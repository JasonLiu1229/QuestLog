"""Error types. Their messages are shown to Claude, so keep them readable."""

from mcp.server.mcpserver.exceptions import ToolError


class QuestLogError(ToolError):
    """Base class for errors that should reach Claude as a readable message."""


class ConfigError(QuestLogError):
    """Missing or rejected credentials or settings."""


class NotFoundError(QuestLogError):
    """Nothing matched what the user asked for."""


class UpstreamError(QuestLogError):
    """A data source failed or returned something unexpected."""

    def __init__(self, source: str, message: str) -> None:
        super().__init__(f"{source}: {message}")
        self.source = source


class UpstreamStatusError(UpstreamError):
    """A data source answered with an HTTP error status."""

    def __init__(self, source: str, status: int, body: str) -> None:
        snippet = " ".join(body.split())[:200]
        message = f"HTTP {status}" + (f" ({snippet})" if snippet else "")
        if status == 429:
            message = "rate limited; try again in a minute"
        super().__init__(source, message)
        self.status = status
        self.body = snippet
