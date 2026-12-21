"""Game log, taste profile, recommendations and backlog picker, with a small fake IGDB."""

import re
import sqlite3
from datetime import UTC, datetime

import httpx
import pytest
import respx
from mcp.server.mcpserver.exceptions import ToolError

from questlog_mcp import taste
from questlog_mcp.cache import TTLCache
from questlog_mcp.context import AppContext
from questlog_mcp.db import MIGRATIONS, Database
from questlog_mcp.igdb import API_URL, TOKEN_URL, normalize
from questlog_mcp.modules.taste import pick_igdb_match
from questlog_mcp.server import build_server

from .conftest import NOW, token_response
from .test_server import text_of


def ts(year: int) -> int:
    return int(datetime(year, 6, 1, tzinfo=UTC).timestamp())


def named(*names: str) -> list[dict]:
    return [{"id": abs(hash(n)) % 10_000, "name": n} for n in names]


PC = {"id": 6, "abbreviation": "PC", "name": "PC (Microsoft Windows)"}
SWITCH = {"id": 130, "abbreviation": "Switch", "name": "Nintendo Switch"}
PS4 = {"id": 48, "abbreviation": "PS4", "name": "PlayStation 4"}


def game(gid, name, year, *, genres=(), themes=(), keywords=(), modes=("Single player",),
         similar=(), rating=85.0, count=300, platforms=(PC,), game_type=0):
    return {
        "id": gid, "name": name, "first_release_date": ts(year), "game_type": game_type,
        "total_rating": rating, "total_rating_count": count, "url": f"https://www.igdb.com/games/{gid}",
        "genres": named(*genres), "themes": named(*themes), "keywords": named(*keywords),
        "game_modes": named(*modes), "player_perspectives": [], "platforms": list(platforms),
        "similar_games": list(similar), "summary": f"{name} summary",
    }


GAMES = {g["id"]: g for g in [
    game(1, "Hades", 2020, genres=("Hack and slash/Beat 'em up", "Indie"), themes=("Action", "Fantasy"),
         keywords=("roguelike", "mythology"), similar=(10, 12, 15), rating=93, count=900),
    game(2, "Celeste", 2018, genres=("Platform", "Indie"), themes=("Action",),
         keywords=("pixel art", "roguelike"), similar=(11, 13), rating=91),
    game(3, "Dark Souls", 2011, genres=("Role-playing (RPG)",), themes=("Fantasy", "Horror"),
         keywords=("difficult",), similar=(14, 10), rating=89),
    game(10, "Dead Cells", 2018, genres=("Platform", "Indie", "Hack and slash/Beat 'em up"),
         themes=("Action", "Fantasy"), keywords=("roguelike", "pixel art"), rating=89, count=500,
         platforms=(PC, SWITCH)),
    game(11, "Hollow Knight", 2017, genres=("Platform", "Indie", "Adventure"), themes=("Action", "Fantasy"),
         keywords=("metroidvania",), rating=92, count=700, platforms=(PC, SWITCH)),
    game(12, "Hades II", 2030, genres=("Hack and slash/Beat 'em up", "Indie"), themes=("Action", "Fantasy"),
         keywords=("roguelike",), rating=None, count=0),
    game(13, "Ori and the Blind Forest", 2015, genres=("Platform", "Adventure"), themes=("Action", "Fantasy"),
         rating=88, count=400),
    game(14, "Bloodborne", 2015, genres=("Role-playing (RPG)",), themes=("Action", "Horror"),
         keywords=("difficult",), rating=92, platforms=(PS4,)),
    game(15, "Hades: Soundtrack Pack", 2020, genres=("Indie",), game_type=1),
    game(20, "Puzzle Thing", 2019, genres=("Puzzle", "Indie"), themes=("Comedy",), rating=80, count=100),
    game(21, "Unpacking", 2021, genres=("Puzzle", "Simulator", "Indie"), themes=("Comedy", "Sandbox"),
         rating=86, count=200),
    game(22, "The Witcher 3: Wild Hunt", 2015, genres=("Role-playing (RPG)", "Adventure"),
         themes=("Action", "Fantasy", "Open world"), rating=94, count=2000),
    game(30, "Doom", 1993, genres=("Shooter",), themes=("Action", "Horror"), rating=88, count=500),
    game(31, "Doom", 2016, genres=("Shooter",), themes=("Action", "Horror"), rating=86, count=900),
    game(40, "Escape the Backrooms", 2025, genres=("Adventure", "Indie"), themes=("Horror",), rating=75, count=60),
    game(41, "Backrooms: Escape Together", 2026, genres=("Adventure", "Indie"), themes=("Horror",), rating=None, count=0),
    game(50, "Overwatch 2: Invasion Bundle", 2023, genres=(), themes=("Action",), game_type=13),
    game(51, "Overwatch 2: Season 15", 2025, genres=("Shooter",), game_type=7),
    game(60, "Terraria", 2011, genres=("Platform", "Role-playing (RPG)", "Indie"), themes=("Action", "Fantasy", "Survival"),
         rating=88, count=1500),
    game(61, "Counter-Strike 2", 2023, genres=("Shooter", "Tactical"), themes=("Action", "Warfare"),
         modes=("Multiplayer",), rating=69, count=381),
]}
# Steam app id -> IGDB id, as IGDB's external_games would answer
STEAM_TO_IGDB = {105600: 60, 730: 61, 413150: 21, 588650: 10, 1145360: 1}
# IGDB's title search buries these exact titles (as it really does for Escape the Backrooms).
BURIED_IN_SEARCH = {40}
HOURS = {1: 22, 2: 9, 10: 25, 11: 30, 13: 10, 20: 3, 21: 4, 22: 52}
REF = {
    "genres": [{"id": i, "name": n, "slug": normalize(n)} for i, n in enumerate(
        ["Platform", "Indie", "Adventure", "Role-playing (RPG)", "Hack and slash/Beat 'em up",
         "Puzzle", "Simulator", "Shooter"], start=100)],
    "themes": [{"id": i, "name": n, "slug": normalize(n)} for i, n in enumerate(
        ["Action", "Fantasy", "Horror", "Comedy", "Sandbox", "Open world"], start=200)],
    "platforms": [PC, SWITCH, PS4],
}


