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


def test_groups_prerequisites_and_reasons():
    from atlas_engine.learning import discover as D
    j = {"direct": "mittel", "conceptual": "mittel", "academic": "hoch", "learning_value": "hoch", "difficulty_fit": "passend"}
    # a prerequisite with similarity 0.44 (Lineare Algebra for KI) is a recommendation, not noise ...
    assert D.classify(j, 0.44, True, True, "grundlage") == "hoch"
    assert D.group_of("hoch", "grundlage") == "voraussetzung"
    # ... the same values for an application stay supplementary, and nothing unverified is ever shown
    assert D.classify(j, 0.44, True, True, "anwendung") == "ergaenzend"
    assert D.classify(j, 0.70, False, True, "teilgebiet") is None
    # branches of a whole discipline get a slightly lower similarity floor
    assert D.classify(j, 0.47, True, True, "teilgebiet", broad=True) == "hoch"
    assert D.classify(j, 0.47, True, True, "teilgebiet", broad=False) == "ergaenzend"
    assert [D.group_of(r, x) for r, x in (("sehr_hoch", "kernthema"), ("hoch", "vertiefung"), ("ergaenzend", "teilgebiet"))] == \
        ["direkt", "verwandt", "ergaenzend"]
    why = D.group_reason("voraussetzung", "grundlage", "Künstliche Intelligenz", 0.441, j,
                         [{"title": "Lineare Algebra 2", "institution": "TUM"}])
    assert "Grundlage, die man für „Künstliche Intelligenz“ braucht" in why and "0,44" in why and "Lineare Algebra 2" in why


async def test_semantic_source_check_drops_keyword_only_sources():
    from atlas_engine.learning import discover as D

    class L:
        async def embed(self, texts):
            # 2-d toy vectors: the query and good sources point the same way, a keyword-only source does not
            v = {"Q": [1, 0], "Operatorformalismus (operator formalism)": [0.9, 0.44], "Lineare Algebra (linear algebra)": [0.3, 0.95],
                 "Quantum Physics I": [0.97, 0.2], "Beiträge zur Theorie positiver Operatoren": [0.45, 0.89],
                 "Linear Algebra": [0.32, 0.95], "Ethik (ethics)": [0.5, 0.866], "Ethik": [0.52, 0.854],
                 "Gut symmetries": [0.51, 0.86]}
            return [v[t] for t in texts], None
    cands = [{"title_de": "Operatorformalismus", "title_en": "operator formalism", "relation": "teilgebiet"},
             {"title_de": "Lineare Algebra", "title_en": "linear algebra", "relation": "grundlage"}]
    srcs = [[{"title": "Beiträge zur Theorie positiver Operatoren"}, {"title": "Quantum Physics I"}], [{"title": "Linear Algebra"}]]
    logs = [[], []]
    out = await D._semantic_source_check(L(), "Q", cands, srcs, logs)
    assert [s["title"] for s in out[0]] == ["Quantum Physics I"] and "verworfen" in logs[0][0]
    assert [s["title"] for s in out[1]] == ["Linear Algebra"]          # prerequisite: close to its own topic
    # a branch verified by a course of exactly that name, although the name alone is far from the discipline
    out = await D._semantic_source_check(L(), "Q", [{"title_de": "Ethik", "title_en": "ethics", "relation": "teilgebiet"}],
                                         [[{"title": "Ethik"}]], [[]])
    assert out[0] and out[0][0]["match"]["topic"] >= D.SRC_SAME_TOPIC


def test_low_learning_value_is_at_most_supplementary():
    from atlas_engine.learning import discover as D
    j = {"direct": "hoch", "conceptual": "eng", "academic": "hoch", "learning_value": "gering", "difficulty_fit": "passend"}
    assert D.classify(j, 0.70, True, True, "teilgebiet") == "ergaenzend"


async def test_ambiguous_sources_are_judged_and_undecided_ones_dropped():
    from atlas_engine.learning import discover as D

    class L:
        def __init__(self, verdicts): self.verdicts = verdicts
        async def embed(self, texts):
            v = {"Q": [1, 0], "Zinspolitik (interest rate policy)": [0.95, 0.31], "Symmetrien (symmetries)": [0.95, 0.31],
                 "Financial Stability and Interest-Rate Policy": [0.5, 0.866], "Gut symmetries": [0.51, 0.86]}
            return [v[t] for t in texts], None
        async def chat(self, role, messages, **k):
            return "\n".join(f"{n} | {v} | Grund" for n, v in enumerate(self.verdicts))
    cands = [{"title_de": "Zinspolitik", "title_en": "interest rate policy", "relation": "teilgebiet"},
             {"title_de": "Symmetrien", "title_en": "symmetries", "relation": "teilgebiet"}]
    srcs = lambda: [[{"title": "Financial Stability and Interest-Rate Policy"}], [{"title": "Gut symmetries"}]]
    out = await D._semantic_source_check(L(["passt", "passt_nicht"]), "Q", cands, srcs(), [[], []], "Geldpolitik")
    assert [len(x) for x in out] == [1, 0] and out[0][0]["match"]["judged"] is True
    class Down(L):
        async def chat(self, *a, **k):
            raise RuntimeError("model down")
    out = await D._semantic_source_check(Down([]), "Q", cands, srcs(), [[], []], "Geldpolitik")
    assert out == [[], []]                                     # never accepted unchecked


async def test_english_titles_are_replaced_by_german_terms():
    from atlas_engine.learning import discover as D

    class L:
        async def chat(self, role, messages, **k):
            assert "Number Theory" in messages[-1]["content"] and "Maxwell" not in messages[-1]["content"]
            return "0 | Zahlentheorie"
    rows = [{"title_de": "Number Theory", "title_en": "Number Theory"},
            {"title_de": "Maxwell-Gleichungen", "title_en": "Maxwell equations"}]
    out = await D._german_titles(L(), rows)
    assert [r["title_de"] for r in out] == ["Zahlentheorie", "Maxwell-Gleichungen"]
