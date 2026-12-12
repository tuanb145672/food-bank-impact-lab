"""With the app guard switched off, writes still fail at the database layer, and nothing commits."""
import ast
import sqlite3
from pathlib import Path

import pytest

from gateway import db

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("sql", [
    "DELETE FROM mcp.src_p3_orders",
    "UPDATE mcp.src_p3_orders SET status = 'x'",
    "CREATE TABLE mcp.x (a INT)",
    "DROP VIEW mcp.orders",
])
def test_database_refuses_writes_without_app_guard(gw, cfg, sql):
    """Call the backend directly (no guard). The read-only connection must refuse."""
    with pytest.raises(db.GatewayDBError) as e:
        gw.backend.query(sql, use_cache=False)
    assert "readonly" in str(e.value).lower() or "read-only" in str(e.value).lower() \
        or "query_only" in str(e.value).lower() or "attempt to write" in str(e.value).lower()
    # data is untouched
    con = sqlite3.connect(cfg.demo_db_path)
    assert con.execute("SELECT COUNT(*) FROM src_p3_orders").fetchone()[0] == 325
    con.close()


def test_no_commit_in_primarius_code_paths():
    """No code path that talks to Primarius may call commit(). Only the gateway's own local
    files (its audit log and the demo database it builds) are allowed to save."""
    allowed = {"gateway/audit.py", "gateway/demo_db.py"}
    offenders = []
    for path in (ROOT / "gateway").rglob("*.py"):
        rel = path.relative_to(ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "commit":
                if rel not in allowed:
                    offenders.append(f"{rel}:{node.lineno}")
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and "COMMIT" in node.value.upper().split():
                if rel not in allowed:
                    offenders.append(f"{rel}:{node.lineno} (COMMIT in SQL)")
    assert not offenders, f"commit() found: {offenders}"


def test_sqlserver_backend_always_rolls_back():
    src = (ROOT / "gateway" / "db.py").read_text()
    assert "autocommit=False" in src and "con.rollback()" in src and "SET LOCK_TIMEOUT" in src


def test_audit_log_is_append_only(gw):
    gw.audit.log(user="x", kind="query")
    with pytest.raises(sqlite3.DatabaseError):
        gw.audit._con.execute("DELETE FROM events")
    with pytest.raises(sqlite3.DatabaseError):
        gw.audit._con.execute("UPDATE events SET user='y'")
