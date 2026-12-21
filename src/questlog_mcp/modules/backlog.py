"""Backlog module (optional): "what should I play tonight?" from games you own but haven't played."""

from typing import Annotated

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from .. import taste
from ..context import AppContext
from ._common import READ_ONLY, readable_errors
from .taste import (
    cached_meta,
    meta_for,
    mood_note,
    parse_mood_for,
    preference_tuples,
    profile_from_log,
    steam_metas_for,
    ttb_text,
    year_of,
)

PLAYING_BONUS = 1.5


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(annotations=READ_ONLY)
    @readable_errors
    async def pick_from_backlog(
        hours_available: Annotated[
            float | None, Field(ge=0.25, le=72, description="How much time the user has, in hours (e.g. 2 for tonight)")
        ] = None,
        mood: Annotated[str | None, Field(max_length=80, description="Optional mood: 'chill', 'scary', 'story', 'co-op', 'short'...")] = None,
        limit: Annotated[int, Field(ge=1, le=10)] = 3,
    ) -> str:
        """Pick what to play from games the user owns but hasn't finished (status backlog or
        playing in their game log), using their taste, mood and how much time they have.
        """
        entries = ctx.db().log_entries()
        candidates = [e for e in entries if e.status in ("backlog", "playing")]
        if not candidates:
            return (
                "Your backlog is empty. Tell me games you own but haven't played yet "
                "(log_game with status backlog), e.g. 'my backlog has Hollow Knight and Outer Wilds'."
            )
        metas, problem = await cached_meta(ctx, [e.igdb_id for e in entries if e.igdb_id])
        steam_metas = steam_metas_for(ctx, entries)
        profile = profile_from_log(entries, metas, steam_metas, preference_tuples(ctx))
        mood_obj = await parse_mood_for(ctx, mood)

        scored = []
        skipped: list[str] = []
        for e in candidates:
            m = meta_for(e, metas, steam_metas)
            if m and (hated := taste.hated_tags(m, profile)):
                skipped.append(f"{e.title} ({', '.join(hated)})")
                continue
            reasons: list[str] = []
            score = 0.0
            if e.status == "playing":
                score += PLAYING_BONUS
                reasons.append("you're already playing it")
            if m:
                tm = taste.match(m, profile)
                score += 0.5 * tm.score
                if tm.likes:
                    reasons.append("you like " + ", ".join(tm.likes[:3]))
                fit, why = taste.time_fit(m, hours_available)
                score += fit
                if why:
                    reasons.append(why)
                ms, mreasons = taste.mood_score(m, mood_obj)
                score += ms
                reasons += mreasons
            scored.append((score, e, m, reasons))

        scored.sort(key=lambda x: -x[0])
        time_text = f"{hours_available:g}h" if hours_available is not None else None
        head = [x for x in (time_text and f"time: {time_text}", mood and f"mood: {mood}") if x]
        lines = [f"From your backlog of {len(candidates)} games" + (f" ({'; '.join(head)})" if head else "") + ":"]
        for n, (_, e, m, reasons) in enumerate(scored[:limit], 1):
            label = f"{e.title} ({year_of(m)})" if m and m.get("first_release_date") else e.title
            lines.append(f"{n}. {label}" + (" [playing]" if e.status == "playing" else ""))
            if reasons:
                lines.append("   Why: " + "; ".join(reasons))
            if m and (t := ttb_text(m)):
                lines.append(f"   {t}")
        if skipped:
            lines.append("Skipped because you hate their genre: " + ", ".join(skipped) + ".")
        if note := mood_note(mood_obj):
            lines.append(f"Note: {note}")
        if problem:
            lines.append(f"Note: {problem}")
        return "\n".join(lines)
