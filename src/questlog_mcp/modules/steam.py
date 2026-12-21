"""Steam module (optional, recommended): import your Steam library and wishlist.

- Library: every owned game enters your game log with a status from its playtime.
  Games you rated yourself keep your status; only their hours are updated.
- Wishlist: games on your Steam wishlist are added to the QuestLog wishlist.
"""

import asyncio
from collections import Counter
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from ..context import AppContext
from ..db import Database
from ..errors import ConfigError, UpstreamError
from ..steam import OwnedGame, SteamClient, status_from_playtime, steam_meta
from ._common import LOCAL_WRITE, readable_errors
from .taste import ensure_meta

STEAM_DETAILS_PER_SYNC = 40  # Steam's store allows roughly 200 requests per 5 minutes
STEAM_DETAILS_CONCURRENCY = 4
SHOW_KEPT = 8
SHOW_ADDED = 10


@dataclass
class Planned:
    game: OwnedGame
    title: str
    igdb_id: int | None
    game_id: int | None  # existing local game, if any
    action: str  # "new", "updated", "same", "kept"
    status: str  # the status the game will have
    old_status: str | None = None


async def _igdb_links(ctx: AppContext, appids: list[int]) -> tuple[dict[int, int], dict[int, dict[str, Any]], str | None]:
    """Steam app id -> IGDB id, plus IGDB details. Works without IGDB keys (no links then)."""
    try:
        igdb = ctx.igdb()
    except ConfigError:
        return {}, {}, "IGDB isn't set up, so games are matched by name and use Steam's genres."
    mapping = await igdb.steam_to_igdb(appids)
    metas = await ensure_meta(ctx, list(set(mapping.values()))) if mapping else {}
    return mapping, metas, None


def _plan_library(db: Database, owned: list[OwnedGame], mapping: dict[int, int],
                  metas: dict[int, dict[str, Any]], liked_hours: float, tried_hours: float) -> list[Planned]:
    plan = []
    for g in sorted(owned, key=lambda g: -g.minutes):
        igdb_id = mapping.get(g.appid)
        title = metas[igdb_id]["name"] if igdb_id in metas else g.name
        gid = db.lookup_game(title, igdb_id=igdb_id, steam_appid=g.appid)
        if gid is None and title != g.name:
            gid = db.lookup_game(g.name, steam_appid=g.appid)
        entry = db.get_log(gid) if gid else None
        if entry and entry.source != "steam":
            plan.append(Planned(g, entry.title, igdb_id, gid, "kept", entry.status, entry.status))
            continue
        status = status_from_playtime(g, liked_hours, tried_hours)
        if entry is None:
            action = "new"
        else:
            action = "updated" if entry.status != status else "same"
        plan.append(Planned(g, title, igdb_id, gid, action, status, entry.status if entry else None))
    return plan


async def _fill_steam_genres(ctx: AppContext, steam: SteamClient, games: list[OwnedGame]) -> tuple[int, int]:
    """Fetch Steam store genres for games without IGDB details. Returns (fetched, still missing)."""
    db = ctx.db()
    have = db.get_steam_meta([g.appid for g in games])
    todo = [g for g in games if g.appid not in have]
    batch, rest = todo[:STEAM_DETAILS_PER_SYNC], todo[STEAM_DETAILS_PER_SYNC:]
    sem = asyncio.Semaphore(STEAM_DETAILS_CONCURRENCY)

    async def one(g: OwnedGame) -> dict[str, Any] | None:
        async with sem:
            details = await steam.app_details(g.appid)
        if not details:
            return None
        return steam_meta(g.appid, {**details, "name": details.get("name") or g.name})

    metas = [m for m in await asyncio.gather(*(one(g) for g in batch)) if m]
    if metas:
        db.save_steam_meta(metas)
    return len(metas), len(rest)


