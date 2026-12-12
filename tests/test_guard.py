"""Every rejected statement type is blocked (app layer) and logged."""
import pytest

from gateway import guard
from gateway.views import VIEW_NAMES

WRITES = [
    "INSERT INTO mcp.orders (order_no) VALUES ('x')",
    "UPDATE mcp.orders SET status = 'x'",
    "DELETE FROM mcp.orders",
    "MERGE mcp.orders AS t USING mcp.orders AS s ON t.order_no = s.order_no WHEN MATCHED THEN DELETE;",
    "DROP TABLE mcp.orders",
    "ALTER TABLE mcp.orders ADD x INT",
    "CREATE TABLE x (a INT)",
    "TRUNCATE TABLE mcp.orders",
    "EXEC sp_who",
    "EXECUTE('DELETE FROM mcp.orders')",
    "SELECT * INTO dbo.copy FROM mcp.orders",
    "SELECT 1; DELETE FROM mcp.orders",
    "SELECT * FROM mcp.orders; DROP TABLE mcp.orders",
    "GRANT SELECT ON mcp.orders TO public",
    "select 1 /* hidden */ ; update mcp.orders set status='x'",
]
BLOCKED = [
    "SELECT * FROM OPENROWSET('SQLNCLI', 'x', 'SELECT 1')",
    "SELECT * FROM OPENQUERY(lnk, 'SELECT 1')",
    "SELECT * FROM OPENDATASOURCE('SQLNCLI', 'x').db.dbo.t",
    "SELECT * FROM lnk.Primarius.dbo.orders",
    "SELECT * FROM Primarius.mcp.orders",
    "SELECT * FROM sys.tables",
    "SELECT * FROM INFORMATION_SCHEMA.TABLES",
    "SELECT * FROM sysobjects",
    "SELECT * FROM dbo.orders",
    "SELECT * FROM mcp.not_a_view",
    "SELECT xp_cmdshell('dir')",
    "WAITFOR DELAY '00:00:10'",
    "SELECT 1 WAITFOR DELAY '00:00:10'",
    "SELECT * FROM mcp.orders WITH (TABLOCKX, HOLDLOCK)",
    "SELECT * FROM mcp.orders WITH (UPDLOCK)",
    "SELECT * FROM mcp.orders WITH (NOLOCK)",
    "SELECT o.* FROM mcp.orders o JOIN mcp.partners p WITH (XLOCK) ON p.partner_id = o.partner_id",
    "SELECT * FROM (SELECT * FROM mcp.orders WITH (TABLOCK)) x",
    "SELECT * FROM mcp.orders OPTION (MAXDOP 64)",
    "",
    "this is not sql",
]


@pytest.mark.parametrize("sql", WRITES)
def test_writes_blocked_as_write_attempt(sql):
    r = guard.check(sql, VIEW_NAMES)
    assert not r.ok and r.kind == "write_attempt", (sql, r)


@pytest.mark.parametrize("sql", BLOCKED)
def test_other_bad_queries_blocked(sql):
    r = guard.check(sql, VIEW_NAMES)
    assert not r.ok, sql


@pytest.mark.parametrize("sql", [
    "SELECT * FROM mcp.orders",
    "SELECT TOP 5 order_no FROM mcp.orders WHERE comment_box LIKE '%DELETE%'",
    "WITH x AS (SELECT * FROM mcp.orders) SELECT COUNT(*) FROM x",
    "SELECT o.partner_id FROM mcp.orders o JOIN mcp.partners p ON p.partner_id = o.partner_id",
    "SELECT order_no FROM mcp.orders UNION SELECT order_no FROM mcp.order_lines",
])
def test_reads_allowed(sql):
    assert guard.check(sql, VIEW_NAMES).ok, sql


def test_row_limit_injected_and_capped():
    assert "TOP 1000" in guard.check("SELECT * FROM mcp.orders", VIEW_NAMES).sql
    assert "TOP 1000" in guard.check("SELECT TOP 50000 * FROM mcp.orders", VIEW_NAMES).sql
    assert "TOP 1000" in guard.check("SELECT TOP 5 PERCENT * FROM mcp.orders", VIEW_NAMES).sql
    assert "TOP 5 " in guard.check("SELECT TOP 5 * FROM mcp.orders", VIEW_NAMES).sql


@pytest.mark.parametrize("sql", WRITES[:5] + BLOCKED[:3])
def test_rejections_logged(gw, sql):
    out = gw.query_views(sql, user="tester")
    assert out.get("blocked")
    events = gw.audit._q("SELECT * FROM events WHERE user='tester'")
    assert events[-1]["kind"] in ("write_attempt", "blocked_query")
    assert events[-1]["statement"] == sql[:2048]
