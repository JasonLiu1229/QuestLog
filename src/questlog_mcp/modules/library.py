"""Library module: your local wishlist, wishlist deals, and "is this a good price?".

Prices: Steam (your country's price and currency) + CheapShark (30+ PC stores, USD,
all-time lows). No API keys needed.
"""

from dataclasses import dataclass
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from ..context import AppContext
from ..db import WishlistItem, title_key
from ..errors import NotFoundError, QuestLogError, UpstreamError
from ..prices import CheapSharkGame, SteamPrice, Verdict, money, verdict
from ._common import LOCAL_WRITE, READ_ONLY, readable_errors

MAX_OTHER_DEALS = 4
BACKFILL_PER_CALL = 10
VERDICT_ORDER = {"great": 0, "good": 1, "wait": 2, "unknown": 3}


@dataclass
class PriceRow:
    title: str
    steam_appid: int | None
    steam: SteamPrice | None
    game: CheapSharkGame | None
    verdict: Verdict
    target: float | None = None
    target_currency: str | None = None
    note: str | None = None

    @property
    def on_sale(self) -> bool:
        if self.steam and self.steam.discount > 0:
            return True
        best = self.game.best if self.game else None
        return bool(best and best.savings > 0)

    @property
    def target_status(self) -> str | None:
        """'met', 'not_met', 'unknown' or None when there's no target."""
        if self.target is None:
            return None
        if self.steam and self.steam.currency and self.steam.currency == self.target_currency:
            return "met" if self.steam.final <= self.target else "not_met"
        best = self.game.best if self.game else None
        if best and self.target_currency == "USD":
            return "met" if best.price <= self.target else "not_met"
        return "unknown"


# ---------- formatting ----------

def _games(n: int) -> str:
    return f"{n} game" if n == 1 else f"{n} games"


def _steam_text(row: PriceRow, country: str) -> str | None:
    if row.steam:
        s = row.steam
        if s.discount:
            return f"Steam {s.final_text} (-{s.discount}%, normally {s.initial_text})"
        return f"Steam {s.final_text}"
    if row.steam_appid:
        return f"Steam: no price in {country} (free-to-play, unreleased or not sold there)"
    return None


def _best_text(row: PriceRow) -> str | None:
    best = row.game.best if row.game else None
    if not best:
        return None
    off = f" (-{best.savings}%)" if best.savings else ""
    return f"best deal {money(best.price, 'USD')} at {best.store}{off}"


def _low_text(row: PriceRow) -> str | None:
    if not row.game or row.game.lowest is None:
        return None
    when = f" ({row.game.lowest_date:%Y-%m-%d})" if row.game.lowest_date else ""
    return f"all-time low {money(row.game.lowest, 'USD')}{when}"


def _target_text(row: PriceRow) -> str | None:
    status = row.target_status
    if status is None:
        return None
    want = money(row.target, row.target_currency)  # type: ignore[arg-type]
    return {
        "met": f"TARGET MET: you wanted {want} or less",
        "not_met": f"Target: {want} (not reached yet)",
        "unknown": f"Target: {want} (no price in {row.target_currency or 'your currency'} to compare with)",
    }[status]


def _links(row: PriceRow) -> str | None:
    links = []
    if row.steam_appid:
        links.append(f"Steam: https://store.steampowered.com/app/{row.steam_appid}/")
    best = row.game.best if row.game else None
    if best:
        links.append(f"Deal: {best.url}")
    return " | ".join(links) or None


def _footer(country: str) -> str:
    return (
        f"Steam prices are for {country}. Other stores' prices and the all-time low come from "
        f"CheapShark in USD; in {country} they may differ. Data: Steam, CheapShark.com"
    )


def format_price(row: PriceRow, query: str, country: str) -> str:
    lines = [row.title]
    if title_key(row.title) != title_key(query):
        lines[0] += f" (closest match for '{query}')"
    if s := _steam_text(row, country):
        lines.append(s + (f" - https://store.steampowered.com/app/{row.steam_appid}/" if row.steam_appid else ""))
    deals = row.game.deals if row.game else []
    if deals:
        best = deals[0]
        lines.append(f"Best deal: {money(best.price, 'USD')} at {best.store}"
                     + (f", {best.savings}% off {money(best.retail, 'USD')}" if best.savings else "")
                     + f" - {best.url}")
        others = [f"{d.store} {money(d.price, 'USD')}" + (f" (-{d.savings}%)" if d.savings else "")
                  for d in deals[1 : 1 + MAX_OTHER_DEALS]]
        if others:
            lines.append("Other stores: " + ", ".join(others))
    elif row.game:
        lines.append("No store tracked by CheapShark sells it right now.")
    if low := _low_text(row):
        lines.append(low[0].upper() + low[1:])
    lines.append(f"Verdict: {row.verdict.text}")
    if row.steam and row.steam.discount == 0 and row.verdict.label != "great" and row.on_sale:
        lines.append("Steam isn't discounted right now, but another store is.")
    lines.append(_footer(country))
    return "\n".join(lines)


