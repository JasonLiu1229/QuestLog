"""Prices without API keys: CheapShark (30+ PC stores, USD, all-time lows) and
Steam (your own country's price and currency).

CheapShark asks that deal links go through CheapShark, so deal URLs use its
redirect link. Steam's store endpoint is public but unofficial.
"""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from .cache import TTLCache
from .errors import UpstreamError
from .http import request_json

CHEAPSHARK_URL = "https://www.cheapshark.com/api/1.0"
CHEAPSHARK_DEAL = "https://www.cheapshark.com/redirect?dealID="
STEAM_APPDETAILS = "https://store.steampowered.com/api/appdetails"
STEAM_STORE = "https://store.steampowered.com/app"

PRICE_TTL = 30 * 60
SEARCH_TTL = 6 * 3600
STORES_TTL = 24 * 3600
CHEAPSHARK_BATCH = 25
STEAM_BATCH = 50

CURRENCY_SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}


def money(amount: float, currency: str | None) -> str:
    """10.0, EUR -> '10,00€'; 10.0, USD -> '$10.00'."""
    if currency == "EUR":
        return f"{amount:.2f}".replace(".", ",") + "€"
    if currency in ("USD", "GBP"):
        return f"{CURRENCY_SYMBOLS[currency]}{amount:.2f}"
    return f"{amount:.2f} {currency}" if currency else f"{amount:.2f}"


