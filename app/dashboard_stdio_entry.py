# app/dashboard_stdio_entry.py
import sys
import traceback
import logging

logger = logging.getLogger("dashboard_stdio_entry")

try:
    logger.info("Loading Dashboard MCP server...")
    from .dashboard_server import build_mcp
    logger.info("Dashboard MCP server loaded successfully")
    mcp = build_mcp()
except Exception as e:
    logger.error(f"Error loading Dashboard MCP server: {e}", exc_info=True)
    sys.exit(1)

if __name__ == "__main__":
    try:
        logger.info("Starting Dashboard MCP (stdio)…")
        mcp.run()
    except Exception as e:
        logger.error(f"Error running Dashboard MCP server: {e}", exc_info=True)
        sys.exit(1)
