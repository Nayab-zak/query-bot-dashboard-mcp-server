# app/main.py
from __future__ import annotations
from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import Response, PlainTextResponse
from .config import settings
from .vertica_server import mcp
from .api import router as api_router

# ✅ ADD THIS import
import sys

# ✅ IMPORTANT: disable Starlette’s automatic slash redirects
app = FastAPI(title="Vertica MCP Server", version="0.1.0", redirect_slashes=False)

# API routes
app.include_router(api_router)

@app.get("/routes", response_class=PlainTextResponse)
def routes():
    lines = []
    for route in app.router.routes:
        path = getattr(route, "path", str(route))
        name = getattr(route, "name", "")
        lines.append(f"{path}  {name}")
    return "\n".join(sorted(lines))

# Prometheus metrics
@app.get("/metrics")
def metrics():
    data = generate_latest()
    return Response(content=data, media_type=CONTENT_TYPE_LATEST)

# CORS: expose Mcp-Session-Id for browser-based clients
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["*"],
    expose_headers=["Mcp-Session-Id"],
)

# --- tiny ASGI wrapper to log incoming requests to the mounted MCP apps ---
class LogASGI:
    def __init__(self, inner, label: str):
        self.inner = inner
        self.label = label
    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            method = scope.get("method", "?")
            path = scope.get("path", "?")
            print(f"[{self.label}] {method} {path}", file=sys.stderr, flush=True)
        return await self.inner(scope, receive, send)

# --- helper to mount both with & without trailing slash ---
def _mount_both(base: str, asgi_app):
    base = (base or "/").strip()
    no_slash = base[:-1] if base.endswith("/") else base
    with_slash = no_slash + "/"
    app.mount(no_slash, asgi_app)
    app.mount(with_slash, asgi_app)

# Wrap MCP apps with our logger
stream_http = LogASGI(mcp.streamable_http_app(), "MCP-HTTP")
sse_http = LogASGI(mcp.sse_app(), "MCP-SSE")

# ✅ Mount BOTH variants so either URL works
_mount_both(settings.STREAMABLE_HTTP_PATH, stream_http)  # e.g., /mcp and /mcp/
_mount_both(settings.SSE_PATH, sse_http)                 # e.g., /sse and /sse/
