"""IGDB client: Twitch app token, rate limiting, and the queries QuestLog needs.

IGDB rules: Twitch "client credentials" token, POST bodies in Apicalypse,
at most 4 requests per second.
"""

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx

from .cache import TTLCache
from .errors import ConfigError, NotFoundError, UpstreamError, UpstreamStatusError
from .http import request_json

TOKEN_URL = "https://id.twitch.tv/oauth2/token"
API_URL = "https://api.igdb.com/v4"

HOUR = 3600
DAY = 24 * HOUR

# IGDB game_type ids we treat as "real games" in lists:
# 0 main game, 4 standalone expansion, 8 remake, 9 remaster, 10 expanded game.
MAIN_GAME_TYPES = (0, 4, 8, 9, 10)
GAME_TYPE_LABELS = {
    0: "game", 1: "DLC", 2: "expansion", 3: "bundle", 4: "standalone expansion",
    5: "mod", 6: "episode", 7: "season", 8: "remake", 9: "remaster",
    10: "expanded game", 11: "port", 12: "fork", 13: "pack", 14: "update",
}

LIST_FIELDS = (
    "name,url,first_release_date,hypes,total_rating,total_rating_count,"
    "genres.name,themes.name,platforms.abbreviation,platforms.name,summary"
)

# Common words people use -> the IGDB genre/theme name they mean.
GENRE_ALIASES = {
    "rpg": "Role-playing (RPG)",
    "roleplaying": "Role-playing (RPG)",
    "fps": "Shooter",
    "shooters": "Shooter",
    "rts": "Real Time Strategy (RTS)",
    "tbs": "Turn-based strategy (TBS)",
    "turnbased": "Turn-based strategy (TBS)",
    "platformer": "Platform",
    "platformers": "Platform",
    "sports": "Sport",
    "sim": "Simulator",
    "simulation": "Simulator",
    "cardgame": "Card & Board Game",
    "boardgame": "Card & Board Game",
    "pointandclick": "Point-and-click",
    "scifi": "Science fiction",
    "openworld": "Open world",
    "horrorgames": "Horror",
    "4x": "4X (explore, expand, exploit, and exterminate)",
    "battleroyale": "Battle Royale",
}

PLATFORM_ALIASES = {
    "windows": "PC",
    "steam": "PC",
    "playstation5": "PS5",
    "playstation4": "PS4",
    "xbox": "Xbox Series X|S",
    "xboxseries": "Xbox Series X|S",
    "xsx": "Xbox Series X|S",
    "macos": "Mac",
    "osx": "Mac",
    "switch": "Switch",
    "nintendoswitch": "Switch",
}


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower().replace("&", "and"))


def quote(text: str) -> str:
    """Make user text safe inside an Apicalypse string literal."""
    cleaned = text.replace("\\", " ").replace('"', " ").replace(";", " ")
    return '"' + " ".join(cleaned.split()) + '"'


@dataclass(frozen=True)
class Filter:
    field: str  # "genres", "themes", "keywords" or "platforms"
    id: int
    name: str