def _key(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", title.lower().replace("&", "and"))


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass
class Deal:
    store: str
    price: float  # USD
    retail: float  # USD
    savings: int  # percent
    url: str


@dataclass
class CheapSharkGame:
    id: str
    title: str
    steam_appid: int | None
    lowest: float | None = None  # all-time low, USD
    lowest_date: datetime | None = None
    deals: list[Deal] = field(default_factory=list)

    @property
    def best(self) -> Deal | None:
        return min(self.deals, key=lambda d: d.price) if self.deals else None


@dataclass
class SteamPrice:
    appid: int
    currency: str | None
    final: float
    initial: float
    discount: int
    final_text: str
    initial_text: str

    @property
    def url(self) -> str:
        return f"{STEAM_STORE}/{self.appid}/"


@dataclass
class Verdict:
    label: str  # "great", "good", "wait", "unknown"
    text: str


def verdict(current: float | None, lowest: float | None, lowest_date: datetime | None) -> Verdict:
    """Compare today's best price with the all-time low (both USD from CheapShark)."""
    if current is None:
        return Verdict("unknown", "No store sells it right now, so there's no price to judge.")
    if lowest is None or lowest <= 0:
        if current == 0:
            return Verdict("great", "It's free right now.")
        return Verdict("unknown", "There's no price history to compare with.")
    when = f" on {lowest_date:%Y-%m-%d}" if lowest_date else ""
    low = money(lowest, "USD")
    above = round((current / lowest - 1) * 100)  # whole percent above the low
    if above <= 5 or current - lowest <= 0.50:
        return Verdict("great", f"At or near its all-time low ({low}{when}). A good time to buy.")
    if above <= 25:
        return Verdict("good", f"A decent price, within 25% of its all-time low ({low}{when}).")
    return Verdict("wait", f"Not a great price: it has been as low as {low}{when}. Worth waiting for a sale.")


class PriceClient:
    def __init__(self, http: httpx.AsyncClient, cache: TTLCache, country: str) -> None:
        self._http = http
        self._cache = cache
        self.country = country.upper()

    # ---------- CheapShark ----------

    async def stores(self) -> dict[str, str]:
        async def fetch() -> dict[str, str]:
            data = await request_json(self._http, "GET", f"{CHEAPSHARK_URL}/stores", source="CheapShark")
            if not isinstance(data, list):
                raise UpstreamError("CheapShark", "unexpected store list")
            return {str(s.get("storeID")): s.get("storeName", "?") for s in data}

        return await self._cache.get_or_set("cs:stores", STORES_TTL, fetch)

    async def search(self, title: str, limit: int = 10) -> list[dict[str, Any]]:
        async def fetch() -> list[dict[str, Any]]:
            data = await request_json(
                self._http,
                "GET",
                f"{CHEAPSHARK_URL}/games",
                source="CheapShark",
                params={"title": title, "limit": limit},
            )
            return data if isinstance(data, list) else []

        return await self._cache.get_or_set(f"cs:search:{_key(title)}:{limit}", SEARCH_TTL, fetch)

    async def find(self, title: str) -> dict[str, Any] | None:
        """Best match for a title: exact (ignoring case and punctuation), else the first result."""
        results = await self.search(title)
        if not results:
            return None
        wanted = _key(title)
        for r in results:
            if _key(r.get("external", "")) == wanted:
                return r
        return results[0]

    async def find_exact(self, title: str) -> dict[str, Any] | None:
        """Only an exact title match (used when filling in games added before they were sold)."""
        wanted = _key(title)
        for r in await self.search(title):
            if _key(r.get("external", "")) == wanted:
                return r
        return None

    async def games(self, ids: list[str]) -> dict[str, CheapSharkGame]:
        ids = [i for i in dict.fromkeys(ids) if i]
        if not ids:
            return {}
        stores = await self.stores()
        out: dict[str, CheapSharkGame] = {}
        for start in range(0, len(ids), CHEAPSHARK_BATCH):
            batch = ids[start : start + CHEAPSHARK_BATCH]

            async def fetch(batch: list[str] = batch) -> Any:
                return await request_json(
                    self._http,
                    "GET",
                    f"{CHEAPSHARK_URL}/games",
                    source="CheapShark",
                    params={"ids": ",".join(batch)},
                )

            data = await self._cache.get_or_set(f"cs:games:{','.join(sorted(batch))}", PRICE_TTL, fetch)
            if isinstance(data, dict):
                for gid, item in data.items():
                    if isinstance(item, dict):
                        out[str(gid)] = parse_cheapshark_game(str(gid), item, stores)
        return out

    # ---------- Steam ----------

    async def steam_prices(self, appids: list[int]) -> dict[int, SteamPrice | None]:
        appids = [a for a in dict.fromkeys(appids) if a]
        out: dict[int, SteamPrice | None] = {}
        for start in range(0, len(appids), STEAM_BATCH):
            batch = appids[start : start + STEAM_BATCH]

            async def fetch(batch: list[int] = batch) -> Any:
                return await request_json(
                    self._http,
                    "GET",
                    STEAM_APPDETAILS,
                    source="Steam",
                    params={
                        "appids": ",".join(map(str, batch)),
                        "cc": self.country.lower(),
                        "filters": "price_overview",
                    },
                )

            data = await self._cache.get_or_set(
                f"steam:{self.country}:{','.join(map(str, sorted(batch)))}", PRICE_TTL, fetch
            )
            out.update(parse_steam_prices(data))
        return out


def parse_cheapshark_game(gid: str, item: dict[str, Any], stores: dict[str, str]) -> CheapSharkGame:
    info = item.get("info") or {}
    low = item.get("cheapestPriceEver") or {}
    low_date = None
    if isinstance(low.get("date"), int | float) and low["date"] > 0:
        low_date = datetime.fromtimestamp(low["date"], UTC)
    deals = []
    for d in item.get("deals") or []:
        price, retail = _float(d.get("price")), _float(d.get("retailPrice"))
        if price is None or not d.get("dealID"):
            continue
        deals.append(
            Deal(
                store=stores.get(str(d.get("storeID")), f"store {d.get('storeID')}"),
                price=price,
                retail=retail if retail is not None else price,
                savings=round(_float(d.get("savings")) or 0),
                url=CHEAPSHARK_DEAL + d["dealID"],  # already URL-encoded; use as given
            )
        )
    deals.sort(key=lambda d: d.price)
    appid = info.get("steamAppID")
    return CheapSharkGame(
        id=gid,
        title=info.get("title") or "?",
        steam_appid=int(appid) if str(appid or "").isdigit() else None,
        lowest=_float(low.get("price")),
        lowest_date=low_date,
        deals=deals,
    )


def parse_steam_prices(data: Any) -> dict[int, SteamPrice | None]:
    """appid -> price; None when Steam has no price (unreleased, delisted, region-locked)."""
    out: dict[int, SteamPrice | None] = {}
    if not isinstance(data, dict):
        return out
    for appid_s, entry in data.items():
        if not str(appid_s).isdigit():
            continue
        appid = int(appid_s)
        if not isinstance(entry, dict) or not entry.get("success"):
            out[appid] = None
            continue
        payload = entry.get("data")
        po = payload.get("price_overview") if isinstance(payload, dict) else None
        if not po:
            # Free-to-play, unreleased and region-locked games all look like this.
            out[appid] = None
            continue
        out[appid] = SteamPrice(
            appid=appid,
            currency=po.get("currency"),
            final=(po.get("final") or 0) / 100,
            initial=(po.get("initial") or 0) / 100,
            discount=int(po.get("discount_percent") or 0),
            final_text=po.get("final_formatted") or money((po.get("final") or 0) / 100, po.get("currency")),
            initial_text=po.get("initial_formatted") or money((po.get("initial") or 0) / 100, po.get("currency")),
        )
    return out
