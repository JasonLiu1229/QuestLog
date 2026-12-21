"""End-to-end through the MCP server object, with all HTTP mocked."""

import httpx
import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from questlog_mcp import freegames
from questlog_mcp.cache import TTLCache
from questlog_mcp.config import Settings
from questlog_mcp.context import AppContext
from questlog_mcp.igdb import API_URL, TOKEN_URL
from questlog_mcp.server import build_server

from .conftest import NOW, token_response
from .test_freegames import EPIC, GAMERPOWER
from .test_igdb import GENRES, PLATFORMS, THEMES


def text_of(result) -> str:
    content = result[0] if isinstance(result, tuple) else result
    if hasattr(content, "content"):
        content = content.content
    return "\n".join(c.text for c in content)


async def test_tools_listed_and_read_only(ctx):
    mcp = build_server(ctx.settings, ctx)
    tools = {t.name: t for t in await mcp.list_tools()}
    assert set(tools) == {
        "search_game", "get_upcoming_games", "get_free_games", "find_similar_games",
        "manage_wishlist", "check_wishlist_deals", "get_price",
        "log_game", "get_taste_profile", "recommend_games",
    }
    writers = {n for n, t in tools.items() if not t.annotations.read_only_hint}
    assert writers == {"manage_wishlist", "log_game"}
    assert all(tools[n].annotations.destructive_hint is False for n in writers)


async def test_core_only_hides_library_tools(settings):
    from questlog_mcp.cache import TTLCache
    s = settings.model_copy(update={"questlog_modules": "core"})
    tools = await build_server(s, AppContext(s, TTLCache())).list_tools()
    assert "manage_wishlist" not in {t.name for t in tools}


@respx.mock
async def test_free_games_end_to_end(ctx):
    respx.get(freegames.EPIC_URL).mock(return_value=httpx.Response(200, json=EPIC))
    respx.get(f"{freegames.GAMERPOWER_URL}/giveaways").mock(return_value=httpx.Response(200, json=GAMERPOWER))
    out = text_of(await build_server(ctx.settings, ctx).call_tool("get_free_games", {}))
    assert "Free to keep right now (2):" in out
    assert "- Free Now - Epic Games Store, normally $19.99" in out
    assert "Free until 2026-12-25 16:00 UTC (in 6 days)" in out
    assert "Claim: https://gp/2" in out and "End date not announced" in out
    assert "Coming soon (2):" in out and "free from 2026-12-25 16:00 UTC (in 6 days) to 2027-01-01 16:00 UTC" in out


@respx.mock
async def test_free_games_clean_titles_direct_links_and_how_to(ctx):
    respx.get(freegames.EPIC_URL).mock(return_value=httpx.Response(200, json={"data": {"Catalog": {"searchStore": {"elements": []}}}}))
    respx.get(f"{freegames.GAMERPOWER_URL}/giveaways").mock(return_value=httpx.Response(200, json=[{
        "title": "Breathedge (Steam) Key Giveaway", "worth": "$24.99", "platforms": "PC, Steam",
        "end_date": "2026-12-19 23:59:00", "type": "Game", "status": "Active",
        "open_giveaway_url": "https://www.gamerpower.com/open/breathedge-steam-key-giveaway",
        "instructions": "1. Link your Steam account.\r\n2. Add the game to your cart and check out.",
    }]))
    respx.get("https://www.gamerpower.com/open/breathedge-steam-key-giveaway").mock(
        return_value=httpx.Response(302, headers={"Location": "https://www.fanatical.com/en/game/breathedge"}))
    respx.get("https://www.fanatical.com/en/game/breathedge").mock(return_value=httpx.Response(200))
    out = text_of(await build_server(ctx.settings, ctx).call_tool("get_free_games", {}))
    assert "- Breathedge - Steam, normally $24.99" in out
    assert "Claim: https://www.fanatical.com/en/game/breathedge" in out
    assert "How: 1. Link your Steam account. 2. Add the game to your cart and check out." in out
    assert "Note: Key giveaways can run out before their end date." in out


@respx.mock
async def test_free_games_survives_one_source_failing(ctx):
    respx.get(freegames.EPIC_URL).mock(return_value=httpx.Response(200, json=EPIC))
    respx.get(f"{freegames.GAMERPOWER_URL}/giveaways").mock(return_value=httpx.Response(500))
    ctx.cache.clear()
    out = text_of(await build_server(ctx.settings, ctx).call_tool("get_free_games", {"include_upcoming": False}))
    assert "Free Now" in out and "GamerPower failed" in out and "Coming soon" not in out


@respx.mock
async def test_free_games_steam_skips_epic(ctx):
    epic = respx.get(freegames.EPIC_URL).mock(return_value=httpx.Response(200, json=EPIC))
    gp = respx.get(f"{freegames.GAMERPOWER_URL}/giveaways").mock(return_value=httpx.Response(200, json=GAMERPOWER[1:]))
    out = text_of(await build_server(ctx.settings, ctx).call_tool("get_free_games", {"platform": "steam"}))
    assert not epic.called and gp.calls[0].request.url.params["platform"] == "steam"
    assert "Steam Thing" in out and "Coming soon" not in out


@respx.mock
async def test_upcoming_end_to_end(ctx):
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=token_response()))

    def side_effect(request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint != "games":
            return httpx.Response(200, json={"genres": GENRES, "themes": THEMES, "platforms": PLATFORMS}[endpoint])
        body = request.content.decode()
        assert "themes = (19)" in body and "platforms = (6)" in body
        return httpx.Response(200, json=[{
            "id": 1, "name": "Scary Game", "first_release_date": 1_800_000_000, "hypes": 77,
            "platforms": [{"abbreviation": "PC"}], "genres": [{"name": "Adventure"}],
            "themes": [{"name": "Horror"}], "url": "https://www.igdb.com/games/scary-game",
        }] if "hypes > 0" in body else [])

    respx.post(url__startswith=API_URL).mock(side_effect=side_effect)
    out = text_of(await build_server(ctx.settings, ctx).call_tool(
        "get_upcoming_games", {"genre": "horror", "platform": "pc", "days": 365, "limit": 5}))
    assert "Upcoming games (next 365 days, theme: Horror, platform: PC (Microsoft Windows))" in out
    assert "1. Scary Game - releases 2027-01-15" in out and "Follows: 77" in out


async def test_missing_credentials_message(settings):
    ctx = AppContext(Settings(_env_file=None), TTLCache(), clock=lambda: NOW)
    with pytest.raises(ToolError, match="questlog-mcp setup"):
        await build_server(ctx.settings, ctx).call_tool("search_game", {"query": "Hades"})
    await ctx.aclose()


async def test_bad_arguments_rejected(ctx):
    with pytest.raises(ToolError):
        await build_server(ctx.settings, ctx).call_tool("get_upcoming_games", {"days": 9999})
