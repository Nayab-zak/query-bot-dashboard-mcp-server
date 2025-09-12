# app/vertica_tools.py
from __future__ import annotations

from typing import List, Dict, Any, Optional, Iterable
from pydantic import BaseModel, Field, field_validator

from .config import settings
from .vertica_client import run_select, list_allowed_tables


# ---------------------------
# Utility guards & helpers
# ---------------------------

def _fq(schema: str, table: str) -> str:
    return f"{schema.strip().lower()}.{table.strip().lower()}"

def _assert_allowed_table(schema: str, table: str) -> str:
    """Ensure the requested table is in the allowed whitelist (or raise)."""
    fq = _fq(schema, table)
    allowed = set(settings.ALLOWED_TABLES)
    if fq not in allowed:
        raise ValueError(f"Access to table '{fq}' is not allowed.")
    return fq

def _coerce_limit(n: Optional[int], default: int = 5, max_n: int = 10_000) -> int:
    if n is None:
        return default
    try:
        val = int(n)
    except Exception:
        return default
    if val <= 0:
        return default
    return min(val, max_n)

def _safe_ident(s: str) -> str:
    return str(s).replace('"', "").replace("`", "").strip().lower()

def _build_filters(filters: Optional[List["KVFilter"]], args: List[Any]) -> str:
    if not filters:
        return ""
    clauses = []
    for f in filters:
        col = _safe_ident(f.column)
        op = f.op.strip().lower()
        if op in ("=", "!=", "<", "<=", ">", ">="):
            clauses.append(f"{col} {op} %s")
            args.append(f.value)
        elif op in ("ilike", "like"):
            v = f.value
            v = v if isinstance(v, str) and ("%" in v or "_" in v) else f"%{v}%"
            clauses.append(f"{col} {op} %s")
            args.append(v)
        elif op == "in":
            vals = f.value if isinstance(f.value, (list, tuple)) else [f.value]
            placeholders = ",".join(["%s"] * len(vals))
            clauses.append(f"{col} IN ({placeholders})")
            args.extend(vals)
        else:
            raise ValueError(f"Unsupported op: {f.op}")
    return " WHERE " + " AND ".join(clauses)


# ---------------------------
# IO models (shared)
# ---------------------------

class VisualInsightsOut(BaseModel):
    status: str
    dashboard_url: Optional[str] = None
    detail: Optional[str] = None

class SQLResult(BaseModel):
    columns: List[str]
    rows: List[List[Any]]

class AllowedOut(BaseModel):
    schemas: Dict[str, List[str]]

class ListTablesIn(BaseModel):
    schema: str
    @field_validator("schema", mode="before")
    @classmethod
    def _lower(cls, v: str) -> str:
        return str(v).strip().lower()

class DescribeTableIn(BaseModel):
    schema: str
    table: str
    @field_validator("schema", "table", mode="before")
    @classmethod
    def _lower2(cls, v: str) -> str:
        return str(v).strip().lower()

class SampleRowsIn(DescribeTableIn):
    limit: Optional[int] = Field(default=5, ge=1, le=10_000)

class RowCountIn(DescribeTableIn):
    pass

class TopValuesIn(DescribeTableIn):
    column: str
    limit: Optional[int] = Field(default=10, ge=1, le=1000)
    @field_validator("column", mode="before")
    @classmethod
    def _lower3(cls, v: str) -> str:
        return str(v).strip().lower()

class FindTablesIn(BaseModel):
    pattern: str
    schema: Optional[str] = None
    @field_validator("pattern", mode="before")
    @classmethod
    def _clean(cls, v: str) -> str:
        return str(v).strip()
    @field_validator("schema", mode="before")
    @classmethod
    def _lower4(cls, v: Optional[str]) -> Optional[str]:
        return str(v).strip().lower() if v else None

class FindColumnsIn(BaseModel):
    pattern: str
    schema: Optional[str] = None
    @field_validator("pattern", mode="before")
    @classmethod
    def _clean2(cls, v: str) -> str:
        return str(v).strip()
    @field_validator("schema", mode="before")
    @classmethod
    def _lower5(cls, v: Optional[str]) -> Optional[str]:
        return str(v).strip().lower() if v else None

class KVFilter(BaseModel):
    column: str
    op: str = Field(description="One of: =, !=, >, >=, <, <=, ilike, like, in")
    value: Any
    @field_validator("column", mode="before")
    @classmethod
    def _lc(cls, v): 
        return str(v).strip().lower()

