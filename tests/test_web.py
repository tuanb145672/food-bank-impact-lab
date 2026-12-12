import importlib
import os

from fastapi.testclient import TestClient


def load_web(monkeypatch, tmp_path, **env):
    monkeypatch.setenv("AUDIT_DB_PATH", str(tmp_path / "audit.db"))
    monkeypatch.setenv("DEMO_DB_PATH", str(tmp_path / "demo.db"))
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    import gateway.config as config
    importlib.reload(config)
    import gateway.web as web
    return importlib.reload(web)


def test_pages_load(monkeypatch, tmp_path):
    web = load_web(monkeypatch, tmp_path)
    c = TestClient(web.app)
    for path in ["/", "/partner?id=P-035", "/order?no=SO900143", "/food", "/sql", "/qr", "/qr.svg",
                 f"/admin?key={web.ADMIN_KEY}"]:
        assert c.get(path).status_code == 200, path
    assert "blocked" in c.post("/sql", data={"sql": "DELETE FROM mcp.orders"}).text


def test_admin_key_locks_admin(monkeypatch, tmp_path):
    web = load_web(monkeypatch, tmp_path, ADMIN_KEY="s3cret")
    c = TestClient(web.app)
    assert c.get("/admin").status_code == 403
    assert c.get("/admin/export.csv").status_code == 403
    assert c.get("/admin?key=wrong").status_code == 403
    assert 'href="/admin"' not in c.get("/").text
    assert c.get("/admin?key=s3cret").status_code == 200
    assert c.get("/admin").status_code == 200  # cookie remembered


def test_admin_locked_without_admin_key(monkeypatch, tmp_path):
    monkeypatch.delenv("ADMIN_KEY", raising=False)
    web = load_web(monkeypatch, tmp_path)
    c = TestClient(web.app)
    assert web.ADMIN_KEY  # a random key was made
    assert c.get("/admin").status_code == 403
    assert c.get("/admin/export.csv").status_code == 403


def test_public_demo_refuses_sqlserver(monkeypatch, tmp_path):
    import pytest
    with pytest.raises(SystemExit):
        load_web(monkeypatch, tmp_path, PUBLIC_DEMO="1", GATEWAY_BACKEND="sqlserver")
    os.environ.pop("GATEWAY_BACKEND", None)


def test_mcp_endpoint_needs_api_key(monkeypatch, tmp_path):
    web = load_web(monkeypatch, tmp_path, MCP_API_KEY="k123", ADMIN_KEY="adm")
    with TestClient(web.app) as c:
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "t", "version": "1"}}}
        hdr = {"accept": "application/json, text/event-stream"}
        assert c.post("/mcp", json=init, headers=hdr).status_code == 401
        assert c.post("/mcp", json=init, headers={**hdr, "authorization": "Bearer wrong"}).status_code == 401
        r = c.post("/mcp", json=init, headers={**hdr, "authorization": "Bearer k123"})
        assert r.status_code == 200, r.text
        assert "k123" not in c.get("/connect").text
        assert "k123" in c.get("/connect?key=adm").text
