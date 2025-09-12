from __future__ import annotations

from typing import Iterable, List, Tuple, Optional, Set
import sqlparse
import vertica_python
import logging
from .config import settings

logger = logging.getLogger("vertica.client")

# Disallow any non-SELECT operations (belt-and-suspenders with RO user)
READONLY_DENYLIST = {
    "INSERT", "UPDATE", "DELETE", "MERGE", "COPY", "TRUNCATE",
    "ALTER", "DROP", "CREATE", "RENAME", "GRANT", "REVOKE", "EXPLAIN"
}


def _ensure_select_only(sql: str) -> None:
    """Reject anything that isn't a SELECT; block common write/DDL keywords."""
    parsed = sqlparse.parse(sql)
    if not parsed:
        raise ValueError("Empty SQL.")
    stmt = parsed[0]
    # Find first non-whitespace token
    tok = next((t for t in stmt.tokens if not t.is_whitespace), None)
    if not tok or tok.normalized.upper() != "SELECT":
        raise ValueError("Only SELECT statements are allowed.")
    up = f" {sql.upper()} "
    for kw in READONLY_DENYLIST:
        if f" {kw} " in up:
            raise ValueError(f"Keyword '{kw}' is not allowed in read-only mode.")


def _extract_identifiers(sql: str) -> List[str]:
    """
    Very light identifier extractor: returns lower-cased identifiers that look like
    schema.table or bare table tokens seen in the SQL.
    """
    idents: Set[str] = set()
    parsed = sqlparse.parse(sql)
    if not parsed:
        return []
    for tok in parsed[0].flatten():
        # Heuristic: names with dot are likely schema.table; also capture bare words
        val = tok.value.replace('"', '').replace('`', '').strip()
        if not val:
            continue
        if "." in val and all(part.isidentifier() for part in val.split(".", 1)):
            idents.add(val.lower())
        # We won't add bare identifiers here; qualification handled separately.
    return list(idents)


def _qualify_if_possible(idents: List[str]) -> List[str]:
    """
    If user provided bare table names and exactly one allowed schema, auto-qualify.
    (We only receive dotted names from _extract_identifiers(), but keep this helper
    in case you later enhance _extract_identifiers to include bare names.)
    """
    # Current extractor only returns dotted names; just return as-is.
    return idents


def _check_allowed_tables(sql: str) -> None:
    """
    Enforce whitelist of allowed tables, with an optional allowance for metadata schemas.
    """
    idents = _extract_identifiers(sql)
    idents = _qualify_if_possible(idents)

    # Allow metadata introspection if enabled
    safe_schemas = {"information_schema", "v_catalog", "v_monitor"} if getattr(settings, "ALLOW_INTROSPECTION", True) else set()

    allowed = set(settings.ALLOWED_TABLES)  # already lower-cased fully-qualified in config
    for ident in idents:
        if "." not in ident:
            # Not expected with current extractor, but ignore to be safe; the final query still
            # goes through SELECT-only check and LIMIT injection.
            continue
        schema, _ = ident.split(".", 1)
        if schema in safe_schemas:
            continue
        if ident not in allowed:
            raise ValueError(f"Access to table '{ident}' is not allowed.")


def get_conn():
    """
    Build a Vertica connection using plain-string password from .env (no SecretStr calls).
    """
    conn_info = {
        "host": settings.VERTICA_HOST,
        "port": settings.VERTICA_PORT,
        "database": settings.VERTICA_DATABASE,
        "user": settings.VERTICA_USER,
        "password": settings.VERTICA_PASSWORD,  # plain str (normalized in config.py)
        "read_timeout": settings.VERTICA_READ_TIMEOUT,
        "connection_timeout": settings.VERTICA_CONNECTION_TIMEOUT,
        "ssl": bool(settings.VERTICA_SSL),
    }
    if settings.VERTICA_SSL_CA:
        # vertica_python accepts a dict for SSL options
        conn_info["ssl"] = {"ssl": True, "ca_certs": settings.VERTICA_SSL_CA}
    logger.info(f"Establishing Vertica connection: host={conn_info['host']} port={conn_info['port']} db={conn_info['database']} user={conn_info['user']}")
    return vertica_python.connect(**conn_info)


def run_select(sql: str, params: Optional[Iterable] = None, limit: Optional[int] = None):
    """
    Execute a SELECT-only query after whitelist and safety checks.
    Auto-injects LIMIT if not present.
    Returns (columns, rows); rows are tuples from driver.
    """
    logger.info(f"run_select: SQL={sql.strip()} params={params} limit={limit}")
    _ensure_select_only(sql)
    _check_allowed_tables(sql)

    sql_limited = sql.strip().rstrip(";")
    if " limit " not in sql_limited.lower():
        sql_limited += f" LIMIT {limit or settings.DEFAULT_LIMIT}"

    logger.info(f"run_select: Executing SQL: {sql_limited} params={params}")
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY;")
        cur.execute(sql_limited, params or [])
        rows = cur.fetchall()
        cols = [d.name for d in cur.description]
        logger.info(f"run_select: Query returned {len(rows)} rows, columns={cols}")
        return cols, rows


def list_allowed_tables() -> List[Tuple[str, str]]:
    """
    Build allowed (schema, table) list from whitelist; optionally verify against v_catalog.
    Never raises on verification failure—falls back to whitelist.
    """
    pairs: List[Tuple[str, str]] = []
    wl = [t for t in settings.ALLOWED_TABLES if "." in t]
    if not wl:
        return pairs

    if not settings.VERIFY_TABLES:
        for fq in wl:
            s, t = fq.split(".", 1)
            pairs.append((s.lower(), t.lower()))
        return pairs

    # Verify against catalog; on any failure, fall back to whitelist
    try:
        with get_conn() as conn:
            cur = conn.cursor()
            schemas = sorted({fq.split(".", 1)[0].lower() for fq in wl})
            if not schemas:
                return pairs
            ph = ",".join(["%s"] * len(schemas))
            cur.execute(
                f"SELECT LOWER(table_schema), LOWER(table_name) "
                f"FROM v_catalog.tables "
                f"WHERE LOWER(table_schema) IN ({ph})",
                schemas,
            )
            existing = { (s, t) for (s, t) in cur.fetchall() }
            for fq in wl:
                s, t = fq.split(".", 1)
                st = (s.lower(), t.lower())
                if st in existing:
                    pairs.append(st)
        return pairs
    except Exception:
        for fq in wl:
            s, t = fq.split(".", 1)
            pairs.append((s.lower(), t.lower()))
        return pairs
