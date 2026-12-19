"""Tool modules. Each module has register(mcp, ctx) and only adds its tools when enabled."""

from collections.abc import Callable

from mcp.server.mcpserver import MCPServer

from ..context import AppContext
from . import core

Register = Callable[[MCPServer, AppContext], None]

MODULES: dict[str, Register] = {
    "core": core.register,
}
