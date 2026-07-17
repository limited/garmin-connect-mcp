from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any

from garmin_open_mcp.adapters.database import Database
from garmin_open_mcp.adapters.garmin import GarminAdapter, GarminError


def _find_key(value: Any, names: tuple[str, ...]) -> Any:
    if isinstance(value, dict):
        for name in names:
            if name in value and value[name] is not None:
                return value[name]
        for child in value.values():
            found = _find_key(child, names)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_key(child, names)
            if found is not None:
                return found
    return None


def _metric(payload: dict[str, Any], *names: str) -> Any:
    return _find_key(payload, tuple(names))


def normalize_activity(item: dict[str, Any]) -> dict[str, Any]:
    activity_type = item.get("activityType") or item.get("activity_type")
    if isinstance(activity_type, dict):
        activity_type = activity_type.get("typeKey") or activity_type.get("typeId")
    return {
        "activity_id": str(item.get("activityId") or item.get("activity_id") or ""),
        "name": item.get("activityName") or item.get("name"),
        "type": activity_type,
        "start_time_local": item.get("startTimeLocal"),
        "start_time_gmt": item.get("startTimeGMT"),
        "duration_seconds": item.get("duration"),
        "elapsed_seconds": item.get("elapsedDuration"),
        "distance_meters": item.get("distance"),
        "calories": item.get("calories"),
        "average_heart_rate": item.get("averageHR"),
        "max_heart_rate": item.get("maxHR"),
        "average_speed_mps": item.get("averageSpeed"),
        "max_speed_mps": item.get("maxSpeed"),
        "elevation_gain_meters": item.get("elevationGain"),
        "aerobic_training_effect": item.get("aerobicTrainingEffect"),
        "anaerobic_training_effect": item.get("anaerobicTrainingEffect"),
        "device": item.get("deviceId") or item.get("deviceMetaDataDTO"),
        "source": "Garmin Connect (unofficial API)",
    }


def normalize_day(
    day: str,
    stats: dict[str, Any],
    sleep: dict[str, Any] | None,
    hrv: dict[str, Any] | None,
) -> dict[str, Any]:
    sleep = sleep or {}
    hrv = hrv or {}
    return {
        "date": day,
        "steps": _metric(stats, "totalSteps", "steps"),
        "step_goal": _metric(stats, "dailyStepGoal", "stepGoal"),
        "distance_meters": _metric(stats, "totalDistanceMeters", "distanceInMeters"),
        "total_calories": _metric(stats, "totalKilocalories", "totalCalories"),
        "active_calories": _metric(stats, "activeKilocalories", "activeCalories"),
        "resting_heart_rate": _metric(stats, "restingHeartRate"),
        "min_heart_rate": _metric(stats, "minHeartRate"),
        "max_heart_rate": _metric(stats, "maxHeartRate"),
        "average_stress": _metric(stats, "averageStressLevel", "avgStressLevel"),
        "max_stress": _metric(stats, "maxStressLevel"),
        "body_battery": _metric(stats, "bodyBatteryMostRecentValue", "bodyBatteryChargedValue"),
        "moderate_intensity_minutes": _metric(stats, "moderateIntensityMinutes"),
        "vigorous_intensity_minutes": _metric(stats, "vigorousIntensityMinutes"),
        "floors_ascended": _metric(stats, "floorsAscended"),
        "respiration_average": _metric(stats, "avgWakingRespirationValue"),
        "spo2_average": _metric(stats, "averageSpo2"),
        "sleep": {
            "duration_seconds": _metric(sleep, "sleepTimeSeconds"),
            "deep_seconds": _metric(sleep, "deepSleepSeconds"),
            "light_seconds": _metric(sleep, "lightSleepSeconds"),
            "rem_seconds": _metric(sleep, "remSleepSeconds"),
            "awake_seconds": _metric(sleep, "awakeSleepSeconds"),
            "score": _metric(sleep, "sleepScore", "overallScore"),
            "start_gmt": _metric(sleep, "sleepStartTimestampGMT"),
            "end_gmt": _metric(sleep, "sleepEndTimestampGMT"),
        },
        "hrv": {
            "weekly_average": _metric(hrv, "weeklyAvg"),
            "last_night_average": _metric(hrv, "lastNightAvg"),
            "last_night_5_min_high": _metric(hrv, "lastNight5MinHigh"),
            "status": _metric(hrv, "status"),
        },
        "source": "Garmin Connect (unofficial API)",
    }


