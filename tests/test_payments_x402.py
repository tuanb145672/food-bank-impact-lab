"""Offline tests for the optional x402 payment rail: a fake facilitator, no network, no chain."""

import json

import anyio
import httpx
import pytest
from mcp import Client

from gateway.payments_x402 import install_if_enabled
from gateway.payments_x402.config import DEVNET, DEVNET_USDC, X402Settings, parse_paid_tools
from gateway.payments_x402.facilitator import Facilitator
from gateway.payments_x402.ledger import PaymentLedger
from gateway.payments_x402.reconcile import check

PAY_TO = "92VFECHBtkqL3shoedeaLEcp7zpckqY5p8KU18bZ3iTU"
FEE_PAYER = "CKPKJWNdJEqa81x7CkZ14BVPiY6y16Sxs7owznqtWYp5"
PAYER = "HBHaPkizYczSRjbd378auY7RKYUjHQ1N9bYRSia1Si5J"


def fake_facilitator(verify_ok=True, settle_ok=True, calls=None):
    calls = calls if calls is not None else []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if req.url.path.endswith("/supported"):
            return httpx.Response(200, json={"kinds": [{"x402Version": 2, "scheme": "exact", "network": DEVNET,
                                                       "extra": {"feePayer": FEE_PAYER}}],
                                             "extensions": [], "signers": {}})
        body = json.loads(req.content)
        assert body["paymentRequirements"]["extra"]["memo"].startswith("hh:")
        if req.url.path.endswith("/verify"):
            return httpx.Response(200, json={"isValid": True, "payer": PAYER} if verify_ok
                                  else {"isValid": False, "invalidReason": "insufficient_funds"})
        if settle_ok:
            return httpx.Response(200, json={"success": True, "transaction": "5sig" + body["paymentRequirements"]["extra"]["memo"][-6:],
                                             "network": DEVNET, "payer": PAYER})
        return httpx.Response(200, json={"success": False, "errorReason": "transaction_failed", "transaction": ""})

    return Facilitator("https://fac.test", client=httpx.Client(transport=httpx.MockTransport(handler))), calls


def settings(tmp_path, **kw):
    s = X402Settings(enabled=True, network=DEVNET, pay_to=PAY_TO, asset=DEVNET_USDC,
                     paid_tools={"pallets_near_date": 10000}, db_path=tmp_path / "payments.db")
    for k, v in kw.items():
        setattr(s, k, v)
    return s


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setenv("DEMO_DB_PATH", str(tmp_path / "demo.db"))
    monkeypatch.setenv("AUDIT_DB_PATH", str(tmp_path / "audit.db"))
    import importlib
    import gateway.config as config
    importlib.reload(config)
    import gateway.mcp_server as mcp_server
    return importlib.reload(mcp_server)


def call(mcp, name, args=None, meta=None):
    async def go():
        async with Client(mcp) as c:
            return await c.call_tool(name, args or {}, meta=meta)
    return anyio.run(go)


def pay_for(first):
    pr = first.structured_content
    return {"x402Version": 2, "resource": pr["resource"], "accepted": pr["accepts"][0],
            "payload": {"transaction": "AAAA"}}


def test_off_by_default_changes_nothing(server, tmp_path, monkeypatch):
    monkeypatch.delenv("X402_ENABLED", raising=False)
    assert install_if_enabled(server.mcp) is None
    r = call(server.mcp, "pallets_near_date", {"days": 3})
    assert not r.is_error


def test_unpaid_call_gets_a_quote(server, tmp_path):
    fac, _ = fake_facilitator()
    install_if_enabled(server.mcp, settings=settings(tmp_path), facilitator=fac)
    r = call(server.mcp, "pallets_near_date", {"days": 3})
    assert r.is_error
    req = r.structured_content["accepts"][0]
    assert req["scheme"] == "exact" and req["network"] == DEVNET and req["amount"] == "10000"
    assert req["payTo"] == PAY_TO and req["asset"] == DEVNET_USDC
    assert req["extra"]["feePayer"] == FEE_PAYER and req["extra"]["memo"].startswith("hh:pallets_near_date:")
    assert json.loads(r.content[0].text)["x402Version"] == 2
    # Free tools are untouched.
    assert not call(server.mcp, "list_available_items").is_error


