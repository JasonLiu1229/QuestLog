"""Steam client and the sync_steam tool, with Steam and IGDB mocked."""

import httpx
import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from questlog_mcp import credentials
from questlog_mcp.cache import TTLCache
from questlog_mcp.errors import ConfigError, NotFoundError, QuestLogError
from questlog_mcp.steam import API_URL, STORE_URL, OwnedGame, SteamClient, status_from_playtime, steam_meta

from .test_taste import FakeIGDB, call  # noqa: F401  (fixtures below reuse the fake IGDB)
from .test_taste import all_modules, fake_igdb, mcp  # noqa: F401

OWNED = "IPlayerService/GetOwnedGames/v1/"
WISHLIST = "IWishlistService/GetWishlist/v1/"
VANITY = "ISteamUser/ResolveVanityURL/v1/"


def owned(*games):
    return {"response": {"game_count": len(games), "games": [
        {"appid": a, "name": n, "playtime_forever": m, "playtime_2weeks": w, "rtime_last_played": 1}
        for a, n, m, w in games]}}


LIBRARY = owned(
    (105600, "Terraria", 18_000, 0),          # IGDB 60, already loved by hand
    (730, "Counter-Strike 2", 90_000, 600),    # IGDB 61, played recently
    (999001, "Dodge Deliveries", 300, 0),      # not on IGDB, saved by name earlier
    (413150, "Unpacking", 0, 0),               # IGDB 21, never played
    (588650, "Dead Cells", 30, 0),             # IGDB 10, half an hour
    (999002, "Mystery Indie", 1_500, 0),       # not on IGDB, 25h
)
STORE = {
    999001: {"name": "Dodge Deliveries", "genres": [{"description": "Action"}, {"description": "Indie"}],
             "categories": [{"description": "Single-player"}, {"description": "Online Co-op"}]},
    999002: {"name": "Mystery Indie", "genres": [{"description": "Casual"}], "categories": []},
    777: {"name": "Some Wish Game", "genres": [], "categories": []},
}


def store_response(request):
    appid = int(request.url.params["appids"])
    if appid in STORE:
        return httpx.Response(200, json={str(appid): {"success": True, "data": {"type": "game", **STORE[appid]}}})
    return httpx.Response(200, json={str(appid): {"success": False}})


@pytest.fixture
def steam_keys(no_real_keyring):
    no_real_keyring["steam_api_key"] = "steamkey"
    no_real_keyring["steam_id"] = "76561198000000001"
    return no_real_keyring


@pytest.fixture
def steam_api(fake_igdb, steam_keys):  # noqa: F811
    """Steam mocked on top of the fake IGDB router (fake_igdb owns the active respx mock)."""
    router = fake_igdb.router
    lib = router.get(f"{API_URL}/{OWNED}").mock(return_value=httpx.Response(200, json=LIBRARY))
    wish = router.get(f"{API_URL}/{WISHLIST}").mock(return_value=httpx.Response(200, json={"response": {"items": [
        {"appid": 777, "priority": 2, "date_added": 1}, {"appid": 1145360, "priority": 1, "date_added": 1}]}}))
    store = router.get(STORE_URL).mock(side_effect=store_response)
    return {"library": lib, "wishlist": wish, "store": store}


# ---------- pure logic ----------

@pytest.mark.parametrize(
    ("minutes", "two_weeks", "status"),
    [(0, 0, "backlog"), (30, 0, "tried"), (119, 0, "tried"), (120, 0, "played"), (1199, 0, "played"),
     (1200, 0, "liked"), (5, 5, "playing"), (0, 1, "playing")],
)
def test_status_from_playtime(minutes, two_weeks, status):
    assert status_from_playtime(OwnedGame(1, "x", minutes, two_weeks, 0), liked_hours=20) == status


def test_steam_meta_maps_to_igdb_names():
    m = steam_meta(999001, {**STORE[999001]})
    assert m["genres"] == ["Indie"] and m["themes"] == ["Action"]
    assert m["modes"] == ["Single player", "Co-operative"]
    assert m["id"] == -999001 and m["source"] == "steam"


# ---------- client ----------

@respx.mock
async def test_resolve_steam_id():
    respx.get(f"{API_URL}/{VANITY}").mock(side_effect=lambda r: httpx.Response(200, json={"response": (
        {"success": 1, "steamid": "76561198000000042"} if r.url.params["vanityurl"] == "jason"
        else {"success": 42, "message": "No match"})}))
    async with httpx.AsyncClient() as http:
        s = SteamClient(http, TTLCache(), "k", None)
        assert await s.resolve_steam_id("76561198000000001") == "76561198000000001"
        assert await s.resolve_steam_id("https://steamcommunity.com/profiles/76561198000000002/") == "76561198000000002"
        assert await s.resolve_steam_id("https://steamcommunity.com/id/jason/") == "76561198000000042"
        assert await s.resolve_steam_id("jason") == "76561198000000042"
        with pytest.raises(NotFoundError, match="no profile"):
            await s.resolve_steam_id("nobody")
        with pytest.raises(NotFoundError, match="doesn't look like"):
            await s.resolve_steam_id("not a url!")


@respx.mock
async def test_private_profile_and_bad_key():
    route = respx.get(f"{API_URL}/{OWNED}").mock(return_value=httpx.Response(200, json={"response": {}}))
    async with httpx.AsyncClient() as http:
        s = SteamClient(http, TTLCache(), "k", "76561198000000001")
        with pytest.raises(QuestLogError, match="'Game details' are probably private"):
            await s.owned_games()
        route.mock(return_value=httpx.Response(403, text="Forbidden"))
        with pytest.raises(ConfigError, match="Steam refused the API key"):
            await s.owned_games()
        with pytest.raises(ConfigError, match="setup steam"):
            await SteamClient(http, TTLCache(), None, None).owned_games()