def format_deals(rows: list[PriceRow], *, only_deals: bool, country: str, notes: list[str]) -> str:
    def sort_key(r: PriceRow) -> tuple[int, int, int, str]:
        return (
            0 if r.target_status == "met" else 1,
            0 if r.on_sale else 1,
            VERDICT_ORDER.get(r.verdict.label, 9),
            r.title.lower(),
        )

    rows = sorted(rows, key=sort_key)
    shown = [r for r in rows if r.on_sale or r.target_status == "met"] if only_deals else rows
    met = sum(r.target_status == "met" for r in rows)
    sale = sum(r.on_sale for r in rows)
    lines = [f"Wishlist: {_games(len(rows))}, {sale} on sale, {met} at or below your target price."]
    if not shown:
        lines.append("Nothing on your wishlist is on sale right now.")
    for r in shown:
        parts = [p for p in (_steam_text(r, country), _best_text(r), _low_text(r)) if p]
        lines.append(f"- {r.title}: " + (" | ".join(parts) if parts else "no price found"))
        if t := _target_text(r):
            lines.append(f"  {t}")
        if r.verdict.label != "unknown":
            lines.append(f"  Verdict: {r.verdict.text}")
        if r.note:
            lines.append(f"  Your note: {r.note}")
        if links := _links(r):
            lines.append(f"  {links}")
    lines += [f"Note: {n}" for n in notes]
    lines.append(_footer(country))
    return "\n".join(lines)


def format_list(items: list[WishlistItem]) -> str:
    if not items:
        return "Your wishlist is empty. Ask to add a game, e.g. 'add Hades to my wishlist'."
    lines = [f"Your wishlist ({_games(len(items))}):"]
    for i in items:
        extra = []
        if i.target_price is not None:
            extra.append(f"target {money(i.target_price, i.target_currency)}")
        if i.note:
            extra.append(f"note: {i.note}")
        extra.append(f"added {i.added_at[:10]}")
        lines.append(f"- {i.title} ({', '.join(extra)})")
    lines.append("Use check_wishlist_deals for current prices.")
    return "\n".join(lines)


# ---------- tools ----------

