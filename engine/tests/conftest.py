import os
import sys
from pathlib import Path

import pytest
import tempfile

# Never touch the real user data directory from tests.
os.environ["ATLAS_DATA_DIR"] = tempfile.mkdtemp(prefix="atlas-test-")
os.environ["ATLAS_NO_BACKGROUND"] = "1"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from atlas_engine.config import Paths  # noqa: E402
from atlas_engine.engine import Engine  # noqa: E402


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path / "data").ensure()


@pytest.fixture
def engine(paths):
    return Engine(paths)


@pytest.fixture
def fake_engine(paths):
    from fakes import FakeLLM
    from atlas_engine.db import Database
    eng = Engine.__new__(Engine)
    eng.paths = paths
    eng.db = Database(paths)
    eng.llm = FakeLLM(eng.db)
    from atlas_engine.engine import Jobs
    eng.jobs = Jobs(eng.db)
    eng.http_override = None
    return eng


@pytest.fixture(autouse=True)
def no_network(monkeypatch, request):
    """Unit tests never touch the internet; live tests are separate scripts / -m live."""
    if request.node.get_closest_marker("live"):
        return
    from atlas_engine.research import http as H

    async def blocked(url, params=None, **kw):
        raise H.FetchError(url, None, "network disabled in unit tests")

    monkeypatch.setattr(H, "fetch", blocked)
    import atlas_engine.research.wikipedia as W
    monkeypatch.setattr(W, "fetch", blocked)
    async def no_json(*a, **k):
        raise H.FetchError("x", None, "network disabled in unit tests")
    monkeypatch.setattr(W, "fetch_json", no_json)
    import atlas_engine.research.institutions as INST      # imports fetch by name — block it too
    monkeypatch.setattr(INST, "fetch", blocked)
    monkeypatch.setattr(INST, "fetch_json", no_json)
    import atlas_engine.research.report as RP

    async def unreachable():
        return False
    monkeypatch.setattr(RP, "_internet_reachable", unreachable)
