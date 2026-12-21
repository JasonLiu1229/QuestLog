import httpx
import pytest
import respx

from questlog_mcp.cache import TTLCache
from questlog_mcp.errors import ConfigError, NotFoundError
from questlog_mcp.igdb import API_URL, TOKEN_URL, IGDBClient, RateLimiter, quote

from .conftest import NOW, token_response

GENRES = [
    {"id": 5, "name": "Shooter", "slug": "shooter"},
    {"id": 12, "name": "Role-playing (RPG)", "slug": "role-playing-rpg"},
    {"id": 8, "name": "Platform", "slug": "platform"},
]
THEMES = [
    {"id": 19, "name": "Horror", "slug": "horror"},
    {"id": 38, "name": "Open world", "slug": "open-world"},
]
PLATFORMS = [
    {"id": 6, "name": "PC (Microsoft Windows)", "abbreviation": "PC", "slug": "win"},
    {"id": 130, "name": "Nintendo Switch", "abbreviation": "Switch", "slug": "switch"},
    {"id": 169, "name": "Xbox Series X|S", "abbreviation": "Series X|S", "slug": "series-x-s"},
    {"id": 167, "name": "PlayStation 5", "abbreviation": "PS5", "slug": "ps5"},
]


def make_client(http, **kw):
    return IGDBClient(http, "cid", "secret", TTLCache(), limiter=RateLimiter(per_second=10_000), **kw)


def igdb_router(handler):
    """Route IGDB calls: handler(endpoint, body) -> json."""

    def side_effect(request: httpx.Request):
        endpoint = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=handler(endpoint, request.content.decode()))

    respx.post(url__startswith=API_URL).mock(side_effect=side_effect)


def reference(endpoint, body):
    return {"genres": GENRES, "themes": THEMES, "platforms": PLATFORMS}.get(endpoint, [])


def test_quote_escapes_user_text():
    assert quote('Hades"; fields *') == '"Hades fields *"'


@respx.mock
async def test_token_is_reused():
    token = respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=token_response()))
    igdb_router(lambda e, b: [{"id": 1, "name": "X"}])
    async with httpx.AsyncClient() as http:
        client = make_client(http)
        await client.query("games", "fields name;")
        await client.query("games", "fields name;")
    assert token.call_count == 1
    sent = token.calls[0].request.content.decode()
    assert "client_secret=secret" in sent and "grant_type=client_credentials" in sent


@respx.mock
async def test_401_refreshes_token_once():
    token = respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=token_response()))
    respx.post(f"{API_URL}/games").mock(
        side_effect=[httpx.Response(401), httpx.Response(200, json=[{"id": 1}])]
    )
    async with httpx.AsyncClient() as http:
        assert await make_client(http).query("games", "fields name;") == [{"id": 1}]
    assert token.call_count == 2


@respx.mock
async def test_bad_credentials_give_setup_hint():
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(400, json={"message": "invalid client"}))
    async with httpx.AsyncClient() as http:
        with pytest.raises(ConfigError, match="questlog-mcp setup"):
            await make_client(http).query("games", "fields name;")


@respx.mock
@pytest.mark.parametrize(
    ("text", "field", "gid"),
    [
        ("rpg", "genres", 12),
        ("RPG", "genres", 12),
        ("role playing", "genres", 12),
        ("fps", "genres", 5),
        ("platformer", "genres", 8),
        ("horror", "themes", 19),
        ("Open World", "themes", 38),
    ],
)
async def test_resolve_genre(text, field, gid):
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=token_response()))
    igdb_router(reference)
    async with httpx.AsyncClient() as http:
        f = await make_client(http).resolve_genre(text)
    assert (f.field, f.id) == (field, gid)


@respx.mock
async def test_resolve_genre_falls_back_to_keyword_then_not_found():
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=token_response()))

    def handler(endpoint, body):
        if endpoint == "keywords":
            return [{"id": 99, "name": "roguelike"}] if "roguelike" in body else []
        return reference(endpoint, body)

    igdb_router(handler)
    async with httpx.AsyncClient() as http:
        client = make_client(http)
        f = await client.resolve_genre("roguelike")
        assert (f.field, f.id) == ("keywords", 99)
        with pytest.raises(NotFoundError, match="Try one of: Horror, Open world"):
            await client.resolve_genre("knitting")


@respx.mock
@pytest.mark.parametrize(
    ("text", "pid"),
    [("pc", 6), ("Steam", 6), ("switch", 130), ("Nintendo Switch", 130), ("xbox", 169), ("ps5", 167), ("PlayStation 5", 167)],
)
async def test_resolve_platform(text, pid):
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=token_response()))
    igdb_router(reference)
    async with httpx.AsyncClient() as http:
        assert (await make_client(http).resolve_platform(text)).id == pid


