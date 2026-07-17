from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from garmin_open_mcp.adapters.database import Database
from garmin_open_mcp.adapters.garmin import GarminAdapter
from garmin_open_mcp.config import Settings, get_settings
from garmin_open_mcp.services.garmin_service import GarminService


@dataclass(slots=True)
class Container:
    settings: Settings
    database: Database
    garmin: GarminAdapter
    service: GarminService


@lru_cache(maxsize=1)
def get_container() -> Container:
    settings = get_settings()
    database = Database(settings.database_path)
    garmin = GarminAdapter(settings.tokenstore_path)
    service = GarminService(garmin, database, max_sync_days=settings.max_sync_days)
    return Container(settings=settings, database=database, garmin=garmin, service=service)
