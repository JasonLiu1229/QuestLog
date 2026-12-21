"""Shared state for one server process: settings, HTTP client, cache, API clients, database."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from .cache import TTLCache
from .config import Settings
from .credentials import get_secret
from .db import Database
from .errors import ConfigError
from .http import make_client
from .igdb import IGDBClient
from .prices import PriceClient
from .steam import SteamClient


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class AppContext:
    settings: Settings
    cache: TTLCache = field(default_factory=TTLCache)
    clock: Callable[[], datetime] = _utcnow
    _http: httpx.AsyncClient | None = None
    _igdb: IGDBClient | None = None
    _prices: PriceClient | None = None
    _db: Database | None = None
    _steam: SteamClient | None = None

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

    def prices(self) -> PriceClient:
        if self._prices is None:
            self._prices = PriceClient(self.http, self.cache, self.settings.country)
        return self._prices

    def steam(self) -> SteamClient:
        if self._steam is None:
            key, _ = get_secret("steam_api_key", self.settings)
            steam_id, _ = get_secret("steam_id", self.settings)
            self._steam = SteamClient(self.http, self.cache, key, steam_id)
        return self._steam

    def db(self) -> Database:
        if self._db is None:
            self._db = Database(self.settings.db_path)
        return self._db

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
        if self._db is not None:
            self._db.close()