class FakeIGDB:
    def __init__(self) -> None:
        self.bodies: list[tuple[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.rsplit("/", 1)[-1]
        body = request.content.decode()
        self.bodies.append((endpoint, body))
        if endpoint in REF:
            return httpx.Response(200, json=REF[endpoint])
        if endpoint == "external_games":
            uids = [int(u) for u in re.findall(r'"(\d+)"', body)]
            return httpx.Response(200, json=[{"id": 9000 + u % 1000, "game": STEAM_TO_IGDB[u], "uid": str(u)}
                                             for u in uids if u in STEAM_TO_IGDB])
        if endpoint == "keywords":
            return httpx.Response(200, json=[{"id": 900, "name": "roguelike"}] if "roguelike" in body else [])
        ids = [int(x) for x in re.search(r"= \(([\d,]+)\)", body).group(1).split(",")] if "= (" in body else []
        if endpoint == "game_time_to_beats":
            return httpx.Response(200, json=[
                {"game_id": i, "normally": HOURS[i] * 3600, "hastily": HOURS[i] * 2600, "count": 30}
                for i in ids if i in HOURS])
        if body.startswith("search"):
            q = normalize(re.search(r'search "([^"]*)"', body).group(1))
            found = [g for g in GAMES.values() if q in normalize(g["name"]) and g["id"] not in BURIED_IN_SEARCH]
            if q == normalize("Escape the Backrooms"):
                found = [GAMES[41]]
            return httpx.Response(200, json=found)
        if "where name ~" in body:
            q = normalize(re.search(r'where name ~ "([^"]*)"', body).group(1))
            return httpx.Response(200, json=[g for g in GAMES.values() if normalize(g["name"]) == q])
        if body.startswith("fields id;"):  # discovery
            return httpx.Response(200, json=[{"id": 11}, {"id": 20}, {"id": 22}, {"id": 1}])
        if "where id = (" in body:
            return httpx.Response(200, json=[GAMES[i] for i in ids if i in GAMES])
        return httpx.Response(200, json=[])


@pytest.fixture
def fake_igdb():
    with respx.mock(assert_all_called=False) as router:
        router.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=token_response()))
        fake = FakeIGDB()
        fake.router = router  # other tests add their own routes (e.g. Steam) to the same mock
        router.post(url__startswith=API_URL).mock(side_effect=fake)
        yield fake


