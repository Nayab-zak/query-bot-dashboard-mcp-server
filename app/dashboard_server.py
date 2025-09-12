# app/dashboard_server.py
from __future__ import annotations

import sys
import logging
from mcp.server.fastmcp import FastMCP
from .config import settings

try:
    from .dashboard_tools import register_dashboard_tools
except Exception as e:
    logging.error(f"Error importing dashboard tools: {e}", exc_info=True)
    raise

def build_mcp() -> FastMCP:
    server_name = getattr(settings, "MCP_DASHBOARD_SERVER_NAME", None) or f"{settings.MCP_SERVER_NAME}-dashboard"
    logger = logging.getLogger("dashboard_server")
    logger.info(f"Creating Dashboard MCP instance '{server_name}'...")
    mcp = FastMCP(server_name)

    logger.info("Registering dashboard tools...")
    register_dashboard_tools(mcp)
    logger.info("Dashboard tools registered successfully")
    return mcp

def main():
    mcp = build_mcp()
    logger = logging.getLogger("dashboard_server")
    logger.info("Starting Dashboard MCP (stdio)…")
    mcp.run()

if __name__ == "__main__":
    main()
