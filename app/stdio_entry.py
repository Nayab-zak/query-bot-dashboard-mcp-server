import sys
import logging

logger = logging.getLogger("vertica_stdio_entry")

try:
    logger.info("Loading MCP server...")
    from .vertica_server import mcp
    logger.info("MCP server loaded successfully")
except Exception as e:
    logger.error(f"Error loading MCP server: {e}", exc_info=True)
    sys.exit(1)

if __name__ == "__main__":
    try:
        logger.info("Starting Vertica MCP (stdio)…")
        mcp.run()
    except Exception as e:
        logger.error(f"Error running MCP server: {e}", exc_info=True)
        sys.exit(1)