@pytest.fixture
def all_modules(settings):
    return settings.model_copy(update={"questlog_modules": "core,library,taste,backlog"})


@pytest.fixture
async def mcp(ctx, all_modules):
    ctx.settings = all_modules
    return build_server(all_modules, ctx)


async def call(mcp, tool, **args) -> str:
    return text_of(await mcp.call_tool(tool, args))


# ---------- pure taste logic ----------

def meta(**kw):
    base = {"genres": [], "themes": [], "keywords": [], "modes": [], "perspectives": [], "ttb": None}
    return base | kw


def test_profile_weights_likes_and_dislikes():
    p = taste.build_profile([
        ("loved", meta(genres=["Indie"], themes=["Action"], keywords=["roguelike"])),
        ("liked", meta(genres=["Indie", "Platform"], keywords=["roguelike"])),
        ("disliked", meta(themes=["Horror"], keywords=["difficult"])),
        ("backlog", meta(genres=["Puzzle"])),
    ])
    assert p.scores[("genres", "Indie")] == 5.0
    assert taste.STATUS_WEIGHTS["playing"] == taste.STATUS_WEIGHTS["liked"]
    assert p.scores[("keywords", "roguelike")] == 2.5  # keywords count half
    assert p.scores[("themes", "Horror")] == -3.0
    assert p.games_with_details == 3 and p.status_counts["backlog"] == 1 and p.positive_games == 2
    assert ("genres", "Puzzle") not in p.scores  # owning a game isn't liking it
    assert p.top(positive=True)[:2] == [("genres", "Indie"), ("themes", "Action")]
    assert ("keywords", "roguelike") in p.top(positive=True)  # shared by 2 games
    assert ("keywords", "difficult") not in p.top(positive=False)  # only 1 game: too noisy to show
    assert p.top(positive=False) == [("themes", "Horror")]


def test_match_prefers_liked_tags_and_flags_disliked():
    p = taste.build_profile([("loved", meta(genres=["Indie"], themes=["Action"])),
                             ("disliked", meta(themes=["Horror"]))])
    good = taste.match(meta(genres=["Indie"], themes=["Action"]), p)
    scary = taste.match(meta(genres=["Indie"], themes=["Horror"]), p)
    assert good.score > scary.score
    assert good.likes == ["Indie", "Action"]  # ties: genres before themes
    assert scary.dislikes == ["Horror"]
    assert taste.match(meta(), p).score == 0


def test_quality_is_bounded_and_trusts_many_ratings():
    assert taste.quality({"rating": 95, "rating_count": 500}) == 1.5
    assert taste.quality({"rating": 95, "rating_count": 5}) == pytest.approx(0.15)
    assert taste.quality({"rating": None}) == 0


@pytest.mark.parametrize(
    ("text", "want", "avoid", "length", "unknown"),
    [
        ("something chill and short", ("genres", "Puzzle"), ("themes", "Horror"), "short", []),
        ("scary co-op", ("modes", "Co-operative"), None, None, []),
        ("a long open world game", ("themes", "Open world"), None, "long", []),
        ("puzzle", ("genres", "Puzzle"), None, None, []),
        ("Fantasy", ("themes", "Fantasy"), None, None, []),  # matched against IGDB names
        ("blorpy", None, None, None, ["blorpy"]),
    ],
)
def test_parse_mood(text, want, avoid, length, unknown):
    m = taste.parse_mood(text, ["Puzzle", "Platform"], ["Fantasy", "Horror"])
    if want:
        assert want in m.want
    if avoid:
        assert avoid in m.avoid
    assert m.length == length and m.unknown == unknown


def test_party_mood_prefers_party_games_over_shooters():
    party = taste.parse_mood("party games with friends", [], [])
    party_game = meta(themes=["Party", "Comedy"], modes=["Co-operative", "Multiplayer"])
    shooter = meta(genres=["Shooter"], modes=["Co-operative", "Multiplayer"])
    assert taste.mood_score(party_game, party)[0] > taste.mood_score(shooter, party)[0] + 2