@respx.mock
async def test_upcoming_tops_up_with_unhyped_games():
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=token_response()))
    bodies = []

    def handler(endpoint, body):
        bodies.append(body)
        if "hypes > 0" in body:
            return [{"id": 1, "name": "Hyped", "hypes": 50}]
        return [{"id": 2, "name": "Quiet"}]

    igdb_router(handler)
    async with httpx.AsyncClient() as http:
        games = await make_client(http).upcoming(now=NOW, days=30, limit=2)
    assert [g["name"] for g in games] == ["Hyped", "Quiet"]
    assert "sort hypes desc" in bodies[0] and "id != (1)" in bodies[1]
    assert "game_type = (0,4,8,9,10)" in bodies[0]


@respx.mock
async def test_similar_prefers_exact_title_and_sorts_by_popularity():
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=token_response()))
    igdb_router(lambda e, b: [
        {"id": 2, "name": "Hades II"},
        {"id": 1, "name": "Hades", "similar_games": [
            {"id": 10, "name": "Niche", "total_rating_count": 5},
            {"id": 11, "name": "Dead Cells", "total_rating_count": 900},
        ]},
    ])
    async with httpx.AsyncClient() as http:
        source, games, from_list = await make_client(http).similar("hades", 10)
    assert source["name"] == "Hades" and from_list
    assert [g["name"] for g in games] == ["Dead Cells", "Niche"]


@respx.mock
async def test_similar_falls_back_to_shared_genres():
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=token_response()))
    bodies = []

    def handler(endpoint, body):
        bodies.append(body)
        if body.startswith("search"):
            return [{"id": 1, "name": "Obscure", "genres": [{"id": 5, "name": "Shooter"}],
                     "themes": [{"id": 19, "name": "Horror"}]}]
        return [{"id": 3, "name": "Doom"}]

    igdb_router(handler)
    async with httpx.AsyncClient() as http:
        _, games, from_list = await make_client(http).similar("Obscure", 5)
    assert not from_list and games[0]["name"] == "Doom"
    assert "genres = [5]" in bodies[1] and "themes = (19)" in bodies[1] and "id != 1" in bodies[1]


@respx.mock
async def test_similar_not_found():
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=token_response()))
    igdb_router(lambda e, b: [])
    async with httpx.AsyncClient() as http:
        with pytest.raises(NotFoundError):
            await make_client(http).similar("zzzz", 5)


# ---------- v0.5: rough release dates ----------

from questlog_mcp.format import _release_line  # noqa: E402
from questlog_mcp.igdb import date_precision, release_info  # noqa: E402


@pytest.mark.parametrize(
    ("human", "precision"),
    [("Feb 04, 2027", "day"), ("2027-02-04", "day"), ("Sep 2027", "month"), ("September 2027", "month"),
     ("Q3 2027", "quarter"), ("2027", "year"), ("TBD", "tbd"), ("", None), (None, None)],
)
def test_date_precision(human, precision):
    assert date_precision(human) == precision


def test_release_info_picks_first_release_and_most_precise():
    game = {"first_release_date": 100, "release_dates": [
        {"date": 100, "human": "2027"}, {"date": 100, "human": "Q3 2027"}, {"date": 200, "human": "Jan 05, 2028"}]}
    assert release_info(game) == {"precision": "quarter", "text": "Q3 2027"}
    assert release_info({"release_dates": [{"date": 1, "human": "Sep 2027"}]}) == {
        "precision": "month", "text": "September 2027"}
    assert release_info({"first_release_date": 1}) is None


def test_release_lines():
    from datetime import UTC, datetime
    now = datetime(2026, 12, 21, tzinfo=UTC)
    exact = int(datetime(2027, 2, 4, tzinfo=UTC).timestamp())
    dec31 = int(datetime(2027, 12, 31, tzinfo=UTC).timestamp())
    assert _release_line({"first_release_date": exact, "release_dates": [{"date": exact, "human": "Feb 04, 2027"}]},
                         now) == "releases 2027-02-04 (in 45 days)"
    assert _release_line({"first_release_date": dec31, "release_dates": [{"date": dec31, "human": "2027"}]},
                         now) == "releases in 2027 (no exact date yet)"
    assert _release_line({"first_release_date": dec31, "release_dates": [{"date": dec31, "human": "Q4 2027"}]},
                         now) == "releases Q4 2027 (no exact date yet)"
    assert _release_line({"release_dates": [{"human": "TBD"}]}, now) == "release date TBD"
    # no details from IGDB: the old hint still applies
    assert _release_line({"first_release_date": dec31}, now).endswith("may be a year-only placeholder")
