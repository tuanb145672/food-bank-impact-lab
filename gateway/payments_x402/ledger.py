"""Payment tracking in a local SQLite file (default var/payments.db). Never stored in Primarius.

Append-only, like gateway/audit.py: rows are never edited or deleted. Each state change is a
new row in `events`. Two tables make double-spending impossible:
  claims       one row per request_id, inserted before /verify (verify-and-consume is atomic)
  settlements  one row per settled payment, UNIQUE on request_id and on tx_signature
"""

from __future__ import annotations

import secrets
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS quotes (
    request_id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    tool TEXT NOT NULL,
    amount INTEGER NOT NULL,
    asset TEXT NOT NULL,
    network TEXT NOT NULL,
    pay_to TEXT NOT NULL,
    memo TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS claims (
    request_id TEXT PRIMARY KEY REFERENCES quotes(request_id),
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settlements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    request_id TEXT NOT NULL UNIQUE REFERENCES quotes(request_id),
    tool TEXT NOT NULL,
    amount INTEGER NOT NULL,
    asset TEXT NOT NULL,
    network TEXT NOT NULL,
    payer TEXT,
    tx_signature TEXT NOT NULL UNIQUE,
    memo TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    request_id TEXT,
    tool TEXT,
    status TEXT NOT NULL,     -- quoted, verified, settled, finalized, failed, reconcile_failed
    reason TEXT,
    tx_signature TEXT
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS settlements_payer ON settlements(payer);
"""
APPEND_ONLY = ["quotes", "claims", "settlements", "events"]


class AlreadyUsed(Exception):
    pass


class PaymentLedger:
    def __init__(self, path: Path | str):
        path = Path(path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        self._db.executescript(SCHEMA)
        for t in APPEND_ONLY:
            self._db.executescript(
                f"CREATE TRIGGER IF NOT EXISTS {t}_no_update BEFORE UPDATE ON {t} "
                f"BEGIN SELECT RAISE(ABORT, 'payments ledger is append-only'); END;"
                f"CREATE TRIGGER IF NOT EXISTS {t}_no_delete BEFORE DELETE ON {t} "
                f"BEGIN SELECT RAISE(ABORT, 'payments ledger is append-only'); END;")

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, args)

    def event(self, status: str, request_id: str | None = None, tool: str | None = None,
              reason: str | None = None, tx_signature: str | None = None) -> None:
        self._exec("INSERT INTO events(ts, request_id, tool, status, reason, tx_signature) VALUES (?,?,?,?,?,?)",
                   (time.time(), request_id, tool, status, (reason or "")[:300] or None, tx_signature))

    def new_quote(self, tool: str, amount: int, asset: str, network: str, pay_to: str) -> dict:
        rid = secrets.token_hex(8)
        memo = f"hh:{tool}:{rid}"[:256]
        self._exec("INSERT INTO quotes VALUES (?,?,?,?,?,?,?,?)",
                   (rid, time.time(), tool, amount, asset, network, pay_to, memo))
        self.event("quoted", rid, tool)
        return {"request_id": rid, "memo": memo}

    def quote_by_memo(self, memo: str) -> dict | None:
        cur = self._exec("SELECT request_id, ts, tool, amount, asset, network, pay_to, memo FROM quotes WHERE memo = ?", (memo,))
        row = cur.fetchone()
        if not row:
            return None
        keys = ["request_id", "ts", "tool", "amount", "asset", "network", "pay_to", "memo"]
        return dict(zip(keys, row))

    def claim(self, request_id: str) -> None:
        """Atomically consume a quote. A second claim of the same quote raises AlreadyUsed."""
        try:
            self._exec("INSERT INTO claims(request_id, ts) VALUES (?, ?)", (request_id, time.time()))
        except sqlite3.IntegrityError as e:
            raise AlreadyUsed(request_id) from e

    def record_settlement(self, quote: dict, payer: str | None, tx_signature: str) -> None:
        try:
            self._exec("INSERT INTO settlements(ts, request_id, tool, amount, asset, network, payer, tx_signature, memo) "
                       "VALUES (?,?,?,?,?,?,?,?,?)",
                       (time.time(), quote["request_id"], quote["tool"], quote["amount"], quote["asset"],
                        quote["network"], payer, tx_signature, quote["memo"]))
        except sqlite3.IntegrityError as e:
            raise AlreadyUsed(tx_signature) from e
        self.event("settled", quote["request_id"], quote["tool"], tx_signature=tx_signature)

    def settlements(self, payer: str | None = None, limit: int = 200) -> list[dict]:
        sql = ("SELECT s.ts, s.request_id, s.tool, s.amount, s.asset, s.network, s.payer, s.tx_signature, s.memo, "
               "(SELECT status FROM events e WHERE e.request_id = s.request_id ORDER BY e.id DESC LIMIT 1) "
               "FROM settlements s")
        args: tuple = ()
        if payer:
            sql += " WHERE s.payer = ?"
            args = (payer,)
        sql += " ORDER BY s.id DESC LIMIT ?"
        keys = ["ts", "request_id", "tool", "amount", "asset", "network", "payer", "tx_signature", "memo", "status"]
        return [dict(zip(keys, r)) for r in self._exec(sql, args + (limit,)).fetchall()]

    def unfinalized(self) -> list[dict]:
        return [s for s in self.settlements(limit=1000) if s["status"] not in ("finalized", "reconcile_failed")]

    def totals(self) -> dict:
        n, amt = self._exec("SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM settlements").fetchone()
        fails = dict(self._exec("SELECT COALESCE(reason, status), COUNT(*) FROM events WHERE status = 'failed' "
                                "GROUP BY 1 ORDER BY 2 DESC LIMIT 10").fetchall())
        return {"payments": n, "amount": amt, "failures_by_reason": fails}
