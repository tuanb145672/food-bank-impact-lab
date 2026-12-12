"""Demo web page (phone-friendly) + admin page + QR code.

Run:  python -m gateway.web
Then open http://<this computer's address>:8000/qr on a laptop screen and scan it with a phone
on the same Wi-Fi. Office network only: never expose this to the public internet.
"""

from __future__ import annotations

import io
import os
import secrets
import socket
import time
from pathlib import Path
from urllib.parse import quote

from contextlib import asynccontextmanager

import segno
from mcp.server.transport_security import TransportSecuritySettings
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from . import ask as ask_mod
from . import mcp_server, partner_mcp
from .partner_tools import ChangeRequests, PartnerDesk, default_requests_path
from . import users
from .audit import read_db_audit
from .config import settings
from .tools import Gateway, RateLimited
from .views import VIEWS

@asynccontextmanager
async def lifespan(_app):
    # Runs the MCP session manager for the /mcp endpoint served by this same app.
    async with mcp_server.mcp.session_manager.run(), partner_mcp.mcp.session_manager.run():
        yield


app = FastAPI(title="Primarius read-only gateway (demo)", docs_url=None, redoc_url=None, openapi_url=None,
              lifespan=lifespan)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
# PUBLIC_DEMO=1 when the demo is reachable from outside the office (e.g. through a tunnel):
# it refuses to run against anything but the sample-data database.
PUBLIC_DEMO = os.environ.get("PUBLIC_DEMO", "").lower() in {"1", "true", "yes"}
if PUBLIC_DEMO and settings.backend != "sqlite":
    raise SystemExit("PUBLIC_DEMO is on: the demo may only run on the sample-data database (GATEWAY_BACKEND=sqlite).")
# ADMIN_KEY locks /admin. Open it once with /admin?key=<ADMIN_KEY>; a cookie remembers it.
ADMIN_KEY = os.environ.get("ADMIN_KEY", "")
PUBLIC_URL_FILE = Path(settings.audit_db_path).parent / "public_url"

# MCP_API_KEY locks the /mcp endpoint (for Claude custom connectors). Claude sends it as
# "Authorization: Bearer <key>". Without it, /mcp is open: only acceptable on sample data.
MCP_API_KEY = os.environ.get("MCP_API_KEY", "")

# Sign-in with username + password (web) and a personal key per person (Claude connector).
# Always on against a real database (GATEWAY_BACKEND=sqlserver); optional for the sample data.
REQUIRE_LOGIN = settings.backend == "sqlserver" or os.environ.get("REQUIRE_LOGIN", "").lower() in {"1", "true", "yes"}
if settings.backend == "sqlserver" and os.environ.get("REQUIRE_LOGIN", "").lower() in {"0", "false", "no"}:
    raise SystemExit("Sign-in can't be turned off when connected to a real database.")
if REQUIRE_LOGIN and not users.has_users():
    raise SystemExit("Sign-in is on but there are no accounts yet. Create one first:\n"
                     "  python -m gateway.users add <your-name> --admin")
PUBLIC_PATHS = {"/login", "/health", "/favicon.ico"}
_failed: dict[str, list[float]] = {}

gw = Gateway()
mcp_server._gw = gw  # MCP tools share the same database pool, cache and audit log

# Serve the MCP server at /mcp on this app, so one https address works for phones and for Claude.
# Stateless JSON responses: simplest for Claude's connector and for tunnels. Host checks are off
# because the public hostname changes; the API key check below is what protects the endpoint.
_mcp_app = mcp_server.mcp.streamable_http_app(
    streamable_http_path="/mcp", stateless_http=True, json_response=True, host=settings.host,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)
for _route in _mcp_app.routes:
    app.router.routes.append(_route)

# Partner self-service connector at /partner-mcp: each partner's key only ever sees that partner's data.
change_requests = ChangeRequests(default_requests_path(gw))
partner_mcp.desk = PartnerDesk(gw, change_requests)
mcp_server.change_requests = change_requests
_partner_app = partner_mcp.mcp.streamable_http_app(
    streamable_http_path="/partner-mcp", stateless_http=True, json_response=True, host=settings.host,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)
for _route in _partner_app.routes:
    app.router.routes.append(_route)

MAX_BODY = 64 * 1024
RANGES = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}

EXAMPLES = [
    ("Which partners had items removed?",
     "SELECT o.partner_id, COUNT(*) AS lines_removed FROM mcp.order_lines l JOIN mcp.orders o "
     "ON o.order_no = l.order_no WHERE l.line_result = 'removed' GROUP BY o.partner_id ORDER BY lines_removed DESC"),
    ("Time picked vs driver window",
     "SELECT time_partner_chose, window_given, COUNT(*) AS stops FROM mcp.delivery_sheets "
     "WHERE stop_type = 'Delivery' GROUP BY time_partner_chose, window_given ORDER BY stops DESC"),
    ("Trucks that had to come back",
     "SELECT date, who, order_no, window_given, handwritten_note FROM mcp.delivery_sheets "
     "WHERE handwritten_note LIKE '%came back%'"),
    ("Try to delete orders (gets blocked)", "DELETE FROM mcp.orders WHERE partner_id = 'P-035'"),
]


