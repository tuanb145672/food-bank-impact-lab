"""Settings, read from environment variables (or a local .env file that is never committed)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


def _bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    # "sqlite" = demo database built from demo_data/*.csv (default).
    # "sqlserver" = Primarius or the Docker stand-in, via pyodbc. Switching to the
    # real Primarius is a config change made by the food bank's DBA.
    backend: str = field(default_factory=lambda: os.environ.get("GATEWAY_BACKEND", "sqlite"))
    demo_data_dir: Path = field(default_factory=lambda: Path(os.environ.get("DEMO_DATA_DIR", ROOT / "demo_data")))
    demo_db_path: Path = field(default_factory=lambda: Path(os.environ.get("DEMO_DB_PATH", ROOT / "var" / "primarius_demo.db")))

    # SQL Server connection. The password comes from the environment, never from a file in git.
    mssql_driver: str = field(default_factory=lambda: os.environ.get("MSSQL_DRIVER", "ODBC Driver 18 for SQL Server"))
    mssql_server: str = field(default_factory=lambda: os.environ.get("MSSQL_SERVER", "localhost,1433"))
    mssql_database: str = field(default_factory=lambda: os.environ.get("MSSQL_DATABASE", "PrimariusDev"))
    mssql_user: str = field(default_factory=lambda: os.environ.get("MSSQL_USER", "mcp_reader"))
    mssql_password: str = field(default_factory=lambda: os.environ.get("MSSQL_PASSWORD", ""))
    mssql_encrypt: bool = field(default_factory=lambda: _bool("MSSQL_ENCRYPT", True))
    mssql_trust_cert: bool = field(default_factory=lambda: _bool("MSSQL_TRUST_SERVER_CERTIFICATE", False))
    # READ COMMITTED by default. READ UNCOMMITTED never blocks Primarius users but can
    # return rows from transactions that later roll back. See SECURITY.md.
    isolation: str = field(default_factory=lambda: os.environ.get("GATEWAY_ISOLATION", "READ COMMITTED"))

    lock_timeout_ms: int = field(default_factory=lambda: int(os.environ.get("GATEWAY_LOCK_TIMEOUT_MS", 5000)))
    query_timeout_s: int = field(default_factory=lambda: int(os.environ.get("GATEWAY_QUERY_TIMEOUT_S", 15)))
    max_rows: int = field(default_factory=lambda: int(os.environ.get("GATEWAY_MAX_ROWS", 1000)))
    max_concurrent: int = field(default_factory=lambda: int(os.environ.get("GATEWAY_MAX_CONCURRENT", 3)))
    cache_seconds: int = field(default_factory=lambda: int(os.environ.get("GATEWAY_CACHE_SECONDS", 180)))
    rate_limit_per_min: int = field(default_factory=lambda: int(os.environ.get("GATEWAY_RATE_LIMIT_PER_MIN", 60)))

    audit_db_path: Path = field(default_factory=lambda: Path(os.environ.get("AUDIT_DB_PATH", ROOT / "var" / "gateway_audit.db")))
    # Folder where SQL Server writes the write-attempt audit files (sql/03_audit_write_attempts.sql).
    db_audit_dir: str = field(default_factory=lambda: os.environ.get("DB_AUDIT_DIR", ""))

    # The phone demo page listens on every interface so phones on the same Wi-Fi can reach it.
    host: str = field(default_factory=lambda: os.environ.get("GATEWAY_HOST", "0.0.0.0"))
    # The MCP endpoint has no sign-in yet, so it listens on this computer only unless told otherwise.
    mcp_host: str = field(default_factory=lambda: os.environ.get("GATEWAY_MCP_HOST", "127.0.0.1"))
    web_port: int = field(default_factory=lambda: int(os.environ.get("GATEWAY_WEB_PORT", 8000)))
    mcp_port: int = field(default_factory=lambda: int(os.environ.get("GATEWAY_MCP_PORT", 8001)))
    # Optional: lets the demo page's "Ask Claude" box work. Leave unset to hide it.
    anthropic_api_key: str = field(default_factory=lambda: os.environ.get("ANTHROPIC_API_KEY", ""))
    claude_model: str = field(default_factory=lambda: os.environ.get("CLAUDE_MODEL", "claude-opus-5-5"))


settings = Settings()
