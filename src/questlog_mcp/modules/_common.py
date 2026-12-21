"""Helpers shared by tool modules."""

import functools
import logging
from collections.abc import Awaitable, Callable
from typing import ParamSpec

from mcp.types import ToolAnnotations

from ..errors import QuestLogError

log = logging.getLogger(__name__)

P = ParamSpec("P")

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
# Changes only your local QuestLog database; nothing is sent or bought.
LOCAL_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)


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
