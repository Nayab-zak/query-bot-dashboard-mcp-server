from __future__ import annotations

from typing import List, Optional, Union
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field
import os, ast, json, logging, sys

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"


def _parse_list_like(value: Union[str, List[str]]) -> List[str]:
    """Accept JSON arrays, Python-lists, or CSV strings; normalize to list[str]."""
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]

    if not isinstance(value, str):
        return []

    s = value.strip()
    if not s:
        return []

    try:  # JSON array
        v = json.loads(s)
        if isinstance(v, list):
            return [str(x).strip() for x in v if str(x).strip()]
    except Exception:
        pass

    try:  # Python list literal
        v = ast.literal_eval(s)
        if isinstance(v, list):
            return [str(x).strip() for x in v if str(x).strip()]
    except Exception:
        pass

    return [x.strip() for x in s.split(",") if x.strip()]


class Settings(BaseSettings):
    # ---------- Vertica connection (all from .env) ----------
    VERTICA_HOST: str = "localhost"
    VERTICA_PORT: int = 5433
    VERTICA_DATABASE: str = "db"
    VERTICA_USER: str = "readonly"
    VERTICA_PASSWORD: str = ""   # plain string, always provided via .env

    VERTICA_SSL: bool = True
    VERTICA_SSL_CA: Optional[str] = None
    VERTICA_READ_TIMEOUT: int = 600
    VERTICA_CONNECTION_TIMEOUT: int = 10

    # ---------- Whitelist ----------
    ALLOWED_SCHEMAS: Union[str, List[str]] = Field(default_factory=list)
    ALLOWED_TABLES: Union[str, List[str]] = Field(default_factory=list)
    DEFAULT_LIMIT: int = 5000
    VERIFY_TABLES: bool = False
    ALLOW_INTROSPECTION: bool = True


    # ---------- HTTP ----------
    HOST: str = "0.0.0.0"
    PORT: int = 8080
    STREAMABLE_HTTP_PATH: str = "/mcp"
    SSE_PATH: str = "/sse"

    # ---------- Orchestrator ----------
    DASHBOARD_WEBHOOK_URL: Optional[str] = None
    INSIGHTS_BASE_URL: Optional[str] = None
    DASHBOARD_WEBHOOK_TOKEN: Optional[str] = None
    OUTBOX_DIR: str = "./outbox"

    # ---------- Misc ----------
    MCP_SERVER_NAME: str = "VerticaMCP"
    LOG_LEVEL: str = "INFO"
    STARTUP_LOG: bool = False

    model_config = SettingsConfigDict(
        env_file=str(ENV_PATH),
        env_file_encoding="utf-8",
        case_sensitive=False,
    )


try:
    settings = Settings()
except Exception as e:
    print(f"[config] Error loading settings: {e}", file=sys.stderr)
    import traceback
    traceback.print_exc(file=sys.stderr)
    raise

# Normalize whitelist inputs
settings.ALLOWED_SCHEMAS = [s.strip() for s in _parse_list_like(settings.ALLOWED_SCHEMAS)]
_raw_tables = [t.strip() for t in _parse_list_like(settings.ALLOWED_TABLES)]

_norm_tables: List[str] = []
for t in _raw_tables:
    t_clean = t.replace('"', "").replace("`", "").strip()
    if "." in t_clean:
        schema, table = t_clean.split(".", 1)
        _norm_tables.append(f"{schema.lower()}.{table.lower()}")
    elif len(settings.ALLOWED_SCHEMAS) == 1:
        _norm_tables.append(f"{settings.ALLOWED_SCHEMAS[0].lower()}.{t_clean.lower()}")
    else:
        _norm_tables.append(t_clean.lower())
settings.ALLOWED_TABLES = _norm_tables

# Ensure OUTBOX exists
try:
    outbox_abs = (Path(settings.OUTBOX_DIR)
                  if os.path.isabs(settings.OUTBOX_DIR)
                  else (BASE_DIR / settings.OUTBOX_DIR))
    outbox_abs.mkdir(parents=True, exist_ok=True)
except Exception as e:
    print(f"[config] warning: could not create OUTBOX_DIR: {e}", file=sys.stderr)

# Logging
import logging.handlers
LOGS_DIR = BASE_DIR / "logs"
LOGS_DIR.mkdir(exist_ok=True)

# Determine log file name based on server type
import sys
if "dashboard" in sys.argv[0] or "dashboard" in os.environ.get("MCP_SERVER_NAME", "").lower():
    log_file = LOGS_DIR / "dashboard_mcp.log"
else:
    log_file = LOGS_DIR / "vertica_mcp.log"

handlers = [logging.StreamHandler(sys.stderr)]
try:
    handlers.append(logging.handlers.RotatingFileHandler(log_file, maxBytes=5_000_000, backupCount=3))
except Exception as e:
    print(f"[config] warning: could not create log file: {e}", file=sys.stderr)

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    handlers=handlers,
    format='%(asctime)s %(levelname)s %(name)s %(message)s'
)

# Optional startup log
if str(settings.STARTUP_LOG).lower() in ("1", "true", "yes", "on"):
    print("[config] using .env at:", ENV_PATH, file=sys.stderr)
    print("[config] schemas:", settings.ALLOWED_SCHEMAS, file=sys.stderr)
    print("[config] tables (first 5):", settings.ALLOWED_TABLES[:5], "...", len(settings.ALLOWED_TABLES), file=sys.stderr)
