"""The gateway's own usage and audit log, in a local SQLite file. Never stored in Primarius.

Append-only: nothing in the code or the admin page deletes or edits rows.
"""

from __future__ import annotations

import csv
import io
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    user TEXT NOT NULL,
    session TEXT,
    channel TEXT,            -- mcp, web, ask
    tool TEXT,
    kind TEXT NOT NULL,      -- query, error, write_attempt, blocked_query, auth_failure, rate_limited, session_start
    statement TEXT,
    reason TEXT,
    ms REAL,
    rows INTEGER,
    bytes_in INTEGER,
    bytes_out INTEGER
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS events_kind ON events(kind);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
    BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
    BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""

STATEMENT_MAX = 2048


class AuditLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        # autocommit mode: every insert is saved immediately
        self._con = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._con.executescript(SCHEMA)

    def log(self, *, user: str, kind: str, channel: str = "", tool: str = "", session: str = "",
            statement: str = "", reason: str = "", ms: float | None = None, rows: int | None = None,
            bytes_in: int | None = None, bytes_out: int | None = None) -> None:
        with self._lock:
            self._con.execute(
                "INSERT INTO events (ts,user,session,channel,tool,kind,statement,reason,ms,rows,bytes_in,bytes_out) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (time.time(), user or "unknown", session, channel, tool, kind,
                 (statement or "")[:STATEMENT_MAX], (reason or "")[:500], ms, rows, bytes_in, bytes_out),
            )

    def _q(self, sql: str, params=()):
        with self._lock:
            cur = self._con.execute(sql, params)
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def summary(self, since_seconds: int) -> dict:
        since = time.time() - since_seconds
        q = self._q
        latencies = [r["ms"] for r in q("SELECT ms FROM events WHERE ts>=? AND kind='query' AND ms IS NOT NULL ORDER BY ms", (since,))]
        p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))] if latencies else None
        return {
            "write_attempts": q("SELECT * FROM events WHERE ts>=? AND kind='write_attempt' ORDER BY ts DESC", (since,)),
            "blocked": q("SELECT * FROM events WHERE ts>=? AND kind='blocked_query' ORDER BY ts DESC LIMIT 50", (since,)),
            "totals": q("""SELECT COUNT(DISTINCT session) AS sessions, COUNT(DISTINCT user) AS users,
                                  SUM(kind='query') AS queries, SUM(kind='error') AS errors,
                                  SUM(kind='auth_failure') AS auth_failures, SUM(kind='rate_limited') AS rate_limited,
                                  COALESCE(SUM(bytes_in),0) AS bytes_in, COALESCE(SUM(bytes_out),0) AS bytes_out
                           FROM events WHERE ts>=?""", (since,))[0],
            "active_sessions": q("SELECT COUNT(DISTINCT session) AS n FROM events WHERE ts>=? AND session<>''",
                                 (time.time() - 900,))[0]["n"],
            "by_tool": q("""SELECT tool, COUNT(*) AS calls, SUM(kind='error') AS errors,
                                   COALESCE(SUM(bytes_out),0) AS bytes_out
                            FROM events WHERE ts>=? AND kind IN ('query','error') GROUP BY tool ORDER BY calls DESC""", (since,)),
            "by_user": q("""SELECT user, COUNT(DISTINCT session) AS sessions, SUM(kind='query') AS queries,
                                   SUM(kind IN ('write_attempt','blocked_query')) AS blocked,
                                   COALESCE(SUM(bytes_in),0) AS bytes_in, COALESCE(SUM(bytes_out),0) AS bytes_out
                            FROM events WHERE ts>=? GROUP BY user ORDER BY queries DESC""", (since,)),
            "p95_ms": p95,
        }

    def export_csv(self, since_seconds: int) -> str:
        rows = self._q("SELECT * FROM events WHERE ts>=? ORDER BY ts", (time.time() - since_seconds,))
        buf = io.StringIO()
        if rows:
            w = csv.DictWriter(buf, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        return buf.getvalue()


def read_db_audit(folder: str, since_seconds: int) -> list[dict]:
    """Database-level write attempts, exported to CSV by sql/04_export_write_attempts.sql.

    Expects rows of: ts_utc, user, event, error_number, statement. Missing folder -> [].
    """
    import calendar
    from datetime import datetime

    if not folder:
        return []
    out: list[dict] = []
    cutoff = time.time() - since_seconds
    for path in sorted(Path(folder).glob("*.csv")):
        try:
            with open(path, newline="", encoding="utf-8", errors="replace") as f:
                for row in csv.reader(f):
                    if len(row) < 5 or not row[0][:4].isdigit():
                        continue
                    try:
                        ts = calendar.timegm(datetime.fromisoformat(row[0].strip()[:19]).timetuple())
                    except ValueError:
                        continue
                    if ts >= cutoff:
                        out.append({"ts": ts, "user": row[1].strip(), "channel": "database", "tool": row[2].strip(),
                                    "statement": ",".join(row[4:]).strip()[:STATEMENT_MAX],
                                    "reason": f"Denied by SQL Server (error {row[3].strip()})" if row[3].strip() not in ("", "NULL")
                                              else "Write statement seen by SQL Server"})
        except OSError:
            continue
    return sorted(out, key=lambda r: r["ts"], reverse=True)