def test_diverse_caps_picks_per_source():
    from questlog_mcp.modules.taste import diverse
    scored = [(10 - i, {"id": i}, "One-Armed Robber", []) for i in range(5)] + [
        (3, {"id": 10}, "Terraria", []), (2, {"id": 11}, "discovered", []), (1, {"id": 12}, "discovered", [])]
    picks = [p[1]["id"] for p in diverse(scored, 5)]
    assert picks == [0, 1, 10, 11, 12]  # only 2 from One-Armed Robber
    assert [p[1]["id"] for p in diverse(scored, 7)] == [0, 1, 10, 11, 12, 2, 3]  # skipped ones fill up


def test_mood_and_time_fit():
    chill = taste.parse_mood("chill short", [], [])
    cozy = meta(genres=["Puzzle"], themes=["Comedy"], ttb={"normally": 4})
    scary = meta(themes=["Horror"], ttb={"normally": 40})
    assert taste.mood_score(cozy, chill)[0] > 0 > taste.mood_score(scary, chill)[0]
    assert taste.time_fit(cozy, 5) == (3.0, "you can finish it in about 4h")
    assert taste.time_fit(meta(keywords=["Roguelike"], ttb={"normally": 30}), 2)[1] == "plays well in short sessions"
    assert taste.time_fit(meta(ttb={"normally": 60}), 2)[0] < 0
    assert taste.time_fit(cozy, None) == (0.0, None)


def test_pick_igdb_match():
    results = [GAMES[30], GAMES[31], {**GAMES[15]}]
    assert pick_igdb_match("Doom (2016)", results)["id"] == 31
    assert pick_igdb_match("doom", results)["id"] == 31  # most ratings wins a tie
    assert pick_igdb_match("Hades", [GAMES[15], GAMES[1]])["id"] == 1  # main game over DLC
    assert pick_igdb_match("x", []) is None


# ---------- database upgrade ----------

def test_v02_database_upgrades_and_keeps_wishlist(tmp_path):
    path = tmp_path / "q.db"
    conn = sqlite3.connect(path)
    conn.executescript(MIGRATIONS[0] + "; PRAGMA user_version = 1;")
    conn.execute("INSERT INTO games (title, title_key) VALUES ('Hades', 'hades')")
    conn.execute("INSERT INTO wishlist (game_id, target_price, target_currency) VALUES (1, 8, 'EUR')")
    conn.commit()
    conn.close()

    db = Database(path)
    assert db.version == len(MIGRATIONS)
    assert db.wishlist()[0].target_price == 8
    gid = db.upsert_game("Hades", igdb_id=1)
    assert gid == 1  # the wishlist's Hades row got its IGDB id, no duplicate
    assert db.set_log(gid, "loved") is None and db.set_log(gid, "played", note="again") == "loved"
    (entry,) = db.log_entries()
    assert (entry.title, entry.igdb_id, entry.status, entry.note) == ("Hades", 1, "played", "again")


def test_same_title_different_games(tmp_path):
    db = Database(tmp_path / "q.db")
    a = db.upsert_game("Doom", igdb_id=30)
    b = db.upsert_game("Doom", igdb_id=31)
    assert a != b and db.upsert_game("Doom", igdb_id=31) == b


def test_meta_cache_round_trip(tmp_path):
    db = Database(tmp_path / "q.db")
    db.save_meta([{"id": 5, "name": "X", "genres": ["Indie"]}])
    assert db.get_meta([5, 6]) == {5: {"id": 5, "name": "X", "genres": ["Indie"]}}
    db.conn.execute("UPDATE igdb_meta SET fetched_at = datetime('now', '-40 days')")
    assert db.get_meta([5]) == {}  # stale: will be fetched again


# ---------- tools ----------

async def test_cold_start_messages(mcp):
    assert "game log is empty" in await call(mcp, "get_taste_profile")
    assert "loved or liked, or genres you love, first" in await call(mcp, "recommend_games")
    assert "backlog is empty" in await call(mcp, "pick_from_backlog")


