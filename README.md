# Primarius read-only gateway

**Team:** [team name]
**Problem:** Partner ordering
**Built at:** Houston Claude Code Impact Lab, December 12, 2026

## In one line

The Programs Facilitator answers "what happened to my order?" and "where's my truck?" in seconds. They ask Claude, which reads Primarius through a gateway that can never change anything.

## Who it's for

**The Programs Facilitator**, who takes most partner calls. Today a partner calls because an item disappeared from their order, the truck isn't there at 8:30, or they want to know what "PROTEIN ASST FRZ" is. Answering means digging through Primarius screens and delivery sheets one at a time. With this, they type a partner ID (or ask Claude in plain English) and see the partner's orders, what was cut and why, and the two-hour window the driver actually works to.

## What it does

An MCP server lets Claude (Claude Code or Claude Desktop) query Primarius **read-only**. Read-only is enforced in three places: the database login, the connection, and the app. Every query is logged. Any write attempt is blocked and shown on an admin page. A phone-friendly demo page with a QR code lets anyone in the room try the same lookups on invented sample data.

## How to try it

**Demo on sample data (no Docker, about 2 minutes):**

1. `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
   (On an older Intel Mac, add `--only-binary=cryptography,pydantic-core,cffi,rpds-py` if `cryptography` fails to build.)
2. `.venv/bin/python -m gateway.web`
3. Open the printed `/qr` address on a laptop screen. People scan it with a phone on the same Wi-Fi.
4. Try partner `P-035`, order `SO900143`, or the "Try to delete orders" button. Then open `/admin` to see the blocked write attempt.

Optional: `export ANTHROPIC_API_KEY=...` before step 2 turns on the **Ask Claude** box.

**If phones can't reach the laptop** (guest Wi-Fi often blocks device-to-device traffic): install `cloudflared` and run `scripts/public_demo.sh`. It puts the demo on a temporary public `https://….trycloudflare.com` address, points the QR code at it, locks `/admin` behind a key it prints, and refuses to run against anything but the sample data. Press Ctrl+C after the demo to take it down.

**Connect Claude to the MCP server (sample data):**

```bash
.venv/bin/python -m gateway.mcp_server          # Streamable HTTP on http://<host>:8001/mcp
claude mcp add --transport http primarius http://localhost:8001/mcp
```

Or let Claude Code start it over stdio itself:
`claude mcp add primarius -- /full/path/.venv/bin/python -m gateway.mcp_server --stdio` (run from this folder).

**Use it inside Claude (claude.ai or Claude Desktop) as a custom connector:** run `scripts/public_demo.sh` and open the `/connect?key=…` link it prints for step-by-step instructions to show the room. In Claude: Customize → Connectors → + Add → Add custom connector, paste `https://<public address>/mcp`, choose **API key** (sent as `Authorization: Bearer`), and paste the key the script printed. Claude connects from Anthropic's cloud, so the server has to be on a public https address: fine for the sample data, and the API key keeps strangers out. Free accounts can add one custom connector; on Team/Enterprise an owner adds it for the organization.

**SQL Server dev stack (needs Docker):** `cp .env.example .env`, set `SA_PASSWORD` and `MCP_READER_PASSWORD`, then `docker compose up --build`. This loads the CSVs into a SQL Server container and runs the same `sql/` scripts the DBA will run.

**Tests:** `.venv/bin/python -m pytest -q`

## What's real and what's faked

**Works today (tested on sample data):**

- MCP server with 9 read-only tools: `list_available_items`, `inventory_vs_portal`, `pallets_near_date`, `order_status`, `partner_orders`, `partner_capacity`, `delivery_window`, `describe_views`, `query_views`
- SQL guard: one `SELECT` over `mcp.*` views only. Writes, `SELECT INTO`, multiple statements, system tables, linked servers, `OPENROWSET`/`OPENQUERY`, `xp_`/`sp_`, and `WAITFOR` are blocked and logged. `TOP 1000` is added or capped.
- Every query runs in a transaction that is always rolled back. It has a lock timeout, a query timeout, a 1,000-row cap, at most 3 queries at once, a 3-minute cache, and a limit of 60 calls a minute per user.
- With the app guard switched off, the demo database still refuses writes (tested)
- Append-only audit log in a local SQLite file (never in Primarius), plus an admin page with write attempts, usage by tool and user, p95 latency, bytes, health, and CSV export
- Phone demo page plus QR code. Optional "Ask Claude" using the same tools.

