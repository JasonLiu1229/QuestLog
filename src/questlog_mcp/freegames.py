"""Free games you can claim and keep: Epic's own feed plus GamerPower for other stores."""

import asyncio
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from .errors import NotFoundError, QuestLogError
from .http import request_json

GAMERPOWER_URL = "https://www.gamerpower.com/api"
EPIC_URL = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
EPIC_STORE = "https://store.epicgames.com/en-US"

# What people type -> GamerPower platform ids (several joined with ".")
PLATFORMS = {
    "pc": "pc",
    "steam": "steam",
    "epic": "epic-games-store",
    "epicgames": "epic-games-store",
    "epicgamesstore": "epic-games-store",
    "gog": "gog",
    "itch": "itchio",
    "itchio": "itchio",
    "ubisoft": "ubisoft",
    "ea": "origin",
    "origin": "origin",
    "battlenet": "battlenet",
    "playstation": "ps4.ps5",
    "ps4": "ps4",
    "ps5": "ps5",
    "xbox": "xbox-one.xbox-series-xs",
    "switch": "switch",
    "android": "android",
    "ios": "ios",
    "drmfree": "drm-free",
}
# Platforms for which Epic's own feed is relevant.
EPIC_RELEVANT = {None, "pc", "epic-games-store"}


# Store tags GamerPower puts in titles, e.g. "Breathedge (Steam) Key" -> "Steam".
# Only these known tags are removed, so a real "(Remastered)" in a title stays.
TITLE_TAGS = {
    "steam": "Steam",
    "epic": "Epic Games Store",
    "epicgames": "Epic Games Store",
    "epicgamesstore": "Epic Games Store",
    "gog": "GOG",
    "gogcom": "GOG",
    "itchio": "itch.io",
    "itch": "itch.io",
    "indiegala": "IndieGala",
    "stove": "Stove",
    "fanatical": "Fanatical",
    "ubisoft": "Ubisoft Connect",
    "ubisoftconnect": "Ubisoft Connect",
    "origin": "EA app",
    "ea": "EA app",
    "eaapp": "EA app",
    "battlenet": "Battle.net",
    "primegaming": "Prime Gaming",
    "amazonprime": "Prime Gaming",
    "amazongames": "Prime Gaming",
    "rift": "Meta Rift (VR)",
    "quest": "Meta Quest (VR)",
    "metaquest": "Meta Quest (VR)",
    "xbox": "Xbox",
    "playstation": "PlayStation",
    "ps4": "PlayStation",
    "ps5": "PlayStation",
    "switch": "Nintendo Switch",
    "drmfree": "DRM-free",
    "mobile": "",  # store comes from the platforms field instead
    "android": "",
    "ios": "",
}

INSTRUCTIONS_CHARS = 200
RESOLVE_TTL = 6 * 3600


@dataclass
class FreeGame:
    title: str
    store: str
    url: str
    status: str  # "now" or "upcoming"
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    worth: str | None = None
    source: str = ""
    ends_text: str | None = None  # GamerPower's end date when it can't be parsed
    how_to: str | None = None  # short claim instructions (GamerPower)
    is_key: bool = False  # a limited key giveaway that can run out early


def clean_title(raw: str) -> tuple[str, str | None, bool]:
    """'Breathedge (Steam) Key Giveaway' -> ('Breathedge', 'Steam', is_key=True).

    Returns (title, store from tag or None, is_key). A store of "" means the tag
    was a device tag like "(Mobile)".
    """
    title = " ".join(raw.split())
    title = re.sub(r"\s*\bgiveaway\b\s*$", "", title, flags=re.I)
    is_key = False
    store: str | None = None
    while True:
        key_match = re.search(r"(?<=\))\s+keys?\s*$", title, flags=re.I)  # "(Steam) Key"
        if key_match:
            is_key = True
            title = title[: key_match.start()]
            continue
        tag_match = re.search(r"\s*\(([^()]+)\)\s*$", title)
        if not tag_match:
            break
        tag = re.sub(r"[^a-z0-9]", "", tag_match.group(1).lower())
        if tag not in TITLE_TAGS:
            break
        if store is None or (store == "" and TITLE_TAGS[tag]):
            store = TITLE_TAGS[tag]
        title = title[: tag_match.start()]
    title = title.strip(" -:")
    return (title or raw.strip()), store, is_key


