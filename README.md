# Primarius read-only gateway

**Team:** HungryHouston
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

**SQL Server dev stack (needs Docker):** `cp .env.example .env`, set `SA_PASSWORD`, `MCP_READER_PASSWORD` and `SESSION_SECRET`, create the first account with `docker compose run --rm gateway python -m gateway.users add <your-name> --admin`, then `docker compose up --build`. This loads the CSVs into a SQL Server container and runs the same `sql/` scripts the DBA will run.

**Tests:** `.venv/bin/python -m pytest -q`

## What's real and what's faked

**Works today (tested on sample data):**

- MCP server with 9 read-only tools: `list_available_items`, `inventory_vs_portal`, `pallets_near_date`, `order_status`, `partner_orders`, `partner_capacity`, `delivery_window`, `describe_views`, `query_views`
- SQL guard: one `SELECT` over `mcp.*` views only. Writes, `SELECT INTO`, multiple statements, system tables, linked servers, `OPENROWSET`/`OPENQUERY`, `xp_`/`sp_`, and `WAITFOR` are blocked and logged. `TOP 1000` is added or capped.
- Every query runs in a transaction that is always rolled back. It has a lock timeout, a query timeout, a 1,000-row cap, at most 3 queries at once, a 3-minute cache, and a limit of 60 calls a minute per user.
- With the app guard switched off, the demo database still refuses writes (tested)
- Append-only audit log in a local SQLite file (never in Primarius), plus an admin page with write attempts, usage by tool and user, p95 latency, bytes, health, and CSV export
- Phone demo page plus QR code. Optional "Ask Claude" using the same tools.
- Sign-in: username and password for the web pages, a personal key per person for Claude. Always on against a real database (see [Sign-in and accounts](#sign-in-and-accounts)).
- Claude custom connector at `/mcp` on the same address as the web pages
- Partner connector at `/partner-mcp`: each partner sees only its own orders, deliveries and change requests (tested), and sends change requests that staff approve on `/requests`

**Written but not yet run against SQL Server** (no Docker on the build laptop):

- `SqlServerBackend` (pyodbc), the `sql/` scripts, `docker-compose.yml`, `scripts/load_sqlserver.py`
- Reading database-level write attempts from CSV (`DB_AUDIT_DIR`, exported by `sql/04`). Tested with a fake CSV only.

**Not built yet:**

- Microsoft 365 / Entra ID single sign-on (OAuth 2.1 + PKCE). Today's sign-in uses the gateway's own accounts.
- TLS on the gateway itself (put it behind IIS or another reverse proxy with the food bank's certificate), email alerts on write attempts

**Data:** `demo_data/` holds invented sample exports from the event's builder pack (no real partners, people or donors). The demo database `var/primarius_demo.db` is built from them on first run.

## How it works

```
 Staff PC                                   Gateway host (office network)                    SQL Server (Primarius)
 ┌───────────────────────────────┐          ┌──────────────────────────────────────┐  1433   ┌───────────────────────┐
 │ Browser ── sign in ───────────│────────► │ web.py   pages · /login · /admin      │ ──────► │ schema mcp: VIEWS only │
 │ Claude ── personal key ───────│── /mcp ► │ mcp_server.py  9 read-only tools      │ mcp_    │ login mcp_reader:      │
 └───────────────────────────────┘          │   └ guard.py   one SELECT, mcp.* only │ reader  │  SELECT on mcp only,   │
                                            │ db.py    rollback-only, timeouts, cap │         │  DENY all writes/DDL   │
                                            │ users.py accounts (hashed passwords)  │ ◄─────  │ XE session: write      │
                                            │ audit.py SQLite audit log (local)     │CSV export│  attempts → .xel → CSV │
                                            └──────────────────────────────────────┘         └───────────────────────┘
```

`tools.py` holds the tools, shared by the web pages, the MCP endpoint and Ask Claude. In demo mode, `db.py` attaches a SQLite file built from the CSVs, read-only, under the schema name `mcp`, so the same `SELECT ... FROM mcp.orders` works on both.

## Partners use it from Claude

Partner agencies can check their own orders in Claude instead of phoning the food bank. Each partner adds its **own connector** at `https://<gateway address>/partner-mcp`, with its own key.

- **Only its own data.** The key decides which partner it is. No partner tool takes a partner ID, so a partner can't ask about anyone else. Another partner's order number answers "not found". There's no free-form SQL for partners.
- **What a partner can ask:** "Where's my truck tomorrow?" (`my_delivery`), "Why was my order short?" (`what_changed`, `my_order`), "What can I order?" (`food_list`), "What's on file for us?" (`my_agency`), "Show my orders" (`my_orders`).
- **Changes without a phone call.** "Please add 2 cases of eggs" becomes a **change request** (`request_change`). It goes to a queue that staff see on the **Requests** page (`/requests`) and in Claude (`list_change_requests`). Staff make the change in Primarius, then mark it done or declined with a note. The partner sees the answer with `my_change_requests`. **Nothing a partner does changes Primarius.**
- **Create a partner's key:** `python -m gateway.users add-partner P-035`. It prints the key once; give it to the partner privately. To cut access: `new-key p-035` or `remove p-035`. Partner accounts can't sign in to the staff web pages.
- **Partners need Claude** (a free account allows one custom connector). Partners without Claude still get their answers the usual way, by phone.

## Sign-in and accounts

- **When it's on:** always when `GATEWAY_BACKEND=sqlserver`. The gateway refuses to start against a real database without at least one account, and sign-in can't be switched off there. On the sample data it's off unless you set `REQUIRE_LOGIN=1`.
- **Web pages:** username and password. Passwords are hashed (PBKDF2-SHA256, random salt) in `var/users.json`, which git ignores. After 5 wrong tries, the account is locked for 15 minutes. Sessions last 12 hours.
- **Claude:** each person gets their **own connector key** when their account is created. Claude sends it as `Authorization: Bearer <key>`. The audit log shows who ran each query, and removing a person or issuing them a new key cuts their access.
- **Admins** (`--admin`) can open `/admin`. Everyone else gets the lookups only.

Manage accounts from a terminal in the project folder:

```bash
python -m gateway.users add maria --admin   # asks for a password (10+ characters), prints maria's connector key once
python -m gateway.users add jose            # a regular staff account
python -m gateway.users list
python -m gateway.users passwd jose         # set a new password
python -m gateway.users new-key jose        # new connector key; the old one stops working
python -m gateway.users remove jose
```

Give each person their connector key privately (not by email to a group). Set `SESSION_SECRET` to a long random value on the server so sign-ins survive restarts.

## Reuse this codebase

The pieces are small and separate, so another food bank, or another problem, can reuse them.

| File | What it does | Change it when… |
|---|---|---|
| `gateway/views.py` | The list of views the gateway may read, with their columns | You expose a new table or column |
| `sql/01_create_mcp_schema_and_views.sql` | The same views, for SQL Server (the DBA runs it) | Same as above: keep both in sync (a test checks this) |
| `gateway/tools.py` | The lookups: each one is a parameterized `SELECT` on `mcp.*` | You add or change a question staff can ask |
| `gateway/mcp_server.py` | Exposes the tools to Claude | You add a tool (one small function each) |
| `gateway/ask.py` | The optional "Ask Claude" box on the web page | You add a tool and want the box to use it too |
| `gateway/guard.py` | The free-form SQL check | Rarely. Keep it strict. |
| `gateway/db.py` | Read-only connections (SQLite demo, SQL Server) | You need another database type |
| `gateway/web.py` + `templates/` | Web pages, sign-in, admin page, QR, `/mcp` | You change what staff see |
| `gateway/users.py` | Accounts, passwords, connector keys | Rarely |
| `demo_data/*.csv` | Sample exports the demo database is built from | You demo with other (made-up) data |

**To add a new lookup**, for example "partners with a cancelled distribution this week":
1. If it needs a new table, add it to `VIEWS` in `views.py`, put a matching CSV in `demo_data/`, and add the view to `sql/01_…sql`.
2. Add a method to `Gateway` in `tools.py` that runs one parameterized `SELECT ... FROM mcp.<view> WHERE ... = ?` through `self._run(...)`.
3. Register it in `mcp_server.py` with `@mcp.tool(annotations=RO)` and a plain-language description (Claude reads it), and optionally add it to `TOOLS` in `ask.py`.
4. Run `.venv/bin/python -m pytest -q`. The tests check the guard, the read-only layers, that no view leaks private columns, and that `sql/01` matches `views.py`.

**To reuse it on a different database** (not Primarius): write the views in `sql/01` against that database's tables, keeping the output column names. Nothing else changes. For a database other than SQL Server, add a backend class in `db.py` next to `SqlServerBackend` that keeps the same rules: read-only login, always roll back, timeouts, row cap.

## Connect it to your real database

Do these in order. Steps 1–3 need the food bank's database admin (DBA), in-house or the Primarius vendor.

1. **Get a yes.** Reading Primarius directly needs approval from the food bank and the Primarius vendor (the event brief says Primarius can't be connected to). Read-only is the only mode this gateway supports. If you can, point it at a **read replica or a nightly copy** instead of the live database.
2. **The DBA creates the views.** Open `sql/01_create_mcp_schema_and_views.sql`. At every `>>> DBA MAP <<<`, replace the dev table (`dbo.p3_orders` and so on) with the real Primarius table and columns, keeping the output column names. Leave out anything private: partner phone numbers, private addresses, neighbor or client records, donor details. Then run it.
3. **The DBA creates the read-only login and the write-attempt audit.** The password is passed on the command line, so it never lands in a file:
   ```
   sqlcmd -S <server> -d <PrimariusDb> -E -i sql\02_create_readonly_login.sql -v MCP_READER_PASSWORD="<strong password>" PRIMARIUS_DB=<PrimariusDb>
   sqlcmd -S <server> -E -i sql\03_audit_write_attempts.sql -v AUDIT_DIR="D:\mcp_audit"
   ```
   Check it as `mcp_reader`: `SELECT TOP 5 * FROM mcp.orders` works, `DELETE FROM mcp.orders` and `SELECT * FROM dbo.<any table>` both fail. Each script has a rollback (`01_rollback.sql` and so on).
4. **Set up the gateway host:** a small Windows server or VM on the office network. Install Python 3.12+ and [Microsoft ODBC Driver 18 for SQL Server](https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server) (if it won't connect to SQL Server 2012, use Driver 17). Then:
   ```
   git clone <this repo> partner-desk && cd partner-desk
   python -m venv .venv
   .venv\Scripts\pip install -r requirements-sqlserver.txt
   ```
   Ask IT for a firewall rule so **only this host** can reach SQL Server on port 1433.
5. **Configure it with environment variables** (system environment or the service's settings, never a file in git). `.env.example` lists them all:
   ```
   GATEWAY_BACKEND=sqlserver
   MSSQL_SERVER=<sql-server-host>,1433
   MSSQL_DATABASE=<PrimariusDb>
   MSSQL_USER=mcp_reader
   MSSQL_PASSWORD=<the password from step 3>
   MSSQL_ENCRYPT=true                  # needs SQL Server 2012 SP4 or the TLS 1.2 update + a certificate
   SESSION_SECRET=<long random string>
   ```
6. **Create accounts** (this is the login and password): `.venv\Scripts\python -m gateway.users add <admin-name> --admin`, then one account per staff member. Note each person's connector key.
7. **Start it:** `.venv\Scripts\python -m gateway.web`. It refuses to start without accounts. To run it as a Windows service that starts on boot, use [NSSM](https://nssm.cc/):
   ```
   nssm install PartnerDesk "C:\partner-desk\.venv\Scripts\python.exe" "-m gateway.web"
   nssm set PartnerDesk AppDirectory "C:\partner-desk"
   nssm set PartnerDesk AppEnvironmentExtra GATEWAY_BACKEND=sqlserver MSSQL_SERVER=... MSSQL_PASSWORD=... SESSION_SECRET=...
   nssm start PartnerDesk
   ```
8. **Staff use it:**
   - **Browser:** `http://<gateway-host>:8000`, then sign in.
   - **Claude Code** (connects from the staff member's own PC, so an office address works): `claude mcp add --transport http partner-desk http://<gateway-host>:8000/mcp --header "Authorization: Bearer <their key>"`
   - **claude.ai / Claude Desktop custom connectors** connect from Anthropic's cloud, not the office, so they need a public `https://` address on port 443. **Don't put real Primarius data on a public address** unless IT agrees. If they do, it should sit behind the food bank's own domain and certificate, with Anthropic's IP addresses allow-listed. Otherwise use Claude Code or the web pages.
9. **Check it:** sign in, look up a partner, then try the "delete" example on the Query page. `/admin` should show one blocked write attempt and nothing else. Set up `sql/04_export_write_attempts.sql` as a SQL Agent job writing CSVs into `DB_AUDIT_DIR`, so database-level denials show on `/admin` too.
10. **To switch back to the sample data:** set `GATEWAY_BACKEND=sqlite`. **To remove it from Primarius entirely:** the DBA runs `03_rollback.sql`, `02_rollback.sql`, then `01_rollback.sql`.

## What the food bank would need to use this

1. **A yes from the food bank and the Primarius vendor to read the database directly.** The Problem 3 brief says Primarius can't be connected to. This design needs that rule changed, for read-only access only. Until then, the demo runs on exports.
2. **A DBA (in-house or the vendor) to:** map the views in `sql/01` to the real Primarius tables (every spot is marked `>>> DBA MAP <<<`), then run `sql/01–03`. Each has a rollback script.
3. **A small Windows server or VM on the office network** to run the gateway, and a firewall rule so only that host reaches SQL Server on 1433.
4. **An admin at the food bank** to create staff accounts (`python -m gateway.users add`).
5. **Switching from sample data to live** is a config change, plus accounts: follow [Connect it to your real database](#connect-it-to-your-real-database).
6. **Owner:** [named food bank staff member, to be filled in]. Runs it: Programs staff, who have Claude.

## What we'd build next

1. **Microsoft 365 / Entra ID single sign-on** in place of the gateway's own accounts (groups `Primarius-MCP-Users` and `Primarius-MCP-Admins`, MFA via Conditional Access), so staff use their work login and leavers lose access automatically.
2. **A "before the truck" draft message per partner** (what was cut, the real delivery window), for staff to review and send. Built from `order_status` and `delivery_window`.

## Team

- Christian Arceo (@HomeTownHer0), optional x402 payment rail on Solana (`gateway/payments_x402/`, off by default, changes no core files): lets an AI agent pay for and complete a request in one step, with no account or invoice, which could make ordering simpler. The payer chooses how: an agent can pay automatically within a spend cap, or a person can approve each payment in their own wallet first. Setup in [docs/x402.md](docs/x402.md).
- [Name], [what you did]
