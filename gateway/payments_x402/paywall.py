"""Wraps chosen MCP tools so each call needs an x402 USDC payment on Solana.

Follows the x402 MCP transport (specs/transports-v2/mcp.md) and the `exact` SVM scheme:
  1. Call with no payment  -> isError result carrying PaymentRequired (structuredContent + JSON text).
     The quote pins a seller memo "hh:<tool>:<request_id>" in accepts[0].extra.memo.
  2. Retry with params._meta["x402/payment"] -> claim the quote (one use only), facilitator /verify,
     run the real tool, facilitator /settle, record the signature, return the data with
     result._meta["x402/payment-response"]. If settlement fails the data is withheld.

The core tool code is untouched: only the registered tool's function is swapped at startup.
"""

from __future__ import annotations

import functools
import json
import logging
import time
from typing import Any

import anyio
from mcp_types import CallToolResult, TextContent

from .config import X402Settings
from .facilitator import Facilitator, FacilitatorError
from .ledger import AlreadyUsed, PaymentLedger

log = logging.getLogger("gateway.payments_x402")
PAYMENT_META = "x402/payment"
RESPONSE_META = "x402/payment-response"


def _error_result(obj: dict) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(obj))],
                          structured_content=obj, is_error=True)


def _payment_from_ctx(ctx: Any) -> dict | None:
    """params._meta["x402/payment"] from the current tools/call, or None."""
    meta = None
    try:
        meta = ctx.request_context.meta
    except Exception:
        meta = None
    if meta is None:
        meta = getattr(getattr(ctx, "_input_params", None), "meta", None)
    if meta is None:
        return None
    if hasattr(meta, "model_dump"):
        meta = meta.model_dump(by_alias=True)
    value = meta.get(PAYMENT_META) if isinstance(meta, dict) else None
    return value if isinstance(value, dict) else None


class PaymentRail:
    def __init__(self, cfg: X402Settings, facilitator: Facilitator, ledger: PaymentLedger):
        self.cfg, self.fac, self.ledger = cfg, facilitator, ledger
        self._fee_payer: str | None = cfg.fee_payer or None

    # --- quotes ---------------------------------------------------------------------------
    def fee_payer(self) -> str:
        if not self._fee_payer:
            self._fee_payer = self.fac.fee_payer(self.cfg.network)
        return self._fee_payer

    def requirements(self, quote: dict) -> dict:
        return {
            "scheme": "exact",
            "network": quote["network"],
            "amount": str(quote["amount"]),
            "asset": quote["asset"],
            "payTo": quote["pay_to"],
            "maxTimeoutSeconds": self.cfg.max_timeout_s,
            "extra": {"feePayer": self.fee_payer(), "memo": quote["memo"]},
        }

    def resource(self, tool: str, description: str = "") -> dict:
        return {"url": f"mcp://tool/{tool}", "description": description[:200] or f"Paid MCP tool {tool}",
                "mimeType": "application/json", "serviceName": "HoustonHungry gateway"}

    def payment_required(self, tool: str, price: int, error: str, description: str = "") -> CallToolResult:
        try:
            fee_payer = self.fee_payer()
        except FacilitatorError as e:
            self.ledger.event("failed", tool=tool, reason=f"facilitator_unavailable: {e}")
            return _error_result({"error": "Payments are unavailable right now. Try again later."})
        q = self.ledger.new_quote(tool, price, self.cfg.asset, self.cfg.network, self.cfg.pay_to)
        quote = {"request_id": q["request_id"], "memo": q["memo"], "amount": price, "asset": self.cfg.asset,
                 "network": self.cfg.network, "pay_to": self.cfg.pay_to}
        req = self.requirements(quote)
        req["extra"]["feePayer"] = fee_payer
        return _error_result({"x402Version": 2, "error": error, "resource": self.resource(tool, description),
                              "accepts": [req]})

    # --- checking a payment ------------------------------------------------------------------
    def check_payment(self, tool: str, payment: dict) -> tuple[dict | None, str]:
        """Server-side checks before the facilitator: returns (quote, "") or (None, reason)."""
        if payment.get("x402Version") != 2:
            return None, "unsupported_x402_version"
        accepted, payload = payment.get("accepted"), payment.get("payload")
        if not isinstance(accepted, dict) or not isinstance(payload, dict) or not isinstance(payload.get("transaction"), str):
            return None, "malformed_payment"
        memo = (accepted.get("extra") or {}).get("memo")
        quote = self.ledger.quote_by_memo(memo) if isinstance(memo, str) else None
        if quote is None or quote["tool"] != tool:
            return None, "unknown_quote"
        if time.time() - quote["ts"] > self.cfg.quote_ttl_s:
            return None, "quote_expired"
        expected = {"scheme": "exact", "network": quote["network"], "asset": quote["asset"],
                    "payTo": quote["pay_to"], "amount": str(quote["amount"])}
        for k, v in expected.items():
            if str(accepted.get(k)) != v:
                return None, f"accepted_{k}_mismatch"
        # Allowlist: only what this server is configured to accept right now.
        if (quote["network"], quote["asset"], quote["pay_to"]) != (self.cfg.network, self.cfg.asset, self.cfg.pay_to):
            return None, "config_changed"
        return quote, ""


