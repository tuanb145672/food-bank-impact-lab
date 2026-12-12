"""Re-check settled payments against the chain at `finalized` commitment.

    python -m gateway.payments_x402.reconcile          # once
    python -m gateway.payments_x402.reconcile --loop   # every 60 s

For each settlement not yet finalized, reads the transaction from Solana RPC and checks, from
chain state only: no error, the receiving wallet's USDC balance rose by at least the amount,
and the memo is in the logs. Passing rows get a `finalized` event; failing rows get
`reconcile_failed`. A transaction the RPC can't return yet is left for the next run:
missing history is not proof that a payment didn't happen.
"""

from __future__ import annotations

import sys
import time

import httpx

from .config import X402Settings
from .ledger import PaymentLedger


def _token_delta(meta: dict, owner: str, mint: str) -> int:
    def total(key: str) -> int:
        return sum(int(b["uiTokenAmount"]["amount"]) for b in meta.get(key) or []
                   if b.get("owner") == owner and b.get("mint") == mint)
    return total("postTokenBalances") - total("preTokenBalances")


def check(tx: dict, s: dict, pay_to: str) -> tuple[bool | None, str]:
    """(True, "") ok, (False, reason) bad, (None, reason) not decidable yet."""
    if tx is None:
        return None, "not_found_at_finalized_yet"
    meta = tx.get("meta") or {}
    if meta.get("err") is not None:
        return False, f"transaction_error: {meta['err']}"
    delta = _token_delta(meta, pay_to, s["asset"])
    if delta < int(s["amount"]):
        return False, f"receiver_got_{delta}_expected_{s['amount']}"
    if not any(s["memo"] in line for line in meta.get("logMessages") or []):
        return False, "memo_missing"
    return True, ""


def run_once(cfg: X402Settings, ledger: PaymentLedger, client: httpx.Client | None = None) -> dict:
    client = client or httpx.Client(timeout=cfg.http_timeout_s)
    counts = {"finalized": 0, "failed": 0, "pending": 0}
    for s in ledger.unfinalized():
        body = {"jsonrpc": "2.0", "id": 1, "method": "getTransaction",
                "params": [s["tx_signature"], {"encoding": "jsonParsed", "commitment": "finalized",
                                               "maxSupportedTransactionVersion": 1}]}
        try:
            tx = client.post(cfg.rpc_url, json=body).json().get("result")
        except Exception:
            counts["pending"] += 1
            continue
        ok, reason = check(tx, s, cfg.pay_to)
        if ok is None:
            counts["pending"] += 1
        elif ok:
            ledger.event("finalized", s["request_id"], s["tool"], tx_signature=s["tx_signature"])
            counts["finalized"] += 1
        else:
            ledger.event("reconcile_failed", s["request_id"], s["tool"], reason, s["tx_signature"])
            counts["failed"] += 1
    return counts


def main() -> None:
    cfg = X402Settings()
    ledger = PaymentLedger(cfg.db_path)
    while True:
        print(run_once(cfg, ledger), flush=True)
        if "--loop" not in sys.argv:
            break
        time.sleep(60)


if __name__ == "__main__":
    main()
