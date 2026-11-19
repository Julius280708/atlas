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


async def test_sources_outside_the_searched_domain_do_not_verify(monkeypatch, fake_engine):
    from atlas_engine.learning import discover as D

    async def ol(q, limit=6):
        return [{"title": "Measurement Problems in Criminal Justice", "edition_count": 5, "key": "/works/X"},
                {"title": "Quantum Theory and the Measurement Problem", "edition_count": 4, "key": "/works/Y"}]

    async def mit(q, limit=5):
        return [{"title": "Gut symmetries", "topics": [], "description": "", "url": "u", "free": True}]
    monkeypatch.setattr(D, "_openlibrary_books", ol)
    monkeypatch.setattr(D.mitlearn, "search", mit)
    cand = {"title_de": "Messproblem", "title_en": "Measurement problem", "search_de": "Messproblem",
            "search_en": "measurement problem", "_query_terms": "Quantenmechanik quantum mechanics"}
    found = await D.verify(fake_engine.db, cand)
    assert [f["title"] for f in found] == ["Quantum Theory and the Measurement Problem"]


async def test_chat_rows_accepts_umlaut_spellings_of_ascii_values():
    from atlas_engine.learning.discover import chat_rows

    class L:
        async def chat(self, role, messages, **k):
            return "0 | gut | vollständig | oberflächlich"
    rows = await chat_rows(L(), "x", [{"role": "user", "content": "q"}], ["n", "reason", "completeness", "depth"],
                           {"completeness": ["vollstaendig", "teilweise"], "depth": ["umfassend", "oberflaechlich"]}, schema=None)
    assert rows and rows[0]["completeness"] == "vollstaendig" and rows[0]["depth"] == "oberflaechlich"


def test_tolerant_rows_handle_echoed_labels_and_one_missing_value():
    from atlas_engine.learning.discover import _tolerant_row
    E = {"relevance": ["hoch", "mittel", "gering"], "depth": ["umfassend", "solide"], "difficulty": ["foundation", "advanced"],
         "completeness": ["vollstaendig", "teilweise"]}
    f = ["n", "reason", "relevance", "depth", "difficulty", "completeness"]
    r = _tolerant_row(["1", "reason", "Erklärt Felder", "hoch", "solide", "solid/fortgeschritten", "vollständig"], f, E)
    assert r == {"n": "1", "reason": "Erklärt Felder", "relevance": "hoch", "depth": "solide", "difficulty": "advanced", "completeness": "vollstaendig"}
    r2 = _tolerant_row(["2", "Kurs", "hoch", "solide", "teilweise"], f, E)            # difficulty missing → None, not guessed
    assert r2["difficulty"] is None and r2["completeness"] == "teilweise"
    assert _tolerant_row(["3", "Kurs", "hoch"], f, E) is None                         # too much missing
