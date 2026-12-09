"""cadder's tests run against the demo project in ``fixture/`` (package ``demo``)."""

import sys
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixture"
sys.path.insert(0, str(FIXTURE / "src"))


@pytest.fixture(autouse=True)
def private_memory_pool(tmp_path_factory, monkeypatch):
    """Every test gets its own FEM memory pool (never the machine's, which real checks may be using)."""
    monkeypatch.setenv("CADDER_POOL_DIR", str(tmp_path_factory.mktemp("pool")))
