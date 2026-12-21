"""Wishlist database, price parsing, verdicts and the library tools end to end."""

from datetime import UTC, datetime

import httpx
import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from questlog_mcp import prices
from questlog_mcp.db import MIGRATIONS, Database
from questlog_mcp.errors import NotFoundError, QuestLogError
from questlog_mcp.server import build_server

from .test_server import text_of

# Shapes copied from real CheapShark / Steam responses (Dec 2026).
STORES = [
    {"storeID": "1", "storeName": "Steam", "isActive": 1},
    {"storeID": "7", "storeName": "GOG", "isActive": 1},
    {"storeID": "15", "storeName": "Fanatical", "isActive": 1},
    {"storeID": "25", "storeName": "Epic Games Store", "isActive": 1},
]
SEARCH_HADES = [
    {"gameID": "285827", "steamAppID": "1145350", "cheapest": "17.99", "external": "Hades II"},
    {"gameID": "196149", "steamAppID": "1145360", "cheapest": "6.24", "external": "Hades"},
    {"gameID": "185903", "steamAppID": "826460", "cheapest": "0.49", "external": "The Road to Hades"},
]
HADES = {
    "info": {"title": "Hades", "steamAppID": "1145360"},
    "cheapestPriceEver": {"price": "4.99", "date": 1750896000},  # 2025-06-26
    "deals": [
        {"storeID": "7", "dealID": "gog%2Fdeal%3D", "price": "8.24", "retailPrice": "24.99", "savings": "67.03"},
        {"storeID": "15", "dealID": "%2FRRvRbW4%3D", "price": "6.24", "retailPrice": "24.99", "savings": "75.03"},
        {"storeID": "1", "dealID": "steam%3D", "price": "24.99", "retailPrice": "24.99", "savings": "0.000000"},
    ],
}
NO_STEAM = {
    "info": {"title": "LEGO Batman", "steamAppID": None},
    "cheapestPriceEver": {"price": "2.28", "date": 1759177295},
    "deals": [{"storeID": "15", "dealID": "lego%3D", "price": "9.99", "retailPrice": "19.99", "savings": "50.0"}],
}
STEAM_BE = {
    "1145360": {"success": True, "data": {"price_overview": {
        "currency": "EUR", "initial": 2450, "final": 612, "discount_percent": 75,
        "initial_formatted": "24,50€", "final_formatted": "6,12€"}}},
    "570": {"success": True, "data": []},
    "999": {"success": False},
}


def mock_apis(*, games=None, steam=None, search=None):
    respx.get(f"{prices.CHEAPSHARK_URL}/stores").mock(return_value=httpx.Response(200, json=STORES))

    def search_side_effect(request):
        title = request.url.params.get("title", "").lower()
        return httpx.Response(200, json=(search or {}).get(title, []))

    def games_side_effect(request):
        ids = request.url.params["ids"].split(",")
        return httpx.Response(200, json={i: (games or {})[i] for i in ids if i in (games or {})})

    respx.get(f"{prices.CHEAPSHARK_URL}/games", params__contains={"title": None}).mock(side_effect=search_side_effect)
    respx.get(f"{prices.CHEAPSHARK_URL}/games").mock(
        side_effect=lambda r: search_side_effect(r) if "title" in r.url.params else games_side_effect(r)
    )
    return respx.get(prices.STEAM_APPDETAILS).mock(return_value=httpx.Response(200, json=steam or {}))


# ---------- database ----------

def test_database_migrates_and_round_trips(tmp_path):
    db = Database(tmp_path / "sub" / "q.db")
    assert db.version == len(MIGRATIONS)
    gid = db.upsert_game("Hades", cheapshark_id="196149", steam_appid=1145360)
    assert db.upsert_game("HADES", steam_appid=None) == gid  # same title key, keeps appid
    assert db.add_to_wishlist(gid, target_price=10, currency="EUR", note="co-op?")
    assert not db.add_to_wishlist(gid, target_price=8, currency="EUR", note=None)  # already there: updates
    (item,) = db.wishlist()
    assert (item.title, item.steam_appid, item.target_price, item.target_currency, item.note) == (
        "Hades", 1145360, 8, "EUR", "co-op?")
    db.update_wishlist(gid, clear_target=True)
    assert db.wishlist()[0].target_price is None
    db.close()
    assert Database(tmp_path / "sub" / "q.db").wishlist()[0].title == "Hades"  # persisted