async def test_log_game_and_profile(mcp, fake_igdb, ctx):
    db = ctx.db()
    db.add_to_wishlist(db.upsert_game("Hades"), target_price=None, currency=None, note=None)

    out = await call(mcp, "log_game", games=["hades", "Celeste"], status="loved", note="favourites")
    assert "Hades (2020): loved - Hack and slash/Beat 'em up, Indie, Action, Fantasy" in out
    assert "Celeste (2018): loved" in out
    assert "Hades is still on your wishlist" in out
    assert out.endswith("Your game log: 2 games (2 loved).")

    out = await call(mcp, "log_game", games=["Dark Souls"], status="disliked")
    assert "Dark Souls (2011): disliked" in out

    out = await call(mcp, "log_game", games=["Hades"], status="played")
    assert "Hades (2020): played (was loved)" in out
    await call(mcp, "log_game", games=["Hades"], status="loved")

    out = await call(mcp, "get_taste_profile")
    assert out.startswith("Taste profile from 3 games (2 loved, 1 disliked):")
    likes = out.splitlines()[1]
    assert likes.startswith("You like: Indie (genre), Action (theme),") and "roguelike (keyword)" in likes
    assert "Single player" not in likes  # every logged game has it: says nothing about taste
    assert "You dislike: Role-playing (RPG) (genre), Horror (theme)" in out
    assert "Loved: Hades, Celeste" in out or "Loved: Celeste, Hades" in out
    assert "Disliked: Dark Souls" in out

    # details are cached locally: no IGDB game lookups for the profile
    before = len(fake_igdb.bodies)
    await call(mcp, "get_taste_profile")
    assert len(fake_igdb.bodies) == before


async def test_log_game_not_on_igdb_is_saved_by_name(mcp, fake_igdb, ctx):
    out = await call(mcp, "log_game", games=["Dodge Deliveries", "Celeste"], status="liked")
    assert "Dodge Deliveries: liked - not on IGDB, saved by name." in out and "Celeste (2018): liked" in out
    assert out.endswith("Your game log: 2 games (2 liked).")
    (entry,) = [e for e in ctx.db().log_entries() if e.title == "Dodge Deliveries"]
    assert entry.igdb_id is None

    out = await call(mcp, "get_taste_profile")
    assert "Liked: Celeste, Dodge Deliveries" in out or "Liked: Dodge Deliveries, Celeste" in out
    assert "Without genre details (not on IGDB, so not in the profile yet): Dodge Deliveries" in out

    out = await call(mcp, "log_game", games=["dodge deliveries", "Hades"], status="liked", remove=True)
    assert "Removed Dodge Deliveries from your game log." in out and "'Hades' isn't in your game log." in out


async def test_name_only_games_are_not_recommended_back(mcp, fake_igdb, ctx):
    await call(mcp, "log_game", games=["Hades", "Celeste"], status="loved")
    db = ctx.db()
    db.set_log(db.upsert_game("Dead Cells"), "played")  # saved by name, no IGDB id
    out = await call(mcp, "recommend_games", limit=10)
    assert "Dead Cells" not in out


async def test_log_game_finds_exact_title_igdb_buries(mcp, fake_igdb):
    out = await call(mcp, "log_game", games=["Escape the Backrooms"], status="liked")
    assert "Escape the Backrooms (2025): liked" in out and "Escape Together" not in out
    assert any("where name ~" in b for _, b in fake_igdb.bodies)


async def test_log_game_refuses_bundles_and_seasons(mcp, fake_igdb):
    out = await call(mcp, "log_game", games=["Overwatch 2"], status="liked")
    assert "IGDB only returned DLC, bundles or seasons" in out
    assert "Your game log: 0 games" in out
    out = await call(mcp, "log_game", games=["Overwatch 2: Invasion Bundle"], status="liked")
    assert "Overwatch 2: Invasion Bundle (2023): liked" in out  # typed exactly: allowed


async def test_log_game_picks_year(mcp, fake_igdb):
    out = await call(mcp, "log_game", games=["Doom (1993)"], status="loved")
    assert "Doom (1993): loved" in out and "closest" not in out