class RateLimiter:
    """At most `per_second` request starts per second, `concurrent` open at once."""

    def __init__(
        self,
        per_second: float = 4,
        concurrent: int = 4,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._interval = 1.0 / per_second
        self._sem = asyncio.Semaphore(concurrent)
        self._lock = asyncio.Lock()
        self._next = 0.0
        self._clock = clock

    async def __aenter__(self) -> None:
        await self._sem.acquire()
        async with self._lock:
            wait = self._next - self._clock()
            if wait > 0:
                await asyncio.sleep(wait)
            self._next = max(self._clock(), self._next) + self._interval

    async def __aexit__(self, *exc: object) -> None:
        self._sem.release()


class IGDBClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        client_id: str,
        client_secret: str,
        cache: TTLCache,
        *,
        clock: Callable[[], float] = time.time,
        limiter: RateLimiter | None = None,
    ) -> None:
        self._http = http
        self._client_id = client_id
        self._client_secret = client_secret
        self._cache = cache
        self._clock = clock
        self._limiter = limiter or RateLimiter()
        self._token: str | None = None
        self._expires_at = 0.0
        self._token_lock = asyncio.Lock()

    # ---------- auth ----------

    def _token_valid(self) -> bool:
        return self._token is not None and self._clock() < self._expires_at - 300

    async def get_token(self, *, force: bool = False) -> str:
        if not force and self._token_valid():
            return self._token  # type: ignore[return-value]
        async with self._token_lock:
            if not force and self._token_valid():
                return self._token  # type: ignore[return-value]
            try:
                data = await request_json(
                    self._http,
                    "POST",
                    TOKEN_URL,
                    source="Twitch",
                    data={
                        "client_id": self._client_id,
                        "client_secret": self._client_secret,
                        "grant_type": "client_credentials",
                    },
                )
            except UpstreamStatusError as exc:
                if exc.status in (400, 401, 403):
                    raise ConfigError(
                        "Twitch rejected the Client ID or Client Secret. "
                        "Run `uv run questlog-mcp setup` to enter them again."
                    ) from exc
                raise
            token = data.get("access_token") if isinstance(data, dict) else None
            if not token:
                raise UpstreamError("Twitch", "no access token in the response")
            self._token = token
            self._expires_at = self._clock() + float(data.get("expires_in", HOUR))
            return token

    # ---------- raw queries ----------

    async def query(self, endpoint: str, body: str) -> list[dict[str, Any]]:
        for attempt in (0, 1):
            token = await self.get_token(force=attempt == 1)
            async with self._limiter:
                try:
                    data = await request_json(
                        self._http,
                        "POST",
                        f"{API_URL}/{endpoint}",
                        source="IGDB",
                        content=body.encode(),
                        headers={
                            "Client-ID": self._client_id,
                            "Authorization": f"Bearer {token}",
                            "Accept": "application/json",
                        },
                    )
                except UpstreamStatusError as exc:
                    if exc.status == 401 and attempt == 0:
                        continue  # token expired early: get a new one and retry once
                    if exc.status in (401, 403):
                        raise ConfigError(
                            "IGDB refused the credentials. Check that the Client ID belongs "
                            "to the same Twitch app as the secret (`uv run questlog-mcp setup`)."
                        ) from exc
                    if exc.status == 400:
                        raise UpstreamError(
                            "IGDB", f"rejected the query ({exc.body}). This is a QuestLog bug."
                        ) from exc
                    raise
            if not isinstance(data, list):
                raise UpstreamError("IGDB", "returned an unexpected response")
            return data
        raise UpstreamError("IGDB", "authentication failed twice")  # pragma: no cover

    async def _reference(self, endpoint: str, fields: str) -> list[dict[str, Any]]:
        return await self._cache.get_or_set(
            f"igdb:{endpoint}",
            DAY,
            lambda: self.query(endpoint, f"fields {fields}; limit 500;"),
        )

    # ---------- lookups ----------

    async def resolve_genre(self, text: str) -> Filter:
        """Match a genre, theme ("horror", "open world") or keyword ("roguelike")."""
        wanted = normalize(GENRE_ALIASES.get(normalize(text), text))
        if not wanted:
            raise NotFoundError("Genre is empty.")

        genres = await self._reference("genres", "name,slug")
        themes = await self._reference("themes", "name,slug")
        for field, items in (("genres", genres), ("themes", themes)):
            match = _best_match(wanted, items, ("name", "slug"))
            if match:
                return Filter(field, match["id"], match["name"])

        keywords = await self.query(
            "keywords", f"fields name; where name ~ {quote(text)}; limit 1;"
        )
        if keywords:
            return Filter("keywords", keywords[0]["id"], keywords[0]["name"])

        names = sorted({g["name"] for g in genres} | {t["name"] for t in themes})
        raise NotFoundError(
            f"No IGDB genre, theme or keyword matches '{text}'. Try one of: {', '.join(names)}."
        )

    async def resolve_platform(self, text: str) -> Filter:
        wanted = normalize(PLATFORM_ALIASES.get(normalize(text), text))
        platforms = await self._reference("platforms", "name,abbreviation,alternative_name,slug")
        match = _best_match(wanted, platforms, ("abbreviation", "name", "alternative_name", "slug"))
        if not match:
            raise NotFoundError(
                f"No platform matches '{text}'. Try e.g. PC, PS5, Xbox Series X|S, Switch, Mac."
            )
        return Filter("platforms", match["id"], match["name"])

    # ---------- features ----------

    async def search(self, name: str, limit: int) -> list[dict[str, Any]]:
        body = (
            f"search {quote(name)}; fields {LIST_FIELDS},game_type; limit {limit};"
        )
        return await self._cache.get_or_set(
            f"search:{normalize(name)}:{limit}", HOUR, lambda: self.query("games", body)
        )

    async def upcoming(
        self,
        *,
        now: datetime,
        days: int,
        limit: int,
        genre: Filter | None = None,
        platform: Filter | None = None,
    ) -> list[dict[str, Any]]:
        """Upcoming games, most-followed ("hyped") first, topped up by release date."""
        start = int(now.timestamp()) // HOUR * HOUR  # hour-aligned so the cache can hit
        end = start + days * DAY
        where = [
            f"first_release_date >= {start}",
            f"first_release_date < {end}",
            f"game_type = ({','.join(map(str, MAIN_GAME_TYPES))})",
        ]
        for f in (genre, platform):
            if f:
                where.append(f"{f.field} = ({f.id})")

        async def fetch() -> list[dict[str, Any]]:
            clause = " & ".join(where)
            hyped = await self.query(
                "games",
                f"fields {LIST_FIELDS}; where {clause} & hypes > 0; sort hypes desc; limit {limit};",
            )
            if len(hyped) >= limit:
                return hyped
            seen = [str(g["id"]) for g in hyped]
            extra = clause + (f" & id != ({','.join(seen)})" if seen else "")
            more = await self.query(
                "games",
                f"fields {LIST_FIELDS}; where {extra}; sort first_release_date asc; "
                f"limit {limit - len(hyped)};",
            )
            return hyped + more

        key = f"upcoming:{start}:{days}:{limit}:{genre and genre.id}:{genre and genre.field}:{platform and platform.id}"
        return await self._cache.get_or_set(key, HOUR, fetch)

    async def similar(self, name: str, limit: int) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
        """Return (source game, similar games, from_igdb_list).

        from_igdb_list is False when IGDB has no similar-games list and we fell
        back to games that share the source game's genres and themes.
        """
        sim = "similar_games"
        fields = (
            "name,url,first_release_date,game_type,summary,total_rating,"
            "genres.name,themes.name,keywords.name,game_modes.name,player_perspectives.name,"
            f"{sim}.name,{sim}.url,{sim}.first_release_date,{sim}.genres.name,"
            f"{sim}.themes.name,{sim}.total_rating,{sim}.total_rating_count"
        )
        candidates = await self.query(
            "games", f"search {quote(name)}; fields {fields}; limit 10;"
        )
        if not candidates:
            raise NotFoundError(f"IGDB has no game called '{name}'. Try search_game first.")
        source = _pick_exact(name, candidates)

        similar = sorted(
            source.get(sim) or [],
            key=lambda g: g.get("total_rating_count") or 0,
            reverse=True,
        )[:limit]
        if similar:
            return source, similar, True

        genre_ids = [g["id"] for g in source.get("genres") or [] if "id" in g]
        theme_ids = [t["id"] for t in source.get("themes") or [] if "id" in t]
        if not genre_ids:
            return source, [], False
        where = [
            f"genres = [{','.join(map(str, genre_ids))}]",
            f"id != {source['id']}",
            f"game_type = ({','.join(map(str, MAIN_GAME_TYPES))})",
            "total_rating_count > 20",
        ]
        if theme_ids:
            where.append(f"themes = ({','.join(map(str, theme_ids))})")
        fallback = await self.query(
            "games",
            f"fields {LIST_FIELDS}; where {' & '.join(where)}; "
            f"sort total_rating_count desc; limit {limit};",
        )
        return source, fallback, False


def _best_match(wanted: str, items: list[dict[str, Any]], keys: tuple[str, ...]) -> dict[str, Any] | None:
    """Exact match on any key, then 'ends with' (switch -> nintendoswitch), then 'starts with'."""

    def candidates(item: dict[str, Any]) -> list[str]:
        out = []
        for k in keys:
            value = item.get(k)
            if value:
                out.append(normalize(str(value)))
                inner = re.search(r"\(([^)]+)\)", str(value))  # "Role-playing (RPG)" -> "rpg"
                if inner:
                    out.append(normalize(inner.group(1)))
        return out

    for test in (
        lambda c: c == wanted,
        lambda c: c.endswith(wanted) and len(wanted) >= 3,
        lambda c: c.startswith(wanted) and len(wanted) >= 3,
    ):
        for item in items:
            if any(test(c) for c in candidates(item)):
                return item
    return None


def _pick_exact(name: str, games: list[dict[str, Any]]) -> dict[str, Any]:
    wanted = normalize(name)
    for game in games:
        if normalize(game.get("name", "")) == wanted:
            return game
    return games[0]
