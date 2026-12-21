import asyncio

import httpx
import pytest
import respx

from questlog_mcp import credentials
from questlog_mcp.cache import TTLCache
from questlog_mcp.config import Settings
from questlog_mcp.errors import UpstreamError, UpstreamStatusError
from questlog_mcp.http import request_json


# ---------- config ----------

def test_core_always_enabled_and_unknown_ignored():
    s = Settings(_env_file=None, questlog_modules="steam, Core ,bogus,steam,library")
    assert s.module_names() == (["core", "library"], ["steam", "bogus"])


def test_default_modules():
    assert Settings(_env_file=None).module_names() == (["core", "library", "taste"], [])


def test_library_can_be_turned_off():
    assert Settings(_env_file=None, questlog_modules="core").module_names() == (["core"], [])


def test_country_and_currency():
    s = Settings(_env_file=None, questlog_country="be")
    assert (s.country, s.currency, s.epic_feed_country) == ("BE", "EUR", "BE")
    assert Settings(_env_file=None, questlog_country="US", epic_country="nl").epic_feed_country == "NL"
    assert Settings(_env_file=None, questlog_country="ZZ").currency is None


# ---------- credentials ----------

def test_keyring_wins_over_env(no_real_keyring):
    no_real_keyring["twitch_client_id"] = "from-keyring"
    s = Settings(_env_file=None, twitch_client_id="from-env")
    assert credentials.get_secret("twitch_client_id", s) == ("from-keyring", "keyring")


def test_env_fallback_and_missing():
    s = Settings(_env_file=None, twitch_client_secret=" s3cret ")
    assert credentials.get_secret("twitch_client_secret", s) == ("s3cret", ".env/environment")
    assert credentials.get_secret("twitch_client_id", s) == (None, "missing")


def test_broken_keyring_falls_back(monkeypatch):
    def boom(*a):
        raise RuntimeError("no backend")

    monkeypatch.setattr(credentials.keyring, "get_password", boom)
    s = Settings(_env_file=None, twitch_client_id="env-id")
    assert credentials.get_secret("twitch_client_id", s) == ("env-id", ".env/environment")


def test_mask_never_shows_whole_secret():
    assert credentials.mask("abcdefghijklmnop") == "abcd...op (16 chars)"
    assert credentials.mask("abc") == "***"
    assert credentials.mask(None) == "(not set)"


# ---------- cache ----------

async def test_cache_expires():
    now = [0.0]
    cache = TTLCache(clock=lambda: now[0])
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        return calls

    assert await cache.get_or_set("k", 10, factory) == 1
    assert await cache.get_or_set("k", 10, factory) == 1
    now[0] = 11
    assert await cache.get_or_set("k", 10, factory) == 2


async def test_cache_dedupes_concurrent_calls():
    cache = TTLCache()
    calls = 0

    async def slow():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return "v"

    results = await asyncio.gather(*(cache.get_or_set("k", 60, slow) for _ in range(5)))
    assert results == ["v"] * 5 and calls == 1


async def test_cache_does_not_store_errors():
    cache = TTLCache()

    async def fail():
        raise ValueError("x")

    with pytest.raises(ValueError):
        await cache.get_or_set("k", 60, fail)

    async def ok():
        return 1

    assert await cache.get_or_set("k", 60, ok) == 1


def test_cache_size_cap():
    cache = TTLCache(max_entries=2)
    for k in "abc":
        cache.set(k, k, 60)
    assert cache.get("a") != "a" and cache.get("c") == "c"


# ---------- http ----------

@respx.mock
async def test_retries_then_succeeds():
    route = respx.get("https://x.test/").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={"ok": True})]
    )
    async with httpx.AsyncClient() as c:
        assert await request_json(c, "GET", "https://x.test/", source="X", backoff=0) == {"ok": True}
    assert route.call_count == 2


@respx.mock
async def test_http_error_is_readable():
    respx.get("https://x.test/").mock(return_value=httpx.Response(404, text="nope"))
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamStatusError) as err:
            await request_json(c, "GET", "https://x.test/", source="X", backoff=0)
    assert err.value.status == 404 and "X: HTTP 404 (nope)" in str(err.value)


@respx.mock
async def test_connection_error_after_retries():
    route = respx.get("https://x.test/").mock(side_effect=httpx.ConnectError("down"))
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamError, match="couldn't connect"):
            await request_json(c, "GET", "https://x.test/", source="X", backoff=0)
    assert route.call_count == 3


@respx.mock
async def test_rate_limit_message():
    respx.get("https://x.test/").mock(return_value=httpx.Response(429))
    async with httpx.AsyncClient() as c:
        with pytest.raises(UpstreamStatusError, match="rate limited"):
            await request_json(c, "GET", "https://x.test/", source="X", backoff=0, retries=0)
