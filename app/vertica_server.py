from __future__ import annotations

import sys
import logging
from mcp.server.fastmcp import FastMCP
from .config import settings

logger = logging.getLogger("vertica_server")

try:
    from .vertica_tools import register_vertica_tools
except Exception as e:
    logger.error(f"Error importing vertica tools: {e}", exc_info=True)
    raise

# Single MCP instance for Claude/clients
logger.info("Creating MCP instance...")
mcp = FastMCP(settings.MCP_SERVER_NAME)

# Register all Vertica tools onto this MCP instance
logger.info("Registering Vertica tools...")
try:
    register_vertica_tools(mcp)
    logger.info("Vertica tools registered successfully")
except Exception as e:
    logger.error(f"Error registering Vertica tools: {e}", exc_info=True)
    raise

# Optional: stdio entry point if you want to run this module directly
if __name__ == "__main__":
    logger.info("Starting Vertica MCP (stdio)…")
    mcp.run()
