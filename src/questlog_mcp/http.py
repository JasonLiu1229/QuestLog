"""Shared HTTP helpers: one client, retries, readable errors."""

import asyncio
import logging
from typing import Any

import httpx

from . import __version__
from .errors import UpstreamError, UpstreamStatusError

log = logging.getLogger(__name__)

USER_AGENT = f"questlog-mcp/{__version__} (personal MCP server)"
RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_RETRY_WAIT = 5.0


def make_client(timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=timeout,
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    )


def _retry_after(resp: httpx.Response, default: float) -> float:
    try:
        return min(float(resp.headers.get("Retry-After", default)), MAX_RETRY_WAIT)
    except ValueError:
        return default


async def request_json(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    source: str,
    retries: int = 2,
    backoff: float = 0.5,
    **kwargs: Any,
) -> Any:
    """Send a request and return parsed JSON.

    Retries timeouts, connection errors, 429 and 5xx. Raises UpstreamStatusError
    for other HTTP errors and UpstreamError when the source can't be reached.
    """
    delay = backoff
    problem = "unknown error"
    for attempt in range(retries + 1):
        try:
            resp = await client.request(method, url, **kwargs)
        except httpx.TimeoutException:
            problem = "timed out"
        except httpx.TransportError as exc:
            problem = f"couldn't connect ({type(exc).__name__})"
        else:
            if resp.status_code in RETRY_STATUS and attempt < retries:
                wait = _retry_after(resp, delay)
                log.info("%s returned %s, retrying in %.1fs", source, resp.status_code, wait)
                await asyncio.sleep(wait)
                delay *= 2
                continue
            if resp.status_code >= 400:
                raise UpstreamStatusError(source, resp.status_code, resp.text)
            try:
                return resp.json()
            except ValueError as exc:
                raise UpstreamError(source, "returned a response that isn't JSON") from exc

        if attempt < retries:
            await asyncio.sleep(delay)
            delay *= 2
    raise UpstreamError(source, problem)
