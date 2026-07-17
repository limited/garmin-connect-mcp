from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from urllib.parse import urlparse

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from garmin_open_mcp.container import Container, get_container

READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)


def create_mcp_server(container: Container | None = None) -> FastMCP:
    container = container or get_container()
    service = container.service
    allowed_hosts = ["127.0.0.1:*", "localhost:*", "testserver"]
    allowed_origins = ["http://127.0.0.1:*", "http://localhost:*"]
    if container.settings.public_url:
        parsed = urlparse(container.settings.public_url)
        if parsed.netloc:
            allowed_hosts.append(parsed.netloc)
            allowed_origins.append(f"{parsed.scheme}://{parsed.netloc}")
    mcp = FastMCP(
        name="Garmin Open MCP",
        instructions=(
            "Read the connected user's Garmin health and activity data. "
            "This is an unofficial, self-hosted integration. Prefer cached data; "
            "only request refresh when the user needs current Garmin data."
        ),
        website_url=container.settings.public_url,
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=allowed_origins,
        ),
    )

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    async def garmin_connection_status(verify: bool = False) -> dict[str, Any]:
        """Check whether a Garmin session exists and when data was last synchronized."""
        return await service.status(verify=verify)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    async def garmin_sync(days: int = 7) -> dict[str, Any]:
        """Synchronize recent Garmin daily summaries and activities into the local cache.

        Use sparingly because Garmin's unofficial API can rate-limit frequent requests.
        """
        return await service.sync_recent(days=days)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    async def garmin_get_day(day: str, refresh: bool = False) -> dict[str, Any]:
        """Get a consolidated health summary for one YYYY-MM-DD date."""
        return await service.get_day(day=day, refresh=refresh)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    async def garmin_get_sleep(
        day: str, refresh: bool = False, include_raw: bool = False
    ) -> dict[str, Any]:
        """Get sleep stages and available sleep metrics for one YYYY-MM-DD date."""
        result = await service.get_sleep(day=day, refresh=refresh)
        if not include_raw:
            result.pop("data", None)
        return result

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    async def garmin_list_activities(
        start_date: str,
        end_date: str,
        activity_type: str | None = None,
        refresh: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        """List activities in an inclusive date range using YYYY-MM-DD dates."""
        return await service.list_activities(
            start_date=start_date,
            end_date=end_date,
            activity_type=activity_type,
            refresh=refresh,
            limit=limit,
        )

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    async def garmin_get_activity(
        activity_id: str, refresh: bool = False, include_samples: bool = False
    ) -> dict[str, Any]:
        """Get one activity. Samples are capped and omitted unless explicitly requested."""
        return await service.get_activity(
            activity_id=activity_id,
            refresh=refresh,
            include_samples=include_samples,
        )

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    async def garmin_get_training_status(day: str, refresh: bool = False) -> dict[str, Any]:
        """Get Garmin training status and readiness for one YYYY-MM-DD date."""
        return await service.get_training_status(day=day, refresh=refresh)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    async def garmin_get_body_metrics(
        start_date: str, end_date: str, refresh: bool = False
    ) -> dict[str, Any]:
        """Get body composition and blood-pressure data for a date range."""
        return await service.get_body_metrics(start_date, end_date, refresh)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    async def garmin_get_trends(start_date: str, end_date: str) -> dict[str, Any]:
        """Calculate trends from locally cached daily summaries."""
        return service.trends(start_date=start_date, end_date=end_date)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    async def garmin_compare_periods(
        first_start: str,
        first_end: str,
        second_start: str,
        second_end: str,
    ) -> dict[str, Any]:
        """Compare daily averages for two locally cached date ranges."""
        return service.compare_periods(first_start, first_end, second_start, second_end)

    @mcp.tool(annotations=READ_ONLY, structured_output=True)
    async def garmin_recent_overview(days: int = 7) -> dict[str, Any]:
        """Return cached trends and activities for the most recent number of days."""
        if not 1 <= days <= 90:
            raise ValueError("days must be between 1 and 90")
        end = date.today()
        start = end - timedelta(days=days - 1)
        return {
            "trends": service.trends(start.isoformat(), end.isoformat()),
            "activities": await service.list_activities(
                start.isoformat(), end.isoformat(), refresh=False
            ),
        }

    return mcp
