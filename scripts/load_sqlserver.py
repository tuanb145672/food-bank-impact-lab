"""Dev only: load demo_data/*.csv into a SQL Server stand-in for Primarius, then apply sql/01-03.

Never point this at the real Primarius: it creates a database and tables.
"""
import csv
import os
import re
import subprocess
import sys
from pathlib import Path

import pyodbc

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from gateway.views import VIEWS  # noqa: E402

SERVER = os.environ.get("MSSQL_SERVER", "sqlserver,1433")
SA = os.environ["SA_PASSWORD"]
DB = "PrimariusDev"
AUDIT_DIR = "/var/opt/mssql/mcp_audit"


def connect(database="master"):
    return pyodbc.connect(f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER={SERVER};DATABASE={database};"
                          f"UID=sa;PWD={SA};Encrypt=yes;TrustServerCertificate=yes", autocommit=True)


def sql_type(values):
    vals = [v for v in values if v != ""]
    if vals and all(re.fullmatch(r"-?\d+", v) for v in vals):
        return "BIGINT"
    if vals and all(re.fullmatch(r"-?\d+(\.\d+)?", v) for v in vals):
        return "DECIMAL(18,4)"
    return "NVARCHAR(400)"


def main():
    con = connect()
    con.execute(f"IF DB_ID('{DB}') IS NULL CREATE DATABASE [{DB}]")
    con.close()
    con = connect(DB)
    for source in sorted({s for s, _, _ in VIEWS.values()}):
        with open(ROOT / "demo_data" / f"{source}.csv", newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        header, body = rows[0], rows[1:]
        types = [sql_type([r[i] for r in body]) for i in range(len(header))]
        con.execute(f"IF OBJECT_ID('dbo.[{source}]') IS NOT NULL DROP TABLE dbo.[{source}]")
        con.execute(f"CREATE TABLE dbo.[{source}] (" + ", ".join(f"[{h}] {t} NULL" for h, t in zip(header, types)) + ")")
        cur = con.cursor()
        cur.fast_executemany = True
        cur.executemany(f"INSERT INTO dbo.[{source}] VALUES ({', '.join('?' * len(header))})",
                        [[None if v == "" else v for v in r] for r in body])
        print(f"loaded {source}: {len(body)} rows")
    con.close()
    for script, extra in [("01_create_mcp_schema_and_views.sql", []),
                          ("02_create_readonly_login.sql", ["-v", f"PRIMARIUS_DB={DB}"]),  # MCP_READER_PASSWORD comes from the environment
                          ("03_audit_write_attempts.sql", ["-v", f"AUDIT_DIR={AUDIT_DIR}"])]:
        text = (ROOT / "sql" / script).read_text()
        if script.startswith("03"):  # Linux container paths use forward slashes
            text = text.replace("$(AUDIT_DIR)\\", "$(AUDIT_DIR)/")
        tmp = Path("/tmp") / script
        tmp.write_text(text)
        # Passwords go through the environment, never argv: sqlcmd reads SQLCMDPASSWORD for -U sa and
        # takes scripting variables such as $(MCP_READER_PASSWORD) from environment variables.
        cmd = ["sqlcmd", "-C", "-b", "-S", SERVER, "-U", "sa", "-d", DB, "-i", str(tmp)] + extra
        print("running", script)
        subprocess.run(cmd, check=True, env={**os.environ, "SQLCMDPASSWORD": SA})
    print("dev Primarius stand-in ready")


if __name__ == "__main__":
    main()