class SelectIn(BaseModel):
    schema: str
    table: str
    columns: Optional[List[str]] = None
    filters: Optional[List[KVFilter]] = None
    order_by: Optional[List[str]] = None
    limit: Optional[int] = Field(default=50, ge=1, le=10_000)
    @field_validator("schema", "table", mode="before")
    @classmethod
    def _lc2(cls, v):
        return str(v).strip().lower()

class AggregateMetric(BaseModel):
    expr: str  # e.g., "COUNT(*) AS cnt", "SUM(teu) AS teu_sum"

class AggregateIn(BaseModel):
    schema: str
    table: str
    group_by: List[str]
    metrics: List[AggregateMetric]
    filters: Optional[List[KVFilter]] = None
    having: Optional[List[KVFilter]] = None
    order_by: Optional[List[str]] = None
    limit: Optional[int] = Field(default=200, ge=1, le=10_000)
    @field_validator("schema", "table", mode="before")
    @classmethod
    def _lc3(cls, v):
        return str(v).strip().lower()

class FindValueIn(BaseModel):
    value: str | int | float
    like: bool = False
    schemas: Optional[List[str]] = None
    tables: Optional[List[str]] = None
    columns: Optional[List[str]] = None
    limit_per_table: int = Field(default=5, ge=1, le=500)


# ---------------------------
# Visual Insights (new)
# ---------------------------

class FallbackItem(BaseModel):
    kpi: str = Field(description="Short identifier for the KPI, e.g. teu_by_line_12m")
    sql: str = Field(description="SELECT-only SQL; must reference whitelisted tables")

class VisualInsightsIn(BaseModel):
    query: str = Field(description="NL ask, e.g. 'Show TEUs for CMA in 2024'")
    fallback: Optional[List[FallbackItem]] = Field(
        default=None,
        description="Optional KPI+SQL list to run locally if external app errors"
    )

class VisualInsightsOut(BaseModel):
    status: str
    dashboard_url: Optional[str] = None
    detail: Optional[str] = None

def _write_fallback_html_report(correlation_id: str, items: List[FallbackItem]) -> str:
    """
    Execute each fallback SQL via run_select() and emit a minimal HTML report.
    Returns absolute file path.
    """
    import os, time, html

    os.makedirs(settings.OUTBOX_DIR, exist_ok=True)
    ts = int(time.time())
    fname = f"visual_{ts}_{correlation_id}.html"
    outpath = os.path.abspath(os.path.join(settings.OUTBOX_DIR, fname))

    blocks: List[str] = []
    for item in items:
        title = html.escape(item.kpi)
        try:
            cols, rows = run_select(item.sql)
            thead = "".join(f"<th>{html.escape(str(c))}</th>" for c in cols)
            trs = []
            for r in rows:
                tds = "".join(f"<td>{html.escape(str(x))}</td>" for x in r)
                trs.append(f"<tr>{tds}</tr>")
            tbody = "\n".join(trs) or "<tr><td colspan='99'><i>No rows</i></td></tr>"
            blocks.append(
                f"<section><h2>{title}</h2>"
                f"<table border='1' cellspacing='0' cellpadding='4'>"
                f"<thead><tr>{thead}</tr></thead>"
                f"<tbody>{tbody}</tbody>"
                f"</table></section>"
            )
        except Exception as e:
            blocks.append(
                f"<section><h2>{title}</h2>"
                f"<p style='color:#b00'><b>Error running SQL:</b> {html.escape(str(e))}</p>"
                f"<pre>{html.escape(item.sql)}</pre></section>"
            )

    html_doc = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<title>Visual Insights (Fallback)</title>"
        "<style>body{font-family:system-ui,Segoe UI,Arial;margin:24px;max-width:1200px}"
        "h1{margin-top:0} section{margin:20px 0} table{border-collapse:collapse}</style>"
        "</head><body>"
        f"<h1>Visual Insights (Fallback)</h1>"
        f"<p><b>Correlation ID:</b> {html.escape(correlation_id)}</p>"
        + "\n".join(blocks) +
        "</body></html>"
    )
    with open(outpath, "w", encoding="utf-8") as f:
        f.write(html_doc)
    return outpath


# ---------------------------
# Tool registration
# ---------------------------