async def test_recommendations(mcp, fake_igdb):
    await call(mcp, "log_game", games=["Hades", "Celeste"], status="loved")
    await call(mcp, "log_game", games=["Dark Souls"], status="disliked")

    out = await call(mcp, "recommend_games", limit=5)
    lines = out.splitlines()
    assert lines[0] == "Recommendations based on your 3 logged games:"
    names = [re.match(r"\d+\. (.+?) \(", l).group(1) for l in lines if re.match(r"\d+\. ", l)]
    assert names[0] == "Dead Cells"  # similar to Hades, fits the profile best
    assert "Hollow Knight" in names
    assert "Hades II" not in names  # unreleased
    assert "Hades: Soundtrack Pack" not in names  # DLC
    assert "Hades" not in names and "Celeste" not in names  # already logged
    assert names.index("Bloodborne") > names.index("Hollow Knight") if "Bloodborne" in names else True
    dc = out[out.index("Dead Cells"):]
    assert "similar to Hades (loved)" in dc and "IGDB also lists it as similar to Dark Souls" in dc
    assert "~25h to finish" in dc

    out = await call(mcp, "recommend_games", include_unreleased=True, limit=20)
    assert "Hades II" in out

    out = await call(mcp, "recommend_games", platform="Switch")
    assert "Bloodborne" not in out and "Dead Cells" in out
    assert "platform: Nintendo Switch" in out

    out = await call(mcp, "recommend_games", genre="adventure", limit=3)
    assert "Dead Cells" not in out and "Hollow Knight" in out


async def test_recommendations_need_igdb(ctx, all_modules):
    from questlog_mcp.config import Settings
    s = Settings(_env_file=None, questlog_db_path=all_modules.db_path, questlog_modules=all_modules.questlog_modules)
    ctx2 = AppContext(s, TTLCache(), clock=lambda: NOW)
    db = ctx2.db()
    db.set_log(db.upsert_game("Hades", igdb_id=1), "loved")
    with pytest.raises(ToolError, match="IGDB isn't set up yet"):
        await build_server(s, ctx2).call_tool("recommend_games", {})
    out = text_of(await build_server(s, ctx2).call_tool("get_taste_profile", {}))
    assert "Loved: Hades" in out and "IGDB isn't set up yet" in out  # profile still works, with a note
    await ctx2.aclose()


async def test_backlog_picker(mcp, fake_igdb):
    await call(mcp, "log_game", games=["Hades", "Celeste"], status="loved")
    await call(mcp, "log_game", games=["Unpacking", "The Witcher 3", "Hollow Knight"], status="backlog")
    await call(mcp, "log_game", games=["Ori and the Blind Forest"], status="playing")

    out = await call(mcp, "pick_from_backlog", hours_available=5, mood="something chill")
    assert out.startswith("From your backlog of 4 games (time: 5h; mood: something chill):")
    first = out.splitlines()[1]
    assert first.startswith("1. Unpacking (2021)")
    assert "you can finish it in about 4h" in out and "fits your mood" in out

    out = await call(mcp, "pick_from_backlog", limit=1)
    assert "1. Ori and the Blind Forest (2015) [playing]" in out and "you're already playing it" in out

    out = await call(mcp, "pick_from_backlog", hours_available=2, limit=4)
    witcher = out[out.index("The Witcher 3"):]
    assert "a long game (~52h), better for a free weekend" in witcher
    assert out.index("The Witcher 3") > out.index("Unpacking")


async def test_backlog_module_is_optional(settings, ctx):
    tools = {t.name for t in await build_server(settings, ctx).list_tools()}
    assert {"log_game", "get_taste_profile", "recommend_games"} <= tools
    assert "pick_from_backlog" not in tools  # default modules: core, library, taste


# ---------- v0.5: tried status, stated preferences ----------

def test_tried_counts_for_nothing():
    p = taste.build_profile([("tried", meta(genres=["Puzzle"])), ("liked", meta(genres=["Indie"]))])
    assert ("genres", "Puzzle") not in p.scores and p.scores[("genres", "Indie")] == 2


def test_stated_preferences_shape_the_profile():
    p = taste.build_profile(
        [("liked", meta(genres=["Indie"]))],
        [("keywords", "roguelike", "love"), ("themes", "Horror", "hate")],
    )
    assert p.scores[("keywords", "roguelike")] == 6 and p.scores[("themes", "Horror")] == -6
    assert p.hated == {("themes", "Horror")}
    assert ("keywords", "roguelike") in p.top(positive=True)  # stated: shown even if no game has it
    assert taste.hated_tags(meta(themes=["Horror", "Action"]), p) == ["Horror"]


