from datetime import UTC, datetime

import pytest

from questlog_mcp import credentials
from questlog_mcp.cache import TTLCache
from questlog_mcp.config import Settings
from questlog_mcp.context import AppContext
from questlog_mcp.igdb import IGDBClient, RateLimiter

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_real_keyring(monkeypatch):
    """Never touch the real OS keyring in tests."""
    store: dict[str, str] = {}
    monkeypatch.setattr(credentials.keyring, "get_password", lambda svc, name: store.get(name))
    monkeypatch.setattr(credentials.keyring, "set_password", lambda svc, name, v: store.__setitem__(name, v))
    return store


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        twitch_client_id="cid",
        twitch_client_secret="secret",
        questlog_country="be",
        questlog_db_path=tmp_path / "questlog.db",
    )


@pytest.fixture
async def ctx(settings):
    context = AppContext(settings, TTLCache(), clock=lambda: NOW)
    context._igdb = IGDBClient(
        context.http, "cid", "secret", context.cache, limiter=RateLimiter(per_second=10_000)
    )
    yield context
    await context.aclose()


def token_response():
    return {"access_token": "tok", "expires_in": 5_000_000, "token_type": "bearer"}
