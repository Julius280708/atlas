import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from atlas_engine.config import Paths  # noqa: E402
from atlas_engine.engine import Engine  # noqa: E402


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path / "data").ensure()


@pytest.fixture
def engine(paths):
    return Engine(paths)
