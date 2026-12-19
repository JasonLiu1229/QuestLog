"""Shared state for one server process: settings, HTTP client, cache, IGDB client."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from .cache import TTLCache
from .config import Settings
from .credentials import get_secret
from .errors import ConfigError
from .http import make_client
from .igdb import IGDBClient


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class AppContext:
    settings: Settings
    cache: TTLCache = field(default_factory=TTLCache)
    clock: Callable[[], datetime] = _utcnow
    _http: httpx.AsyncClient | None = None
    _igdb: IGDBClient | None = None

    @property
    def http(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = make_client(self.settings.http_timeout)
        return self._http

    def igdb(self) -> IGDBClient:
        if self._igdb is None:
            client_id, _ = get_secret("twitch_client_id", self.settings)
            secret, _ = get_secret("twitch_client_secret", self.settings)
            if not client_id or not secret:
                raise ConfigError(
                    "IGDB isn't set up yet. In the project folder run `uv run questlog-mcp setup` "
                    "(see the README), then restart Claude."
                )
            self._igdb = IGDBClient(self.http, client_id, secret, self.cache)
        return self._igdb

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
