"""Tool modules. Each module has register(mcp, ctx) and only adds its tools when enabled."""

from collections.abc import Callable

from mcp.server.mcpserver import MCPServer

from ..context import AppContext
from . import backlog, core, library, steam, taste

Register = Callable[[MCPServer, AppContext], None]

MODULES: dict[str, Register] = {
    "core": core.register,
    "library": library.register,
    "taste": taste.register,
    "backlog": backlog.register,
    "steam": steam.register,
}
