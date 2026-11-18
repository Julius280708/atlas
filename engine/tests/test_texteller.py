"""TexTeller integration (runs only when the model is installed; ~1.3 GB)."""
from pathlib import Path

import pytest

from atlas_engine.notebook import texteller as T

pytestmark = pytest.mark.skipif(not T.available(), reason="TexTeller model not installed")
HERE = Path(__file__).parent / "data" / "texteller"


def test_start_token_matches_reference_and_reads_training_style_image():
    m = T.TexTeller.get()
    assert m.start == 0
    # a TexTeller training-set rendering (OleehyO/latex-formulas-80M, handwritten_online): label \[t\in\mathbb{K}\]
    assert m.recognize(HERE / "train_style_t_in_K.png")["latex"] == r"t\in\mathbb{K}"


def test_unload_frees_instance():
    T.TexTeller.get()
    assert T.TexTeller.loaded()
    T.TexTeller.unload()
    assert not T.TexTeller.loaded()
