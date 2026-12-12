#!/usr/bin/env bash
# Put the phone demo on a public https address so anyone can scan the QR code, on any network.
# Note: the free tunnel gets a NEW random address on every start (keys are reused), so people
# have to update the URL in their Claude connector after a restart. Avoid restarts during the demo.
# Sample data only: PUBLIC_DEMO=1 refuses to start against a real database. No sign-in, so stop
# it (Ctrl+C) when the demo is over. Needs: brew install cloudflared
# Uses HTTP/2 because guest Wi-Fi often blocks QUIC (UDP).
set -euo pipefail
cd "$(dirname "$0")/.."
command -v cloudflared >/dev/null || { echo "Install cloudflared first: brew install cloudflared"; exit 1; }
mkdir -p var
export PUBLIC_DEMO=1 GATEWAY_BACKEND=sqlite
# Keys are kept in var/demo_keys.env (git-ignored) and reused on every restart, so connectors
# people already added in Claude keep working. Delete that file to issue new keys.
if [ -f var/demo_keys.env ]; then set -a; . var/demo_keys.env; set +a; fi
export ADMIN_KEY="${ADMIN_KEY:-$(python3 -c 'import secrets; print(secrets.token_urlsafe(9))')}"
export MCP_API_KEY="${MCP_API_KEY:-$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')}"
(umask 077; printf 'ADMIN_KEY=%s\nMCP_API_KEY=%s\n' "$ADMIN_KEY" "$MCP_API_KEY" > var/demo_keys.env)
# Everyone using the Claude connector shares one identity, so allow more calls a minute.
export GATEWAY_RATE_LIMIT_PER_MIN="${GATEWAY_RATE_LIMIT_PER_MIN:-300}"
rm -f var/public_url var/tunnel.log

# Demo partner keys for sample partners, so people in the room can try the partner connector.
# Kept in var/demo_partner_keys.txt (git-ignored). Sample data only.
.venv/bin/python - <<'PY'
from pathlib import Path
from gateway import users
out = Path("var/demo_partner_keys.txt")
# Reuse keys from earlier runs so partners' connectors keep working; only create missing ones.
known = dict(l.split(" ", 1) for l in out.read_text().split("\n") if " " in l) if out.exists() else {}
for pid in ("P-035", "P-062", "P-055"):
    if pid in known and users.user_for_key(known[pid]):
        continue
    try:
        known[pid] = users.add_partner(pid)
    except ValueError:
        known[pid] = users.new_key(pid.lower())
out.write_text("\n".join(f"{p} {k}" for p, k in known.items()) + "\n")
out.chmod(0o600)
PY

.venv/bin/python -m gateway.web & WEB=$!
cloudflared tunnel --no-autoupdate --protocol http2 --url "http://localhost:${GATEWAY_WEB_PORT:-8000}" > var/tunnel.log 2>&1 & TUN=$!
trap 'kill $WEB $TUN 2>/dev/null; rm -f var/public_url; echo "Stopped. The public address is gone."' EXIT INT TERM

for _ in $(seq 1 30); do
  URL=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' var/tunnel.log | head -1 || true)
  [ -n "$URL" ] && break; sleep 1
done
[ -n "${URL:-}" ] || { echo "Tunnel didn't start; see var/tunnel.log"; exit 1; }
echo "$URL" > var/public_url
echo
echo "  Public demo:  $URL"
echo "  Show the QR:  http://localhost:${GATEWAY_WEB_PORT:-8000}/qr   (points at the public address)"
echo "  Admin (team only): $URL/admin?key=$ADMIN_KEY"
echo "  Claude connector:  $URL/mcp   (API key, Authorization: Bearer $MCP_API_KEY)"
echo "  Partner connector: $URL/partner-mcp   (each partner's own key; demo keys in var/demo_partner_keys.txt)"
echo "  Connector how-to (shows the keys; team/projector only): $URL/connect?key=$ADMIN_KEY"
echo "  Partner change requests (staff): $URL/requests?key=$ADMIN_KEY"
echo "  Ctrl+C to stop."
wait $WEB
