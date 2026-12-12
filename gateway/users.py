"""Staff accounts: username + password for the web pages, and a personal key for the Claude connector.

Stored in var/users.json (git-ignored). Passwords are hashed with PBKDF2-SHA256 and a random salt;
connector keys are stored only as SHA-256 hashes. Nothing here is ever written to Primarius.

Manage accounts from a terminal in this folder:
    python -m gateway.users add maria            # asks for a password, prints her connector key
    python -m gateway.users add maria --admin    # can also open /admin
    python -m gateway.users list
    python -m gateway.users passwd maria         # set a new password
    python -m gateway.users new-key maria        # new connector key (old one stops working)
    python -m gateway.users remove maria
    python -m gateway.users add-partner P-035    # a partner agency: prints its connector key (no web login)
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path

from .config import ROOT

ITERATIONS = 310_000
MIN_PASSWORD = 10
_lock = threading.Lock()


def users_path() -> Path:
    return Path(os.environ.get("USERS_FILE", ROOT / "var" / "users.json"))


def _load() -> dict:
    p = users_path()
    if not p.exists():
        return {}
    return json.loads(p.read_text() or "{}")


def _save(data: dict) -> None:
    p = users_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.chmod(tmp, 0o600)
    tmp.replace(p)


def _hash_pw(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${dk.hex()}"


def _check_pw(password: str, stored: str) -> bool:
    try:
        _, iters, salt, digest = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iters))
        return hmac.compare_digest(dk.hex(), digest)
    except (ValueError, TypeError):
        return False


def _key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def has_users() -> bool:
    """True when at least one staff account exists (partner accounts can't sign in to the web pages)."""
    return any(r.get("role") != "partner" for r in _load().values())


def add_user(username: str, password: str, admin: bool = False) -> str:
    """Create a user. Returns their personal connector key (shown once, never stored in plain text)."""
    username = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{2,40}", username):
        raise ValueError("Usernames: 2-40 characters, letters, numbers, dot, dash or underscore.")
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Passwords need at least {MIN_PASSWORD} characters.")
    key = "pd_" + secrets.token_urlsafe(24)
    with _lock:
        data = _load()
        if username in data:
            raise ValueError(f"{username} already exists.")
        data[username] = {"pw": _hash_pw(password), "key": _key_hash(key), "admin": admin,
                          "created": int(time.time())}
        _save(data)
    return key


def add_partner(partner_id: str) -> str:
    """Create a connector-only account for one partner agency. Its key can only ever see that partner's data."""
    pid = partner_id.strip().upper()
    if not re.fullmatch(r"P-\d{3}", pid):
        raise ValueError("Partner IDs look like P-035.")
    username = pid.lower()
    key = "pp_" + secrets.token_urlsafe(24)
    with _lock:
        data = _load()
        if username in data:
            raise ValueError(f"{pid} already has an account. Use new-key {username} to replace its key.")
        data[username] = {"pw": "!", "key": _key_hash(key), "admin": False, "role": "partner",
                          "partner_id": pid, "created": int(time.time())}
        _save(data)
    return key


def set_password(username: str, password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Passwords need at least {MIN_PASSWORD} characters.")
    with _lock:
        data = _load()
        data[username]["pw"] = _hash_pw(password)
        _save(data)


def new_key(username: str) -> str:
    with _lock:
        data = _load()
        key = ("pp_" if data[username].get("role") == "partner" else "pd_") + secrets.token_urlsafe(24)
        data[username]["key"] = _key_hash(key)
        _save(data)
    return key


def remove_user(username: str) -> None:
    with _lock:
        data = _load()
        data.pop(username, None)
        _save(data)


_DUMMY = _hash_pw("not-a-real-password")


def check_login(username: str, password: str) -> dict | None:
    """Returns {"user":..., "admin":...} or None. Takes the same time whether or not the user exists."""
    username = (username or "").strip().lower()
    rec = _load().get(username)
    if rec and rec.get("role") == "partner":
        rec = None  # partner accounts use the Claude connector only, never the staff web pages
    ok = _check_pw(password or "", rec["pw"] if rec else _DUMMY)
    return {"user": username, "admin": bool(rec.get("admin"))} if rec and ok else None


def user_for_key(key: str) -> dict | None:
    if not key:
        return None
    h = _key_hash(key)
    for name, rec in _load().items():
        if hmac.compare_digest(rec.get("key", ""), h):
            return {"user": name, "admin": bool(rec.get("admin")), "role": rec.get("role", "staff"),
                    "partner_id": rec.get("partner_id")}
    return None


def is_admin(username: str) -> bool:
    return bool(_load().get(username, {}).get("admin"))


# ---- signed session cookies -------------------------------------------------
SESSION_HOURS = 12


def _secret() -> bytes:
    env = os.environ.get("SESSION_SECRET")
    if env:
        return env.encode()
    p = users_path().parent / "session_secret"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(secrets.token_hex(32))
        os.chmod(p, 0o600)
    return p.read_text().strip().encode()


def make_session(username: str) -> str:
    exp = int(time.time()) + SESSION_HOURS * 3600
    body = f"{username}|{exp}"
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}|{sig}"


def read_session(cookie: str) -> str | None:
    try:
        username, exp, sig = (cookie or "").split("|")
        good = hmac.new(_secret(), f"{username}|{exp}".encode(), hashlib.sha256).hexdigest()
        rec = _load().get(username)
        if hmac.compare_digest(sig, good) and int(exp) > time.time() and rec and rec.get("role") != "partner":
            return username
    except ValueError:
        pass
    return None


# ---- command line -------------------------------------------------------------
def _ask_password() -> str:
    pw = getpass.getpass("Password (10+ characters): ")
    if pw != getpass.getpass("Same password again: "):
        sys.exit("Passwords didn't match.")
    return pw


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m gateway.users", description="Manage Partner Desk staff accounts.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add"); a.add_argument("username"); a.add_argument("--admin", action="store_true")
    sub.add_parser("list")
    sub.add_parser("add-partner").add_argument("partner_id")
    for c in ("passwd", "new-key", "remove"):
        sub.add_parser(c).add_argument("username")
    args = ap.parse_args(argv)
    data = _load()
    if args.cmd not in ("add", "list", "add-partner") and args.username not in data:
        sys.exit(f"No user {args.username}.")
    try:
        if args.cmd == "add":
            key = add_user(args.username, _ask_password(), args.admin)
            print(f"Added {args.username}{' (admin)' if args.admin else ''}.\n"
                  f"Their Claude connector key (shown once, give it to them privately):\n  {key}")
        elif args.cmd == "add-partner":
            key = add_partner(args.partner_id)
            print(f"Added partner {args.partner_id.upper()}.\n"
                  f"Its Claude connector key (shown once; give it to the partner privately):\n  {key}\n"
                  f"Connector URL: https://<gateway address>/partner-mcp")
        elif args.cmd == "list":
            for name, rec in sorted(data.items()):
                tag = "  (admin)" if rec.get("admin") else f"  (partner {rec['partner_id']})" if rec.get("role") == "partner" else ""
                print(f"{name}{tag}")
            if not data:
                print("No users yet. Add one: python -m gateway.users add <name> --admin")
        elif args.cmd == "passwd":
            set_password(args.username, _ask_password()); print("Password changed.")
        elif args.cmd == "new-key":
            print(f"New connector key for {args.username} (old one no longer works):\n  {new_key(args.username)}")
        elif args.cmd == "remove":
            remove_user(args.username); print(f"Removed {args.username}.")
    except ValueError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
