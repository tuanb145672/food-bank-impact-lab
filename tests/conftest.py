import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gateway.audit import AuditLog  # noqa: E402
from gateway.config import Settings  # noqa: E402
from gateway.tools import Gateway  # noqa: E402


@pytest.fixture
def cfg(tmp_path):
    s = Settings()
    s.backend = "sqlite"
    s.demo_db_path = tmp_path / "demo.db"
    s.audit_db_path = tmp_path / "audit.db"
    s.cache_seconds = 0
    s.rate_limit_per_min = 10_000
    return s


@pytest.fixture
def gw(cfg):
    return Gateway(cfg)
