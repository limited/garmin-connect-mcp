from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from garmin_open_mcp.adapters.database import Database
from garmin_open_mcp.services.garmin_service import GarminService, normalize_activity, normalize_day


class FakeGarmin:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.has_tokens = True

    async def connection_status(self, verify: bool = False) -> dict[str, Any]:
        return {"connected": True, "verified": verify}

    async def call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        self.calls.append((method, args))
        responses: dict[str, Any] = {
            "get_stats": {
                "totalSteps": 12345,
                "restingHeartRate": 49,
                "averageStressLevel": 22,
                "bodyBatteryMostRecentValue": 76,
            },
            "get_sleep_data": {
                "dailySleepDTO": {
                    "sleepTimeSeconds": 28800,
                    "deepSleepSeconds": 4200,
                    "lightSleepSeconds": 16800,
                    "remSleepSeconds": 5400,
                    "sleepScores": {"overall": {"value": 86}},
                }
            },
            "get_hrv_data": {"hrvSummary": {"weeklyAvg": 61, "lastNightAvg": 65}},
            "get_activities_by_date": [
                {
                    "activityId": 42,
                    "activityName": "Morning Run",
                    "activityType": {"typeKey": "running"},
                    "startTimeLocal": "2026-07-17 07:00:00",
                    "duration": 1800,
                    "distance": 5000,
                }
            ],
            "get_activity": {
                "activityId": 42,
                "activityName": "Morning Run",
                "activityType": {"typeKey": "running"},
                "startTimeLocal": "2026-07-17 07:00:00",
            },
        }
        return responses[method]


@pytest.fixture
def service(tmp_path: Path) -> GarminService:
    return GarminService(FakeGarmin(), Database(tmp_path / "test.sqlite3"))  # type: ignore[arg-type]


def test_normalize_activity() -> None:
    result = normalize_activity(
        {
            "activityId": 99,
            "activityName": "Ride",
            "activityType": {"typeKey": "cycling"},
            "distance": 30000,
        }
    )
    assert result["activity_id"] == "99"
    assert result["type"] == "cycling"
    assert result["distance_meters"] == 30000


def test_normalize_day_finds_nested_values() -> None:
    result = normalize_day(
        "2026-07-17",
        {"totalSteps": 10000},
        {"dailySleepDTO": {"sleepTimeSeconds": 27000}},
        {"hrvSummary": {"weeklyAvg": 55}},
    )
    assert result["steps"] == 10000
    assert result["sleep"]["duration_seconds"] == 27000
    assert result["hrv"]["weekly_average"] == 55


@pytest.mark.asyncio
async def test_get_day_uses_cache(service: GarminService) -> None:
    first = await service.get_day("2026-07-17")
    second = await service.get_day("2026-07-17")
    fake = service.garmin
    assert first["steps"] == 12345
    assert first["cached"] is False
    assert second["cached"] is True
    assert len(fake.calls) == 3  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_activity_refresh_populates_cache(service: GarminService) -> None:
    result = await service.list_activities("2026-07-01", "2026-07-17", refresh=True)
    cached = await service.list_activities("2026-07-01", "2026-07-17")
    assert result["count"] == 1
    assert result["activities"][0]["name"] == "Morning Run"
    assert cached["count"] == 1
    assert cached["cached"] is True


def test_trends_aggregate_cached_days(service: GarminService) -> None:
    service.database.put_cache(
        "day", "2026-07-16", {"steps": 8000, "resting_heart_rate": 50, "sleep": {}}
    )
    service.database.put_cache(
        "day", "2026-07-17", {"steps": 12000, "resting_heart_rate": 48, "sleep": {}}
    )
    result = service.trends("2026-07-16", "2026-07-17")
    assert result["totals"]["steps"] == 20000
    assert result["daily_averages"]["steps"] == 10000
    assert result["daily_averages"]["resting_heart_rate"] == 49
