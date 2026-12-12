"""Build the demo database from demo_data/*.csv.

The file stands in for Primarius: raw tables named src_<csv name> plus the curated
views. The gateway attaches it read-only under the schema name `mcp`, so queries
look the same as against SQL Server (`SELECT ... FROM mcp.orders`).
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from .views import VIEWS


def _sql_type(values: list[str]) -> str:
    vals = [v for v in values if v != ""]
    if not vals:
        return "TEXT"
    try:
        for v in vals:
            int(v)
        return "INTEGER"
    except ValueError:
        pass
    try:
        for v in vals:
            float(v)
        return "REAL"
    except ValueError:
        return "TEXT"


def build(data_dir: Path, db_path: Path) -> Path:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    try:
        for source in {src for src, _, _ in VIEWS.values()}:
            with open(data_dir / f"{source}.csv", newline="", encoding="utf-8") as f:
                rows = list(csv.reader(f))
            header, body = rows[0], rows[1:]
            types = [_sql_type([r[i] for r in body]) for i in range(len(header))]
            cols = ", ".join(f'"{h}" {t}' for h, t in zip(header, types))
            con.execute(f'CREATE TABLE "src_{source}" ({cols})')

            def conv(v: str, t: str):
                if v == "":
                    return None
                return int(v) if t == "INTEGER" else float(v) if t == "REAL" else v

            con.executemany(
                f'INSERT INTO "src_{source}" VALUES ({", ".join("?" * len(header))})',
                [[conv(v, t) for v, t in zip(r, types)] for r in body],
            )
        for name, (source, columns, _) in VIEWS.items():
            con.execute(f'CREATE VIEW "{name}" AS SELECT {", ".join(chr(34) + c + chr(34) for c in columns)} '
                        f'FROM "src_{source}"')
        con.commit()  # building our own demo file, not Primarius
    finally:
        con.close()
    tmp.replace(db_path)
    return db_path


def ensure(data_dir: Path, db_path: Path) -> Path:
    """Build the demo database if it's missing or older than any CSV."""
    csvs = list(data_dir.glob("*.csv"))
    if db_path.exists() and all(db_path.stat().st_mtime >= c.stat().st_mtime for c in csvs):
        return db_path
    return build(data_dir, db_path)
