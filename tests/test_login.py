"""Sign-in: username + password for the web pages, a personal key per person for /mcp."""
import importlib

import pytest
from fastapi.testclient import TestClient

INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
CALL = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "partner_capacity", "arguments": {"partner_id": "P-035"}}}
HDR = {"accept": "application/json, text/event-stream"}


def load(monkeypatch, tmp_path, **env):
    monkeypatch.setenv("AUDIT_DB_PATH", str(tmp_path / "audit.db"))
    monkeypatch.setenv("DEMO_DB_PATH", str(tmp_path / "demo.db"))
    monkeypatch.setenv("USERS_FILE", str(tmp_path / "users.json"))
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    import gateway.config as config
    importlib.reload(config)
    import gateway.users as users
    importlib.reload(users)
    return users


def web(monkeypatch):
    import gateway.web as w
    return importlib.reload(w)


def test_refuses_to_start_without_accounts(monkeypatch, tmp_path):
    load(monkeypatch, tmp_path, REQUIRE_LOGIN="1")
    with pytest.raises(SystemExit):
        web(monkeypatch)


def test_real_database_always_needs_login(monkeypatch, tmp_path):
    load(monkeypatch, tmp_path, GATEWAY_BACKEND="sqlserver", REQUIRE_LOGIN="0")
    with pytest.raises(SystemExit):
        web(monkeypatch)
    monkeypatch.setenv("GATEWAY_BACKEND", "sqlite")


def test_passwords_are_hashed_and_checked(monkeypatch, tmp_path):
    users = load(monkeypatch, tmp_path)
    key = users.add_user("maria", "a-long-password-1", admin=True)
    raw = (tmp_path / "users.json").read_text()
    assert "a-long-password-1" not in raw and key not in raw
    assert users.check_login("maria", "a-long-password-1") == {"user": "maria", "admin": True}
    assert users.check_login("maria", "wrong-password!!") is None
    assert users.check_login("nobody", "a-long-password-1") is None
    assert users.user_for_key(key)["user"] == "maria"
    with pytest.raises(ValueError):
        users.add_user("short", "tooshort")


def test_web_login_flow_and_mcp_keys(monkeypatch, tmp_path):
    users = load(monkeypatch, tmp_path, REQUIRE_LOGIN="1")
    key_m = users.add_user("maria", "a-long-password-1", admin=True)
    key_j = users.add_user("jose", "another-password-2")
    w = web(monkeypatch)
    with TestClient(w.app) as c:
        r = c.get("/partner?id=P-035", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login")
        assert c.post("/sql", data={"sql": "SELECT 1"}).status_code == 401
        assert c.post("/login", data={"username": "jose", "password": "nope-nope-nope"}).status_code == 401
        r = c.post("/login", data={"username": "jose", "password": "another-password-2", "next": "/partner?id=P-035"},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/partner?id=P-035"
        assert c.get("/partner?id=P-035").status_code == 200
        assert c.get("/admin").status_code == 403          # jose isn't an admin
        assert "jose · Sign out" in c.get("/").text
        c.get("/logout")
        assert c.get("/", follow_redirects=False).status_code == 303

        # /mcp: shared or wrong keys fail; each person's key works and is logged under their name
        assert c.post("/mcp", json=INIT, headers=HDR).status_code == 401
        assert c.post("/mcp", json=INIT, headers={**HDR, "authorization": "Bearer pd_wrong"}).status_code == 401
        assert c.post("/mcp", json=INIT, headers={**HDR, "authorization": f"Bearer {key_m}"}).status_code == 200
        r = c.post("/mcp", json=CALL, headers={**HDR, "authorization": f"Bearer {key_m}"})
        assert r.status_code == 200, r.text
        rows = w.gw.audit._q("SELECT user, channel FROM events WHERE tool='partner_capacity' AND channel='mcp'")
        assert rows and rows[-1]["user"] == "maria"


def test_lockout_after_five_wrong_passwords(monkeypatch, tmp_path):
    users = load(monkeypatch, tmp_path, REQUIRE_LOGIN="1")
    users.add_user("maria", "a-long-password-1")
    w = web(monkeypatch)
    c = TestClient(w.app)
    for _ in range(5):
        c.post("/login", data={"username": "maria", "password": "wrong-wrong-wrong"})
    assert c.post("/login", data={"username": "maria", "password": "a-long-password-1"}).status_code == 429