def wrap_tool(mcp: Any, name: str, price: int, rail: PaymentRail) -> None:
    tool = mcp._tool_manager.get_tool(name)
    if tool is None:
        raise ValueError(f"X402_PAID_TOOLS names {name!r}, which is not a tool on this server")
    if getattr(tool.fn, "_x402_wrapped", False):
        return
    original, ctx_kw, desc = tool.fn, tool.context_kwarg, tool.description or ""
    cfg, ledger = rail.cfg, rail.ledger

    @functools.wraps(original)
    async def paid(*args: Any, **kwargs: Any) -> Any:
        ctx = kwargs.get(ctx_kw) if ctx_kw else None
        payment = _payment_from_ctx(ctx)
        if payment is None:
            return await anyio.to_thread.run_sync(rail.payment_required, name, price,
                                                  f"This tool costs {cfg.usd(price)} USDC per call. Pay with x402.", desc)
        quote, reason = rail.check_payment(name, payment)
        if quote is None:
            ledger.event("failed", tool=name, reason=reason)
            return await anyio.to_thread.run_sync(rail.payment_required, name, price, f"Payment rejected: {reason}", desc)
        try:
            ledger.claim(quote["request_id"])
        except AlreadyUsed:
            ledger.event("failed", quote["request_id"], name, "quote_already_used")
            return await anyio.to_thread.run_sync(rail.payment_required, name, price, "Payment rejected: quote_already_used", desc)

        requirements = rail.requirements(quote)
        try:
            v = await anyio.to_thread.run_sync(rail.fac.verify, payment, requirements)
        except FacilitatorError as e:
            v = {"isValid": False, "invalidReason": f"facilitator_error: {e}"}
        if not v.get("isValid"):
            ledger.event("failed", quote["request_id"], name, f"verify: {v.get('invalidReason')}")
            return await anyio.to_thread.run_sync(rail.payment_required, name, price,
                                                  f"Payment invalid: {v.get('invalidReason')}", desc)
        ledger.event("verified", quote["request_id"], name)

        result = await original(*args, **kwargs)  # the real, read-only tool

        try:
            s = await anyio.to_thread.run_sync(rail.fac.settle, payment, requirements)
        except FacilitatorError as e:
            s = {"success": False, "errorReason": f"facilitator_error: {e}"}
        if not s.get("success"):
            ledger.event("failed", quote["request_id"], name, f"settle: {s.get('errorReason')}",
                         tx_signature=s.get("transaction") or None)
            # Withhold the tool's output: settlement failed.
            return await anyio.to_thread.run_sync(rail.payment_required, name, price,
                                                  f"Settlement failed: {s.get('errorReason')}", desc)
        try:
            ledger.record_settlement(quote, s.get("payer"), s["transaction"])
        except AlreadyUsed:
            ledger.event("failed", quote["request_id"], name, "duplicate_signature", s["transaction"])
            return _error_result({"error": "Payment already used."})

        out = tool.fn_metadata.convert_result(result)
        receipt = {"success": True, "transaction": s["transaction"], "network": s.get("network", cfg.network),
                   "payer": s.get("payer"), "memo": quote["memo"], "explorer": cfg.explorer_tx(s["transaction"])}
        return out.model_copy(update={"meta": {**(out.meta or {}), RESPONSE_META: receipt}})

    paid._x402_wrapped = True  # type: ignore[attr-defined]
    tool.fn = paid
    tool.description = (desc + f"\n\nPaid tool: {cfg.usd(price)} USDC per call on Solana, paid with x402. "
                        "Call it once to get the price, then retry with the payment in "
                        "_meta[\"x402/payment\"].").strip()
