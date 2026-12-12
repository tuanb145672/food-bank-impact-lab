"""Read-only connections to Primarius (or the demo stand-in).

Layer 2 of 3 (see SECURITY.md): every query runs inside a transaction that is
always rolled back, never committed, with lock and query timeouts, a row cap and
at most N queries at once. Results are cached briefly to keep load off Primarius.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Any

import sqlglot

from .config import Settings, settings as default_settings


class GatewayDBError(Exception):
    pass


@dataclass
class Result:
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    ms: float
    cached: bool = False

    def as_dicts(self) -> list[dict]:
        return [dict(zip(self.columns, r)) for r in self.rows]


class _Cache:
    def __init__(self, seconds: int):
        self.seconds = seconds
        self._d: dict[tuple, tuple[float, Result]] = {}
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            hit = self._d.get(key)
            if hit and time.monotonic() - hit[0] < self.seconds:
                return hit[1]
            self._d.pop(key, None)
            return None

    def put(self, key, value: Result):
        with self._lock:
            if len(self._d) > 500:
                self._d.clear()
            self._d[key] = (time.monotonic(), value)


class Backend:
    """Run one read-only T-SQL SELECT. Subclasses only differ in how they connect."""

    name = "base"

    def __init__(self, cfg: Settings):
        self.cfg = cfg
        self._slots = threading.BoundedSemaphore(cfg.max_concurrent)
        self._waiting = 0
        self._wait_lock = threading.Lock()
        self._cache = _Cache(cfg.cache_seconds)
        self.last_latency_ms: float | None = None

    @property
    def queue_depth(self) -> int:
        return self._waiting

    def query(self, tsql: str, params: tuple = (), use_cache: bool = True) -> Result:
        key = (tsql, params)
        if use_cache and self.cfg.cache_seconds > 0:
            hit = self._cache.get(key)
            if hit:
                return Result(hit.columns, hit.rows, hit.truncated, 0.0, cached=True)
        with self._wait_lock:
            self._waiting += 1
        acquired = self._slots.acquire(timeout=self.cfg.query_timeout_s)
        with self._wait_lock:
            self._waiting -= 1
        if not acquired:
            raise GatewayDBError("The gateway is busy. Try again in a moment.")
        try:
            start = time.perf_counter()
            cols, rows, truncated = self._run(tsql, params)
            ms = (time.perf_counter() - start) * 1000
            self.last_latency_ms = ms
        finally:
            self._slots.release()
        res = Result(cols, rows, truncated, ms)
        if use_cache and self.cfg.cache_seconds > 0:
            self._cache.put(key, res)
        return res

    def ping(self) -> bool:
        try:
            self.query("SELECT 1 AS ok", use_cache=False)
            return True
        except Exception:
            return False

    def _run(self, tsql: str, params: tuple):
        raise NotImplementedError


class SqliteDemoBackend(Backend):
    """Demo database built from demo_data/*.csv, attached read-only as schema `mcp`."""

    name = "sqlite-demo"

    def __init__(self, cfg: Settings):
        super().__init__(cfg)
        from . import demo_db
        demo_db.ensure(cfg.demo_data_dir, cfg.demo_db_path)

    def _run(self, tsql: str, params: tuple):
        sql = sqlglot.transpile(tsql, read="tsql", write="sqlite")[0]
        con = sqlite3.connect("file::memory:", uri=True, timeout=self.cfg.lock_timeout_ms / 1000, check_same_thread=False)
        try:
            con.execute(f"ATTACH DATABASE 'file:{self.cfg.demo_db_path}?mode=ro' AS mcp")
            con.execute("PRAGMA query_only = ON")
            deadline = time.monotonic() + self.cfg.query_timeout_s
            con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
            con.execute("BEGIN")
            try:
                cur = con.execute(sql, params)
                cols = [d[0] for d in cur.description or []]
                rows = [list(r) for r in cur.fetchmany(self.cfg.max_rows + 1)]
            finally:
                con.rollback()  # always roll back, never commit
        except sqlite3.Error as e:
            raise GatewayDBError(str(e)) from e
        finally:
            con.close()
        return cols, rows[: self.cfg.max_rows], len(rows) > self.cfg.max_rows


class SqlServerBackend(Backend):
    """Primarius on SQL Server (2012+) or the Docker stand-in, through pyodbc."""

    name = "sqlserver"

    def _connect(self):
        import pyodbc  # only needed for SQL Server

        if not self.cfg.mssql_password:
            raise GatewayDBError("MSSQL_PASSWORD is not set (put it in the environment, not in a file in git).")
        conn_str = (
            f"DRIVER={{{self.cfg.mssql_driver}}};SERVER={self.cfg.mssql_server};"
            f"DATABASE={self.cfg.mssql_database};UID={self.cfg.mssql_user};PWD={self.cfg.mssql_password};"
            f"Encrypt={'yes' if self.cfg.mssql_encrypt else 'no'};"
            f"TrustServerCertificate={'yes' if self.cfg.mssql_trust_cert else 'no'};"
            "ApplicationIntent=ReadOnly;APP=mcp-gateway"
        )
        con = pyodbc.connect(conn_str, autocommit=False, timeout=self.cfg.query_timeout_s)
        con.timeout = self.cfg.query_timeout_s
        return con

    def _run(self, tsql: str, params: tuple):
        iso = self.cfg.isolation.upper()
        if iso not in {"READ COMMITTED", "READ UNCOMMITTED"}:
            raise GatewayDBError("GATEWAY_ISOLATION must be READ COMMITTED or READ UNCOMMITTED.")
        try:
            con = self._connect()
        except GatewayDBError:
            raise
        except Exception as e:
            raise GatewayDBError(f"Could not connect to SQL Server: {e}") from e
        try:
            cur = con.cursor()
            cur.execute(f"SET LOCK_TIMEOUT {int(self.cfg.lock_timeout_ms)}")
            cur.execute(f"SET TRANSACTION ISOLATION LEVEL {iso}")
            cur.execute(tsql, params)
            cols = [d[0] for d in cur.description or []]
            rows = [list(r) for r in cur.fetchmany(self.cfg.max_rows + 1)]
            return cols, rows[: self.cfg.max_rows], len(rows) > self.cfg.max_rows
        except Exception as e:
            raise GatewayDBError(str(e)) from e
        finally:
            try:
                con.rollback()  # always roll back, never commit
            finally:
                con.close()


def make_backend(cfg: Settings | None = None) -> Backend:
    cfg = cfg or default_settings
    if cfg.backend == "sqlserver":
        return SqlServerBackend(cfg)
    return SqliteDemoBackend(cfg)
