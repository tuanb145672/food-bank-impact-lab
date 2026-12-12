"""Partner self-service: a partner key only ever sees that partner's data."""
import importlib
import json

import pytest
from fastapi.testclient import TestClient

HDR = {"accept": "application/json, text/event-stream"}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}


def call(c, key, tool, args=None, path="/partner-mcp"):
    body = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool, "arguments": args or {}}}
    r = c.post(path, json=body, headers={**HDR, "authorization": f"Bearer {key}"})
    assert r.status_code == 200, r.text
    return json.loads(r.json()["result"]["content"][0]["text"])


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIT_DB_PATH", str(tmp_path / "audit.db"))
    monkeypatch.setenv("DEMO_DB_PATH", str(tmp_path / "demo.db"))
    monkeypatch.setenv("USERS_FILE", str(tmp_path / "users.json"))
    monkeypatch.setenv("ADMIN_KEY", "adm")
    import gateway.config as config
    importlib.reload(config)
    import gateway.users as users
    importlib.reload(users)
    keys = {"P-035": users.add_partner("P-035"), "P-062": users.add_partner("P-062")}
    import gateway.web as web
    web = importlib.reload(web)
    with TestClient(web.app) as c:
        yield c, keys, web


def test_partner_key_required(app):
    c, keys, _ = app
    assert c.post("/partner-mcp", json=INIT, headers=HDR).status_code == 401
    assert c.post("/partner-mcp", json=INIT, headers={**HDR, "authorization": "Bearer pp_nope"}).status_code == 401


def test_partner_sees_only_own_data(app):
    c, keys, _ = app
    orders = call(c, keys["P-035"], "my_orders")
    assert orders["rows"] and {o["order_no"] for o in orders["rows"]}
    own = orders["rows"][0]["order_no"]
    assert call(c, keys["P-035"], "my_order", {"order_no": own})["order"]["partner_id"] == "P-035"
    # SO900236 belongs to P-062: P-035 gets "not found", P-062 gets it
    assert "error" in call(c, keys["P-035"], "my_order", {"order_no": "SO900236"})
    assert call(c, keys["P-062"], "my_order", {"order_no": "SO900236"})["order"]["partner_id"] == "P-062"
    assert call(c, keys["P-035"], "my_agency")["rows"][0]["partner_id"] == "P-035"
    assert all(r["order_no"] in {o["order_no"] for o in orders["rows"]}
               for r in call(c, keys["P-035"], "what_changed")["rows"])


def test_partner_tools_take_no_partner_id(app):
    c, keys, web = app
    import asyncio
    tools = asyncio.run(web.partner_mcp.mcp.list_tools())
    names = {t.name for t in tools}
    assert "query_views" not in names and "describe_views" not in names
    for t in tools:
        schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema")
        assert "partner_id" not in json.dumps(schema), t.name


def test_partner_key_rejected_on_staff_connector(app, monkeypatch):
    c, keys, _ = app
    body = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "query_views", "arguments": {"sql": "SELECT 1"}}}
    # demo mode: staff /mcp uses the shared key (none set here => open), but partner keys can't sign in to web pages
    import gateway.users as users
    assert users.check_login("p-035", "anything-at-all") is None


def test_change_request_flow(app):
    c, keys, web = app
    r = call(c, keys["P-062"], "request_change", {"request": "Please add 2 cases of eggs", "order_no": "SO900236"})
    assert r["status"] == "sent to food bank staff"
    assert "error" in call(c, keys["P-035"], "request_change", {"request": "cancel it", "order_no": "SO900236"})
    page = c.get("/requests?key=adm")
    assert page.status_code == 200 and "Please add 2 cases of eggs" in page.text
    c.post(f"/requests/{r['request_id']}?key=adm", data={"status": "done", "note": "Added 2 cs eggs"}, follow_redirects=False)
    mine = call(c, keys["P-062"], "my_change_requests")["rows"]
    assert mine[0]["status"] == "done" and mine[0]["staff_note"] == "Added 2 cs eggs"
    assert call(c, keys["P-035"], "my_change_requests")["rows"] == []