**Written but not yet run against SQL Server** (no Docker on the build laptop):

- `SqlServerBackend` (pyodbc), the `sql/` scripts, `docker-compose.yml`, `scripts/load_sqlserver.py`
- Reading database-level write attempts from CSV (`DB_AUDIT_DIR`, exported by `sql/04`). Tested with a fake CSV only.

**Not built yet:**

- Microsoft 365 / Entra ID sign-in (OAuth 2.1 + PKCE). The demo has no sign-in: each browser gets a random ID.
- Windows service install, TLS on the endpoints, email alerts on write attempts

**Data:** `demo_data/` holds invented sample exports from the event's builder pack (no real partners, people or donors). The demo database `var/primarius_demo.db` is built from them on first run.

## How it works

```
 Staff PC (Claude Code / Desktop)          Gateway host (office network only)               SQL Server (Primarius)
 ┌──────────────────────────────┐   MCP    ┌──────────────────────────────────────┐  1433   ┌───────────────────────┐
 │ Claude ── MCP client         │ ───────► │ mcp_server.py  (9 read-only tools)    │ ──────► │ schema mcp: VIEWS only │
 └──────────────────────────────┘          │   └ guard.py   (one SELECT, mcp.*)    │ mcp_    │ login mcp_reader:      │
 Phone (same Wi-Fi) ── demo page ───────►  │ web.py  demo page · /admin · /qr       │ reader  │  SELECT on mcp only,   │
                                           │ db.py   rollback-only, timeouts, cap   │         │  DENY all writes/DDL   │
                                           │ audit.py  SQLite audit log (local)     │ ◄─────  │ XE session: write      │
                                           └──────────────────────────────────────┘ CSV export│  attempts → .xel → CSV │
```

`tools.py` holds the tools, shared by the MCP server, the demo page and Ask Claude. In demo mode, `db.py` attaches a SQLite file built from the CSVs, read-only, under the schema name `mcp`, so the same `SELECT ... FROM mcp.orders` works on both.

## What the food bank would need to use this

1. **A yes from the food bank and the Primarius vendor to read the database directly.** The Problem 3 brief says Primarius can't be connected to. This design needs that rule changed, for read-only access only. Until then, the demo runs on exports.
2. **A DBA (in-house or the vendor) to:** map the views in `sql/01` to the real Primarius tables (every spot is marked `>>> DBA MAP <<<`), then run `sql/01–03`. Each has a rollback script.
3. **A small Windows server or VM on the office network** to run the gateway, and a firewall rule so only that host reaches SQL Server on 1433.
4. **IT** to register the gateway in Entra ID once sign-in is built (next phase).
5. **Switching from sample data to live** is a config change only: set `GATEWAY_BACKEND=sqlserver` and the `MSSQL_*` settings (password from the environment or Windows Credential Manager, never a file in git).
6. **Owner:** [named food bank staff member, to be filled in]. Runs it: Programs staff, who have Claude.

## What we'd build next

1. **Entra ID sign-in** for the MCP endpoint and admin page (groups `Primarius-MCP-Users` and `Primarius-MCP-Admins`, MFA via Conditional Access). Then which Claude client the office uses: Claude Code reaches an internal address directly, while Claude Desktop and claude.ai connectors may connect from Anthropic's cloud, which can't reach an office-only server, so those would need a local stdio bridge on each PC.
2. **A "before the truck" draft message per partner** (what was cut, the real delivery window), for staff to review and send. Built from `order_status` and `delivery_window`.

## Team

- [Name], [what you did]
- [Name], [what you did]
