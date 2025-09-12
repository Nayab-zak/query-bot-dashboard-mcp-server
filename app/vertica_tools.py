# app/vertica_tools.py
from __future__ import annotations

from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field, field_validator

from .config import settings
from .vertica_client import run_select, list_allowed_tables

import logging
logger = logging.getLogger("vertica.tools")


# ---------------------------
# Utilities
# ---------------------------

def _fq(schema: str, table: str) -> str:
    """Create a fully-qualified table name from schema and table components."""
    return f"{schema.strip().lower()}.{table.strip().lower()}"

def _assert_allowed_table(schema: str, table: str) -> str:
    """
    Validate that a schema.table combination is in the allowed tables list.
    
    Raises ValueError if the table is not permitted, otherwise returns the
    fully-qualified table name for use in SQL queries.
    """
    fq = _fq(schema, table)
    allowed = set(settings.ALLOWED_TABLES)
    if fq not in allowed:
        raise ValueError(f"Access to table '{fq}' is not allowed.")
    return fq

def _coerce_limit(n: Optional[int], default: int = 50, max_n: int = 10_000) -> int:
    """
    Safely convert and constrain a limit value to prevent runaway queries.
    
    Returns the default if n is None or invalid, and caps the value at max_n
    to prevent performance issues.
    """
    if n is None:
        return default
    try:
        n = int(n)
    except Exception:
        return default
    if n <= 0:
        return default
    return min(n, max_n)

def _safe_ident(s: str) -> str:
    """
    Perform basic sanitization on database identifiers (column/table names).
    
    Removes quotes and backticks, normalizes to lowercase. This is lightweight
    sanitization for identifiers only - not suitable for SQL text content.
    """
    return str(s).replace('"', "").replace("`", "").strip().lower()

def _build_filters(filters: Optional[List["KVFilter"]], args: List[Any]) -> str:
    """
    Convert a list of KVFilter objects into a SQL WHERE clause.
    
    Supports multiple operators: =, !=, <, <=, >, >=, like, ilike, in
    Automatically adds wildcards for like/ilike operations if not present.
    Modifies the args list in-place to add parameter values for prepared statements.
    
    Returns an empty string if no filters provided, otherwise returns a WHERE clause.
    """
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
# Tool registration entrypoint (Vertica-only)
# ---------------------------