def test_paid_call_returns_data_and_receipt_once(server, tmp_path):
    fac, calls = fake_facilitator()
    rail = install_if_enabled(server.mcp, settings=settings(tmp_path), facilitator=fac)
    first = call(server.mcp, "pallets_near_date", {"days": 3})
    payment = pay_for(first)
    paid = call(server.mcp, "pallets_near_date", {"days": 3}, meta={"x402/payment": payment})
    assert not paid.is_error
    receipt = paid.meta["x402/payment-response"]
    assert receipt["success"] and receipt["payer"] == PAYER and "explorer.solana.com" in receipt["explorer"]
    assert calls[-2:] == ["/verify", "/settle"]
    rows = rail.ledger.settlements()
    assert len(rows) == 1 and rows[0]["tx_signature"] == receipt["transaction"] and rows[0]["amount"] == 10000
    # Replaying the same payment is refused and does not settle again.
    again = call(server.mcp, "pallets_near_date", {"days": 3}, meta={"x402/payment": payment})
    assert again.is_error and "quote_already_used" in again.structured_content["error"]
    assert calls.count("/settle") == 1


def test_tampered_price_is_refused_before_facilitator(server, tmp_path):
    fac, calls = fake_facilitator()
    install_if_enabled(server.mcp, settings=settings(tmp_path), facilitator=fac)
    payment = pay_for(call(server.mcp, "pallets_near_date"))
    payment["accepted"]["amount"] = "1"
    r = call(server.mcp, "pallets_near_date", meta={"x402/payment": payment})
    assert r.is_error and "accepted_amount_mismatch" in r.structured_content["error"]
    assert "/verify" not in calls


def test_invalid_payment_and_failed_settlement_withhold_data(server, tmp_path):
    fac, _ = fake_facilitator(verify_ok=False)
    install_if_enabled(server.mcp, settings=settings(tmp_path), facilitator=fac)
    r = call(server.mcp, "pallets_near_date", meta={"x402/payment": pay_for(call(server.mcp, "pallets_near_date"))})
    assert r.is_error and "insufficient_funds" in r.structured_content["error"]


def test_failed_settlement_withholds_data(server, tmp_path):
    fac, _ = fake_facilitator(settle_ok=False)
    rail = install_if_enabled(server.mcp, settings=settings(tmp_path), facilitator=fac)
    r = call(server.mcp, "pallets_near_date", meta={"x402/payment": pay_for(call(server.mcp, "pallets_near_date"))})
    assert r.is_error and "Settlement failed" in r.structured_content["error"]
    assert "accepts" in r.structured_content and rail.ledger.settlements() == []


def test_settings_guard_rails(tmp_path):
    with pytest.raises(ValueError):
        settings(tmp_path, network="solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp").validate()  # mainnet refused
    with pytest.raises(ValueError):
        settings(tmp_path, pay_to="").validate()
    with pytest.raises(ValueError):
        parse_paid_tools("pallets_near_date:0.01")  # floats refused
    assert parse_paid_tools("a:10000, b:5") == {"a": 10000, "b": 5}


def test_ledger_is_append_only(tmp_path):
    led = PaymentLedger(tmp_path / "p.db")
    led.new_quote("t", 1, DEVNET_USDC, DEVNET, PAY_TO)
    with pytest.raises(Exception):
        led._exec("DELETE FROM quotes")


def test_reconcile_checks_chain_state():
    s = {"asset": DEVNET_USDC, "amount": 10000, "memo": "hh:t:abc"}
    good = {"meta": {"err": None, "logMessages": ['Program log: Memo (len 8): "hh:t:abc"'],
                     "preTokenBalances": [{"owner": PAY_TO, "mint": DEVNET_USDC, "uiTokenAmount": {"amount": "5"}}],
                     "postTokenBalances": [{"owner": PAY_TO, "mint": DEVNET_USDC, "uiTokenAmount": {"amount": "10005"}}]}}
    assert check(good, s, PAY_TO) == (True, "")
    assert check(None, s, PAY_TO)[0] is None
    short = json.loads(json.dumps(good)); short["meta"]["postTokenBalances"][0]["uiTokenAmount"]["amount"] = "9"
    assert check(short, s, PAY_TO)[0] is False
    nomemo = json.loads(json.dumps(good)); nomemo["meta"]["logMessages"] = []
    assert check(nomemo, s, PAY_TO) == (False, "memo_missing")


def test_web_pages(server, tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    fac, _ = fake_facilitator()
    app = FastAPI()
    install_if_enabled(server.mcp, app, settings=settings(tmp_path), facilitator=fac, is_admin=lambda r: False)
    c = TestClient(app)
    assert c.get("/payments").status_code == 403
    assert "wallet-standard:app-ready" in c.get("/payments/connect").text
    assert c.get("/payments/by-payer", params={"address": PAYER}).json() == {"payments": []}