def _short_instructions(text: Any) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    text = re.sub(r"<[^>]+>", " ", text)  # occasional HTML
    text = " ".join(text.split())
    if len(text) <= INSTRUCTIONS_CHARS:
        return text
    return text[: INSTRUCTIONS_CHARS - 1].rsplit(" ", 1)[0] + "…"


def platform_id(text: str | None) -> str | None:
    if not text:
        return None
    key = re.sub(r"[^a-z0-9]", "", text.lower())
    if key not in PLATFORMS:
        raise NotFoundError(
            f"Unknown platform '{text}'. Try: steam, epic, gog, itch, ubisoft, ea, pc, "
            "playstation, xbox, switch, android, ios."
        )
    return PLATFORMS[key]


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def title_key(title: str) -> str:
    """Normalize titles so 'Game X (Epic Games) Giveaway' matches 'Game X'."""
    t = title.lower()
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", t)
    t = re.sub(r"\b(giveaway|free|key|for pc)\b", " ", t)
    return re.sub(r"[^a-z0-9]", "", t)


# ---------- Epic ----------

def _epic_slug(el: dict[str, Any]) -> str | None:
    for mapping in el.get("offerMappings") or []:
        if mapping.get("pageSlug"):
            return mapping["pageSlug"]
    for mapping in (el.get("catalogNs") or {}).get("mappings") or []:
        if mapping.get("pageSlug"):
            return mapping["pageSlug"]
    slug = el.get("productSlug")
    if isinstance(slug, str) and slug and slug != "[]":
        return slug.removesuffix("/home")
    return None


def parse_epic(data: Any, now: datetime) -> list[FreeGame]:
    try:
        elements = data["data"]["Catalog"]["searchStore"]["elements"]
    except (KeyError, TypeError) as exc:
        raise QuestLogError("Epic Games Store: unexpected response format") from exc

    games: list[FreeGame] = []
    for el in elements or []:
        promotions = el.get("promotions") or {}
        slug = _epic_slug(el)
        url = f"{EPIC_STORE}/p/{slug}" if slug else f"{EPIC_STORE}/free-games"
        worth = (((el.get("price") or {}).get("totalPrice") or {}).get("fmtPrice") or {}).get(
            "originalPrice"
        )
        if worth in ("0", "$0.00"):
            worth = None
        for group_key, status in (("promotionalOffers", "now"), ("upcomingPromotionalOffers", "upcoming")):
            for group in promotions.get(group_key) or []:
                for offer in group.get("promotionalOffers") or []:
                    if (offer.get("discountSetting") or {}).get("discountPercentage") != 0:
                        continue  # a discount, not a free giveaway
                    start = _parse_iso(offer.get("startDate"))
                    end = _parse_iso(offer.get("endDate"))
                    if end and end <= now:
                        continue
                    real_status = "now" if status == "now" and (not start or start <= now) else "upcoming"
                    games.append(
                        FreeGame(
                            title=el.get("title") or "Unknown game",
                            store="Epic Games Store",
                            url=url,
                            status=real_status,
                            starts_at=start,
                            ends_at=end,
                            worth=worth,
                            source="Epic",
                        )
                    )
    return games


async def fetch_epic(http: httpx.AsyncClient, country: str, now: datetime) -> list[FreeGame]:
    data = await request_json(
        http,
        "GET",
        EPIC_URL,
        source="Epic Games Store",
        params={"locale": "en-US", "country": country.upper(), "allowCountries": country.upper()},
    )
    return parse_epic(data, now)


# ---------- GamerPower ----------

