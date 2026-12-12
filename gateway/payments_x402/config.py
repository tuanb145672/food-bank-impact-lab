"""Settings for the optional x402 payment rail. Everything is off unless X402_ENABLED=true.

Only public values live here: the receiving address is a public key. The server never
holds a private key, because the facilitator signs as fee payer and the payer signs
their own transfer.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent

DEVNET = "solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1"
MAINNET = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"
DEVNET_USDC = "4zMMC9srt5Ri5X14GAgXhaHii3GnPAEERYPJgZJDncDU"
RPC_BY_NETWORK = {DEVNET: "https://api.devnet.solana.com", MAINNET: "https://api.mainnet-beta.solana.com"}


def _bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def parse_paid_tools(raw: str) -> dict[str, int]:
    """"pallets_near_date:10000,list_available_items:5000" -> {name: price in base units}."""
    out: dict[str, int] = {}
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        name, _, price = part.partition(":")
        if not price.strip().isdigit() or int(price) <= 0:
            raise ValueError(f"X402_PAID_TOOLS entry {part!r}: price must be a whole number of base units > 0")
        out[name.strip()] = int(price)
    return out


@dataclass
class X402Settings:
    enabled: bool = field(default_factory=lambda: _bool("X402_ENABLED"))
    network: str = field(default_factory=lambda: os.environ.get("X402_NETWORK", DEVNET))
    allow_mainnet: bool = field(default_factory=lambda: _bool("X402_ALLOW_MAINNET"))
    pay_to: str = field(default_factory=lambda: os.environ.get("X402_PAY_TO", "").strip())
    asset: str = field(default_factory=lambda: os.environ.get("X402_ASSET", DEVNET_USDC).strip())
    asset_decimals: int = field(default_factory=lambda: int(os.environ.get("X402_ASSET_DECIMALS", 6)))
    facilitator_url: str = field(default_factory=lambda: os.environ.get("X402_FACILITATOR_URL", "https://x402.org/facilitator").rstrip("/"))
    # Optional override; normally read from the facilitator's GET /supported.
    fee_payer: str = field(default_factory=lambda: os.environ.get("X402_FEE_PAYER", "").strip())
    paid_tools: dict[str, int] = field(default_factory=lambda: parse_paid_tools(os.environ.get("X402_PAID_TOOLS", "pallets_near_date:10000")))
    rpc_url: str = field(default_factory=lambda: os.environ.get("X402_RPC_URL", ""))
    db_path: Path = field(default_factory=lambda: Path(os.environ.get("X402_DB_PATH", ROOT / "var" / "payments.db")))
    quote_ttl_s: int = field(default_factory=lambda: int(os.environ.get("X402_QUOTE_TTL_SECONDS", 300)))
    max_timeout_s: int = field(default_factory=lambda: int(os.environ.get("X402_MAX_TIMEOUT_SECONDS", 60)))
    http_timeout_s: float = field(default_factory=lambda: float(os.environ.get("X402_HTTP_TIMEOUT_SECONDS", 15)))
    public_url: str = field(default_factory=lambda: os.environ.get("PUBLIC_URL", "").rstrip("/"))

    def __post_init__(self) -> None:
        if not self.rpc_url:
            self.rpc_url = RPC_BY_NETWORK.get(self.network, RPC_BY_NETWORK[DEVNET])

    def validate(self) -> None:
        """Refuse to start on settings that would take money wrongly. Called only when enabled."""
        if not self.network.startswith("solana:"):
            raise ValueError("X402_NETWORK must be a Solana CAIP-2 id")
        if self.network == MAINNET and not self.allow_mainnet:
            raise ValueError("Mainnet is refused unless X402_ALLOW_MAINNET=true")
        if not (32 <= len(self.pay_to) <= 44):
            raise ValueError("X402_PAY_TO must be the receiving wallet's public address")
        if not self.paid_tools:
            raise ValueError("X402_PAID_TOOLS is empty: nothing to charge for")
        if self.network == MAINNET and self.asset == DEVNET_USDC:
            raise ValueError("X402_ASSET is the Devnet USDC mint but X402_NETWORK is mainnet")

    @property
    def cluster(self) -> str:
        return "" if self.network == MAINNET else "devnet"

    def explorer_tx(self, sig: str) -> str:
        q = f"?cluster={self.cluster}" if self.cluster else ""
        return f"https://explorer.solana.com/tx/{sig}{q}"

    def usd(self, base_units: int) -> str:
        return f"${base_units / 10 ** self.asset_decimals:,.{min(self.asset_decimals, 4)}f}"