def lan_url() -> str:
    """Address in the QR code: PUBLIC_URL, else var/public_url (written when a tunnel starts), else this computer's LAN address."""
    if os.environ.get("PUBLIC_URL"):
        return os.environ["PUBLIC_URL"].rstrip("/")
    try:
        url = PUBLIC_URL_FILE.read_text().strip()
        if url.startswith("https://"):
            return url.rstrip("/")
    except OSError:
        pass
    ip = "127.0.0.1"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # no packet is sent; just picks the outgoing interface
        ip = s.getsockname()[0]
        s.close()
    except OSError:
        pass
    return f"http://{ip}:{settings.web_port}"


def _bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    return auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "")


@app.middleware("http")
async def identify(request: Request, call_next):
    """Works out who is asking. With sign-in on: a session cookie (web) or a personal key (/mcp).
    Demo mode without sign-in: each browser gets a random ID so the admin page can tell users apart."""
    if int(request.headers.get("content-length") or 0) > MAX_BODY:
        return PlainTextResponse("Request too large", status_code=413)
    path = request.url.path

    if path.rstrip("/") == "/partner-mcp":
        # Always needs a partner's own key, in every mode. The key decides which partner this is.
        who = users.user_for_key(_bearer(request))
        if not who or who.get("role") != "partner" or not who.get("partner_id"):
            gw.audit.log(user="partner-connector", kind="auth_failure", channel="partner", reason="missing or wrong partner key")
            return JSONResponse({"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
        token = partner_mcp.current_partner.set(who["partner_id"])
        try:
            return await call_next(request)
        finally:
            partner_mcp.current_partner.reset(token)

    if path.rstrip("/") == "/mcp":
        who = None
        if REQUIRE_LOGIN:
            who = users.user_for_key(_bearer(request))
            ok = who is not None and who.get("role") != "partner"  # partner keys only work on /partner-mcp
        else:
            ok = not MCP_API_KEY or secrets.compare_digest(_bearer(request).encode(), MCP_API_KEY.encode())
        if not ok:
            gw.audit.log(user="connector", kind="auth_failure", channel="mcp", reason="missing or wrong key")
            return JSONResponse({"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
        token = mcp_server.current_user.set(who["user"] if who else None)
        try:
            return await call_next(request)
        finally:
            mcp_server.current_user.reset(token)

    if REQUIRE_LOGIN:
        user = users.read_session(request.cookies.get("pd_session", ""))
        if not user and path not in PUBLIC_PATHS:
            if request.method == "GET":
                return RedirectResponse(f"/login?next={quote(str(request.url.path) + ('?' + request.url.query if request.url.query else ''))}",
                                        status_code=303)
            return PlainTextResponse("Please sign in.", status_code=401)
        request.state.user = user or "signed-out"
        request.state.admin = bool(user) and users.is_admin(user)
        return await call_next(request)

    uid = request.cookies.get("demo_user")
    new = not uid or len(uid) > 40
    if new:
        uid = "phone-" + secrets.token_hex(3)
    request.state.user = uid
    request.state.admin = False
    response = await call_next(request)
    if new and path not in ("/health", "/qr.svg", "/favicon.ico"):
        response.set_cookie("demo_user", uid, max_age=86400, httponly=True, samesite="lax")
        gw.audit.log(user=uid, kind="session_start", channel="web", session=uid)
    return response


def is_admin(request: Request) -> bool:
    if REQUIRE_LOGIN:
        return getattr(request.state, "admin", False)
    if not ADMIN_KEY:
        return True
    given = request.query_params.get("key") or request.cookies.get("admin_key") or ""
    return secrets.compare_digest(given.encode(), ADMIN_KEY.encode())


def _https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    if not REQUIRE_LOGIN:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", ctx(request, next=next, error=""))


@app.post("/login", response_class=HTMLResponse)
def login_post(request: Request, username: str = Form(""), password: str = Form(""), next: str = Form("/")):
    if not REQUIRE_LOGIN:
        return RedirectResponse("/", status_code=303)
    name = username.strip().lower()
    now = time.time()
    recent = [t for t in _failed.get(name, []) if now - t < 900]
    if len(recent) >= 5:
        gw.audit.log(user=name or "unknown", kind="auth_failure", channel="web", reason="locked: too many tries")
        return templates.TemplateResponse(request, "login.html", ctx(request, next=next,
                                          error="Too many tries. Wait 15 minutes or ask an admin."), status_code=429)
    who = users.check_login(name, password)
    if not who:
        _failed[name] = recent + [now]
        gw.audit.log(user=name or "unknown", kind="auth_failure", channel="web", reason="wrong username or password")
        return templates.TemplateResponse(request, "login.html", ctx(request, next=next,
                                          error="That username and password don't match."), status_code=401)
    _failed.pop(name, None)
    gw.audit.log(user=who["user"], kind="session_start", channel="web", session=who["user"])
    target = next if next.startswith("/") and not next.startswith("//") else "/"
    resp = RedirectResponse(target, status_code=303)
    resp.set_cookie("pd_session", users.make_session(who["user"]), max_age=users.SESSION_HOURS * 3600,
                    httponly=True, samesite="lax", secure=_https(request))
    return resp


@app.get("/logout")
def logout():
    resp = RedirectResponse("/login" if REQUIRE_LOGIN else "/", status_code=303)
    resp.delete_cookie("pd_session")
    return resp


def ctx(request: Request, **kw) -> dict:
    return {"request": request, "user": getattr(request.state, "user", ""), "ask_enabled": ask_mod.enabled(),
            "backend": gw.backend.name, "show_admin": is_admin(request), "login_mode": REQUIRE_LOGIN, **kw}


def call(request: Request, name: str, *args, **kwargs) -> dict:
    u = request.state.user
    try:
        return getattr(gw, name)(*args, user=u, channel="web", session=u, **kwargs)
    except RateLimited as e:
        return {"error": str(e)}


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse(request, "home.html", ctx(request, examples=EXAMPLES, views=VIEWS))


@app.get("/go")
def go(q: str = ""):
    """One search box: order numbers go to the order page, everything else to the partner page."""
    from fastapi.responses import RedirectResponse
    from urllib.parse import quote
    q = q.strip().upper().replace(" ", "")
    if q.startswith("SO") or (q.isdigit() and len(q) >= 6):
        return RedirectResponse(f"/order?no={quote('SO' + q if q.isdigit() else q)}", status_code=303)
    return RedirectResponse(f"/partner?id={quote(q)}", status_code=303)


@app.get("/partner", response_class=HTMLResponse)
def partner(request: Request, id: str = ""):
    pid = id.strip().upper()
    if pid and not pid.startswith("P-") and pid.isdigit():
        pid = f"P-{int(pid):03d}"
    data = {}
    if pid:
        data = {"capacity": call(request, "partner_capacity", pid),
                "windows": call(request, "delivery_window", pid),
                "orders": call(request, "partner_orders", pid)}
    return templates.TemplateResponse(request, "partner.html", ctx(request, pid=pid, data=data))


@app.get("/order", response_class=HTMLResponse)
def order(request: Request, no: str = ""):
    data = call(request, "order_status", no) if no.strip() else None
    return templates.TemplateResponse(request, "order.html", ctx(request, no=no.strip().upper(), data=data))


@app.get("/food", response_class=HTMLResponse)
def food(request: Request, storage: str = ""):
    data = call(request, "list_available_items", None, storage or None)
    return templates.TemplateResponse(request, "food.html", ctx(request, storage=storage, data=data))


@app.post("/sql", response_class=HTMLResponse)
def sql(request: Request, sql: str = Form("")):
    data = call(request, "query_views", sql)
    return templates.TemplateResponse(request, "sql.html", ctx(request, sql=sql, data=data, examples=EXAMPLES))


@app.get("/sql", response_class=HTMLResponse)
def sql_get(request: Request):
    return templates.TemplateResponse(request, "sql.html", ctx(request, sql="", data=None, examples=EXAMPLES))


_ask_times: list[float] = []


@app.post("/ask", response_class=HTMLResponse)
def ask(request: Request, question: str = Form("")):
    if not ask_mod.enabled():
        data = {"error": "Ask Claude is off. Set ANTHROPIC_API_KEY on the computer running the demo."}
    elif not question.strip():
        data = None
    else:
        now = time.monotonic()
        _ask_times[:] = [t for t in _ask_times if now - t < 60]
        if len(_ask_times) >= 20:  # keep API spend in check when a whole room scans the QR code
            data = {"error": "Lots of questions right now. Try again in a minute."}
        else:
            _ask_times.append(now)
            u = request.state.user
            data = ask_mod.ask(gw, question, user=u, session=u)
    return templates.TemplateResponse(request, "ask.html", ctx(request, question=question, data=data))


@app.get("/admin", response_class=HTMLResponse)
def admin(request: Request, range: str = "24h"):
    if not is_admin(request):
        return PlainTextResponse("Admin page is locked. Ask the team for the link.", status_code=403)
    secs = RANGES.get(range, 86400)
    s = gw.audit.summary(secs)
    db_events = read_db_audit(settings.db_audit_dir, secs)
    s["write_attempts"] = sorted(s["write_attempts"] + db_events, key=lambda e: e["ts"], reverse=True)
    health = {"reachable": gw.backend.ping(), "last_ms": gw.backend.last_latency_ms,
              "queue": gw.backend.queue_depth, "max_concurrent": settings.max_concurrent}
    resp = templates.TemplateResponse(request, "admin.html", ctx(request, s=s, range=range, ranges=RANGES,
                                                                 health=health, fmt_ts=fmt_ts))
    if ADMIN_KEY and request.query_params.get("key"):
        resp.set_cookie("admin_key", ADMIN_KEY, max_age=86400, httponly=True, samesite="lax")
    return resp


@app.get("/admin/export.csv")
def admin_export(request: Request, range: str = "30d"):
    if not is_admin(request):
        return PlainTextResponse("Admin page is locked.", status_code=403)
    body = gw.audit.export_csv(RANGES.get(range, 30 * 86400))
    return Response(body, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="gateway-audit-{range}.csv"'})


@app.get("/requests", response_class=HTMLResponse)
def requests_page(request: Request, status: str = "new"):
    """Staff review partners' change requests. Changes are made in Primarius by staff, not here."""
    if not (REQUIRE_LOGIN or is_admin(request)):
        return PlainTextResponse("Staff only.", status_code=403)
    rows = change_requests.list(status=None if status == "all" else status)
    counts = {s: len(change_requests.list(status=s)) for s in ("new", "done", "declined")}
    return templates.TemplateResponse(request, "requests.html", ctx(request, rows=rows, status=status,
                                      counts=counts, fmt_ts=fmt_ts))


@app.post("/requests/{req_id}")
def requests_update(request: Request, req_id: int, status: str = Form(...), note: str = Form("")):
    if not (REQUIRE_LOGIN or is_admin(request)):
        return PlainTextResponse("Staff only.", status_code=403)
    try:
        change_requests.set_status(req_id, status, by=getattr(request.state, "user", "staff"), note=note)
    except ValueError as e:
        return PlainTextResponse(str(e), status_code=400)
    gw.audit.log(user=getattr(request.state, "user", "staff"), kind="query", channel="web", tool="change_request",
                 statement=f"request {req_id} -> {status}", reason=note[:200])
    return RedirectResponse("/requests", status_code=303)


@app.get("/connect", response_class=HTMLResponse)
def connect(request: Request):
    """How to add this as a custom connector in Claude. The key only shows for the team (admin key)."""
    resp = templates.TemplateResponse(request, "connect.html", ctx(request, url=lan_url() + "/mcp",
                                      partner_url=lan_url() + "/partner-mcp",
                                      demo_partner_keys=_demo_partner_keys() if is_admin(request) else [],
                                      mcp_key="" if REQUIRE_LOGIN else (MCP_API_KEY if is_admin(request) else ""),
                                      needs_key=REQUIRE_LOGIN or bool(MCP_API_KEY)))
    if ADMIN_KEY and request.query_params.get("key"):
        resp.set_cookie("admin_key", ADMIN_KEY, max_age=86400, httponly=True, samesite="lax")
    return resp


@app.get("/qr", response_class=HTMLResponse)
def qr(request: Request):
    return templates.TemplateResponse(request, "qr.html", ctx(request, url=lan_url()))


@app.get("/qr.svg")
def qr_svg():
    buf = io.BytesIO()
    segno.make(lan_url(), error="m").save(buf, kind="svg", scale=10, border=2)
    return Response(buf.getvalue(), media_type="image/svg+xml")


@app.get("/health")
def health():
    return {"ok": gw.backend.ping(), "backend": gw.backend.name}


def _demo_partner_keys() -> list[tuple[str, str]]:
    """Demo only: keys scripts/public_demo.sh created for sample partners (var/demo_partner_keys.txt)."""
    f = PUBLIC_URL_FILE.parent / "demo_partner_keys.txt"
    if REQUIRE_LOGIN or not f.exists():
        return []
    return [tuple(line.split(" ", 1)) for line in f.read_text().split("\n") if " " in line]


def fmt_ts(ts: float) -> str:
    return time.strftime("%b %d %H:%M:%S", time.localtime(ts))


def main() -> None:
    import uvicorn

    print(f"\n  Demo page:  {lan_url()}\n  QR code:    {lan_url()}/qr\n  Admin:      {lan_url()}/admin"
          f"\n  MCP:        {lan_url()}/mcp{'  (API key required)' if MCP_API_KEY else ''}\n")
    uvicorn.run(app, host=settings.host, port=settings.web_port, log_level="warning")


if __name__ == "__main__":
    main()
