"""Steam: your owned games with playtime, your wishlist, and store details per game.

- Owned games need a Steam Web API key and a profile whose "Game details" are public.
  Steam applies your privacy settings even to your own key.
- The wishlist must be public too.
- Store details (genres, co-op/multiplayer) need no key.
"""

import re
from dataclasses import dataclass
from typing import Any

import httpx

from .cache import TTLCache
from .errors import ConfigError, NotFoundError, QuestLogError, UpstreamError, UpstreamStatusError
from .http import request_json

API_URL = "https://api.steampowered.com"
STORE_URL = "https://store.steampowered.com/api/appdetails"
APIKEY_PAGE = "https://steamcommunity.com/dev/apikey"
PRIVACY_PAGE = "https://steamcommunity.com/my/edit/settings"

DETAILS_TTL = 7 * 24 * 3600

# Steam store genres -> the IGDB genre/theme names QuestLog's taste profile uses,
# so Steam-only games land on the same tags as everything else.
STEAM_GENRES: dict[str, tuple[str, str]] = {
    "Action": ("themes", "Action"),
    "Adventure": ("genres", "Adventure"),
    "Indie": ("genres", "Indie"),
    "RPG": ("genres", "Role-playing (RPG)"),
    "Strategy": ("genres", "Strategy"),
    "Simulation": ("genres", "Simulator"),
    "Sports": ("genres", "Sport"),
    "Racing": ("genres", "Racing"),
    "Casual": ("genres", "Arcade"),
    "Massively Multiplayer": ("genres", "MOBA"),  # closest coarse match; refined by categories
}
STEAM_CATEGORIES: dict[str, tuple[str, str]] = {
    "Single-player": ("modes", "Single player"),
    "Multi-player": ("modes", "Multiplayer"),
    "Online PvP": ("modes", "Multiplayer"),
    "LAN PvP": ("modes", "Multiplayer"),
    "PvP": ("modes", "Multiplayer"),
    "Co-op": ("modes", "Co-operative"),
    "Online Co-op": ("modes", "Co-operative"),
    "LAN Co-op": ("modes", "Co-operative"),
    "Shared/Split Screen": ("modes", "Split screen"),
    "Shared/Split Screen Co-op": ("modes", "Split screen"),
    "Shared/Split Screen PvP": ("modes", "Split screen"),
    "MMO": ("modes", "Massively Multiplayer Online (MMO)"),
}


@dataclass
class OwnedGame:
    appid: int
    name: str
    minutes: int
    minutes_2weeks: int
    last_played: int  # unix time, 0 if never

    @property
    def hours(self) -> float:
        return round(self.minutes / 60, 1)


def status_from_playtime(game: OwnedGame, liked_hours: float, tried_hours: float = 2.0) -> str:
    """How an imported game enters your log. Steam can't tell love from hate,
    so it never sets "loved", "disliked" or "dropped": those stay yours to set.
    A game opened for less than `tried_hours` is "tried": it doesn't count for your taste."""
    if game.minutes_2weeks > 0:
        return "playing"
    if game.minutes == 0:
        return "backlog"
    if game.minutes >= liked_hours * 60:
        return "liked"
    if game.minutes < tried_hours * 60:
        return "tried"
    return "played"


def steam_meta(appid: int, details: dict[str, Any]) -> dict[str, Any]:
    """Store details -> the same shape as IGDB details, so the taste profile can use them."""
    meta: dict[str, Any] = {
        "id": -appid, "steam_appid": appid, "name": details.get("name") or f"Steam app {appid}",
        "genres": [], "themes": [], "keywords": [], "modes": [], "perspectives": [],
        "source": "steam",
    }
    for g in details.get("genres") or []:
        mapped = STEAM_GENRES.get(g.get("description", ""))
        if mapped and mapped[1] not in meta[mapped[0]]:
            meta[mapped[0]].append(mapped[1])
    for c in details.get("categories") or []:
        mapped = STEAM_CATEGORIES.get(c.get("description", ""))
        if mapped and mapped[1] not in meta[mapped[0]]:
            meta[mapped[0]].append(mapped[1])
    return meta


