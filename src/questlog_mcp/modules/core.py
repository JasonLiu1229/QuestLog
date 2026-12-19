"""Core module: game search, upcoming games, free games, similar games."""

import asyncio
import functools
import logging
from collections.abc import Awaitable, Callable
from typing import Annotated, ParamSpec

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from .. import format as fmt
from .. import freegames
from ..context import AppContext
from ..errors import QuestLogError

log = logging.getLogger(__name__)

P = ParamSpec("P")

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
FREE_GAMES_TTL = 30 * 60


def readable_errors(fn: Callable[P, Awaitable[str]]) -> Callable[P, Awaitable[str]]:
    """Turn unexpected exceptions into a short message instead of a stack trace."""

    @functools.wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> str:
        try:
            return await fn(*args, **kwargs)
        except QuestLogError:
            raise
        except Exception as exc:
            log.exception("tool %s failed", fn.__name__)
            raise QuestLogError(f"Unexpected error in {fn.__name__}: {type(exc).__name__}: {exc}") from exc

    return wrapper


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(annotations=READ_ONLY)
    @readable_errors
    async def search_game(
        query: Annotated[str, Field(min_length=1, max_length=100, description="Game title, e.g. 'Hades'")],
        limit: Annotated[int, Field(ge=1, le=10, description="How many matches to return")] = 5,
    ) -> str:
        """Look up a game on IGDB: release year, platforms, genres, rating, summary and link.

        Use it to find the right game when a title is ambiguous (e.g. 'Hades' vs 'Hades II').
        """
        games = await ctx.igdb().search(query.strip(), limit)
        return fmt.search_results(games, query.strip())

    @mcp.tool(annotations=READ_ONLY)
    @readable_errors
    async def get_upcoming_games(
        genre: Annotated[
            str | None,
            Field(max_length=60, description="Optional genre, theme or keyword: 'shooter', 'rpg', 'horror', 'roguelike'"),
        ] = None,
        platform: Annotated[
            str | None, Field(max_length=40, description="Optional platform: 'PC', 'PS5', 'Xbox', 'Switch'")
        ] = None,
        days: Annotated[int, Field(ge=1, le=365, description="How far ahead to look")] = 90,
        limit: Annotated[int, Field(ge=1, le=25)] = 10,
    ) -> str:
        """List upcoming game releases, most anticipated first (by IGDB follows).

        Filter by genre/theme (e.g. 'horror', 'open world', 'rpg') and platform.
        Dates are UTC; mention them in the user's local terms.
        """
        igdb = ctx.igdb()
        genre_f = await igdb.resolve_genre(genre) if genre and genre.strip() else None
        platform_f = await igdb.resolve_platform(platform) if platform and platform.strip() else None
        now = ctx.clock()
        games = await igdb.upcoming(now=now, days=days, limit=limit, genre=genre_f, platform=platform_f)
        return fmt.upcoming(games, days=days, genre=genre_f, platform=platform_f, now=now)

    @mcp.tool(annotations=READ_ONLY)
    @readable_errors
    async def get_free_games(
        platform: Annotated[
            str | None,
            Field(max_length=30, description="Optional store/platform: steam, epic, gog, itch, ubisoft, ea, playstation, xbox, switch"),
        ] = None,
        include_upcoming: Annotated[bool, Field(description="Also list announced upcoming freebies (Epic)")] = True,
    ) -> str:
        """Games that are free to claim and keep right now, with claim links and end dates,
        plus Epic's announced upcoming free games. Does not claim anything for the user.
        """
        gp_platform = freegames.platform_id(platform)
        now = ctx.clock()
        want_epic = gp_platform in freegames.EPIC_RELEVANT
        notes: list[str] = []

        async def epic() -> list[freegames.FreeGame]:
            if not want_epic:
                return []
            return await ctx.cache.get_or_set(
                f"epic:{ctx.settings.epic_country}:{int(now.timestamp()) // FREE_GAMES_TTL}",
                FREE_GAMES_TTL,
                lambda: freegames.fetch_epic(ctx.http, ctx.settings.epic_country, now),
            )

        async def gamerpower() -> list[freegames.FreeGame]:
            return await ctx.cache.get_or_set(
                f"gamerpower:{gp_platform}",
                FREE_GAMES_TTL,
                lambda: freegames.fetch_gamerpower(ctx.http, gp_platform),
            )

        epic_res, gp_res = await asyncio.gather(epic(), gamerpower(), return_exceptions=True)
        if isinstance(epic_res, BaseException) and isinstance(gp_res, BaseException):
            raise QuestLogError(f"Couldn't reach any free-games source. {epic_res} | {gp_res}")
        if isinstance(epic_res, BaseException):
            notes.append(f"Epic's feed failed ({epic_res}); Epic games may be missing and upcoming ones aren't shown.")
            epic_res = []
        if isinstance(gp_res, BaseException):
            notes.append(f"GamerPower failed ({gp_res}); only Epic games are shown.")
            gp_res = []

        games = freegames.merge(epic_res, gp_res)
        if not include_upcoming:
            games = [g for g in games if g.status == "now"]
        await freegames.resolve_claim_urls(ctx.http, games, ctx.cache)
        return fmt.free_games(games, now=now, notes=notes, include_upcoming=include_upcoming and want_epic)

    @mcp.tool(annotations=READ_ONLY)
    @readable_errors
    async def find_similar_games(
        game: Annotated[str, Field(min_length=1, max_length=100, description="The game to find matches for")],
        limit: Annotated[int, Field(ge=1, le=20)] = 10,
    ) -> str:
        """Find games similar to a given game. Returns the game's genres, themes, modes and
        keywords plus IGDB's similar-games list, so you can rank and explain the matches.
        """
        source, games, from_list = await ctx.igdb().similar(game.strip(), limit)
        return fmt.similar(source, games, from_list)