class GarminService:
    def __init__(self, garmin: GarminAdapter, database: Database, max_sync_days: int = 31):
        self.garmin = garmin
        self.database = database
        self.max_sync_days = max_sync_days
        self._sync_lock = asyncio.Lock()

    async def status(self, verify: bool = False) -> dict[str, Any]:
        status = await self.garmin.connection_status(verify=verify)
        status.update(
            {
                "latest_sync": self.database.latest_sync(),
                "storage": str(self.database.path),
            }
        )
        return status

    async def get_day(self, day: str, refresh: bool = False) -> dict[str, Any]:
        date.fromisoformat(day)
        cached = self.database.get_cache_record("day", day)
        if cached and not refresh:
            return {**cached["payload"], "fetched_at": cached["fetched_at"], "cached": True}

        stats = await self.garmin.call("get_stats", day)
        sleep: dict[str, Any] | None = None
        hrv: dict[str, Any] | None = None
        warnings: list[str] = []
        try:
            sleep = await self.garmin.call("get_sleep_data", day)
        except GarminError as exc:
            warnings.append(f"sleep: {exc}")
        try:
            hrv = await self.garmin.call("get_hrv_data", day)
        except GarminError as exc:
            warnings.append(f"hrv: {exc}")
        result = normalize_day(day, stats, sleep, hrv)
        if warnings:
            result["warnings"] = warnings
        self.database.put_cache("day", day, result)
        return {**result, "fetched_at": Database.now(), "cached": False}

    async def get_sleep(self, day: str, refresh: bool = False) -> dict[str, Any]:
        date.fromisoformat(day)
        cached = self.database.get_cache_record("sleep", day)
        if cached and not refresh:
            return {
                "date": day,
                "data": cached["payload"],
                "fetched_at": cached["fetched_at"],
                "cached": True,
            }
        payload = await self.garmin.call("get_sleep_data", day)
        self.database.put_cache("sleep", day, payload)
        normalized = normalize_day(day, {}, payload, {})["sleep"]
        return {
            "date": day,
            "summary": normalized,
            "data": payload,
            "fetched_at": Database.now(),
            "cached": False,
        }

    async def list_activities(
        self,
        start_date: str,
        end_date: str,
        activity_type: str | None = None,
        refresh: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        if end < start:
            raise ValueError("end_date must be on or after start_date")
        if (end - start).days > 366:
            raise ValueError("activity queries are limited to 366 days")
        limit = max(1, min(limit, 500))
        if refresh:
            payload = await self.garmin.call(
                "get_activities_by_date", start_date, end_date, activity_type
            )
            self.database.upsert_activities(payload)
        cached = self.database.list_activities(start_date, end_date, activity_type, limit)
        return {
            "start_date": start_date,
            "end_date": end_date,
            "activity_type": activity_type,
            "count": len(cached),
            "activities": [normalize_activity(item) for item in cached],
            "cached": not refresh,
        }

    async def get_activity(
        self, activity_id: str, refresh: bool = False, include_samples: bool = False
    ) -> dict[str, Any]:
        payload = self.database.get_activity(activity_id)
        if refresh or payload is None:
            payload = await self.garmin.call("get_activity", activity_id)
            self.database.upsert_activities([payload])
        result: dict[str, Any] = {
            "summary": normalize_activity(payload),
            "details": payload,
            "cached": not refresh,
        }
        if include_samples:
            result["samples"] = await self.garmin.call(
                "get_activity_details", activity_id, 500, 1000
            )
        return result

    async def get_training_status(self, day: str, refresh: bool = False) -> dict[str, Any]:
        date.fromisoformat(day)
        cached = self.database.get_cache_record("training", day)
        if cached and not refresh:
            return {
                "date": day,
                "data": cached["payload"],
                "fetched_at": cached["fetched_at"],
                "cached": True,
            }
        status = await self.garmin.call("get_training_status", day)
        readiness = await self.garmin.call("get_training_readiness", day)
        result = {"status": status, "readiness": readiness}
        self.database.put_cache("training", day, result)
        return {"date": day, "data": result, "fetched_at": Database.now(), "cached": False}

    async def get_body_metrics(
        self, start_date: str, end_date: str, refresh: bool = False
    ) -> dict[str, Any]:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        if end < start or (end - start).days > 366:
            raise ValueError("body metric range must be between 0 and 366 days")
        key = f"{start_date}:{end_date}"
        cached = self.database.get_cache_record("body", key)
        if cached and not refresh:
            return {"data": cached["payload"], "fetched_at": cached["fetched_at"], "cached": True}
        composition = await self.garmin.call("get_body_composition", start_date, end_date)
        blood_pressure = await self.garmin.call("get_blood_pressure", start_date, end_date)
        result = {"body_composition": composition, "blood_pressure": blood_pressure}
        self.database.put_cache("body", key, result)
        return {"data": result, "fetched_at": Database.now(), "cached": False}

    async def sync_recent(self, days: int = 7) -> dict[str, Any]:
        if not 1 <= days <= self.max_sync_days:
            raise ValueError(f"days must be between 1 and {self.max_sync_days}")
        if self._sync_lock.locked():
            raise RuntimeError("A Garmin sync is already running")
        async with self._sync_lock:
            run_id = self.database.start_sync(days)
            end = date.today()
            start = end - timedelta(days=days - 1)
            details: dict[str, Any] = {"days": 0, "activities": 0, "errors": []}
            try:
                activities = await self.garmin.call(
                    "get_activities_by_date", start.isoformat(), end.isoformat(), None
                )
                details["activities"] = self.database.upsert_activities(activities)
                cursor = start
                while cursor <= end:
                    try:
                        await self.get_day(cursor.isoformat(), refresh=True)
                        details["days"] += 1
                    except GarminError as exc:
                        details["errors"].append({"date": cursor.isoformat(), "error": str(exc)})
                    cursor += timedelta(days=1)
                status = "partial" if details["errors"] else "completed"
                self.database.finish_sync(run_id, status, details)
                return {"sync_id": run_id, "status": status, **details}
            except Exception as exc:
                details["fatal_error"] = str(exc)
                self.database.finish_sync(run_id, "failed", details)
                raise

    def trends(self, start_date: str, end_date: str) -> dict[str, Any]:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        if end < start or (end - start).days > 366:
            raise ValueError("trend range must be between 0 and 366 days")
        rows = self.database.list_cache("day", start_date, end_date)
        metrics = [
            "steps",
            "distance_meters",
            "total_calories",
            "active_calories",
            "resting_heart_rate",
            "average_stress",
            "body_battery",
            "moderate_intensity_minutes",
            "vigorous_intensity_minutes",
        ]
        totals: dict[str, float] = {}
        averages: dict[str, float] = {}
        for metric in metrics:
            values = [row["payload"].get(metric) for row in rows]
            numeric = [float(value) for value in values if isinstance(value, int | float)]
            if numeric:
                totals[metric] = round(sum(numeric), 2)
                averages[metric] = round(sum(numeric) / len(numeric), 2)
        sleep_values = [row["payload"].get("sleep", {}).get("duration_seconds") for row in rows]
        sleep_numeric = [float(value) for value in sleep_values if isinstance(value, int | float)]
        if sleep_numeric:
            averages["sleep_duration_seconds"] = round(sum(sleep_numeric) / len(sleep_numeric), 2)
        return {
            "start_date": start_date,
            "end_date": end_date,
            "days_requested": (end - start).days + 1,
            "days_available": len(rows),
            "totals": totals,
            "daily_averages": averages,
            "daily": [{"date": row["key"], **row["payload"]} for row in rows],
        }

    def compare_periods(
        self, first_start: str, first_end: str, second_start: str, second_end: str
    ) -> dict[str, Any]:
        first = self.trends(first_start, first_end)
        second = self.trends(second_start, second_end)
        changes: dict[str, Any] = {}
        keys = set(first["daily_averages"]) | set(second["daily_averages"])
        for key in sorted(keys):
            before = first["daily_averages"].get(key)
            after = second["daily_averages"].get(key)
            if before is None or after is None:
                continue
            delta = round(after - before, 2)
            percent = round((delta / before) * 100, 2) if before else None
            changes[key] = {
                "first_average": before,
                "second_average": after,
                "absolute_change": delta,
                "percent_change": percent,
            }
        return {"first_period": first, "second_period": second, "changes": changes}

    def about(self) -> dict[str, Any]:
        return {
            "name": "Garmin Open MCP",
            "version": "0.1.0",
            "unofficial": True,
            "notice": "Not affiliated with or endorsed by Garmin.",
            "server_time": datetime.now(UTC).isoformat(),
        }
