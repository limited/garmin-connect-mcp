from __future__ import annotations

import secrets
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field

from garmin_open_mcp.adapters.garmin import (
    GarminAuthRequired,
    GarminError,
    GarminRateLimited,
)
from garmin_open_mcp.container import Container, get_container
from garmin_open_mcp.mcp_server import create_mcp_server


class SyncRequest(BaseModel):
    days: int = Field(default=7, ge=1, le=31)


class MCPKeyMiddleware:
    """Protect the remote MCP route with the same static bearer/API key."""

    def __init__(self, app: Any, api_key: str):
        self.app = app
        self.api_key = api_key

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        if scope.get("type") == "http" and path.startswith("/mcp"):
            headers = {k.lower(): v for k, v in scope.get("headers", [])}
            authorization = headers.get(b"authorization", b"").decode()
            x_api_key = headers.get(b"x-api-key", b"").decode()
            supplied = authorization.removeprefix("Bearer ") if authorization else x_api_key
            if not supplied or not secrets.compare_digest(supplied, self.api_key):
                response = JSONResponse(
                    {"detail": "Missing or invalid API key"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(container: Container | None = None) -> FastAPI:
    container = container or get_container()
    service = container.service
    api_key = container.settings.resolved_api_key()
    mcp = create_mcp_server(container)
    mcp_app = mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with mcp_app.router.lifespan_context(mcp_app):
            yield

    app = FastAPI(
        title="Garmin Open MCP",
        version="0.1.0",
        description=(
            "Unofficial, self-hosted Garmin Connect API for MCP and GPT Actions. "
            "Not affiliated with or endorsed by Garmin."
        ),
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
        servers=(
            [{"url": container.settings.public_url}] if container.settings.public_url else None
        ),
    )

    api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

    async def require_api_key(request: Request, key: str | None = Security(api_key_header)) -> None:
        authorization = request.headers.get("Authorization", "")
        bearer_key = (
            authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else None
        )
        supplied = key or bearer_key
        if not supplied or not secrets.compare_digest(supplied, api_key):
            raise HTTPException(
                status_code=401,
                detail="Missing or invalid API key; use X-API-Key or Authorization: Bearer",
            )

    router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)])

    @router.get("/status", operation_id="getGarminConnectionStatus")
    async def status(verify: bool = False) -> dict[str, Any]:
        """Check Garmin connection and local synchronization status."""
        return await service.status(verify=verify)

    @router.post("/sync", operation_id="syncGarminData")
    async def sync(request: SyncRequest) -> dict[str, Any]:
        """Synchronize recent health and activity data from Garmin Connect."""
        return await service.sync_recent(request.days)

    @router.get("/day/{day}", operation_id="getGarminDay")
    async def get_day(day: date, refresh: bool = False) -> dict[str, Any]:
        """Get a consolidated Garmin health summary for one day."""
        return await service.get_day(day.isoformat(), refresh=refresh)

    @router.get("/sleep/{day}", operation_id="getGarminSleep")
    async def get_sleep(
        day: date, refresh: bool = False, include_raw: bool = False
    ) -> dict[str, Any]:
        """Get Garmin sleep metrics and stages for one day."""
        result = await service.get_sleep(day.isoformat(), refresh=refresh)
        if not include_raw:
            result.pop("data", None)
        return result

    @router.get("/activities", operation_id="listGarminActivities")
    async def list_activities(
        start_date: date,
        end_date: date,
        activity_type: str | None = None,
        refresh: bool = False,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> dict[str, Any]:
        """List Garmin activities in an inclusive date range."""
        return await service.list_activities(
            start_date.isoformat(),
            end_date.isoformat(),
            activity_type=activity_type,
            refresh=refresh,
            limit=limit,
        )

    @router.get("/activities/{activity_id}", operation_id="getGarminActivity")
    async def get_activity(
        activity_id: str, refresh: bool = False, include_samples: bool = False
    ) -> dict[str, Any]:
        """Get one Garmin activity and optionally capped chart samples."""
        return await service.get_activity(activity_id, refresh, include_samples)

    @router.get("/training/{day}", operation_id="getGarminTrainingStatus")
    async def training(day: date, refresh: bool = False) -> dict[str, Any]:
        """Get Garmin training status and readiness."""
        return await service.get_training_status(day.isoformat(), refresh)

    @router.get("/body", operation_id="getGarminBodyMetrics")
    async def body(start_date: date, end_date: date, refresh: bool = False) -> dict[str, Any]:
        """Get Garmin body composition and blood-pressure data."""
        return await service.get_body_metrics(start_date.isoformat(), end_date.isoformat(), refresh)

    @router.get("/trends", operation_id="getGarminTrends")
    async def trends(start_date: date, end_date: date) -> dict[str, Any]:
        """Calculate trends from synchronized daily summaries."""
        return service.trends(start_date.isoformat(), end_date.isoformat())

    @router.get("/compare", operation_id="compareGarminPeriods")
    async def compare(
        first_start: date,
        first_end: date,
        second_start: date,
        second_end: date,
    ) -> dict[str, Any]:
        """Compare daily averages between two date ranges."""
        return service.compare_periods(
            first_start.isoformat(),
            first_end.isoformat(),
            second_start.isoformat(),
            second_end.isoformat(),
        )

    @router.get("/recent", operation_id="getRecentGarminOverview")
    async def recent(days: Annotated[int, Query(ge=1, le=90)] = 7) -> dict[str, Any]:
        """Get cached health trends and activities for the latest days."""
        end = date.today()
        start = end - timedelta(days=days - 1)
        return {
            "trends": service.trends(start.isoformat(), end.isoformat()),
            "activities": await service.list_activities(
                start.isoformat(), end.isoformat(), refresh=False
            ),
        }

    app.include_router(router)

    @app.exception_handler(GarminAuthRequired)
    async def auth_error(_: Request, exc: GarminAuthRequired) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=401)

    @app.exception_handler(GarminRateLimited)
    async def rate_error(_: Request, exc: GarminRateLimited) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=429)

    @app.exception_handler(GarminError)
    async def garmin_error(_: Request, exc: GarminError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=503)

    @app.exception_handler(ValueError)
    async def value_error(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.get("/health", include_in_schema=False)
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "garmin-open-mcp",
            "garmin_tokens_present": container.garmin.has_tokens,
        }

    @app.get("/docs", include_in_schema=False)
    async def docs() -> HTMLResponse:
        return get_swagger_ui_html(openapi_url="/openapi.json", title="Garmin Open MCP API")

    @app.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
    async def privacy() -> str:
        return PRIVACY_HTML

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def home() -> str:
        state = "Connected" if container.garmin.has_tokens else "Setup required"
        state_class = "good" if container.garmin.has_tokens else "warn"
        return HOME_HTML.replace("{{STATE}}", state).replace("{{STATE_CLASS}}", state_class)

    app.mount("/", MCPKeyMiddleware(mcp_app, api_key))
    return app


