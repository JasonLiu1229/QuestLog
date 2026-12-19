"""Builds the MCP server with the enabled modules."""

import logging

from mcp.server.mcpserver import MCPServer

from . import __version__
from .config import PLANNED_MODULES, Settings
from .context import AppContext
from .modules import MODULES

log = logging.getLogger(__name__)

INSTRUCTIONS = """\
QuestLog gives you live gaming data: upcoming releases, free games to claim, game lookups
and similar games. Times are UTC: convert them to the user's time zone. For free games,
give the claim link; never claim games for the user. When recommending from similar-game
lists, explain each pick with the genres, themes or keywords it shares.
"""


def build_server(settings: Settings | None = None, ctx: AppContext | None = None) -> MCPServer:
    settings = settings or Settings()
    ctx = ctx or AppContext(settings)
    enabled, ignored = settings.module_names()
    for name in ignored:
        if name in PLANNED_MODULES:
            log.warning("Module '%s' isn't in QuestLog %s yet; ignoring it.", name, __version__)
        else:
            log.warning("Unknown module '%s' in QUESTLOG_MODULES; ignoring it.", name)

    mcp = MCPServer("questlog", version=__version__, instructions=INSTRUCTIONS)
    for name in enabled:
        MODULES[name](mcp, ctx)
    return mcp
