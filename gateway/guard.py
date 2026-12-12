"""Application-layer read-only guard for free-form SQL.

Layer 3 of 3 (see SECURITY.md). The database login and the always-rolled-back
connection are the real protection; this guard stops bad statements early and
records them so staff can see them on the admin page.

Allowed: exactly one SELECT that reads only from the curated `mcp.*` views.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

MAX_ROWS = 1000

# Words that mean someone tried to change data or the database.
WRITE_KEYWORDS = (
    "INSERT", "UPDATE", "DELETE", "MERGE", "DROP", "ALTER", "CREATE",
    "TRUNCATE", "EXEC", "EXECUTE", "GRANT", "REVOKE", "DENY", "BULK",
)
# Not writes, but never allowed (reach outside the views, or stall the server).
BLOCKED_KEYWORDS = (
    "OPENROWSET", "OPENQUERY", "OPENDATASOURCE", "WAITFOR", "SHUTDOWN",
    "DBCC", "BACKUP", "RESTORE", "KILL", "RECONFIGURE", "USE",
)
BLOCKED_PREFIXES = ("xp_", "sp_", "fn_")
SYSTEM_SCHEMAS = {"sys", "information_schema", "master", "msdb", "tempdb", "model"}

_word = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass
class GuardResult:
    ok: bool
    sql: str = ""            # rewritten SQL to run (T-SQL), when ok
    kind: str = ""           # "write_attempt" or "blocked_query", when not ok
    reason: str = ""


def _strip_comments_and_strings(sql: str) -> str:
    """Remove comments and string literals so keyword checks see only real code."""
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"'(?:[^']|'')*'", "''", sql)
    return sql


def check(sql: str, allowed_views: set[str]) -> GuardResult:
    """Validate one free-form query. `allowed_views` holds lowercase view names without schema."""
    if not sql or not sql.strip():
        return GuardResult(False, kind="blocked_query", reason="Empty query.")
    if len(sql) > 20_000:
        return GuardResult(False, kind="blocked_query", reason="Query is too long.")

    code = _strip_comments_and_strings(sql)
    words = {w.upper() for w in _word.findall(code)}

    hit = [k for k in WRITE_KEYWORDS if k in words]
    if hit:
        return GuardResult(False, kind="write_attempt",
                           reason=f"Read-only gateway: {', '.join(hit)} is not allowed.")
    if re.search(r"\bSELECT\b[^;]*\bINTO\b", code, flags=re.I | re.S):
        return GuardResult(False, kind="write_attempt",
                           reason="SELECT INTO creates a table and is not allowed.")
    hit = [k for k in BLOCKED_KEYWORDS if k in words]
    if hit:
        return GuardResult(False, kind="blocked_query", reason=f"{', '.join(hit)} is not allowed.")
    hit = [w for w in _word.findall(code) if w.lower().startswith(BLOCKED_PREFIXES)]
    if hit:
        return GuardResult(False, kind="blocked_query",
                           reason=f"System procedures/functions are not allowed: {hit[0]}")

    try:
        statements = [s for s in sqlglot.parse(sql, read="tsql") if s is not None]
    except ParseError as e:
        return GuardResult(False, kind="blocked_query", reason=f"Could not parse SQL: {str(e)[:200]}")
    if len(statements) != 1:
        return GuardResult(False, kind="blocked_query", reason="Send exactly one statement.")

    stmt = statements[0]
    if not isinstance(stmt, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        return GuardResult(False, kind="write_attempt" if not isinstance(stmt, exp.Query) else "blocked_query",
                           reason=f"Only SELECT is allowed (got {stmt.key.upper()}).")
    if stmt.find(exp.Into):
        return GuardResult(False, kind="write_attempt", reason="SELECT INTO is not allowed.")
    # Table hints (TABLOCKX, HOLDLOCK, UPDLOCK, ...) take locks on the tables under the views
    # and hold them until rollback, which can block Primarius users. Query options (MAXDOP,
    # RECOMPILE, ...) change how hard the server works. Neither is needed to read.
    if stmt.find(exp.WithTableHint):
        return GuardResult(False, kind="blocked_query",
                           reason="Table hints such as WITH (TABLOCKX) or WITH (NOLOCK) are not allowed.")
    if stmt.find(exp.QueryOption):
        return GuardResult(False, kind="blocked_query", reason="OPTION (...) query hints are not allowed.")

    cte_names = {c.alias_or_name.lower() for c in stmt.find_all(exp.CTE)}
    for table in stmt.find_all(exp.Table):
        name = table.name.lower()
        schema = (table.db or "").lower()
        catalog = (table.catalog or "").lower()
        if not schema and name in cte_names:
            continue
        if catalog:
            return GuardResult(False, kind="blocked_query",
                               reason=f"Other databases and linked servers are not allowed: {table.sql('tsql')}")
        if schema in SYSTEM_SCHEMAS or name.startswith("sys"):
            return GuardResult(False, kind="blocked_query", reason=f"System tables are not allowed: {table.sql('tsql')}")
        if schema != "mcp" or name not in allowed_views:
            return GuardResult(False, kind="blocked_query",
                               reason=f"Only mcp.* views can be queried; '{table.sql('tsql')}' is not one. "
                                      "Call describe_views to see what's available.")

    # Add a row limit when none is given; cap any limit (TOP n, TOP n PERCENT) at MAX_ROWS.
    if isinstance(stmt, exp.Select):
        limit = stmt.args.get("limit")
        n = None
        if isinstance(limit, exp.Limit) and isinstance(limit.expression, exp.Literal) \
                and not limit.expression.is_string and "PERCENT" not in words:
            try:
                n = int(limit.expression.this)
            except ValueError:
                n = None
        if n is None or n > MAX_ROWS:
            stmt = stmt.limit(MAX_ROWS)

    return GuardResult(True, sql=stmt.sql(dialect="tsql"))