class SteamClient:
    def __init__(self, http: httpx.AsyncClient, cache: TTLCache, key: str | None, steam_id: str | None) -> None:
        self._http = http
        self._cache = cache
        self.key = key
        self.steam_id = steam_id

    def _need(self, key: bool = True) -> None:
        if (key and not self.key) or not self.steam_id:
            raise ConfigError(
                "Steam isn't set up yet. In the project folder run `uv run questlog-mcp setup steam` "
                "(see docs/steam-setup.md), then restart Claude."
            )

    async def _api(self, path: str, params: dict[str, Any]) -> Any:
        try:
            return await request_json(self._http, "GET", f"{API_URL}/{path}", source="Steam", params=params)
        except UpstreamStatusError as exc:
            if exc.status in (401, 403):
                raise ConfigError(
                    "Steam refused the API key. Check it at "
                    f"{APIKEY_PAGE} and run `uv run questlog-mcp setup steam` again."
                ) from exc
            raise

    async def owned_games(self) -> list[OwnedGame]:
        self._need()
        data = await self._api(
            "IPlayerService/GetOwnedGames/v1/",
            {
                "key": self.key, "steamid": self.steam_id, "include_appinfo": 1,
                "include_played_free_games": 1, "skip_unvetted_apps": 0,
            },
        )
        resp = (data or {}).get("response") or {}
        if "games" not in resp:
            raise QuestLogError(
                "Steam returned no games. Your profile's 'Game details' are probably private: set them "
                f"to Public at {PRIVACY_PAGE} (Privacy Settings), then sync again. Steam applies your "
                "privacy settings even to your own API key."
            )
        return [
            OwnedGame(
                appid=int(g["appid"]),
                name=g.get("name") or f"Steam app {g['appid']}",
                minutes=int(g.get("playtime_forever") or 0),
                minutes_2weeks=int(g.get("playtime_2weeks") or 0),
                last_played=int(g.get("rtime_last_played") or 0),
            )
            for g in resp["games"]
            if g.get("appid")
        ]

    async def wishlist(self) -> list[int]:
        """App ids on your Steam wishlist, highest priority first."""
        self._need(key=False)
        params: dict[str, Any] = {"steamid": self.steam_id}
        if self.key:
            params["key"] = self.key
        data = await self._api("IWishlistService/GetWishlist/v1/", params)
        items = ((data or {}).get("response") or {}).get("items")
        if items is None:
            raise QuestLogError(
                "Steam returned no wishlist. It's probably private: set your profile and 'Game details' "
                f"to Public at {PRIVACY_PAGE}, then sync again."
            )
        items = sorted(items, key=lambda i: (i.get("priority") or 0) or 10**9)
        return [int(i["appid"]) for i in items if i.get("appid")]

    async def app_details(self, appid: int) -> dict[str, Any] | None:
        """Name, genres and categories from the Steam store. None if the store has no page."""

        async def fetch() -> dict[str, Any] | None:
            try:
                data = await request_json(
                    self._http, "GET", STORE_URL, source="Steam store",
                    params={"appids": appid, "filters": "basic,genres,categories"},
                )
            except UpstreamError:
                return None
            entry = (data or {}).get(str(appid)) or {}
            payload = entry.get("data")
            if not entry.get("success") or not isinstance(payload, dict):
                return None
            return {
                "name": payload.get("name"),
                "type": payload.get("type"),
                "genres": payload.get("genres") or [],
                "categories": payload.get("categories") or [],
            }

        return await self._cache.get_or_set(f"steam:details:{appid}", DETAILS_TTL, fetch)

    async def resolve_steam_id(self, text: str) -> str:
        """Accept a 17-digit Steam ID, a profile URL, or a custom URL name."""
        text = text.strip().rstrip("/")
        if re.fullmatch(r"7656\d{13}", text):
            return text
        m = re.search(r"steamcommunity\.com/profiles/(7656\d{13})", text)
        if m:
            return m.group(1)
        m = re.search(r"steamcommunity\.com/id/([^/?#]+)", text)
        vanity = m.group(1) if m else text
        if not re.fullmatch(r"[A-Za-z0-9_-]{2,32}", vanity):
            raise NotFoundError(f"'{text}' doesn't look like a Steam profile URL or ID.")
        if not self.key:
            raise ConfigError("A Steam API key is needed to look up a custom profile URL.")
        data = await self._api("ISteamUser/ResolveVanityURL/v1/", {"key": self.key, "vanityurl": vanity})
        resp = (data or {}).get("response") or {}
        if resp.get("success") != 1 or not resp.get("steamid"):
            raise NotFoundError(f"Steam has no profile with the custom URL '{vanity}'.")
        return str(resp["steamid"])
