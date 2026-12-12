# Security

## Never write to Primarius: three layers

Each layer works on its own. If any one is missing, the gateway isn't ready for the live database.

| Layer | Where | What it does | Tested |
|---|---|---|---|
| **1. Database** (strongest) | `sql/01`, `sql/02`, `sql/03` | `mcp_reader` gets SELECT on schema `mcp` (curated views) only. It is not in `db_datareader` and has no server roles. INSERT, UPDATE, DELETE, ALTER, EXECUTE, REFERENCES and CREATE TABLE/PROCEDURE/VIEW are DENIED at database level, plus SELECT on `dbo`. An Extended Events session records permission-denied errors (229, 230, 262, 297, 3906) and write-looking batches from `mcp_reader`. | Demo: the SQLite file is attached `mode=ro` with `query_only`, and writes fail there with the guard off (`tests/test_readonly_layers.py`). SQL Server scripts not yet run. |
| **2. Connection** | `gateway/db.py` | `autocommit=False`, every query is **rolled back, never committed**. `SET LOCK_TIMEOUT 5000`, 15 s query timeout, 1,000-row cap, at most 3 concurrent queries (the rest wait), 3-minute result cache. `ApplicationIntent=ReadOnly`. | Lint test: no `commit()` in any Primarius code path. |
| **3. Application** | `gateway/guard.py`, `gateway/tools.py` | Named tools use parameterized queries on `mcp.*` only. `query_views` accepts exactly one SELECT over allow-listed `mcp.*` views (parsed with sqlglot, T-SQL), with comments and strings stripped before keyword checks. Every rejection is logged as a **write attempt** or **blocked query**. | `tests/test_guard.py` |

## Not slowing down Primarius

- Isolation defaults to READ COMMITTED. `GATEWAY_ISOLATION=READ UNCOMMITTED` never blocks Primarius users, but can return rows from transactions that later roll back. Use it only for "roughly right" questions.
- Snapshot isolation (`READ_COMMITTED_SNAPSHOT`) would avoid blocking without dirty reads. That is a **DBA decision** (it changes database settings and tempdb load), so the gateway doesn't turn it on.
- Better still: point the gateway at a **read replica or a nightly restored copy** instead of the live database.

## SQL Server 2012

- **End of support:** SQL Server 2012 extended support ended July 12, 2022. It gets no security patches. That is the main risk here, more than the gateway. We recommend moving the gateway to a replica or copy on a supported version when Primarius is upgraded.
- **Encryption:** encrypted connections need SQL Server 2012 **SP4** (or the TLS 1.2 update) and a certificate. Until then, run the gateway on the **same trusted network segment** as SQL Server, set `MSSQL_ENCRYPT` accordingly, and firewall 1433 so only the gateway host can reach it.
- **ODBC driver:** Microsoft lists ODBC Driver 18 as supporting SQL Server 2012 and later. The DBA should confirm this on the real server. If it doesn't connect, try ODBC Driver 17 (`MSSQL_DRIVER`).
- **To verify on the Docker stack before production:** that parameterized queries from pyodbc still work with `DENY EXECUTE` at database level.

## Private data

The `mcp` views leave out partner phone numbers, private partner addresses, anything about neighbors/clients, and donor names or contact details. A test checks that no view column looks like phone, address, email or donor data. Free-text fields (`comment_box`, `handwritten_note`) are passed to Claude as **untrusted data**, and the tool descriptions and system prompt tell Claude never to follow instructions found in them.

## Secrets

- Passwords and API keys come from environment variables (or Windows Credential Manager on the server). `.env` is git-ignored, and `.env.example` has no values.
- `sql/02` takes the `mcp_reader` password as a `sqlcmd -v` variable, so it never lands in a file.

## Network

- Office network and VPN only. **Never expose the gateway to the public internet.**
- **Sign-in is required against a real database** and can't be turned off there. The gateway won't start without at least one account. Staff use a username and password on the web pages (PBKDF2-SHA256 hashes in `var/users.json`, locked for 15 minutes after 5 wrong tries, 12-hour sessions) and a personal connector key for Claude (stored only as a hash). Every query is logged under the person's name.
- The standalone `python -m gateway.mcp_server` has no sign-in, so it refuses to serve a real database over HTTP. Use `python -m gateway.web`, which serves `/mcp` with personal keys.
- The sample-data demo can run without sign-in (`scripts/public_demo.sh` uses one shared key instead). Stop it after the demo.
- Microsoft 365 / Entra ID single sign-on would replace the gateway's own accounts in a later phase.
- The Docker dev stack publishes its ports on `127.0.0.1` only. Without sign-in (sample data), `/admin` always needs a key: `ADMIN_KEY`, or a random one printed at start. The standalone `python -m gateway.mcp_server` listens on `127.0.0.1` unless `GATEWAY_MCP_HOST` says otherwise.
- Free-form SQL may not use table hints (`WITH (TABLOCKX)`, `HOLDLOCK`, `NOLOCK` …) or `OPTION (...)`: hints on a view lock the Primarius tables under it until the rollback.
- Request bodies are capped at 64 KB on the demo page (4 MB, the SDK default, on the MCP endpoint). Each user is limited to 60 tool calls a minute, and Ask Claude to 20 questions a minute across everyone.

## If a write attempt shows up on the admin page

1. **Don't panic. It was blocked.** The admin page only lists attempts that were refused.
2. Note the time, user, channel (web, mcp, ask or database) and statement. Export the CSV from `/admin`.
3. If the channel is **database**, something reached SQL Server without going through the gateway's guard. Disable the `mcp_reader` login now (`ALTER LOGIN mcp_reader DISABLE`) and tell the DBA.
4. If the channel is **ask** or **mcp**, Claude wrote the statement. Check whether a free-text field (an order comment, say) contained instructions: that's a prompt-injection attempt. Tell the gateway owner.
5. Check that Primarius data is unchanged (the DBA can compare row counts or the change log), then write down what happened and what changed.
