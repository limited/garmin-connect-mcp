from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from garmin_open_mcp.adapters.database import Database
from garmin_open_mcp.api.app import create_app
from garmin_open_mcp.config import Settings
from garmin_open_mcp.container import Container
from garmin_open_mcp.services.garmin_service import GarminService


class APIFakeGarmin:
    has_tokens = False

    async def connection_status(self, verify: bool = False) -> dict[str, Any]:
        return {"connected": False, "verified": verify}

    async def call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"Unexpected Garmin call: {method}")


def make_container(tmp_path: Path) -> Container:
    settings = Settings(data_dir=tmp_path, api_key="test-secret")
    database = Database(settings.database_path)
    garmin = APIFakeGarmin()
    service = GarminService(garmin, database)  # type: ignore[arg-type]
    return Container(  # type: ignore[arg-type]
        settings=settings,
        database=database,
        garmin=garmin,
        service=service,
    )


def test_public_health_and_home(tmp_path: Path) -> None:
    with TestClient(create_app(make_container(tmp_path))) as client:
        assert client.get("/health").status_code == 200
        home = client.get("/")
        assert home.status_code == 200
        assert "Setup required" in home.text


def test_api_requires_key(tmp_path: Path) -> None:
    with TestClient(create_app(make_container(tmp_path))) as client:
        assert client.get("/api/v1/status").status_code == 401
        response = client.get("/api/v1/status", headers={"X-API-Key": "test-secret"})
        assert response.status_code == 200
        assert response.json()["connected"] is False
        bearer_response = client.get(
            "/api/v1/status", headers={"Authorization": "Bearer test-secret"}
        )
        assert bearer_response.status_code == 200


def test_mcp_requires_bearer_key(tmp_path: Path) -> None:
    with TestClient(create_app(make_container(tmp_path))) as client:
        assert client.post("/mcp").status_code == 401
        response = client.post(
            "/mcp",
            headers={
                "Authorization": "Bearer test-secret",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
        )
        assert response.status_code == 200
        assert response.json()["result"]["serverInfo"]["name"] == "Garmin Open MCP"


def test_openapi_describes_action_auth(tmp_path: Path) -> None:
    app = create_app(make_container(tmp_path))
    schema = app.openapi()
    assert schema["components"]["securitySchemes"]["APIKeyHeader"]["name"] == "X-API-Key"
    assert schema["paths"]["/api/v1/day/{day}"]["get"]["operationId"] == "getGarminDay"
