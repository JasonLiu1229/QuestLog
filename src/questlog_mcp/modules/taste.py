"""Taste module: your game log, your taste profile, and recommendations based on it.

Needs IGDB (Twitch keys) to look up genres, themes and keywords of the games you log.
"""

import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from .. import taste
from ..context import AppContext
from ..db import STATUSES, LogEntry, title_key
from ..errors import ConfigError, NotFoundError, QuestLogError
from ..igdb import MAIN_GAME_TYPES, Filter, game_meta, normalize
from ._common import LOCAL_WRITE, READ_ONLY, readable_errors

Status = Literal["loved", "liked", "played", "disliked", "dropped", "playing", "backlog"]

MAX_CANDIDATES = 400
DISCOVER_PER_QUERY = 40
MIN_RATINGS_FOR_DISCOVERED = 20
MAX_PICKS_PER_SOURCE = 2  # so one game's similar-games list can't fill the whole list
UNRATED_PENALTY = 1.0  # games almost nobody has rated are usually obscure
MAX_LIST_PER_STATUS = 15
STATUS_LABELS = {
    "loved": "Loved", "liked": "Liked", "playing": "Playing now", "backlog": "Backlog (own, not played)",
    "played": "Played", "dropped": "Dropped", "disliked": "Disliked",
}


# ---------- shared helpers (also used by the backlog module) ----------

async def ensure_meta(ctx: AppContext, igdb_ids: list[int]) -> dict[int, dict[str, Any]]:
    """IGDB details for these games: from the local cache, fetching only what's missing."""
    db = ctx.db()
    ids = [i for i in dict.fromkeys(igdb_ids) if i]
    have = db.get_meta(ids)
    missing = [i for i in ids if i not in have]
    if missing:
        igdb = ctx.igdb()
        games = await igdb.details(missing)
        ttb = await igdb.time_to_beat([g["id"] for g in games])
        metas = [game_meta(g, ttb.get(g["id"])) for g in games]
        db.save_meta(metas)
        have.update({m["id"]: m for m in metas})
    return have


async def cached_meta(ctx: AppContext, igdb_ids: list[int]) -> tuple[dict[int, dict[str, Any]], str | None]:
    """Like ensure_meta, but works without IGDB keys (cache only) and says so."""
    try:
        return await ensure_meta(ctx, igdb_ids), None
    except ConfigError as exc:
        return ctx.db().get_meta(igdb_ids, max_age_days=36500), str(exc)


# DLC, bundles, mods, seasons, packs and updates aren't "the game": never log one of
# these for a plain title (only when the user types its exact name).
NOT_A_GAME = {1: "DLC", 3: "bundle", 5: "mod", 7: "season", 13: "pack", 14: "update"}