def test_find_in_wishlist(tmp_path):
    db = Database(tmp_path / "q.db")
    with pytest.raises(NotFoundError, match="empty"):
        db.find_in_wishlist("x")
    for t in ("Hades", "Hades II", "Hollow Knight"):
        db.add_to_wishlist(db.upsert_game(t), target_price=None, currency=None, note=None)
    assert db.find_in_wishlist("hades").title == "Hades"  # exact wins over partial
    assert db.find_in_wishlist("hollow").title == "Hollow Knight"
    with pytest.raises(NotFoundError, match="several"):
        db.find_in_wishlist("h")
    with pytest.raises(NotFoundError, match="isn't on your wishlist"):
        db.find_in_wishlist("Celeste")


def test_newer_database_is_refused(tmp_path):
    db = Database(tmp_path / "q.db")
    db.conn.execute("PRAGMA user_version = 99")
    db.close()
    with pytest.raises(QuestLogError, match="newer QuestLog"):
        Database(tmp_path / "q.db")


def test_negative_target_rejected_by_database(tmp_path):
    import sqlite3
    db = Database(tmp_path / "q.db")
    with pytest.raises(sqlite3.IntegrityError):
        db.add_to_wishlist(db.upsert_game("X"), target_price=-1, currency="EUR", note=None)


# ---------- prices ----------

def test_money_formats():
    assert prices.money(10, "EUR") == "10,00€"
    assert prices.money(6.24, "USD") == "$6.24"
    assert prices.money(5, "SEK") == "5.00 SEK"


def test_parse_cheapshark_game_sorts_deals_and_keeps_links():
    g = prices.parse_cheapshark_game("196149", HADES, {s["storeID"]: s["storeName"] for s in STORES})
    assert (g.title, g.steam_appid, g.lowest) == ("Hades", 1145360, 4.99)
    assert g.lowest_date == datetime(2025, 6, 26, tzinfo=UTC)
    assert [d.store for d in g.deals] == ["Fanatical", "GOG", "Steam"]
    assert g.best.savings == 75
    assert g.best.url == "https://www.cheapshark.com/redirect?dealID=%2FRRvRbW4%3D"  # unchanged


def test_parse_steam_prices():
    parsed = prices.parse_steam_prices(STEAM_BE)
    hades = parsed[1145360]
    assert (hades.currency, hades.final, hades.initial, hades.discount, hades.final_text) == (
        "EUR", 6.12, 24.50, 75, "6,12€")
    assert parsed[570] is None and parsed[999] is None


@pytest.mark.parametrize(
    ("current", "low", "label"),
    [(4.99, 4.99, "great"), (5.20, 4.99, "great"), (6.00, 4.99, "good"), (9.99, 4.99, "wait"),
     (None, 4.99, "unknown"), (5.0, None, "unknown"), (0.0, None, "great")],
)
def test_verdict(current, low, label):
    assert prices.verdict(current, low, None).label == label


# ---------- tools ----------

@respx.mock
async def test_add_list_check_and_remove(ctx):
    steam = mock_apis(games={"196149": HADES}, steam=STEAM_BE, search={"hades": SEARCH_HADES})
    mcp = build_server(ctx.settings, ctx)

    out = text_of(await mcp.call_tool("manage_wishlist", {"action": "add", "game": "hades", "target_price": 10}))
    assert "Added Hades to your wishlist." in out and "Target: 10,00€ or less." in out
    assert "Now: Steam 6,12€ (-75%, normally 24,50€) | best deal $6.24 at Fanatical (-75%)" in out
    assert steam.calls[0].request.url.params["cc"] == "be"

    out = text_of(await mcp.call_tool("manage_wishlist", {"action": "add", "game": "Metro 2039"}))
    assert "Added Metro 2039" in out and "doesn't sell it yet" in out

    out = text_of(await mcp.call_tool("manage_wishlist", {"action": "list"}))
    assert "Your wishlist (2 games):" in out
    assert "1 game," not in out and "- Hades (target 10,00€, added" in out

    out = text_of(await mcp.call_tool("check_wishlist_deals", {}))
    assert out.startswith("Wishlist: 2 games, 1 on sale, 1 at or below your target price.")
    assert "- Hades: Steam 6,12€ (-75%, normally 24,50€) | best deal $6.24 at Fanatical (-75%) | all-time low $4.99 (2025-06-26)" in out
    assert "TARGET MET: you wanted 10,00€ or less" in out
    assert "Deal: https://www.cheapshark.com/redirect?dealID=%2FRRvRbW4%3D" in out
    assert out.index("Hades") < out.index("Metro 2039")  # deals first

    only = text_of(await mcp.call_tool("check_wishlist_deals", {"only_deals": True}))
    assert "Metro 2039" not in only

    out = text_of(await mcp.call_tool("manage_wishlist", {"action": "update", "game": "hades", "target_price": 5}))
    assert "target set to 5,00€" in out
    out = text_of(await mcp.call_tool("check_wishlist_deals", {}))
    assert "Target: 5,00€ (not reached yet)" in out

    out = text_of(await mcp.call_tool("manage_wishlist", {"action": "remove", "game": "metro"}))
    assert out == "Removed Metro 2039 from your wishlist."


