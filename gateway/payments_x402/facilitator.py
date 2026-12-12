"""Minimal client for an x402 V2 facilitator: GET /supported, POST /verify, POST /settle.

Fails closed: a timeout, a non-200 or a malformed body is treated as "not paid".
"""

from __future__ import annotations

from typing import Any

import httpx


class FacilitatorError(Exception):
    pass


class Facilitator:
    def __init__(self, base_url: str, timeout_s: float = 15, client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=timeout_s)
        self._supported: dict | None = None

    def _get(self, path: str) -> dict:
        try:
            r = self._client.get(self.base_url + path)
            r.raise_for_status()
            body = r.json()
        except Exception as e:  # network, HTTP or JSON error
            raise FacilitatorError(f"GET {path} failed: {type(e).__name__}") from e
        if not isinstance(body, dict):
            raise FacilitatorError(f"GET {path}: malformed response")
        return body

    def _post(self, path: str, payload: dict, requirements: dict) -> dict:
        body = {"x402Version": 2, "paymentPayload": payload, "paymentRequirements": requirements}
        try:
            r = self._client.post(self.base_url + path, json=body)
            data = r.json()
        except Exception as e:
            raise FacilitatorError(f"POST {path} failed: {type(e).__name__}") from e
        if not isinstance(data, dict):
            raise FacilitatorError(f"POST {path}: malformed response")
        return data

    def supported(self, refresh: bool = False) -> dict:
        if self._supported is None or refresh:
            self._supported = self._get("/supported")
        return self._supported

    def fee_payer(self, network: str) -> str:
        """The facilitator's fee-payer address for `exact` on this network."""
        sup = self.supported()
        for kind in sup.get("kinds") or []:
            if kind.get("scheme") == "exact" and kind.get("network") == network:
                fp = (kind.get("extra") or {}).get("feePayer")
                if fp:
                    return fp
        signers = (sup.get("signers") or {}).get("solana:*") or (sup.get("signers") or {}).get(network) or []
        if signers:
            return signers[0]
        raise FacilitatorError(f"facilitator does not list exact on {network}")

    def verify(self, payload: dict, requirements: dict) -> dict[str, Any]:
        data = self._post("/verify", payload, requirements)
        if data.get("isValid") is not True:
            data.setdefault("invalidReason", "invalid")
            data["isValid"] = False
        return data

    def settle(self, payload: dict, requirements: dict) -> dict[str, Any]:
        data = self._post("/settle", payload, requirements)
        if data.get("success") is not True or not data.get("transaction"):
            data["success"] = False
            data.setdefault("errorReason", "settlement_failed")
        return data
