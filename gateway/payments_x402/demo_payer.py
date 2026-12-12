"""Demo agent that pays for an x402 MCP tool on Solana Devnet. For testing only.

    pip install -r gateway/payments_x402/requirements-client.txt
    X402_PAYER_KEYPAIR=~/x402-devnet/demo-payer.json \
      python -m gateway.payments_x402.demo_payer --url http://localhost:8000/mcp --tool pallets_near_date

Reads a throwaway Devnet keypair (a JSON array of 64 numbers, like solana-keygen writes).
Never point this at a wallet holding real funds. It refuses prices above --max-usdc.

What it does, following the x402 exact SVM spec:
  1. calls the tool with no payment and reads the PaymentRequired quote
  2. builds a v0 transaction: SetComputeUnitLimit, SetComputeUnitPrice, TransferChecked
     (payer USDC -> payTo USDC), then a Memo carrying extra.memo; fee payer = facilitator
  3. signs it as the payer only (partially signed), base64-encodes it
  4. retries the same tools/call with _meta["x402/payment"] and prints the data and receipt
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import struct
from pathlib import Path

import httpx
from mcp import Client
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import MessageV0, to_bytes_versioned
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import VersionedTransaction

TOKEN_PROGRAM = Pubkey.from_string("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA")
ATA_PROGRAM = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
MEMO_PROGRAM = Pubkey.from_string("MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr")
COMPUTE_BUDGET = Pubkey.from_string("ComputeBudget111111111111111111111111111111")
RPC = {"solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1": "https://api.devnet.solana.com"}


def ata(owner: Pubkey, mint: Pubkey) -> Pubkey:
    return Pubkey.find_program_address([bytes(owner), bytes(TOKEN_PROGRAM), bytes(mint)], ATA_PROGRAM)[0]


def build_payment(payer: Keypair, req: dict, rpc_url: str, decimals: int = 6) -> str:
    mint, pay_to = Pubkey.from_string(req["asset"]), Pubkey.from_string(req["payTo"])
    fee_payer = Pubkey.from_string(req["extra"]["feePayer"])
    amount = int(req["amount"])
    blockhash = req["extra"].get("recentBlockhash")
    if not blockhash:
        r = httpx.post(rpc_url, json={"jsonrpc": "2.0", "id": 1, "method": "getLatestBlockhash",
                                      "params": [{"commitment": "finalized"}]}, timeout=15).json()
        blockhash = r["result"]["value"]["blockhash"]
    ixs = [
        Instruction(COMPUTE_BUDGET, bytes([2]) + struct.pack("<I", 20_000), []),         # SetComputeUnitLimit
        Instruction(COMPUTE_BUDGET, bytes([3]) + struct.pack("<Q", 1), []),              # SetComputeUnitPrice
        Instruction(TOKEN_PROGRAM, bytes([12]) + struct.pack("<QB", amount, decimals), [  # TransferChecked
            AccountMeta(ata(payer.pubkey(), mint), is_signer=False, is_writable=True),
            AccountMeta(mint, is_signer=False, is_writable=False),
            AccountMeta(ata(pay_to, mint), is_signer=False, is_writable=True),
            AccountMeta(payer.pubkey(), is_signer=True, is_writable=False),
        ]),
        Instruction(MEMO_PROGRAM, req["extra"]["memo"].encode(), []),                    # Memo, after the transfer
    ]
    msg = MessageV0.try_compile(fee_payer, ixs, [], Hash.from_string(blockhash))
    keys = list(msg.account_keys)
    sigs = [Signature.default()] * msg.header.num_required_signatures
    sigs[keys.index(payer.pubkey())] = payer.sign_message(to_bytes_versioned(msg))
    return base64.b64encode(bytes(VersionedTransaction.populate(msg, sigs))).decode()


def _structured(result) -> dict:
    if result.structured_content:
        return result.structured_content
    try:
        return json.loads(result.content[0].text)
    except Exception:
        return {}


async def run(url: str, tool: str, args: dict, max_usdc: float) -> None:
    key_path = Path(os.path.expanduser(os.environ["X402_PAYER_KEYPAIR"]))
    payer = Keypair.from_bytes(bytes(json.loads(key_path.read_text())))
    async with Client(url) as session:
        if True:
            first = await session.call_tool(tool, args)
            pr = _structured(first)
            if not first.is_error or "accepts" not in pr:
                print("No payment needed:", pr or first.content)
                return
            req = next(a for a in pr["accepts"] if a["scheme"] == "exact" and a["network"].startswith("solana:"))
            if int(req["amount"]) > max_usdc * 1_000_000:
                raise SystemExit(f"Price {req['amount']} base units is over --max-usdc {max_usdc}")
            print(f"Paying {int(req['amount']) / 1e6} USDC to {req['payTo']} (memo {req['extra']['memo']})")
            tx_b64 = build_payment(payer, req, RPC.get(req["network"], os.environ.get("X402_RPC_URL", "")))
            payment = {"x402Version": 2, "resource": pr["resource"], "accepted": req, "payload": {"transaction": tx_b64}}
            paid = await session.call_tool(tool, args, meta={"x402/payment": payment})
            print(json.dumps({"is_error": paid.is_error, "receipt": (paid.meta or {}).get("x402/payment-response"),
                              "data": _structured(paid)}, indent=2)[:4000])


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://localhost:8000/mcp")
    p.add_argument("--tool", default="pallets_near_date")
    p.add_argument("--args", default="{}", help='JSON tool arguments, e.g. \'{"days": 5}\'')
    p.add_argument("--max-usdc", type=float, default=0.10)
    a = p.parse_args()
    asyncio.run(run(a.url, a.tool, json.loads(a.args), a.max_usdc))


if __name__ == "__main__":
    main()