async def import_library(ctx: AppContext, steam: SteamClient, preview: bool) -> list[str]:
    db = ctx.db()
    owned = await steam.owned_games()
    if not owned:
        return ["Your Steam library is empty."]
    mapping, metas, problem = await _igdb_links(ctx, [g.appid for g in owned])
    settings = ctx.settings
    plan = _plan_library(db, owned, mapping, metas, settings.questlog_steam_liked_hours,
                         settings.questlog_steam_tried_hours)

    linked_name_only: list[str] = []
    if not preview:
        for p in plan:
            g = p.game
            if p.game_id is not None:
                before = db.get_log(p.game_id)
                had_ids = bool(before and (before.igdb_id or before.steam_appid))
                db.link_game(p.game_id, igdb_id=p.igdb_id, steam_appid=g.appid)
                if p.action == "kept" and not had_ids:
                    linked_name_only.append(p.title)
                gid = p.game_id
            else:
                gid = db.upsert_game(p.title, igdb_id=p.igdb_id, steam_appid=g.appid)
            if p.action == "kept":
                db.set_hours(gid, g.hours)
            else:
                db.set_log(gid, p.status, hours_played=g.hours, source="steam")

    # Tried and backlog games don't shape your taste, so they don't need Steam's genres.
    without_igdb = [p.game for p in plan if p.igdb_id is None and p.status not in ("tried", "backlog")]
    fetched = remaining = 0
    if without_igdb and not preview:
        # Most-played first: those shape your profile most.
        fetched, remaining = await _fill_steam_genres(ctx, steam, sorted(without_igdb, key=lambda g: -g.minutes))

    total_hours = sum(g.minutes for g in owned) / 60
    counts = Counter(p.action for p in plan)
    new_status = Counter(p.status for p in plan if p.action == "new")
    lines = [f"Steam library: {len(owned)} games, {total_hours:,.0f} hours played in total."]
    if counts["new"]:
        order = ("playing", "liked", "played", "tried", "backlog")
        lines.append(f"{'Would add' if preview else 'Added'} to your game log: {counts['new']} ("
                     + ", ".join(f"{new_status[s]} {s}" for s in order if new_status[s]) + ")")
    if counts["updated"]:
        changes = [f"{p.title} ({p.old_status} -> {p.status})" for p in plan if p.action == "updated"]
        lines.append(f"{'Would update' if preview else 'Updated'} from Steam: {counts['updated']}: "
                     + ", ".join(changes[:SHOW_ADDED]) + (" ..." if len(changes) > SHOW_ADDED else ""))
    kept = [p for p in plan if p.action == "kept"]
    if kept:
        lines.append(f"Kept your own status for {len(kept)} (hours added): "
                     + ", ".join(f"{p.title} ({p.status}, {p.game.hours:g}h)" for p in kept[:SHOW_KEPT])
                     + (" ..." if len(kept) > SHOW_KEPT else ""))
    top = [p for p in plan if p.game.minutes][:5]
    if top:
        lines.append("Most played: " + ", ".join(f"{p.title} ({p.game.hours:g}h, {p.status})" for p in top))
    if linked_name_only:
        lines.append("Now linked to Steam (were saved by name only): " + ", ".join(linked_name_only))
    owned_ids = {g.appid for g in owned}
    planned_ids = {p.game_id for p in plan if p.game_id}
    owned_wishlisted = [
        i.title for i in db.wishlist() if (i.steam_appid in owned_ids) or (i.game_id in planned_ids)
    ]
    if owned_wishlisted:
        lines.append("You own these now, but they're still on your QuestLog wishlist: "
                     + ", ".join(owned_wishlisted) + ". Want them removed?")
    linked = sum(1 for p in plan if p.igdb_id is not None)
    detail = f"Linked to IGDB: {linked} of {len(owned)} games."
    if fetched or remaining:
        detail += f" Steam's genres added for {fetched} more" + (
            f"; {remaining} still need them (the next sync fetches more)." if remaining else "."
        )
    lines.append(detail)
    if problem:
        lines.append(f"Note: {problem}")
    lines.append(
        f"Hours can't tell love from dislike: imported games are 'liked' from "
        f"{settings.questlog_steam_liked_hours:g}h, 'tried' under {settings.questlog_steam_tried_hours:g}h "
        "(doesn't count for your taste), otherwise 'played' or 'backlog'. Tell me which ones you loved, "
        "disliked or dropped to sharpen your profile."
    )
    return lines


async def import_wishlist(ctx: AppContext, steam: SteamClient, preview: bool) -> list[str]:
    db = ctx.db()
    appids = await steam.wishlist()
    if not appids:
        return ["Your Steam wishlist is empty."]
    already = db.wishlist_appids()
    candidates = [a for a in appids if a not in already]
    mapping, metas, problem = await _igdb_links(ctx, candidates)

    added, linked, unnamed = [], [], 0
    on_wishlist = {e.title for e in db.wishlist()}
    for appid in candidates:
        igdb_id = mapping.get(appid)
        title = metas[igdb_id]["name"] if igdb_id in metas else None
        if not title:
            try:
                details = await steam.app_details(appid)
            except UpstreamError:
                details = None
            title = (details or {}).get("name")
        if not title:
            unnamed += 1
            continue
        gid = db.lookup_game(title, igdb_id=igdb_id, steam_appid=appid)
        existing_title = next((i.title for i in db.wishlist() if gid and i.game_id == gid), None)
        if existing_title or title in on_wishlist:
            linked.append(existing_title or title)
            if not preview and gid:
                db.link_game(gid, igdb_id=igdb_id, steam_appid=appid)
            continue
        added.append(title)
        if not preview:
            gid = gid or db.upsert_game(title, igdb_id=igdb_id, steam_appid=appid)
            db.link_game(gid, igdb_id=igdb_id, steam_appid=appid)
            db.add_to_wishlist(gid, target_price=None, currency=None, note=None)

    lines = [f"Steam wishlist: {len(appids)} games."]
    if added:
        lines.append(f"{'Would add' if preview else 'Added'} to your QuestLog wishlist: {len(added)}: "
                     + ", ".join(added[:SHOW_ADDED]) + (" ..." if len(added) > SHOW_ADDED else ""))
    else:
        lines.append("Nothing new to add.")
    already_count = len(appids) - len(candidates) + len(linked)
    if already_count:
        lines.append(f"Already on your QuestLog wishlist: {already_count}.")
    if unnamed:
        lines.append(f"Skipped {unnamed} that Steam's store no longer shows.")
    if problem:
        lines.append(f"Note: {problem}")
    lines.append("Games you remove on Steam stay on your QuestLog wishlist until you remove them here.")
    return lines


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(annotations=LOCAL_WRITE)
    @readable_errors
    async def sync_steam(
        what: Annotated[
            Literal["library", "wishlist", "both"],
            Field(description="library: owned games + playtime into the game log; wishlist: Steam wishlist into the QuestLog wishlist"),
        ] = "both",
        preview: Annotated[bool, Field(description="Show what would change without saving anything")] = False,
    ) -> str:
        """Import the user's Steam library (with playtime) into their game log and/or their Steam
        wishlist into the QuestLog wishlist. Games the user rated themselves keep their rating;
        only their hours are added. Only the local QuestLog database changes, never Steam.
        """
        steam = ctx.steam()
        lines: list[str] = []
        if preview:
            lines.append("Preview: nothing was saved. Sync again without preview to apply.")
        if what in ("library", "both"):
            lines += await import_library(ctx, steam, preview)
        if what in ("wishlist", "both"):
            if lines:
                lines.append("")
            lines += await import_wishlist(ctx, steam, preview)
        return "\n".join(lines)
