"""Optional x402 payment rail for the read-only MCP gateway.

Off by default. Nothing in the core imports this package. To offer it, add two lines to
gateway/web.py after the MCP server is set up (see docs/x402.md):

    from gateway.payments_x402 import install_if_enabled
    install_if_enabled(mcp_server.mcp, app, is_admin=is_admin)

With X402_ENABLED unset or false, install_if_enabled() returns None and changes nothing.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from .config import X402Settings
from .facilitator import Facilitator
from .ledger import PaymentLedger
from .paywall import PaymentRail, wrap_tool

log = logging.getLogger("gateway.payments_x402")
__all__ = ["install_if_enabled", "PaymentRail", "X402Settings"]


def install_if_enabled(mcp: Any, app: Any = None, *, is_admin: Callable[[Any], bool] | None = None,
                       settings: X402Settings | None = None, facilitator: Facilitator | None = None,
                       ledger: PaymentLedger | None = None) -> PaymentRail | None:
    cfg = settings or X402Settings()
    if not cfg.enabled:
        return None
    cfg.validate()
    rail = PaymentRail(cfg, facilitator or Facilitator(cfg.facilitator_url, cfg.http_timeout_s),
                       ledger or PaymentLedger(cfg.db_path))
    for name, price in cfg.paid_tools.items():
        wrap_tool(mcp, name, price, rail)
    if app is not None:
        from .web import add_routes
        add_routes(app, rail, is_admin)
    log.warning("x402 payment rail ON: %s on %s, paying %s", ", ".join(cfg.paid_tools), cfg.network, cfg.pay_to)
    return rail