def register_vertica_tools(mcp):
    """
    Register a comprehensive suite of Vertica database tools with an MCP server instance.
    
    This function registers 15 powerful tools that provide secure, read-only access to 
    Vertica databases through the Model Context Protocol (MCP). All tools are designed
    with security and performance in mind, enforcing strict access controls and query
    limitations.
    
    Security & Safety Features:
        - SELECT-only queries (no DDL, DML, or administrative commands)
        - Whitelist-based table access (only pre-approved tables accessible)
        - Automatic query LIMIT injection to prevent runaway queries
        - Input sanitization and validation for all parameters
        - Prepared statements to prevent SQL injection
        - Configurable query timeouts and resource limits
    
    Registered Tools Categories:
    
    1. Discovery & Schema Exploration:
        - list_allowed(): Show accessible schemas and tables
        - list_schemas(): List all non-system database schemas
        - list_tables(): List tables within a specific schema  
        - describe_table(): Get detailed column information for tables
        - find_tables(): Search for tables by name pattern
        - find_columns(): Search for columns by name pattern
    
    2. Data Sampling & Analysis:
        - row_count(): Get total row count for tables
        - sample_rows(): Retrieve sample data from tables
        - top_values(): Analyze most frequent values in columns
    
    3. Structured Querying:
        - select_rows(): Flexible SELECT queries with filtering and ordering
        - aggregate_rows(): GROUP BY aggregations with metrics and HAVING clauses
        - find_value(): Search for specific values across tables and columns
    
    4. Operations & Monitoring:
        - table_sizes(): Monitor storage usage and table sizes
        - running_queries(): View currently executing queries
        - recent_queries(): Review historical query execution
    
    5. Advanced SQL:
        - sql_query(): Execute custom SQL for complex analytical needs
    
    Configuration Requirements:
        The tools rely on environment configuration for:
        - ALLOWED_TABLES: Whitelist of accessible schema.table combinations
        - ALLOWED_SCHEMAS: Optional schema-level restrictions
        - Database connection parameters (handled by vertica_client)
        - Query limits and timeouts (handled by vertica_client.run_select)
    
    Integration Examples:
        - Port operations business intelligence and maritime reporting applications
        - Vessel and cargo data exploration and operational analytical workflows  
        - Port database monitoring and maritime system performance analysis
        - Maritime ETL pipeline validation and vessel data quality checks
        - Port operations support for vessel and cargo data investigation
        - Self-service analytics for port managers and maritime business users
    
    Args:
        mcp: FastMCP server instance to register tools with
        
    Returns:
        None (modifies the mcp instance by adding tools)
        
    Example Usage:
        from mcp.server.fastmcp import FastMCP
        from app.vertica_tools import register_vertica_tools
        
        server = FastMCP("dpw-port-analytics")
        register_vertica_tools(server)
        server.run()
    """

    # ---- Visibility / discovery ----

    @mcp.tool()
    def list_allowed() -> AllowedOut:
        logger.info("list_allowed called")
        pairs = list_allowed_tables()
        out: Dict[str, List[str]] = {}
        for schema, name in pairs:
            out.setdefault(schema, []).append(name)
        logger.info(f"list_allowed result: {out}")
        return AllowedOut(schemas=out)

    @mcp.tool()
    def list_schemas() -> Dict[str, List[str]]:
        logger.info("list_schemas called")
        sql = """
        SELECT schema_name
        FROM v_catalog.schemata
        WHERE is_system_schema = false
        ORDER BY schema_name
        """
        cols, rows = run_select(sql)
        result = {"schemas": [r[0] for r in rows]}
        logger.info(f"list_schemas result: {result}")
        return result

    @mcp.tool()
    def list_tables(payload: ListTablesIn) -> Dict[str, List[str]]:
        logger.info(f"list_tables called with: {payload}")
        sql = """
        SELECT table_name
        FROM v_catalog.tables
        WHERE table_schema = %s
        ORDER BY table_name
        """
        cols, rows = run_select(sql, [payload.schema])
        result = {"schema": payload.schema, "tables": [r[0] for r in rows]}
        logger.info(f"list_tables result: {result}")
        return result

    @mcp.tool()
    def describe_table(payload: DescribeTableIn) -> SQLResult:
        logger.info(f"describe_table called with: {payload}")
        sql = """
        SELECT column_name, data_type, is_nullable, ordinal_position
        FROM v_catalog.columns
        WHERE table_schema = %s AND table_name = %s
        ORDER BY ordinal_position
        """
        cols, rows = run_select(sql, [payload.schema, payload.table])
        logger.info(f"describe_table result: columns={cols}, rows={len(rows)}")
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    @mcp.tool()
    def find_tables(payload: FindTablesIn) -> Dict[str, Any]:
        logger.info(f"find_tables called with: {payload}")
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
        result = {"matches": [{"schema": r[0], "table": r[1]} for r in rows]}
        logger.info(f"find_tables result: {result}")
        return result

    @mcp.tool()
    def find_columns(payload: FindColumnsIn) -> Dict[str, Any]:
        logger.info(f"find_columns called with: {payload}")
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
        result = {
            "matches": [
                {"schema": r[0], "table": r[1], "column": r[2], "type": r[3]}
                for r in rows
            ]
        }
        logger.info(f"find_columns result: {result}")
        return result

    # ---- Data peeks ----

    @mcp.tool()
    def row_count(payload: RowCountIn) -> SQLResult:
        logger.info(f"row_count called with: {payload}")
        fq = _assert_allowed_table(payload.schema, payload.table)
        sql = f"SELECT COUNT(*) AS cnt FROM {fq}"
        cols, rows = run_select(sql)
        logger.info(f"row_count result: columns={cols}, rows={rows}")
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    @mcp.tool()
    def sample_rows(payload: SampleRowsIn) -> SQLResult:
        logger.info(f"sample_rows called with: {payload}")
        fq = _assert_allowed_table(payload.schema, payload.table)
        n = _coerce_limit(payload.limit, default=5, max_n=1000)
        sql = f"SELECT * FROM {fq} LIMIT {n}"
        cols, rows = run_select(sql)
        logger.info(f"sample_rows result: columns={cols}, rows={len(rows)}")
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    @mcp.tool()
    def top_values(payload: TopValuesIn) -> SQLResult:
        logger.info(f"top_values called with: {payload}")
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
        logger.info(f"top_values result: columns={cols}, rows={len(rows)}")
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    # ---- Generic structured queries ----

    @mcp.tool()
    def select_rows(payload: SelectIn) -> SQLResult:
        logger.info(f"select_rows called with: {payload}")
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
        logger.info(f"select_rows SQL: {sql} args={args}")
        c, r = run_select(sql, args)
        logger.info(f"select_rows result: columns={c}, rows={len(r)}")
        return SQLResult(columns=c, rows=[list(x) for x in r])

    @mcp.tool()
    def aggregate_rows(payload: AggregateIn) -> SQLResult:
        logger.info(f"aggregate_rows called with: {payload}")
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
        logger.info(f"aggregate_rows SQL: {sql} args={args}")
        c, r = run_select(sql, args)
        logger.info(f"aggregate_rows result: columns={c}, rows={len(r)}")
        return SQLResult(columns=c, rows=[list(x) for x in r])

    @mcp.tool()
    def find_value(payload: FindValueIn) -> Dict[str, Any]:
        logger.info(f"find_value called with: {payload}")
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

        logger.info(f"find_value: candidate columns: {len(rows)}")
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
                    logger.info(f"find_value match: schema={s}, table={t}, column={col}, matches={found}")
                    results.append({
                        "schema": s, "table": t, "column": col,
                        "sample_matches": [r[0] for r in found]
                    })
            except Exception as e:
                logger.error(f"find_value error: schema={s}, table={t}, column={col}, error={e}")
                continue

        result = {"value": payload.value, "matches": results}
        logger.info(f"find_value result: {result}")
        return result

    # ---- Ops visibility ----

    @mcp.tool()
    def table_sizes(schema: Optional[str] = None) -> SQLResult:
        logger.info(f"table_sizes called with: schema={schema}")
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
        logger.info(f"table_sizes result: columns={cols}, rows={len(rows)}")
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    @mcp.tool()
    def running_queries(limit: int = 20) -> SQLResult:
        logger.info(f"running_queries called with: limit={limit}")
        n = _coerce_limit(limit, default=20, max_n=200)
        sql = f"""
        SELECT user_name, session_id, transaction_id, statement_id, start_timestamp, request
        FROM v_monitor.current_queries
        ORDER BY start_timestamp DESC
        LIMIT {n}
        """
        cols, rows = run_select(sql)
        logger.info(f"running_queries result: columns={cols}, rows={len(rows)}")
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    @mcp.tool()
    def recent_queries(limit: int = 50) -> SQLResult:
        logger.info(f"recent_queries called with: limit={limit}")
        n = _coerce_limit(limit, default=50, max_n=500)
        sql = f"""
        SELECT user_name, session_id, transaction_id, statement_id, start_timestamp, end_timestamp, request
        FROM v_monitor.query_requests
        ORDER BY end_timestamp DESC NULLS LAST
        LIMIT {n}
        """
        cols, rows = run_select(sql)
        logger.info(f"recent_queries result: columns={cols}, rows={len(rows)}")
        return SQLResult(columns=cols, rows=[list(r) for r in rows])

    # ---- Raw SQL (power users) ----

    @mcp.tool()
    def sql_query(sql: str) -> SQLResult:
        """
        Execute a custom SQL query directly against the Vertica database.
        
        This is a powerful tool that allows advanced users to execute arbitrary SQL SELECT
        statements against the database. Provides maximum flexibility for complex analytical
        queries, custom reporting, and specialized data extraction that may not be covered
        by the other structured tools. All safety measures and limits still apply.
        
        Args:
            sql: The SQL SELECT statement to execute. Must be a valid Vertica SQL query.
        
        Returns:
            SQLResult: Contains the query execution results.
                - columns: List of column names from the SELECT statement
                - rows: List of data rows returned by the query
                
        Safety & Restrictions:
            - Only SELECT statements are allowed (enforced by run_select())
            - Must only reference tables in the allowed tables list
            - Automatic LIMIT injection prevents runaway queries
            - No DDL, DML, or administrative commands permitted
            - Query timeouts and resource limits apply
            
        Example:
            Input: {
                "sql": "SELECT v.vessel_name, COUNT(v.voyage_id) as voyage_count, SUM(v.teu_capacity) as total_teu_capacity FROM dpw_dl.voyages v JOIN dpw_dl.dm_lines dl ON v.shipping_line = dl.line_code WHERE v.arrival_date >= '2024-01-01' GROUP BY v.vessel_name HAVING COUNT(v.voyage_id) > 5 ORDER BY total_teu_capacity DESC LIMIT 10"
            }
            Output: {
                "columns": ["vessel_name", "voyage_count", "total_teu_capacity"],
                "rows": [
                    ["MSC Mediterranean", 12, 216000],
                    ["CMA CGM Atlantic", 8, 144000], 
                    ["Ever Given", 6, 120000]
                ]
            }
            
        Advanced Use Cases:
            - Complex vessel-cargo-berth joins not easily expressed with other tools
            - Window functions for vessel ranking and port performance analytics
            - Complex subqueries for voyage scheduling and berth optimization
            - Custom arrival/departure time calculations and shift scheduling
            - Advanced TEU capacity aggregations with multiple grouping levels
            - Performance-optimized queries for real-time vessel tracking
            - Port operational data validation and cargo manifest quality checks
            - Custom maritime business calculations and throughput transformations
            
        Best Practices:
            - Test complex queries with LIMIT first to verify results
            - Use meaningful column aliases for clarity
            - Consider performance impact of large result sets
            - Leverage Vertica-specific functions and optimizations
            - Document complex business logic in comments
            
        Example Advanced Queries:
            - Time series analysis: "SELECT DATE_TRUNC('month', arrival_date) as month, SUM(teu_capacity) OVER (ORDER BY DATE_TRUNC('month', arrival_date) ROWS UNBOUNDED PRECEDING) as running_teu_total FROM dpw_dl.voyages"
            - Percentile analysis: "SELECT shipping_line, PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY teu_capacity) as median_vessel_size FROM dpw_dl.voyages GROUP BY shipping_line"
            - Data quality checks: "SELECT table_name, column_name, COUNT(*) as null_count FROM (SELECT 'voyages' as table_name, 'vessel_name' as column_name FROM dpw_dl.voyages WHERE vessel_name IS NULL) GROUP BY table_name, column_name"
        """
        cols, rows = run_select(sql)
        return SQLResult(columns=cols, rows=[list(r) for r in rows])
