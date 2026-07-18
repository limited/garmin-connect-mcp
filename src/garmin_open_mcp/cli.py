from __future__ import annotations

import getpass
import json
import logging
import sys
from pathlib import Path
from typing import Annotated

import typer
import uvicorn

from garmin_open_mcp.adapters.garmin import GarminError
from garmin_open_mcp.api.app import create_app
from garmin_open_mcp.container import get_container
from garmin_open_mcp.mcp_server import create_mcp_server

app = typer.Typer(
    no_args_is_help=True,
    help="Unofficial, self-hosted Garmin Connect MCP server.",
)


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


@app.command("init")
def initialize() -> None:
    """Initialize private storage and generate the API key."""
    container = get_container()
    key = container.settings.resolved_api_key()
    typer.echo(f"Data directory: {container.settings.data_dir}")
    typer.echo(f"Database: {container.settings.database_path}")
    typer.echo(f"API key: {key}")
    typer.echo("Keep the API key private. It grants access to Garmin health data.")


@app.command()
def login(
    email: Annotated[str | None, typer.Option(help="Garmin email; prompts if omitted")] = None,
) -> None:
    """Log into Garmin interactively and store only the resulting session tokens."""
    container = get_container()
    email = email or typer.prompt("Garmin email")
    password = getpass.getpass("Garmin password: ")
    if not password:
        raise typer.BadParameter("Password cannot be empty")
    try:
        result = container.garmin.login_interactive(
            email,
            password,
            prompt_mfa=lambda: typer.prompt("Garmin MFA code"),
        )
    except GarminError as exc:
        typer.echo(f"Login failed: {exc}", err=True)
        raise typer.Exit(1) from exc
    finally:
        password = ""
    typer.echo(f"Connected: {result.get('display_name') or email}")
    typer.echo(f"Tokens stored at {container.settings.tokenstore_path}")
    typer.echo(
        "Authentication succeeded. Any strategy-specific 429 warnings above mean "
        "a fallback login strategy was rate-limited; a later strategy succeeded."
    )


@app.command()
def logout(
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip confirmation")] = False,
) -> None:
    """Remove the locally stored Garmin session."""
    container = get_container()
    if not yes and not typer.confirm("Delete locally stored Garmin session tokens?"):
        raise typer.Abort()
    container.garmin.clear_tokens()
    typer.echo("Garmin session tokens removed.")


@app.command("show-api-key")
def show_api_key() -> None:
    """Print the static key used by REST and remote MCP clients."""
    typer.echo(get_container().settings.resolved_api_key())


@app.command()
def status(
    verify: Annotated[
        bool, typer.Option(help="Make a lightweight Garmin request to verify tokens")
    ] = False,
) -> None:
    """Show connection and synchronization status."""
    import asyncio

    result = asyncio.run(get_container().service.status(verify=verify))
    typer.echo(json.dumps(result, indent=2, default=str))


@app.command()
def doctor() -> None:
    """Verify storage permissions, Garmin authentication, and API configuration."""
    import asyncio

    container = get_container()
    checks = {
        "data_directory": {
            "path": str(container.settings.data_dir),
            "exists": container.settings.data_dir.exists(),
        },
        "database": {
            "path": str(container.settings.database_path),
            "exists": container.settings.database_path.exists(),
        },
        "api_key": {"configured": bool(container.settings.resolved_api_key())},
        "garmin": asyncio.run(container.service.status(verify=True)),
    }
    typer.echo(json.dumps(checks, indent=2, default=str))
    if not checks["garmin"].get("connected"):
        raise typer.Exit(1)


@app.command()
def sync(
    days: Annotated[int, typer.Option(min=1, max=31, help="Recent days to synchronize")] = 7,
) -> None:
    """Synchronize recent Garmin health summaries and activities."""
    import asyncio

    configure_logging(get_container().settings.log_level)
    try:
        result = asyncio.run(get_container().service.sync_recent(days))
    except (GarminError, ValueError, RuntimeError) as exc:
        typer.echo(f"Sync failed: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(result, indent=2, default=str))


@app.command()
def serve(
    host: Annotated[str | None, typer.Option(help="HTTP bind address")] = None,
    port: Annotated[int | None, typer.Option(help="HTTP port")] = None,
    reload: Annotated[bool, typer.Option(help="Enable development reload")] = False,
) -> None:
    """Serve REST/OpenAPI and remote Streamable HTTP MCP endpoints."""
    settings = get_container().settings
    configure_logging(settings.log_level)
    uvicorn.run(
        create_app(),
        host=host or settings.host,
        port=port or settings.port,
        log_level=settings.log_level.lower(),
        reload=reload,
    )


@app.command()
def stdio() -> None:
    """Run a local stdio MCP server for desktop clients."""
    configure_logging(get_container().settings.log_level)
    create_mcp_server().run(transport="stdio")


@app.command("print-config")
def print_config() -> None:
    """Print a sample MCP client configuration."""
    executable = str(Path(sys.argv[0]).resolve())
    config = {
        "mcpServers": {
            "garmin": {
                "command": executable,
                "args": ["stdio"],
            }
        }
    }
    typer.echo(json.dumps(config, indent=2))