def register(mcp: MCPServer, ctx: AppContext) -> None:
    settings = ctx.settings

    async def load_rows(
        items: list[tuple[str, str | None, int | None]], notes: list[str]
    ) -> list[tuple[CheapSharkGame | None, SteamPrice | None, int | None]]:
        """For (title, cheapshark_id, steam_appid) tuples, fetch prices in as few calls as possible."""
        prices = ctx.prices()
        games: dict[str, CheapSharkGame] = {}
        try:
            games = await prices.games([cs for _, cs, _ in items if cs])
        except UpstreamError as exc:
            notes.append(f"CheapShark failed ({exc}); only Steam prices are shown.")
        appids = []
        for _, cs, appid in items:
            appids.append(appid or (games[cs].steam_appid if cs in games else None))
        steam: dict[int, SteamPrice | None] = {}
        try:
            steam = await prices.steam_prices([a for a in appids if a])
        except UpstreamError as exc:
            notes.append(f"Steam failed ({exc}); only CheapShark prices are shown.")
        return [
            (games.get(cs) if cs else None, steam.get(appid) if appid else None, appid)
            for (_, cs, _), appid in zip(items, appids, strict=True)
        ]

    def make_row(title: str, game: CheapSharkGame | None, steam: SteamPrice | None,
                 appid: int | None, item: WishlistItem | None = None) -> PriceRow:
        best = game.best if game else None
        return PriceRow(
            title=title,
            steam_appid=appid,
            steam=steam,
            game=game,
            verdict=verdict(best.price if best else None, game.lowest if game else None,
                            game.lowest_date if game else None),
            target=item.target_price if item else None,
            target_currency=item.target_currency if item else None,
            note=item.note if item else None,
        )

    @mcp.tool(annotations=LOCAL_WRITE)
    @readable_errors
    async def manage_wishlist(
        action: Annotated[
            Literal["add", "remove", "list", "update"],
            Field(description="add a game, remove it, list the wishlist, or update its target price/note"),
        ],
        game: Annotated[str | None, Field(max_length=100, description="Game title (not needed for list)")] = None,
        target_price: Annotated[
            float | None,
            Field(ge=0, le=10_000, description="Alert when the price is at or below this, in the user's currency"),
        ] = None,
        note: Annotated[str | None, Field(max_length=200, description="Optional note, e.g. 'wait for GOTY edition'")] = None,
        clear_target: Annotated[bool, Field(description="With update: remove the target price")] = False,
    ) -> str:
        """Manage the user's local wishlist (stored on their PC, never shared).

        Target prices are in the user's own currency (set by QUESTLOG_COUNTRY).
        """
        db = ctx.db()
        if action == "list":
            return format_list(db.wishlist())

        if not game or not game.strip():
            raise QuestLogError(f"Say which game to {action}.")
        game = game.strip()

        if action == "remove":
            item = db.find_in_wishlist(game)
            db.remove_from_wishlist(item.game_id)
            return f"Removed {item.title} from your wishlist."

        if action == "update":
            item = db.find_in_wishlist(game)
            if not clear_target and target_price is None and note is None:
                raise QuestLogError("Nothing to update: give a target_price, a note or clear_target.")
            db.update_wishlist(item.game_id, target_price=target_price, currency=settings.currency,
                               note=note, clear_target=clear_target)
            changes = []
            if clear_target:
                changes.append("removed the target price")
            elif target_price is not None:
                changes.append(f"target set to {money(target_price, settings.currency)}")
            if note is not None:
                changes.append("note updated")
            return f"{item.title}: {', '.join(changes)}."

        # add
        notes: list[str] = []
        match = None
        try:
            match = await ctx.prices().find(game)
        except UpstreamError as exc:
            notes.append(f"Couldn't look the game up on CheapShark ({exc}); saved by name only.")
        title = match.get("external") if match else game
        cs_id = str(match["gameID"]) if match and match.get("gameID") else None
        appid_raw = match.get("steamAppID") if match else None
        appid = int(appid_raw) if str(appid_raw or "").isdigit() else None
        if match is None and not notes:
            notes.append("CheapShark doesn't sell it yet (maybe unreleased); saved by name, prices will show once it's sold.")

        game_id = ctx.db().upsert_game(title or game, cheapshark_id=cs_id, steam_appid=appid)
        added = db.add_to_wishlist(game_id, target_price=target_price, currency=settings.currency, note=note)

        lines = [f"{'Added' if added else 'Already on your wishlist:'} {title}"
                 + (" to your wishlist." if added else ".")]
        if match and title_key(title or "") != title_key(game):
            lines.append(f"(Closest match for '{game}'. If it's the wrong game, remove it and add the full title.)")
        if target_price is not None:
            lines.append(f"Target: {money(target_price, settings.currency)} or less.")
        if cs_id or appid:
            (row_game, steam, appid2), = await load_rows([(title or game, cs_id, appid)], notes)
            row = make_row(title or game, row_game, steam, appid2)
            parts = [p for p in (_steam_text(row, settings.country), _best_text(row)) if p]
            if parts:
                lines.append("Now: " + " | ".join(parts))
        lines += [f"Note: {n}" for n in notes]
        return "\n".join(lines)

    @mcp.tool(annotations=READ_ONLY)
    @readable_errors
    async def check_wishlist_deals(
        only_deals: Annotated[bool, Field(description="Only show games on sale or at/below their target")] = False,
    ) -> str:
        """Current prices for every game on the user's wishlist: Steam price in their currency,
        the best deal across 30+ PC stores, the all-time low, and whether their target price is met.
        """
        items = ctx.db().wishlist()
        if not items:
            return "Your wishlist is empty. Ask to add a game, e.g. 'add Hades to my wishlist'."
        notes: list[str] = []
        # Games added before they were sold (or while CheapShark was down): try again, exact titles only.
        for item in [i for i in items if not i.cheapshark_id][:BACKFILL_PER_CALL]:
            try:
                match = await ctx.prices().find_exact(item.title)
            except UpstreamError:
                break
            if match and match.get("gameID"):
                appid_raw = match.get("steamAppID")
                item.cheapshark_id = str(match["gameID"])
                item.steam_appid = int(appid_raw) if str(appid_raw or "").isdigit() else item.steam_appid
                ctx.db().upsert_game(item.title, cheapshark_id=item.cheapshark_id, steam_appid=item.steam_appid)
        loaded = await load_rows([(i.title, i.cheapshark_id, i.steam_appid) for i in items], notes)
        rows = [make_row(i.title, g, s, a, i) for i, (g, s, a) in zip(items, loaded, strict=True)]
        return format_deals(rows, only_deals=only_deals, country=settings.country, notes=notes)

    @mcp.tool(annotations=READ_ONLY)
    @readable_errors
    async def get_price(
        game: Annotated[str, Field(min_length=1, max_length=100, description="Game title")],
    ) -> str:
        """Is this a good price? Current Steam price in the user's currency, the best deal
        across 30+ PC stores, the all-time low, and a buy-or-wait verdict.
        """
        query = game.strip()
        match = await ctx.prices().find(query)
        if not match:
            raise NotFoundError(
                f"CheapShark doesn't know '{query}'. It only tracks PC games that stores sell now; "
                "unreleased and console-only games aren't there."
            )
        cs_id = str(match["gameID"])
        appid_raw = match.get("steamAppID")
        appid = int(appid_raw) if str(appid_raw or "").isdigit() else None
        notes: list[str] = []
        (g, s, a), = await load_rows([(match.get("external", query), cs_id, appid)], notes)
        row = make_row(g.title if g else match.get("external", query), g, s, a)
        text = format_price(row, query, settings.country)
        return "\n".join([text, *[f"Note: {n}" for n in notes]])