HOME_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Garmin Open MCP</title><style>
:root{color-scheme:dark;--bg:#07120e;--panel:#0d2118;--line:#1f4935;--green:#6ee7a8;--muted:#9ab6a8;--text:#eefbf4;--amber:#ffd27d}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at 20% 0,#143c29 0,transparent 38%),var(--bg);color:var(--text);font:16px/1.55 ui-sans-serif,system-ui,-apple-system,sans-serif}
main{max-width:960px;margin:auto;padding:72px 24px}.eyebrow{color:var(--green);font-weight:700;letter-spacing:.12em;text-transform:uppercase;font-size:.78rem}h1{font-size:clamp(2.5rem,8vw,5.5rem);line-height:.95;margin:.3em 0 .25em;letter-spacing:-.055em}h1 span{color:var(--green)}.lead{max-width:690px;color:var(--muted);font-size:1.2rem}.status{display:inline-flex;align-items:center;gap:9px;border:1px solid var(--line);background:#0a1a13;padding:8px 13px;border-radius:999px;margin:24px 0}.dot{width:9px;height:9px;border-radius:50%;background:var(--green);box-shadow:0 0 15px var(--green)}.status.warn .dot{background:var(--amber);box-shadow:0 0 15px var(--amber)}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin:42px 0}.card{border:1px solid var(--line);border-radius:18px;background:linear-gradient(145deg,#10281d,#0a1912);padding:23px}.card b{display:block;font-size:1.05rem;margin-bottom:7px}.card p{margin:0;color:var(--muted);font-size:.92rem}code{background:#06100c;border:1px solid #173a2a;border-radius:7px;padding:2px 6px;color:#b8f7d4}.steps{border-top:1px solid var(--line);padding-top:27px}.steps li{margin:11px 0;color:var(--muted)}a{color:var(--green)}footer{margin-top:50px;color:#6f8e7e;font-size:.85rem}@media(max-width:700px){main{padding-top:45px}.grid{grid-template-columns:1fr}h1{font-size:3.6rem}}
</style></head><body><main><div class="eyebrow">Private · Open source · Self-hosted</div><h1>Your Garmin data,<br><span>ready to talk.</span></h1><p class="lead">A local-first bridge from Garmin Connect to MCP clients and ChatGPT mobile. Your server, your tokens, your health data.</p><div class="status {{STATE_CLASS}}"><span class="dot"></span>{{STATE}}</div><section class="grid"><div class="card"><b>MCP endpoint</b><p>Connect clients at <code>/mcp</code> using your generated bearer key.</p></div><div class="card"><b>GPT Actions API</b><p>Import <code>/openapi.json</code> and authenticate with <code>X-API-Key</code>.</p></div><div class="card"><b>Local cache</b><p>SQLite keeps summaries useful and limits requests to Garmin.</p></div></section><section class="steps"><h2>Get connected</h2><ol><li>On the server, run <code>garmin-open-mcp login</code>.</li><li>Run <code>garmin-open-mcp sync --days 7</code>.</li><li>Get the secret with <code>garmin-open-mcp show-api-key</code>.</li><li>Open the <a href="/docs">API explorer</a> or configure your GPT Action.</li></ol></section><footer>Unofficial community software. Not affiliated with or endorsed by Garmin.</footer></main></body></html>"""

PRIVACY_HTML = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Privacy — Garmin Open MCP</title><style>body{max-width:760px;margin:60px auto;padding:0 22px;background:#07120e;color:#eefbf4;font:16px/1.6 system-ui}a{color:#6ee7a8}h1,h2{line-height:1.15}</style></head><body><a href="/">← Home</a><h1>Privacy</h1><p>Garmin Open MCP is self-hosted software. Garmin session tokens, cached health summaries and activities are stored on the server selected by its operator. The project does not include a central analytics or telemetry service.</p><h2>Data controls</h2><p>Delete the configured data directory or run the logout command to remove local session tokens. Protect the server URL and API key as sensitive credentials.</p><h2>Disclaimer</h2><p>This project is unofficial and is not affiliated with or endorsed by Garmin.</p></body></html>"""
