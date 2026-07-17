from __future__ import annotations

import contextlib
import os
import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for the single-user server."""

    model_config = SettingsConfigDict(env_prefix="GARMIN_MCP_", extra="ignore")

    data_dir: Path = Field(
        default_factory=lambda: Path.home() / ".local" / "share" / "garmin-open-mcp"
    )
    host: str = "0.0.0.0"
    port: int = 8000
    public_url: str | None = None
    api_key: str | None = None
    log_level: str = "INFO"
    max_sync_days: int = 31
    cache_ttl_minutes: int = 60

    @property
    def database_path(self) -> Path:
        return self.data_dir / "garmin.sqlite3"

    @property
    def tokenstore_path(self) -> Path:
        return self.data_dir / "tokens"

    @property
    def api_key_path(self) -> Path:
        return self.data_dir / "api-key"

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.tokenstore_path.mkdir(parents=True, exist_ok=True, mode=0o700)
        with contextlib.suppress(OSError):
            os.chmod(self.data_dir, 0o700)
            os.chmod(self.tokenstore_path, 0o700)

    def resolved_api_key(self) -> str:
        if self.api_key:
            return self.api_key
        self.ensure_directories()
        if self.api_key_path.exists():
            return self.api_key_path.read_text(encoding="utf-8").strip()
        key = secrets.token_urlsafe(32)
        self.api_key_path.write_text(key + "\n", encoding="utf-8")
        os.chmod(self.api_key_path, 0o600)
        return key


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
