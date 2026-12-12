"""Partner self-service: lookups locked to ONE partner, plus change requests for staff to review.

The partner ID never comes from the partner or from Claude. It comes from the partner's connector key
(see web.py), so a partner can't ask about anyone else's orders. Order lookups for another partner's
order answer "not found" so they don't even confirm the order exists.

Change requests are stored in the gateway's own local file (var/change_requests.db), never in
Primarius. Staff review them and make any change in Primarius themselves.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from .tools import READ_ONLY_NOTE, Gateway

PARTNER_NOTE = ("This is your agency's own information only. Nothing here can change an order. "
                "To ask for a change, use request_change: food bank staff review it and confirm.")


class ChangeRequests:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._con = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._con.execute("""CREATE TABLE IF NOT EXISTS change_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, partner_id TEXT NOT NULL,
            order_no TEXT, request TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new',
            handled_by TEXT, handled_ts REAL, staff_note TEXT)""")

    def add(self, partner_id: str, order_no: str | None, request: str) -> int:
        with self._lock:
            cur = self._con.execute("INSERT INTO change_requests (ts, partner_id, order_no, request) VALUES (?,?,?,?)",
                                    (time.time(), partner_id, order_no, request[:1000]))
            return cur.lastrowid

    def list(self, status: str | None = None, partner_id: str | None = None, limit: int = 200) -> list[dict]:
        sql = "SELECT * FROM change_requests WHERE (? IS NULL OR status = ?) AND (? IS NULL OR partner_id = ?) ORDER BY ts DESC LIMIT ?"
        with self._lock:
            cur = self._con.execute(sql, (status, status, partner_id, partner_id, limit))
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def set_status(self, req_id: int, status: str, by: str, note: str = "") -> bool:
        if status not in {"new", "done", "declined"}:
            raise ValueError("status must be new, done or declined")
        with self._lock:
            cur = self._con.execute("UPDATE change_requests SET status=?, handled_by=?, handled_ts=?, staff_note=? WHERE id=?",
                                    (status, by, time.time(), note[:500], req_id))
            return cur.rowcount == 1


class PartnerDesk:
    """Every method takes the partner_id resolved from the connector key, never from user input."""

    def __init__(self, gw: Gateway, requests: ChangeRequests):
        self.gw = gw
        self.requests = requests

    def _k(self, pid: str) -> dict:
        return {"user": pid.lower(), "channel": "partner", "session": pid.lower()}

    def _owns(self, pid: str, order_no: str) -> bool:
        r = self.gw._run("partner_check_order", "SELECT order_no FROM mcp.orders WHERE order_no = ? AND partner_id = ?",
                         ((order_no or "").strip().upper(), pid), **self._k(pid))
        return bool(r.get("rows"))

    def my_info(self, pid: str) -> dict:
        r = self.gw.partner_capacity(pid, **self._k(pid))
        r["note"] = PARTNER_NOTE
        return r

    def my_orders(self, pid: str, date_from: str | None = None, date_to: str | None = None) -> dict:
        r = self.gw.partner_orders(pid, date_from, date_to, **self._k(pid))
        r["note"] = PARTNER_NOTE
        return r

    def my_order(self, pid: str, order_no: str) -> dict:
        if not self._owns(pid, order_no):
            return {"error": f"No order {order_no} found for your agency. Check the number on your confirmation."}
        r = self.gw.order_status(order_no, **self._k(pid))
        r["note"] = PARTNER_NOTE
        return r

    def what_changed(self, pid: str, date_from: str | None = None) -> dict:
        sql = ("SELECT o.order_no, o.requested_date, l.description, l.cases_ordered, l.cases_released, "
               "l.cases_picked, l.line_result, l.removal_reason FROM mcp.order_lines l "
               "JOIN mcp.orders o ON o.order_no = l.order_no WHERE o.partner_id = ? "
               "AND l.line_result IN ('removed', 'reduced', 'short at pick', 'added by warehouse from comment') "
               "AND (? IS NULL OR o.requested_date >= ?) ORDER BY o.requested_date DESC, o.order_no")
        r = self.gw._run("partner_what_changed", sql, (pid, date_from, date_from), **self._k(pid),
                         args={"from": date_from})
        r["note"] = PARTNER_NOTE
        return r

    def my_delivery(self, pid: str, date: str | None = None) -> dict:
        r = self.gw.delivery_window(pid, date, **self._k(pid))
        r["note"] = ("window_given is the two-hour window the driver actually works to. "
                     "time_partner_chose is the time picked at checkout. " + PARTNER_NOTE)
        return r

    def food_list(self, pid: str, category: str | None = None, storage: str | None = None) -> dict:
        return self.gw.list_available_items(category, storage, **self._k(pid))

    def request_change(self, pid: str, request: str, order_no: str | None = None) -> dict:
        request = (request or "").strip()
        if len(request) < 3:
            return {"error": "Say what you'd like changed, e.g. 'add 2 cases of eggs' or 'cancel the oats'."}
        if order_no and not self._owns(pid, order_no):
            return {"error": f"No order {order_no} found for your agency."}
        req_id = self.requests.add(pid, (order_no or "").strip().upper() or None, request)
        self.gw.audit.log(kind="query", tool="request_change", rows=1, statement=request[:500], **self._k(pid))
        return {"request_id": req_id, "status": "sent to food bank staff",
                "note": "Not changed yet. Staff will review it and confirm. Nothing in your order changes "
                        "until they do."}

    def my_requests(self, pid: str) -> dict:
        rows = self.requests.list(partner_id=pid, limit=50)
        return {"rows": [{k: r[k] for k in ("id", "order_no", "request", "status", "staff_note")} | {
            "sent": time.strftime("%Y-%m-%d %H:%M", time.localtime(r["ts"]))} for r in rows], "note": PARTNER_NOTE}


def default_requests_path(gw: Gateway) -> Path:
    return Path(gw.cfg.audit_db_path).parent / "change_requests.db"


__all__ = ["PartnerDesk", "ChangeRequests", "READ_ONLY_NOTE"]
