"""Pages for the payment rail, added to the FastAPI app only when the rail is on.

  /payments           staff view: totals, recent payments with Solana Explorer links (admin only
                      when an is_admin check is passed in)
  /payments/connect   connect a Solana wallet (Wallet Standard: Phantom, Solflare, Backpack...)
                      and see that address's own payments. Asks the wallet to sign nothing.
  /payments/by-payer  JSON used by the connect page
"""

from __future__ import annotations

import html
import time
from typing import Any, Callable

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>
body{{font-family:system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;color:#1d2433}}
table{{border-collapse:collapse;width:100%;font-size:14px}}td,th{{border-bottom:1px solid #e3e6ec;padding:6px 8px;text-align:left}}
code{{font-size:12px}}.muted{{color:#667}}button{{padding:8px 14px;border-radius:8px;border:1px solid #889;background:#fff;cursor:pointer;margin:4px}}
</style></head><body>{body}</body></html>"""


def _rows(rail, items: list[dict]) -> str:
    cfg = rail.cfg
    if not items:
        return "<p class='muted'>No payments yet.</p>"
    out = ["<table><tr><th>When (UTC)</th><th>Tool</th><th>Amount</th><th>Payer</th><th>Status</th><th>Transaction</th></tr>"]
    for s in items:
        sig = html.escape(s["tx_signature"])
        out.append(
            f"<tr><td>{time.strftime('%Y-%m-%d %H:%M', time.gmtime(s['ts']))}</td><td>{html.escape(s['tool'])}</td>"
            f"<td>{cfg.usd(s['amount'])}</td><td><code>{html.escape((s['payer'] or '')[:8])}…</code></td>"
            f"<td>{html.escape(s['status'] or '')}</td>"
            f"<td><a href='{html.escape(cfg.explorer_tx(s['tx_signature']))}' target='_blank' rel='noopener'>{sig[:10]}…</a></td></tr>")
    out.append("</table>")
    return "".join(out)


CONNECT_JS = """
<script>
const wallets = [];
function register(...ws) {
  for (const w of ws) {
    const solana = (w.chains || []).some(c => c.startsWith('solana:'));
    if (solana && w.features && w.features['standard:connect'] && !wallets.includes(w)) wallets.push(w);
  }
  render(); return () => {};
}
window.addEventListener('wallet-standard:register-wallet', e => { try { e.detail({ register }); } catch (_) {} });
window.dispatchEvent(new CustomEvent('wallet-standard:app-ready', { detail: { register } }));
function render() {
  const box = document.getElementById('wallets');
  box.innerHTML = wallets.length ? '' : '<p class="muted">No Solana wallet found in this browser. Install Phantom or Solflare.</p>';
  for (const w of wallets) {
    const b = document.createElement('button'); b.textContent = 'Connect ' + w.name;
    b.onclick = () => connect(w); box.appendChild(b);
  }
}
async function connect(w) {
  const { accounts } = await w.features['standard:connect'].connect();
  const address = accounts[0] && accounts[0].address;
  if (!address) return;
  document.getElementById('who').textContent = 'Connected: ' + address;
  const r = await fetch('by-payer?address=' + encodeURIComponent(address));
  const data = await r.json();
  const t = document.getElementById('mine');
  if (!data.payments.length) { t.innerHTML = '<p class="muted">No payments from this wallet yet.</p>'; return; }
  t.innerHTML = '<table><tr><th>When (UTC)</th><th>Tool</th><th>Amount</th><th>Status</th><th>Transaction</th></tr>' +
    data.payments.map(p => `<tr><td>${new Date(p.ts*1000).toISOString().slice(0,16).replace('T',' ')}</td><td>${p.tool}</td>` +
      `<td>${p.amount_display}</td><td>${p.status||''}</td><td><a target="_blank" rel="noopener" href="${p.explorer}">${p.tx_signature.slice(0,10)}…</a></td></tr>`).join('') + '</table>';
}
setTimeout(render, 300);
</script>"""


def add_routes(app: Any, rail, is_admin: Callable[[Request], bool] | None = None) -> None:
    cfg, ledger = rail.cfg, rail.ledger

    @app.get("/payments", response_class=HTMLResponse)
    def payments_page(request: Request):
        if is_admin is not None and not is_admin(request):
            raise HTTPException(status_code=403, detail="Admins only")
        t = ledger.totals()
        fails = "".join(f"<li>{html.escape(str(k))}: {v}</li>" for k, v in t["failures_by_reason"].items()) or "<li>none</li>"
        body = (f"<h1>x402 payments</h1><p>{t['payments']} payments, {cfg.usd(t['amount'])} total, network "
                f"<code>{html.escape(cfg.network)}</code>, paid to <code>{html.escape(cfg.pay_to)}</code>.</p>"
                f"<p class='muted'>Every row is a public Solana transaction; its memo carries the request ID.</p>"
                f"{_rows(rail, ledger.settlements())}<h3>Refusals by reason</h3><ul>{fails}</ul>"
                f"<p><a href='/payments/connect'>Connect a wallet</a></p>")
        return HTMLResponse(PAGE.format(title="x402 payments", body=body))

    @app.get("/payments/connect", response_class=HTMLResponse)
    def connect_page():
        body = ("<h1>Connect a Solana wallet</h1><p class='muted'>Shows the payments made from your wallet. "
                "Nothing is signed and nothing is sent.</p><div id='wallets'></div><p id='who'></p><div id='mine'></div>"
                + CONNECT_JS)
        return HTMLResponse(PAGE.format(title="Connect wallet", body=body))

    @app.get("/payments/by-payer")
    def by_payer(address: str = ""):
        address = address.strip()
        if not (32 <= len(address) <= 44) or not address.isalnum():
            return JSONResponse({"payments": []})
        items = [{**s, "amount_display": cfg.usd(s["amount"]), "explorer": cfg.explorer_tx(s["tx_signature"])}
                 for s in ledger.settlements(payer=address, limit=100)]
        return JSONResponse({"payments": items})