@respx.mock
async def test_add_reports_closest_match(ctx):
    mock_apis(games={"285827": {**HADES, "info": {"title": "Hades II", "steamAppID": "1145350"}}},
              search={"hadez 2": [SEARCH_HADES[0]]})
    out = text_of(await build_server(ctx.settings, ctx).call_tool(
        "manage_wishlist", {"action": "add", "game": "hadez 2"}))
    assert "Added Hades II" in out and "Closest match for 'hadez 2'" in out


@respx.mock
async def test_get_price_verdict_and_other_stores(ctx):
    mock_apis(games={"196149": HADES}, steam=STEAM_BE, search={"hades": SEARCH_HADES})
    out = text_of(await build_server(ctx.settings, ctx).call_tool("get_price", {"game": "Hades"}))
    assert out.splitlines()[0] == "Hades"
    assert "Steam 6,12€ (-75%, normally 24,50€) - https://store.steampowered.com/app/1145360/" in out
    assert "Best deal: $6.24 at Fanatical, 75% off $24.99 - https://www.cheapshark.com/redirect?dealID=%2FRRvRbW4%3D" in out
    assert "Other stores: GOG $8.24 (-67%), Steam $24.99" in out
    assert "All-time low $4.99 (2025-06-26)" in out
    assert "Verdict: A decent price, within 25% of its all-time low" in out
    assert "Steam prices are for BE" in out


@respx.mock
async def test_get_price_without_steam(ctx):
    mock_apis(games={"612": NO_STEAM}, search={"lego batman": [{"gameID": "612", "steamAppID": None, "external": "LEGO Batman"}]})
    out = text_of(await build_server(ctx.settings, ctx).call_tool("get_price", {"game": "LEGO Batman"}))
    assert "Steam" not in out.splitlines()[1]
    assert "Verdict: Not a great price: it has been as low as $2.28" in out


@respx.mock
async def test_get_price_unknown_game(ctx):
    mock_apis(search={})
    with pytest.raises(ToolError, match="CheapShark doesn't know"):
        await build_server(ctx.settings, ctx).call_tool("get_price", {"game": "Nonexistent"})


@respx.mock
async def test_deals_survive_steam_outage(ctx):
    mock_apis(games={"196149": HADES}, search={"hades": SEARCH_HADES})
    respx.get(prices.STEAM_APPDETAILS).mock(return_value=httpx.Response(503))
    db = ctx.db()
    db.add_to_wishlist(db.upsert_game("Hades", cheapshark_id="196149", steam_appid=1145360),
                       target_price=10, currency="EUR", note=None)
    out = text_of(await build_server(ctx.settings, ctx).call_tool("check_wishlist_deals", {}))
    assert "best deal $6.24 at Fanatical" in out and "Steam failed" in out
    assert "no price in EUR to compare with" in out


@respx.mock
async def test_check_fills_in_games_added_before_they_were_sold(ctx):
    db = ctx.db()
    db.add_to_wishlist(db.upsert_game("Hades"), target_price=None, currency=None, note=None)
    db.add_to_wishlist(db.upsert_game("Metro 2039"), target_price=None, currency=None, note=None)
    mock_apis(games={"196149": HADES}, steam=STEAM_BE,
              search={"hades": SEARCH_HADES, "metro 2039": [{"gameID": "1", "external": "Metro Exodus"}]})
    out = text_of(await build_server(ctx.settings, ctx).call_tool("check_wishlist_deals", {}))
    assert "- Hades: Steam 6,12€" in out
    assert "- Metro 2039: no price found" in out  # "Metro Exodus" is not an exact match
    saved = {i.title: (i.cheapshark_id, i.steam_appid) for i in db.wishlist()}
    assert saved == {"Hades": ("196149", 1145360), "Metro 2039": (None, None)}


async def test_wishlist_tool_errors(ctx):
    mcp = build_server(ctx.settings, ctx)
    out = text_of(await mcp.call_tool("check_wishlist_deals", {}))
    assert "Your wishlist is empty" in out
    with pytest.raises(ToolError, match="Say which game to add"):
        await mcp.call_tool("manage_wishlist", {"action": "add"})
    with pytest.raises(ToolError):
        await mcp.call_tool("manage_wishlist", {"action": "add", "game": "x", "target_price": -5})