def register_vertica_tools(mcp):
    """
    Attach a suite of read-only, Vertica-aware tools to an MCP instance.
    All SQL executes through run_select(), which enforces:
      - SELECT-only
      - whitelist enforcement (plus optional v_catalog/v_monitor introspection)
      - LIMIT injection/capping (implemented in vertica_client.run_select)
    """

    # ---- Visibility / discovery ----

    @mcp.tool()
    def list_allowed() -> AllowedOut:
        pairs = list_allowed_tables()
        out: Dict[str, List[str]] = {}
        for schema, name in pairs:
            out.setdefault(schema, []).append(name)
        return AllowedOut(schemas=out)

    @mcp.tool()
    def list_schemas() -> Dict[str, List[str]]:
        sql = """
        SELECT schema_name
        FROM v_catalog.schemata
        WHERE is_system_schema = false
        ORDER BY schema_name
        """
        cols, rows = run_select(sql)
        return {"schemas": [r[0] for r in rows]}

    @mcp.tool()
    def list_tables(payload: ListTablesIn) -> Dict[str, List[str]]:
        sql = """
        SELECT table_name
        FROM v_catalog.tables
        WHERE table_schema = %s
        ORDER BY table_name
        """
        cols, rows = run_select(sql, [payload.schema])
        return {"schema": payload.schema, "tables": [r[0] for r in rows]}

    @mcp.tool()
    def describe_table(payload: DescribeTableIn) -> SQLResult:
        sql = """
        SELECT column_name, data_type, is_nullable, ordinal_position
        FROM v_catalog.columns
        WHERE table_schema = %s AND table_name = %s
        ORDER BY ordinal_position
        """
        cols, rows = run_select(sql, [payload.schema, payload.table])
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    @mcp.tool()
    def find_tables(payload: FindTablesIn) -> Dict[str, Any]:
        like = payload.pattern
        if "%" not in like:
            like = f"%{like}%"

        params: List[Any] = []
        if payload.schema:
            sql = """
            SELECT table_schema, table_name
            FROM v_catalog.tables
            WHERE table_schema = %s AND table_name ILIKE %s
            ORDER BY table_schema, table_name
            """
            params = [payload.schema, like]
        else:
            allowed = [s.lower() for s in settings.ALLOWED_SCHEMAS] or None
            if allowed:
                placeholders = ",".join(["%s"] * len(allowed))
                sql = f"""
                SELECT table_schema, table_name
                FROM v_catalog.tables
                WHERE table_schema IN ({placeholders}) AND table_name ILIKE %s
                ORDER BY table_schema, table_name
                """
                params = [*allowed, like]
            else:
                sql = """
                SELECT t.table_schema, t.table_name
                FROM v_catalog.tables t
                JOIN v_catalog.schemata s
                  ON s.schema_name = t.table_schema
                WHERE s.is_system_schema = false
                  AND t.table_name ILIKE %s
                ORDER BY t.table_schema, t.table_name
                """
                params = [like]

        cols, rows = run_select(sql, params)
        return {"matches": [{"schema": r[0], "table": r[1]} for r in rows]}

    @mcp.tool()
    def find_columns(payload: FindColumnsIn) -> Dict[str, Any]:
        like = payload.pattern
        if "%" not in like:
            like = f"%{like}%"

        params: List[Any] = []
        if payload.schema:
            sql = """
            SELECT table_schema, table_name, column_name, data_type
            FROM v_catalog.columns
            WHERE table_schema = %s AND column_name ILIKE %s
            ORDER BY table_schema, table_name, ordinal_position
            """
            params = [payload.schema, like]
        else:
            allowed = [s.lower() for s in settings.ALLOWED_SCHEMAS] or None
            if allowed:
                placeholders = ",".join(["%s"] * len(allowed))
                sql = f"""
                SELECT table_schema, table_name, column_name, data_type
                FROM v_catalog.columns
                WHERE table_schema IN ({placeholders}) AND column_name ILIKE %s
                ORDER BY table_schema, table_name, ordinal_position
                """
                params = [*allowed, like]
            else:
                sql = """
                SELECT c.table_schema, c.table_name, c.column_name, c.data_type
                FROM v_catalog.columns c
                JOIN v_catalog.schemata s
                  ON s.schema_name = c.table_schema
                WHERE s.is_system_schema = false
                  AND c.column_name ILIKE %s
                ORDER BY c.table_schema, c.table_name, c.ordinal_position
                """
                params = [like]

        cols, rows = run_select(sql, params)
        return {
            "matches": [
                {"schema": r[0], "table": r[1], "column": r[2], "type": r[3]}
                for r in rows
            ]
        }

    # ---- Data peeks ----

    @mcp.tool()
    def row_count(payload: RowCountIn) -> SQLResult:
        fq = _assert_allowed_table(payload.schema, payload.table)
        sql = f"SELECT COUNT(*) AS cnt FROM {fq}"
        cols, rows = run_select(sql)
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    @mcp.tool()
    def sample_rows(payload: SampleRowsIn) -> SQLResult:
        fq = _assert_allowed_table(payload.schema, payload.table)
        n = _coerce_limit(payload.limit, default=5, max_n=1000)
        sql = f"SELECT * FROM {fq} LIMIT {n}"
        cols, rows = run_select(sql)
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    @mcp.tool()
    def top_values(payload: TopValuesIn) -> SQLResult:
        fq = _assert_allowed_table(payload.schema, payload.table)
        n = _coerce_limit(payload.limit, default=10, max_n=1000)
        col = _safe_ident(payload.column)
        sql = f"""
        SELECT {col} AS value, COUNT(*) AS freq
        FROM {fq}
        GROUP BY {col}
        ORDER BY freq DESC
        LIMIT {n}
        """
        cols, rows = run_select(sql)
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    # ---- Generic structured queries ----

    @mcp.tool()
    def select_rows(payload: SelectIn) -> SQLResult:
        fq = _assert_allowed_table(payload.schema, payload.table)
        cols = "*"
        if payload.columns:
            cols = ", ".join(_safe_ident(c) for c in payload.columns)
        args: List[Any] = []
        where = _build_filters(payload.filters, args)
        order = ""
        if payload.order_by:
            order = " ORDER BY " + ", ".join(o.strip() for o in payload.order_by)
        n = _coerce_limit(payload.limit, default=50, max_n=10_000)
        sql = f"SELECT {cols} FROM {fq}{where}{order} LIMIT {n}"
        c, r = run_select(sql, args)
        return SQLResult(columns=c, rows=[list(x) for x in r])

    @mcp.tool()
    def aggregate_rows(payload: AggregateIn) -> SQLResult:
        fq = _assert_allowed_table(payload.schema, payload.table)
        gb = ", ".join(_safe_ident(c) for c in payload.group_by)
        mets = ", ".join(m.expr for m in payload.metrics)
        args: List[Any] = []
        where = _build_filters(payload.filters, args)
        having = _build_filters(payload.having, args).replace(" WHERE ", " HAVING ")
        order = ""
        if payload.order_by:
            order = " ORDER BY " + ", ".join(payload.order_by)
        n = _coerce_limit(payload.limit, default=200, max_n=10_000)
        sql = f"SELECT {gb}, {mets} FROM {fq}{where} GROUP BY {gb}{having}{order} LIMIT {n}"
        c, r = run_select(sql, args)
        return SQLResult(columns=c, rows=[list(x) for x in r])

    @mcp.tool()
    def find_value(payload: FindValueIn) -> Dict[str, Any]:
        """
        Search for a scalar value across allowed tables/columns via v_catalog.columns heuristics.
        """
        allowed_pairs = list_allowed_tables()  # (schema, table)
        allowed_set = {(s, t) for (s, t) in allowed_pairs}

        schemas = set(_safe_ident(s) for s in (payload.schemas or settings.ALLOWED_SCHEMAS) or [])
        if not schemas:
            schemas = set(s for (s, _) in allowed_pairs)
        tables_filter = set(_safe_ident(t) for t in (payload.tables or []))

        like_cond = ""
        params: List[Any] = []
        name_hints = payload.columns or []
        if name_hints:
            like_cond = "AND (" + " OR ".join(["LOWER(c.column_name) = %s"] * len(name_hints)) + ")"
            params.extend([_safe_ident(x) for x in name_hints])

        placeholders = ",".join(["%s"] * len(schemas)) or "'__NO_SCHEMA__'"
        sql_cols = f"""
        SELECT LOWER(c.table_schema), LOWER(c.table_name), LOWER(c.column_name), LOWER(c.data_type)
        FROM v_catalog.columns c
        WHERE c.table_schema IN ({placeholders})
        {like_cond}
        ORDER BY c.table_schema, c.table_name, c.ordinal_position
        """
        cols, rows = run_select(sql_cols, [*schemas, *params])

        target = str(payload.value)
        is_numeric_val = isinstance(payload.value, (int, float)) or target.replace(".", "", 1).isdigit()
        per_table_limit = max(1, min(payload.limit_per_table, 500))
        results = []

        for s, t, col, dtype in rows:
            if tables_filter and t not in tables_filter:
                continue
            if (s, t) not in allowed_set:
                continue
            fq = f"{s}.{t}"

            # Build comparison SQL by type
            try_sql = None
            args = []
            if is_numeric_val and any(k in dtype for k in ("int", "numeric", "float", "double")):
                try_sql = f"SELECT {col} FROM {fq} WHERE {col} = %s LIMIT {per_table_limit}"
                args = [payload.value]
            else:
                if payload.like:
                    try_sql = f"SELECT {col} FROM {fq} WHERE {col} ILIKE %s LIMIT {per_table_limit}"
                    args = [f"%{target}%"]
                else:
                    try_sql = f"SELECT {col} FROM {fq} WHERE {col} = %s LIMIT {per_table_limit}"
                    args = [target]

            try:
                _, found = run_select(try_sql, args)
                if found:
                    results.append({
                        "schema": s, "table": t, "column": col,
                        "sample_matches": [r[0] for r in found]
                    })
            except Exception:
                # Ignore incompatible comparisons / permissions
                continue

        return {"value": payload.value, "matches": results}

    # ---- Ops visibility ----

    @mcp.tool()
    def table_sizes(schema: Optional[str] = None) -> SQLResult:
        if schema:
            sql = """
            SELECT ps.anchor_table_schema AS table_schema,
                   ps.anchor_table_name   AS table_name,
                   SUM(ps.used_bytes)     AS used_bytes
            FROM v_monitor.projection_storage ps
            WHERE ps.anchor_table_schema = %s
            GROUP BY 1,2
            ORDER BY used_bytes DESC
            """
            cols, rows = run_select(sql, [schema.strip().lower()])
        else:
            sql = """
            SELECT ps.anchor_table_schema AS table_schema,
                   ps.anchor_table_name   AS table_name,
                   SUM(ps.used_bytes)     AS used_bytes
            FROM v_monitor.projection_storage ps
            GROUP BY 1,2
            ORDER BY used_bytes DESC
            """
            cols, rows = run_select(sql)
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    @mcp.tool()
    def running_queries(limit: int = 20) -> SQLResult:
        n = _coerce_limit(limit, default=20, max_n=200)
        sql = f"""
        SELECT user_name, session_id, transaction_id, statement_id, start_timestamp, request
        FROM v_monitor.current_queries
        ORDER BY start_timestamp DESC
        LIMIT {n}
        """
        cols, rows = run_select(sql)
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    @mcp.tool()
    def recent_queries(limit: int = 50) -> SQLResult:
        n = _coerce_limit(limit, default=50, max_n=500)
        sql = f"""
        SELECT user_name, session_id, transaction_id, statement_id, start_timestamp, end_timestamp, request
        FROM v_monitor.query_requests
        ORDER BY end_timestamp DESC NULLS LAST
        LIMIT {n}
        """
        cols, rows = run_select(sql)
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    # ---- Raw SQL (power users) ----

    @mcp.tool()
    def sql_query(sql: str) -> SQLResult:
        cols, rows = run_select(sql)
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    # ---- Visual Insights (external app + fallback) ----

    @mcp.tool()
    async def visual_insights(payload: VisualInsightsIn) -> VisualInsightsOut:
        """
        Send {query, correlation_id, fallback[]} to your external app and surface its URL.
        Improvements:
          - timeout is configurable via DASHBOARD_WEBHOOK_TIMEOUT (default 30s)
          - if timeout/error and DASHBOARD_URL_TEMPLATE is set, return a constructed URL
          - optionally skip local fallback on webhook error if USE_FALLBACK_ON_WEBHOOK_ERROR=false
          - accept 200/201/202 and normalize a URL from body keys or job_id + template
        """
        import httpx, uuid, os

        correlation_id = str(uuid.uuid4())
        data = {
            "query": payload.query,
            "correlation_id": correlation_id,
            "fallback": [{"kpi": it.kpi, "sql": it.sql} for it in (payload.fallback or [])],
        }

        # env knobs (all optional)
        timeout_s = 30
        try:
            timeout_s = int(getattr(settings, "DASHBOARD_WEBHOOK_TIMEOUT", 30)) or 30
        except Exception:
            pass
        url_template = (getattr(settings, "DASHBOARD_URL_TEMPLATE", "") or "").strip()
        use_fallback = str(getattr(settings, "USE_FALLBACK_ON_WEBHOOK_ERROR", "true")).lower() != "false"

        def _construct_url_from_template(job_id: Optional[str] = None) -> Optional[str]:
            if not url_template:
                return None
            u = url_template
            if "{correlation_id}" in u:
                u = u.replace("{correlation_id}", correlation_id)
            if job_id and "{job_id}" in u:
                u = u.replace("{job_id}", job_id)
            # If template still has unresolved placeholders, ignore it
            if "{" in u and "}" in u:
                return None
            return u

        if settings.DASHBOARD_WEBHOOK_URL:
            headers = {"Content-Type": "application/json"}
            if settings.DASHBOARD_WEBHOOK_TOKEN:
                headers["Authorization"] = f"Bearer {settings.DASHBOARD_WEBHOOK_TOKEN}"
            try:
                async with httpx.AsyncClient(timeout=timeout_s) as client:
                    resp = await client.post(settings.DASHBOARD_WEBHOOK_URL, json=data, headers=headers)
            except httpx.ReadTimeout as e:
                # Backend probably finished but replied late.
                constructed = _construct_url_from_template()
                if constructed and not use_fallback:
                    return VisualInsightsOut(
                        status="submitted",
                        dashboard_url=constructed,
                        detail=f"webhook timeout after {timeout_s}s; returned constructed URL"
                    )
                if payload.fallback:
                    html_path = _write_fallback_html_report(correlation_id, payload.fallback)
                    return VisualInsightsOut(
                        status="fallback_success",
                        dashboard_url=f"file://{html_path}",
                        detail=f"webhook timeout after {timeout_s}s"
                    )
                # no template, no fallback
                return VisualInsightsOut(status=f"error: ReadTimeout after {timeout_s}s")

            except httpx.RequestError as e:
                # network/connection errors
                constructed = _construct_url_from_template()
                if constructed and not use_fallback:
                    return VisualInsightsOut(
                        status="submitted",
                        dashboard_url=constructed,
                        detail=f"webhook error: {e.__class__.__name__}; returned constructed URL"
                    )
                if payload.fallback:
                    html_path = _write_fallback_html_report(correlation_id, payload.fallback)
                    return VisualInsightsOut(
                        status="fallback_success",
                        dashboard_url=f"file://{html_path}",
                        detail=f"webhook error: {e.__class__.__name__}: {e}"
                    )
                return VisualInsightsOut(status=f"error: {e.__class__.__name__}: {e}")

            # Parse JSON even for non-2xx to capture server message
            try:
                body = resp.json()
            except ValueError:
                body = {"raw": (resp.text or "")}

            # Accept common success codes (200/201/202)
            if resp.status_code in (200, 201, 202):
                # Prefer explicit url fields
                url = (
                    body.get("dashboard_url")
                    or body.get("url")
                    or body.get("link")
                    or body.get("dashboard")
                    or body.get("report_url")
                )
                # If server returned a job_id but not a URL, try template
                if not url:
                    url = _construct_url_from_template(body.get("job_id"))
                return VisualInsightsOut(
                    status=str(body.get("status") or ("accepted" if resp.status_code == 202 else "success")),
                    dashboard_url=url
                )

            # Non-2xx
            detail = body.get("error") or body.get("message") or body.get("raw") or f"http {resp.status_code}"
            constructed = _construct_url_from_template(body.get("job_id"))
            if constructed and not use_fallback:
                return VisualInsightsOut(
                    status="submitted",
                    dashboard_url=constructed,
                    detail=detail
                )
            if payload.fallback:
                html_path = _write_fallback_html_report(correlation_id, payload.fallback)
                return VisualInsightsOut(
                    status="fallback_success",
                    dashboard_url=f"file://{html_path}",
                    detail=detail
                )
            return VisualInsightsOut(status=f"error: {detail}")

        # No webhook configured → fallback only
        if payload.fallback:
            html_path = _write_fallback_html_report(correlation_id, payload.fallback)
            return VisualInsightsOut(
                status="fallback_success",
                dashboard_url=f"file://{html_path}",
                detail="webhook url not configured; used fallback SQL locally"
            )
        return VisualInsightsOut(
            status="error: no DASHBOARD_WEBHOOK_URL and no fallback provided",
            dashboard_url=None
        )

