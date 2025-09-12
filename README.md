# Query Bot Dashboard MCP Server

This project integrates a dashboard visual insights generator with a Model Context Protocol (MCP) server. It provides an API to call external webhooks and return dashboard/report URLs based on natural language queries.

## Main Features
- Visual insights via external webhook
- Configurable via environment variables
- Pydantic models for input/output

## Example Usage (Claude Dual Server)

The recommended way to run with Claude is to use the dual server configuration:

```
See example_usage/example_config_dual_servers.json
```

This file configures two MCP servers:
- `vertica-mcp`: for Vertica database queries
- `dashboard-mcp`: for dashboard/visual insights

Each server is started with its own entry point and environment. Adjust the paths as needed for your environment.

## Quick Start
1. Install dependencies: `pip install -r requirements.txt`
2. Configure environment variables in `.env` or via `app/config.py`
3. Run the server: `python app/main.py`

## Files
- `app/dashboard_tools.py`: Main logic for dashboard visual insights
- `app/config.py`: Configuration management

# Vertica MCP Server (Read-Only)

Production-friendly MCP server that exposes Vertica (read-only) to Claude Desktop and other MCP clients.
It supports **Streamable HTTP** (recommended), **SSE** (legacy), and also a small REST API.

## Why this stack?
- Uses the **official Python MCP SDK** (`mcp`) and its `FastMCP` server.
- Streamable HTTP is **superseding SSE** for production deployments (better scaling; session resumability).
- Works cross‑platform (Linux now, Windows later), container-friendly, and keeps creds in `.env`.

## Quick start

### 1) Install with `uv` (fastest) or pip
```bash
# using uv (recommended by the MCP SDK)
uv sync
# or
pip install -e .
```

### 2) Configure
Copy `.env.example` to `.env` and fill in your Vertica creds and allowed schemas/tables.
Use a **read-only database user** with `USAGE` on the schema and `SELECT` on the tables you want.
(See Vertica docs linked below.)

### 3) Run
```bash
uv run uvicorn app.main:app --host 0.0.0.0 --port 8080
# or with pip
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

- MCP Streamable HTTP endpoint: `http://localhost:8080/mcp`
- MCP SSE endpoint (legacy): `http://localhost:8080/sse`
- REST: `POST /api/submit_query`, `POST /api/sql`, `GET /healthz`, `GET /metrics`

### 4) Connect Claude Desktop

**Local** (stdio) or **Remote** (HTTP) both work.

- Remote (HTTP): In Claude web app, add a **Custom Connector** pointing to `http(s)://YOUR_HOST:8080/mcp`.
- Local (stdio): You can also run the server via `mcp run` from this repo and point Claude Desktop config to it.

See the docs linked below for the exact steps and screenshots.

## Tools the server exposes

- `list_allowed`: list the schemas/tables Claude is allowed to use
- `sql_query`: run a **SELECT-only** query against allowed tables (auto-applies LIMIT)
- `submit_query`: forward JSON `{ "query": "..." }` to your orchestrator/webhook and return its JSON (e.g. dashboard URL)

The server also exposes a REST API so non‑MCP callers can hit the same functionality.

## Security / Read‑Only
- Enforce a **read‑only DB user** (USAGE on schema + SELECT on whitelisted tables).
- Each session is set to `READ ONLY` transaction mode and we block DML/DDL keywords defensively.
- The server only advertises allowed schemas/tables to reduce context size for the LLM.

## Docker (optional)
```bash
docker build -t vertica-mcp-server:0.1 .
docker run --env-file .env -p 8080:8080 vertica-mcp-server:0.1
```

## References
- MCP overview & SDKs: https://modelcontextprotocol.io/docs/sdk
- Python SDK docs & Streamable HTTP guidance: https://github.com/modelcontextprotocol/python-sdk
- Claude Desktop + MCP (local): https://modelcontextprotocol.io/quickstart/user
- Remote MCP connectors in Claude: https://modelcontextprotocol.io/docs/tutorials/use-remote-mcp-server
- Vertica GRANTs (schema/table): https://docs.vertica.com/latest/en/admin/db-users-and-privileges/db-privileges/granting-and-revoking-privileges/
- Set session read‑only: https://docs.vertica.com/latest/en/sql-reference/statements/begin/