def pick_igdb_match(query: str, results: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Best IGDB result for a typed title. 'Doom (2016)' prefers the 2016 game."""
    year = None
    m = re.search(r"\((\d{4})\)\s*$", query)
    if m:
        year, query = int(m.group(1)), query[: m.start()].strip()
    wanted = normalize(query)
    results = [
        g for g in results
        if g.get("game_type", 0) not in NOT_A_GAME or normalize(g.get("name", "")) == wanted
    ]

    def release_year(g: dict[str, Any]) -> int | None:
        ts = g.get("first_release_date")
        return datetime.fromtimestamp(ts, UTC).year if isinstance(ts, int | float) else None

    def rank(g: dict[str, Any]) -> tuple[int, int, int, int]:
        exact = normalize(g.get("name", "")) == wanted
        main = g.get("game_type", 0) in MAIN_GAME_TYPES
        right_year = year is not None and release_year(g) == year
        return (not right_year, not exact, not main, -(g.get("total_rating_count") or 0))

    return min(results, key=rank) if results else None


def steam_metas_for(ctx: AppContext, entries: list[LogEntry]) -> dict[int, dict[str, Any]]:
    """Steam store details for logged games IGDB doesn't know (saved by the Steam import)."""
    return ctx.db().get_steam_meta([e.steam_appid for e in entries if e.steam_appid], max_age_days=36500)


def meta_for(e: LogEntry, metas: dict[int, dict[str, Any]], steam_metas: dict[int, dict[str, Any]]) -> dict[str, Any] | None:
    """IGDB details if we have them, otherwise Steam's genres and categories."""
    return (metas.get(e.igdb_id) if e.igdb_id else None) or (
        steam_metas.get(e.steam_appid) if e.steam_appid else None
    )


def profile_from_log(
    entries: list[LogEntry], metas: dict[int, dict[str, Any]], steam_metas: dict[int, dict[str, Any]] | None = None
) -> taste.Profile:
    return taste.build_profile([(e.status, meta_for(e, metas, steam_metas or {})) for e in entries])


def year_of(meta: dict[str, Any]) -> str:
    ts = meta.get("first_release_date")
    return str(datetime.fromtimestamp(ts, UTC).year) if isinstance(ts, int | float) else "TBA"


def ttb_text(meta: dict[str, Any]) -> str | None:
    ttb = meta.get("ttb") or {}
    if ttb.get("normally"):
        return f"~{ttb['normally']:g}h to finish"
    return None


async def parse_mood_for(ctx: AppContext, text: str | None) -> taste.Mood:
    if not text or not text.strip():
        return taste.Mood()
    try:
        genres, themes = await ctx.igdb().genre_and_theme_names()
    except ConfigError:
        genres, themes = [], []
    return taste.parse_mood(text, genres, themes)


def mood_note(mood: taste.Mood) -> str | None:
    if mood.unknown and not mood.understood:
        return f"Mood words not understood: {', '.join(mood.unknown)}. Try chill, scary, story, co-op, short..."
    return None


# ---------- tools ----------

def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(annotations=LOCAL_WRITE)
    @readable_errors
    async def log_game(
        games: Annotated[
            list[Annotated[str, Field(min_length=1, max_length=100)]],
            Field(min_length=1, max_length=25, description="One or more game titles. Add a year to pick a version: 'Doom (2016)'"),
        ],
        status: Annotated[
            Status,
            Field(description=(
                "loved / liked / played (no strong opinion) / disliked / dropped (quit it) / "
                "playing (right now) / backlog (owns it, hasn't played yet)"
            )),
        ],
        note: Annotated[str | None, Field(max_length=200, description="Optional note, e.g. 'great co-op'")] = None,
        remove: Annotated[bool, Field(description="Remove these games from the log instead")] = False,
    ) -> str:
        """Record games the user has played or owns and how they felt about them, in their local
        game log. This builds their taste profile for recommendations and the backlog picker.
        Several games with the same status can be logged in one call.
        """
        db = ctx.db()
        lines: list[str] = []

        if remove:
            for name in games:
                try:
                    entry = db.find_in_log(name)
                except NotFoundError as exc:
                    lines.append(str(exc))
                    continue
                db.remove_log(entry.game_id)
                lines.append(f"Removed {entry.title} from your game log.")
            return "\n".join(lines)

        igdb = ctx.igdb()
        logged: list[tuple[str, int, str | None, str]] = []  # (query, igdb_id, old status, name)
        for name in games:
            query = name.strip()
            results = await igdb.search(re.sub(r"\s*\(\d{4}\)\s*$", "", query), 10)
            game = pick_igdb_match(query, results)
            if not game:
                extras = [g["name"] for g in results if g.get("game_type") in NOT_A_GAME][:3]
                if extras:
                    lines.append(
                        f"'{query}': IGDB only returned DLC, bundles or seasons ({', '.join(extras)}). "
                        "The game may be listed under another name: try search_game and log that exact title."
                    )
                    continue
                # Not on IGDB (many small indie games aren't): save it by name anyway.
                title = re.sub(r"\s*\(\d{4}\)\s*$", "", query)
                gid = db.upsert_game(title)
                old = db.set_log(gid, status, note=note)
                lines.append(
                    f"{title}: {status}" + (f" (was {old})" if old and old != status else "")
                    + " - not on IGDB, saved by name. It's in your log but can't shape your taste profile "
                    "until its genres are known. If the name has a typo, remove it and log it again."
                )
                continue
            gid = db.upsert_game(game["name"], igdb_id=game["id"])
            old = db.set_log(gid, status, note=note)
            logged.append((query, game["id"], old, game["name"]))

        metas = await ensure_meta(ctx, [i for _, i, _, _ in logged])
        wishlist = db.wishlist_keys()
        for query, igdb_id, old, gname in logged:
            meta = metas.get(igdb_id) or {}
            tags = (meta.get("genres") or [])[:2] + (meta.get("themes") or [])[:2]
            line = f"{gname} ({year_of(meta)}): {status}" + (f" (was {old})" if old and old != status else "")
            if tags:
                line += f" - {', '.join(tags)}"
            lines.append(line)
            if normalize(re.sub(r"\s*\(\d{4}\)\s*$", "", query)) != normalize(gname):
                lines.append(f"  (closest IGDB match for '{query}'; if wrong, remove it and add a more exact title)")
            if status in taste.OWNED and title_key(gname) in wishlist:
                lines.append(f"  {gname} is still on your wishlist. Remove it there if you own it now.")

        counts = {s: 0 for s in STATUSES}
        for e in db.log_entries():
            counts[e.status] += 1
        summary = ", ".join(f"{n} {s}" for s, n in counts.items() if n)
        lines.append(f"Your game log: {sum(counts.values())} games ({summary}).")
        return "\n".join(lines)

    @mcp.tool(annotations=READ_ONLY)
    @readable_errors
    async def get_taste_profile() -> str:
        """The user's taste profile: genres, themes and keywords they like and dislike (worked out
        from their game log), and their logged games grouped by status (loved, backlog, ...).
        """
        entries = ctx.db().log_entries()
        if not entries:
            return (
                "Your game log is empty, so there's no taste profile yet. Tell me games you loved, "
                "liked or disliked (log_game), e.g. 'I loved Hades and Celeste, I disliked Dark Souls'."
            )
        metas, problem = await cached_meta(ctx, [e.igdb_id for e in entries if e.igdb_id])
        steam_metas = steam_metas_for(ctx, entries)
        profile = profile_from_log(entries, metas, steam_metas)

        counts = ", ".join(f"{n} {s}" for s, n in profile.status_counts.most_common())
        lines = [f"Taste profile from {len(entries)} games ({counts}):"]
        no_details = [e.title for e in entries if not meta_for(e, metas, steam_metas)]
        likes = profile.top(positive=True, limit=10)
        dislikes = profile.top(positive=False, limit=6)
        if likes:
            lines.append("You like: " + ", ".join(f"{n} ({taste.FIELD_LABELS[f]})" for f, n in likes))
        if dislikes:
            lines.append("You dislike: " + ", ".join(f"{n} ({taste.FIELD_LABELS[f]})" for f, n in dislikes))
        if not likes and not dislikes:
            lines.append("No clear likes or dislikes yet.")

        by_status = taste.group_by_status([(e.status, e.title) for e in entries])
        for status in ("loved", "liked", "playing", "backlog", "played", "dropped", "disliked"):
            titles = by_status.get(status)
            if titles:
                more = f" (+{len(titles) - MAX_LIST_PER_STATUS} more)" if len(titles) > MAX_LIST_PER_STATUS else ""
                lines.append(f"{STATUS_LABELS[status]}: {', '.join(titles[:MAX_LIST_PER_STATUS])}{more}")

        if no_details:
            lines.append(
                f"Without genre details (not on IGDB, so not in the profile yet): {', '.join(no_details[:10])}"
            )
        if profile.positive_games < 3 or not profile.status_counts["disliked"] + profile.status_counts["dropped"]:
            lines.append("Tip: log a few more games, including ones you didn't like, for sharper recommendations.")
        if problem:
            lines.append(f"Note: {problem}")
        return "\n".join(lines)

    @mcp.tool(annotations=READ_ONLY)
    @readable_errors
    async def recommend_games(
        mood: Annotated[str | None, Field(max_length=80, description="Optional mood, e.g. 'chill', 'scary', 'co-op', 'short story game'")] = None,
        genre: Annotated[str | None, Field(max_length=60, description="Optional hard filter: genre, theme or keyword, e.g. 'roguelike'")] = None,
        platform: Annotated[str | None, Field(max_length=40, description="Optional: only games on this platform, e.g. 'PC', 'Switch'")] = None,
        include_unreleased: Annotated[bool, Field(description="Also suggest games that aren't out yet")] = False,
        limit: Annotated[int, Field(ge=1, le=20)] = 8,
    ) -> str:
        """Recommend games the user hasn't logged yet, based on their taste profile: IGDB's
        similar games for what they loved and liked, plus top-rated games in their favourite
        genres, scored against their likes and dislikes. Returns reasons for each pick.
        """
        db = ctx.db()
        igdb = ctx.igdb()
        entries = db.log_entries()
        positives = [e for e in entries if e.status in taste.POSITIVE and e.igdb_id]
        if not positives:
            return (
                "I need a few games you loved or liked first. Tell me some (log_game), "
                "e.g. 'I loved Hades and Hollow Knight, I liked Celeste'."
            )
        logged_ids = {e.igdb_id for e in entries if e.igdb_id}
        logged_titles = {title_key(e.title) for e in entries}  # also catches games saved by name only
        metas = await ensure_meta(ctx, list(logged_ids))
        profile = profile_from_log(entries, metas, steam_metas_for(ctx, entries))
        mood_obj = await parse_mood_for(ctx, mood)
        genre_f = await igdb.resolve_genre(genre) if genre and genre.strip() else None
        platform_f = await igdb.resolve_platform(platform) if platform and platform.strip() else None
        now = ctx.clock()

        # 1. candidates from IGDB's similar-games lists
        sources: dict[int, list[tuple[str, str]]] = {}
        warnings: dict[int, list[str]] = {}
        for e in entries:
            meta = metas.get(e.igdb_id) if e.igdb_id else None
            for sid in (meta or {}).get("similar") or []:
                if e.status in taste.POSITIVE:
                    sources.setdefault(sid, []).append((e.title, e.status))
                elif e.status in ("disliked", "dropped"):
                    warnings.setdefault(sid, []).append(e.title)

        # 2. candidates from top-rated games in the user's favourite genres/themes
        discovered: list[int] = []
        top_genres = [n for _, n in profile.top(positive=True, limit=2, fields=("genres",))]
        top_themes = [n for _, n in profile.top(positive=True, limit=2, fields=("themes",))]
        filter_sets: list[list[Filter]] = []
        g1 = await igdb.tag_filter(top_genres[0]) if top_genres else None
        t1 = await igdb.tag_filter(top_themes[0]) if top_themes else None
        g2 = await igdb.tag_filter(top_genres[1]) if len(top_genres) > 1 else None
        if g1 and t1:
            filter_sets.append([g1, t1])
        if g1:
            filter_sets.append([g1])
        if g2:
            filter_sets.append([g2] + ([t1] if t1 else []))
        if genre_f:
            filter_sets = [[genre_f]] + [[genre_f, f[0]] for f in filter_sets[:2] if f[0] != genre_f]
        for filters in filter_sets:
            discovered += await igdb.discover(filters, now=now, limit=DISCOVER_PER_QUERY)

        candidate_ids = [i for i in dict.fromkeys([*sources, *discovered]) if i not in logged_ids]
        candidate_ids = candidate_ids[:MAX_CANDIDATES]
        cmetas = await ensure_meta(ctx, candidate_ids)
        wishlist = db.wishlist_keys()

        scored: list[tuple[float, dict[str, Any], str, list[str]]] = []
        for cid in candidate_ids:
            m = cmetas.get(cid)
            if not m or m.get("game_type", 0) not in MAIN_GAME_TYPES or title_key(m["name"]) in logged_titles:
                continue
            released = isinstance(m.get("first_release_date"), int | float) and m["first_release_date"] <= now.timestamp()
            if not released and not include_unreleased:
                continue
            if genre_f and not _has(m, genre_f):
                continue
            if platform_f and platform_f.id not in (m.get("platform_ids") or []):
                continue
            if cid not in sources and (m.get("rating_count") or 0) < MIN_RATINGS_FOR_DISCOVERED:
                continue
            tm = taste.match(m, profile)
            mscore, mreasons = taste.mood_score(m, mood_obj)
            similar_bonus = sum(taste.STATUS_WEIGHTS[s] for _, s in sources.get(cid, []))
            score = tm.score + similar_bonus - 2.0 * len(warnings.get(cid, [])) + 0.6 * taste.quality(m) + mscore
            if not m.get("rating") or (m.get("rating_count") or 0) < 3:
                score -= UNRATED_PENALTY
            reasons = []
            srcs = sorted(sources.get(cid, []), key=lambda s: -taste.STATUS_WEIGHTS[s[1]])
            primary = srcs[0][0] if srcs else "discovered"
            if srcs:
                reasons.append("similar to " + ", ".join(f"{t} ({s})" for t, s in srcs[:3]))
            if tm.likes:
                reasons.append("you like " + ", ".join(tm.likes))
            reasons += mreasons
            if cid in warnings:
                reasons.append("careful: IGDB also lists it as similar to " + ", ".join(warnings[cid][:2]) + ", which you didn't like")
            elif tm.dislikes:
                reasons.append("careful: has " + ", ".join(tm.dislikes) + ", which you tend to dislike")
            if title_key(m["name"]) in wishlist:
                reasons.append("already on your wishlist")
            scored.append((score, m, primary, reasons))

        scored.sort(key=lambda x: -x[0])
        picks = diverse(scored, limit)
        if not picks:
            return "No new games matched. Try without the genre/platform filter, or log more games you like."

        basis = f"{len(entries)} logged games"
        filters = [x for x in (genre_f and f"{genre_f.field[:-1]}: {genre_f.name}",
                               platform_f and f"platform: {platform_f.name}",
                               mood and f"mood: {mood}") if x]
        lines = [f"Recommendations based on your {basis}" + (f" ({'; '.join(filters)})" if filters else "") + ":"]
        for n, (_, m, _, reasons) in enumerate(picks, 1):
            rating = f", rating {round(m['rating'])}" if m.get("rating") else ""
            plats = ", ".join((m.get("platforms") or [])[:5])
            lines.append(f"{n}. {m['name']} ({year_of(m)}{rating})" + (f" - {plats}" if plats else ""))
            if reasons:
                lines.append("   Why: " + "; ".join(reasons))
            extra = [x for x in (ttb_text(m), m.get("url")) if x]
            if extra:
                lines.append("   " + " | ".join(extra))
        if note := mood_note(mood_obj):
            lines.append(f"Note: {note}")
        lines.append("Explain the picks with these reasons. The user can log_game what they've already played to refine this.")
        return "\n".join(lines)


def diverse(scored: list[tuple[float, dict[str, Any], str, list[str]]], limit: int) -> list[tuple[float, dict[str, Any], str, list[str]]]:
    """Best first, but at most MAX_PICKS_PER_SOURCE picks that came from the same liked game.
    If that leaves the list short, the skipped ones fill it up."""
    picks, skipped, per_source = [], [], {}
    for item in scored:
        source = item[2]
        if source != "discovered" and per_source.get(source, 0) >= MAX_PICKS_PER_SOURCE:
            skipped.append(item)
            continue
        per_source[source] = per_source.get(source, 0) + 1
        picks.append(item)
        if len(picks) == limit:
            return picks
    return picks + skipped[: limit - len(picks)]


def _has(meta: dict[str, Any], f: Filter) -> bool:
    field = {"genres": "genres", "themes": "themes", "keywords": "keywords"}.get(f.field, f.field)
    return normalize(f.name) in {normalize(x) for x in meta.get(field) or []}
