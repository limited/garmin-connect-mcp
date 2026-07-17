from __future__ import annotations

import asyncio
import contextlib
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from garminconnect import (
    Garmin,
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)


class GarminError(RuntimeError):
    pass


class GarminAuthRequired(GarminError):
    pass


class GarminRateLimited(GarminError):
    pass


class GarminUnavailable(GarminError):
    pass


class GarminAdapter:
    """Replaceable wrapper around the unofficial python-garminconnect client."""

    def __init__(self, tokenstore: Path):
        self.tokenstore = tokenstore
        self.tokenstore.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._client: Garmin | None = None
        self._lock = threading.RLock()

    @property
    def has_tokens(self) -> bool:
        return self.tokenstore.exists() and any(self.tokenstore.iterdir())

    def secure_token_files(self) -> None:
        if not self.tokenstore.exists():
            return
        os.chmod(self.tokenstore, 0o700)
        for path in self.tokenstore.rglob("*"):
            with contextlib.suppress(OSError):
                os.chmod(path, 0o700 if path.is_dir() else 0o600)

    def login_interactive(
        self,
        email: str,
        password: str,
        prompt_mfa: Callable[[], str],
    ) -> dict[str, Any]:
        with self._lock:
            client = Garmin(email=email, password=password, prompt_mfa=prompt_mfa)
            self._translate(lambda: client.login(str(self.tokenstore)))
            self._client = client
            self.secure_token_files()
            return {
                "connected": True,
                "display_name": client.get_full_name(),
                "tokenstore": str(self.tokenstore),
            }

    def clear_tokens(self) -> None:
        with self._lock:
            self._client = None
            if self.tokenstore.exists():
                for path in sorted(self.tokenstore.rglob("*"), reverse=True):
                    if path.is_file() or path.is_symlink():
                        path.unlink(missing_ok=True)
                    elif path.is_dir():
                        path.rmdir()

    def _ensure_client(self) -> Garmin:
        with self._lock:
            if self._client is not None:
                return self._client
            if not self.has_tokens:
                raise GarminAuthRequired("Garmin is not connected. Run `garmin-open-mcp login`.")
            client = Garmin()
            self._translate(lambda: client.login(str(self.tokenstore)))
            self._client = client
            self.secure_token_files()
            return client

    def _translate(self, operation: Callable[[], Any]) -> Any:
        try:
            return operation()
        except GarminConnectAuthenticationError as exc:
            self._client = None
            raise GarminAuthRequired(
                "Garmin authentication expired or was rejected. Run `garmin-open-mcp login`."
            ) from exc
        except GarminConnectTooManyRequestsError as exc:
            raise GarminRateLimited(
                "Garmin rate-limited this account. Wait before syncing again."
            ) from exc
        except GarminConnectConnectionError as exc:
            raise GarminUnavailable(f"Garmin Connect request failed: {exc}") from exc
        except GarminError:
            raise
        except Exception as exc:
            raise GarminUnavailable(f"Unexpected Garmin response: {exc}") from exc

    def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            client = self._ensure_client()
            return self._translate(lambda: getattr(client, method)(*args, **kwargs))

    async def call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        return await asyncio.to_thread(self._call, method, *args, **kwargs)

    async def connection_status(self, verify: bool = False) -> dict[str, Any]:
        if not self.has_tokens:
            return {"connected": False, "reason": "No Garmin token session found"}
        if not verify:
            return {"connected": True, "verified": False}
        try:
            name = await self.call("get_full_name")
            return {"connected": True, "verified": True, "display_name": name}
        except GarminError as exc:
            return {"connected": False, "verified": True, "reason": str(exc)}