def test_v04_database_upgrades_with_tried_and_preferences(tmp_path):
    path = tmp_path / "q.db"
    conn = sqlite3.connect(path)
    for n, script in enumerate(MIGRATIONS[:3], start=1):
        conn.executescript(script + f"; PRAGMA user_version = {n};")
    conn.execute("INSERT INTO games (title, title_key, igdb_id) VALUES ('Hades', 'hades', 1)")
    conn.execute("INSERT INTO game_log (game_id, status, note, source) VALUES (1, 'loved', 'best', 'manual')")
    conn.commit()
    conn.close()
    db = Database(path)
    assert db.version == len(MIGRATIONS)
    (e,) = db.log_entries()
    assert (e.title, e.status, e.note) == ("Hades", "loved", "best")  # kept through the table rebuild
    db.set_log(db.upsert_game("Dead Cells"), "tried")
    assert db.set_preference("themes", "Horror", "hate", tag_id=202) is None
    assert db.set_preference("themes", "Horror", "dislike") == "hate"
    assert [(p.name, p.level, p.tag_id) for p in db.preferences()] == [("Horror", "dislike", 202)]


async def test_log_genre_preferences(mcp, fake_igdb):
    out = await call(mcp, "log_game", genres=["rogue-likes", "co-op", "RPGs"], genre_feeling="love")
    assert "You love roguelike (keyword), matched from 'rogue-likes'." in out
    assert "You love Co-operative (mode), matched from 'co-op'." in out
    assert "You love Role-playing (RPG) (genre), matched from 'RPGs'." in out
    out = await call(mcp, "log_game", genres=["horror"], genre_feeling="hate")
    assert "You hate Horror (theme). Games with it won't be recommended" in out
    out = await call(mcp, "log_game", genres=["blorp"], genre_feeling="like")
    assert "'blorp' isn't an IGDB genre" in out

    out = await call(mcp, "get_taste_profile")
    assert out.startswith("Taste profile from 0 games and 4 stated preferences:")
    assert ("You told me: love Co-operative (mode), roguelike (keyword), Role-playing (RPG) (genre); "
            "hate Horror (theme)") in out

    out = await call(mcp, "log_game", genres=["Horror"], remove=True)
    assert "Removed your stated preference for Horror (theme)." in out


async def test_log_game_needs_status_or_feeling(mcp):
    with pytest.raises(ToolError, match="Give a status"):
        await mcp.call_tool("log_game", {"games": ["Hades"]})
    with pytest.raises(ToolError, match="Give a genre_feeling"):
        await mcp.call_tool("log_game", {"genres": ["horror"]})
    with pytest.raises(ToolError, match="Give games"):
        await mcp.call_tool("log_game", {})


async def test_games_and_genres_in_one_call(mcp, fake_igdb):
    out = await call(mcp, "log_game", games=["Hades"], status="loved", genres=["roguelike"], genre_feeling="love")
    assert "You love roguelike (keyword)." in out and "Hades (2020): loved" in out


async def test_recommend_from_preferences_only(mcp, fake_igdb):
    await call(mcp, "log_game", genres=["platformer"], genre_feeling="love")
    out = await call(mcp, "recommend_games")
    assert out.startswith("Recommendations based on your 0 logged games")
    assert any(b.startswith("fields id;") and "genres = (" in b for _, b in fake_igdb.bodies)  # discovery by your genre
    assert "Hollow Knight" in out


async def test_hate_excludes_games(mcp, fake_igdb):
    await call(mcp, "log_game", games=["Hades", "Celeste"], status="loved")
    await call(mcp, "log_game", genres=["fantasy"], genre_feeling="hate")
    out = await call(mcp, "recommend_games", limit=10)
    assert "Dead Cells" not in out and "Hollow Knight" not in out  # both Fantasy
    assert "Left out because you hate them:" in out and "with Fantasy" in out

    await call(mcp, "log_game", games=["Hollow Knight", "Unpacking"], status="backlog")
    out = await call(mcp, "pick_from_backlog")
    assert "Skipped because you hate their genre: Hollow Knight (Fantasy)." in out
    assert "1. Unpacking" in out