def _store_from_platforms(platforms: str) -> str:
    parts = [p.strip() for p in platforms.split(",") if p.strip()]
    specific = [p for p in parts if p not in ("PC", "DRM-Free")]
    return ", ".join(specific or parts) or "Unknown store"


def parse_gamerpower(data: Any) -> list[FreeGame]:
    if isinstance(data, dict):
        return []  # {"status": 0, "status_message": "No active giveaways ..."}
    if not isinstance(data, list):
        raise QuestLogError("GamerPower: unexpected response format")
    games = []
    for item in data:
        if item.get("status", "Active") != "Active" or item.get("type", "Game") != "Game":
            continue
        end_raw = item.get("end_date") or ""
        ends_at = None
        if end_raw and end_raw != "N/A":
            try:
                ends_at = datetime.strptime(end_raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
            except ValueError:
                pass
        worth = item.get("worth")
        title, tag_store, is_key = clean_title(item.get("title") or "Unknown")
        platform_store = _store_from_platforms(item.get("platforms") or "")
        if tag_store:
            store = tag_store
        elif tag_store == "":  # "(Mobile)" and similar
            store = f"{platform_store} (mobile)"
        else:
            store = platform_store
        games.append(
            FreeGame(
                title=title,
                store=store,
                url=item.get("open_giveaway_url") or item.get("gamerpower_url") or "",
                status="now",
                ends_at=ends_at,
                worth=None if worth in (None, "N/A", "$0.00") else worth,
                source="GamerPower",
                ends_text=None if ends_at or end_raw in ("", "N/A") else end_raw,
                how_to=_short_instructions(item.get("instructions")),
                is_key=is_key,
            )
        )
    return games


async def resolve_claim_url(http: httpx.AsyncClient, url: str, *, timeout: float = 8.0) -> str:
    """Follow GamerPower's /open/ redirect to the real claim page (Steam, GOG, Fanatical...).

    Reads only the response headers. Falls back to the GamerPower link on any problem.
    """
    if "gamerpower.com/open/" not in url:
        return url
    try:
        async with http.stream("GET", url, timeout=timeout, follow_redirects=True) as resp:
            final = resp.url
            ok = resp.status_code < 400
    except httpx.HTTPError:
        return url
    if not ok or final.host.endswith("gamerpower.com"):
        return url
    return str(final)


async def resolve_claim_urls(http: httpx.AsyncClient, games: list[FreeGame], cache: Any) -> None:
    """Replace GamerPower links with direct claim links, a few at a time, cached."""
    sem = asyncio.Semaphore(6)

    async def one(game: FreeGame) -> None:
        original = game.url
        async with sem:
            game.url = await cache.get_or_set(
                f"claim:{original}", RESOLVE_TTL, lambda: resolve_claim_url(http, original)
            )

    await asyncio.gather(*(one(g) for g in games if g.source == "GamerPower" and g.url))


async def fetch_gamerpower(http: httpx.AsyncClient, platform: str | None) -> list[FreeGame]:
    if platform and "." in platform:
        url, params = f"{GAMERPOWER_URL}/filter", {"platform": platform, "type": "game"}
    else:
        url, params = f"{GAMERPOWER_URL}/giveaways", {"type": "game"}
        if platform:
            params["platform"] = platform
    data = await request_json(http, "GET", url, source="GamerPower", params=params)
    return parse_gamerpower(data)


# ---------- merge ----------

def merge(epic: list[FreeGame], gamerpower: list[FreeGame]) -> list[FreeGame]:
    """Epic's feed wins for Epic games; GamerPower adds the other stores."""
    epic_now = {title_key(g.title) for g in epic if g.status == "now"}
    out = list(epic)
    seen = set(epic_now)
    for g in gamerpower:
        key = title_key(g.title)
        if key in seen:
            continue
        seen.add(key)
        out.append(g)
    far = datetime.max.replace(tzinfo=UTC)
    out.sort(key=lambda g: (g.status != "now", (g.starts_at if g.status == "upcoming" else g.ends_at) or far))
    return out