@respx.mock
async def test_wishlist_order_and_private():
    route = respx.get(f"{API_URL}/{WISHLIST}").mock(return_value=httpx.Response(200, json={"response": {"items": [
        {"appid": 3, "priority": 0}, {"appid": 1, "priority": 2}, {"appid": 2, "priority": 1}]}}))
    async with httpx.AsyncClient() as http:
        s = SteamClient(http, TTLCache(), None, "76561198000000001")  # wishlist works without a key
        assert await s.wishlist() == [2, 1, 3]  # priority 0 = unranked, last
        assert "key" not in route.calls[0].request.url.params
        route.mock(return_value=httpx.Response(200, json={"response": {}}))
        with pytest.raises(QuestLogError, match="probably private"):
            await s.wishlist()


# ---------- sync_steam ----------

@pytest.fixture
async def steam_mcp(ctx, all_modules):  # noqa: F811
    from questlog_mcp.server import build_server
    s = all_modules.model_copy(update={"questlog_modules": "core,library,taste,backlog,steam"})
    ctx.settings = s
    return build_server(s, ctx)


async def test_sync_library(steam_mcp, steam_api, ctx):
    db = ctx.db()
    await call(steam_mcp, "log_game", games=["Terraria"], status="loved")
    await call(steam_mcp, "log_game", games=["Dodge Deliveries"], status="liked")  # not on IGDB
    db.add_to_wishlist(db.upsert_game("Unpacking"), target_price=None, currency=None, note=None)

    out = await call(steam_mcp, "sync_steam", what="library")
    assert out.startswith("Steam library: 6 games, 1,830 hours played in total.")
    assert "Added to your game log: 4 (1 playing, 1 liked, 1 tried, 1 backlog)" in out
    assert "Kept your own status for 2 (hours added): Terraria (loved, 300h), Dodge Deliveries (liked, 5h)" in out
    assert "Most played: Counter-Strike 2 (1500h, playing), Terraria (300h, loved)" in out
    assert "Now linked to Steam (were saved by name only): Dodge Deliveries" in out
    assert "Linked to IGDB: 4 of 6 games. Steam's genres added for 2 more." in out
    assert "still on your QuestLog wishlist: Unpacking" in out

    log = {e.title: e for e in db.log_entries()}
    assert log["Terraria"].status == "loved" and log["Terraria"].hours_played == 300 and log["Terraria"].source == "manual"
    assert log["Counter-Strike 2"].status == "playing" and log["Counter-Strike 2"].source == "steam"
    assert log["Unpacking"].status == "backlog" and log["Dead Cells"].status == "tried"  # 30 minutes
    assert log["Mystery Indie"].status == "liked" and log["Mystery Indie"].igdb_id is None
    assert log["Dodge Deliveries"].steam_appid == 999001

    profile = await call(steam_mcp, "get_taste_profile")
    assert "Without genre details" not in profile  # Steam's genres filled the gap
    assert "Co-operative (mode)" in profile or "Indie (genre)" in profile


async def test_resync_updates_only_steam_entries(steam_mcp, steam_api, ctx):
    await call(steam_mcp, "log_game", games=["Terraria"], status="loved")
    await call(steam_mcp, "sync_steam", what="library")
    steam_api["library"].mock(return_value=httpx.Response(200, json=owned(
        (105600, "Terraria", 18_000, 120), (730, "Counter-Strike 2", 90_000, 0), (588650, "Dead Cells", 1_300, 0))))
    out = await call(steam_mcp, "sync_steam", what="library")
    assert "Updated from Steam: 2: Counter-Strike 2 (playing -> liked), Dead Cells (tried -> liked)" in out
    assert {e.title: e.status for e in ctx.db().log_entries()}["Terraria"] == "loved"  # yours, never changed


async def test_preview_saves_nothing(steam_mcp, steam_api, ctx):
    out = await call(steam_mcp, "sync_steam", preview=True)
    assert out.startswith("Preview: nothing was saved.")
    assert "Would add to your game log: 6" in out and "Would add to your QuestLog wishlist: 2" in out
    assert ctx.db().log_entries() == [] and ctx.db().wishlist() == []
    assert not steam_api["store"].calls or all(
        int(c.request.url.params["appids"]) in (777,) for c in steam_api["store"].calls)  # only wishlist names


async def test_sync_wishlist(steam_mcp, steam_api, ctx):
    db = ctx.db()
    db.add_to_wishlist(db.upsert_game("Hades"), target_price=10, currency="EUR", note=None)
    out = await call(steam_mcp, "sync_steam", what="wishlist")
    assert "Steam wishlist: 2 games." in out
    assert "Added to your QuestLog wishlist: 1: Some Wish Game" in out
    assert "Already on your QuestLog wishlist: 1." in out
    items = {i.title: i for i in db.wishlist()}
    assert items["Hades"].steam_appid == 1145360 and items["Hades"].target_price == 10  # linked, target kept
    assert items["Some Wish Game"].steam_appid == 777
    out = await call(steam_mcp, "sync_steam", what="wishlist")
    assert "Nothing new to add." in out


async def test_sync_without_setup(steam_mcp, fake_igdb):  # noqa: F811
    with pytest.raises(ToolError, match="setup steam"):
        await steam_mcp.call_tool("sync_steam", {})


async def test_steam_module_is_optional(settings, ctx):
    from questlog_mcp.server import build_server
    tools = {t.name for t in await build_server(settings, ctx).list_tools()}
    assert "sync_steam" not in tools
