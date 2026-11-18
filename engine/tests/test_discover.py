"""Discover relevance rules (deterministic part) and source support check."""
from atlas_engine.learning.discover import classify, supports

J = lambda d, c, a="hoch", lv="hoch": {"direct": d, "conceptual": c, "academic": a, "learning_value": lv, "difficulty_fit": "passend"}


def test_classification_rules():
    assert classify(J("hoch", "eng"), 0.65, True, True) == "sehr_hoch"
    assert classify(J("hoch", "eng"), 0.55, True, True) == "hoch"
    assert classify(J("mittel", "eng"), 0.63, True, True) == "sehr_hoch"
    assert classify(J("mittel", "mittel"), 0.52, True, True) == "hoch"
    assert classify(J("mittel", "mittel"), 0.45, True, True) == "ergaenzend"
    assert classify(J("gering", "lose"), 0.41, True, True) is None          # e.g. Elektrochemische Zellen
    assert classify(J("hoch", "eng"), 0.70, False, True) is None            # never shown without a verified source
    assert classify(J("hoch", "eng", a="gering"), 0.70, True, True) != "sehr_hoch"


def test_source_support_requires_subject_words():
    assert supports("Elektrodynamik (Physik III)", ["Elektrodynamik", "Classical electrodynamics"])
    assert supports("Electromagnetic Fields, Forces, and Motion", ["Elektromagnetische Felder", "Electromagnetic fields"])
    assert not supports("Elektrochemie für Ingenieure", ["Elektrodynamik", "Electrodynamics"])
    assert not supports("Introduction to Fields", ["Electromagnetic fields"])
