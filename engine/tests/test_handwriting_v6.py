"""V6: learning from verified corrections (capture, store, retrieval, safeguards, evaluation, pipeline)."""
from __future__ import annotations

import asyncio

import numpy as np
from PIL import Image, ImageDraw

from atlas_engine.handwriting import learning as L


def _ex(i, doc, src, dst, typ="greek", left="", desc=None):
    return {"id": i, "doc_id": doc, "patterns": [{"type": typ, "from": src, "to": dst, "left": left}], "desc": desc}


# ---- structure ----------------------------------------------------------------------------------------------------------

def test_maths_structure_is_kept_x2_x_sup_x_sub():
    assert L.tex_atoms("x2") == ["x", "2"] and L.tex_atoms("x^2") == ["x", "^{2}"] and L.tex_atoms("x_{2}") == ["x", "_{2}"]
    p = L.math_patterns("x2", "x^2")
    assert len(p) == 1 and {k: p[0][k] for k in ("type", "from", "to", "left")} == \
        {"type": "subsup", "from": ["2"], "to": ["^{2}"], "left": "x"}
    assert L.math_patterns("x2", "x_2")[0]["to"] == ["_{2}"]
    assert L.math_patterns("v(t)", "\\nu(t)")[0]["type"] == "greek"
    assert L.math_patterns("x \\in R", "x \\in \\mathbb{R}")[0]["type"] == "number_set"
    assert L.math_patterns("\\sqrt{a^2+6^2}", "\\sqrt{a^2+b^2}")[0]["inside"] == "\\sqrt"
    assert L.math_patterns("\\frac{1}{2}", "\\int_0^1 x dx") == []          # another formula, not a symbol fix
    assert L.atoms_to_tex(["\\nu", "x"]) == "\\nu x"


# ---- retrieval: context first, evidence, safeguards ---------------------------------------------------------------------

def test_one_document_alone_is_only_a_suggestion_two_documents_apply():
    one = [_ex(1, 10, ["v"], ["\\nu"]), _ex(2, 10, ["v"], ["\\nu"]), _ex(3, 10, ["v"], ["\\nu"])]
    s = L.suggest("v(t) = 3t", "math", one)
    assert s["decision"] == "suggest" and s["docs"] == 1 and len(s["samples"]) == L.MAX_PER_DOC   # no domination
    two = one + [_ex(4, 11, ["v"], ["\\nu"])]
    s2 = L.suggest("v(t) = 3t", "math", two)
    assert s2["decision"] == "apply" and s2["text"] == "\\nu(t) = 3t" and s2["docs"] == 2


def test_context_decides_not_the_subject():
    exs = [_ex(1, 10, ["v"], ["\\nu"]), _ex(2, 11, ["v"], ["\\nu"])]
    assert L.suggest("x^2 + 1", "math", exs) is None                      # no 'v' in the reading: nothing applies
    sub = [_ex(1, 10, ["2"], ["^{2}"], "subsup", left="x"), _ex(2, 11, ["2"], ["^{2}"], "subsup", left="x")]
    assert L.suggest("a2 + 1", "math", sub) is None                       # recorded after 'x', not after 'a'
    assert L.suggest("x2 + 1", "math", sub)["text"] == "x^{2} + 1"


def test_contradicting_corrections_are_never_applied():
    exs = [_ex(1, 10, ["v"], ["\\nu"]), _ex(2, 11, ["v"], ["\\nu"]), _ex(3, 12, ["v"], ["\\upsilon"]),
           _ex(4, 13, ["v"], ["\\upsilon"])]
    s = L.suggest("v + 1", "math", exs)
    assert s["decision"] == "suggest" and s["contradiction"]


def test_one_example_applies_only_with_strong_visual_evidence():
    a = np.zeros(10, dtype=np.float32); a[0] = 1
    b = np.zeros(10, dtype=np.float32); b[0] = 0.6; b[1] = 0.8
    word = [{"id": 1, "doc_id": 10, "patterns": [{"type": "word", "from": ["kontroll"], "to": ["konkret"]}], "desc": a}]
    assert L.suggest("kontroll", "text", word, a)["decision"] == "apply"          # similarity 1.0
    assert L.suggest("kontroll", "text", word, b)["decision"] == "suggest"        # similarity 0.6
    assert L.suggest("ganz anders", "text", word, a) is None


def test_visual_descriptor_prefers_the_same_handwriting():
    def img(text, dx=0):
        im = Image.new("RGB", (400, 90), (250, 250, 246))
        ImageDraw.Draw(im).text((20 + dx, 20), text, fill=(30, 35, 120))
        return im.resize((800, 180))
    d1, d2, d3 = L.descriptor(img("Funktion")), L.descriptor(img("Funktion", 6)), L.descriptor(img("xyz 123 ===")) 
    assert L.similarity(d1, d2) > L.similarity(d1, d3)
    assert L.from_blob(L.to_blob(d1)).shape == d1.shape


# ---- capture, store, rollback, evaluation through the review ------------------------------------------------------------

def _two_documents(paths, tmp_path):
    from atlas_engine.db import Database
    from atlas_engine.handwriting import pipeline as PL
    from atlas_engine.handwriting import store as S
    from test_handwriting import FakeV2, _page4
    db = Database(paths)
    db.set_setting("hw.texteller_check", False)
    db.set_setting("hw.reading", "regions")
    docs = []
    for k in (1, 2):
        did = S.create(db, paths, [_page4(tmp_path / f"Kraefte 0{k}-10-2026.png")], title=f"K{k}", subject="Physik")
        asyncio.run(PL.process(db, FakeV2(db), paths, did, lambda *a, **kw: None))
        docs.append(did)
    return db, PL, S, docs


def test_correction_is_captured_with_crop_patterns_and_log(paths, tmp_path):
    db, PL, S, (d1, _) = _two_documents(paths, tmp_path)
    it = next(i for i in S.items(db, d1, "open") if i["kind"] == "display_math")
    out = PL.resolve_item(db, paths, it["id"], "correct", "F = m b", recompile=False)
    row = db.one("SELECT * FROM hw_samples WHERE id=?", (out["sample_id"],))
    assert row["status"] == "confirmed" and row["origin"] == "correction" and row["doc_id"] == d1
    assert row["page"] == 1 and row["descriptor"] and row["category"] in L.CATEGORIES
    assert (paths.hw_profile / row["image"]).exists()                      # original crop kept
    assert "\"to\": [\"b\"]" in row["patterns"]
    assert db.one("SELECT * FROM hw_learning_log WHERE sample_id=? AND action='add'", (row["id"],))


def test_learning_is_used_on_another_document_never_on_its_own(paths, tmp_path):
    db, PL, S, (d1, d2) = _two_documents(paths, tmp_path)
    it = next(i for i in S.items(db, d1, "open") if i["kind"] == "display_math")
    PL.resolve_item(db, paths, it["id"], "correct", "F = m b", recompile=False)
    assert L.examples(db, exclude_doc=d1, family="math") == []             # same-document leakage excluded
    from test_handwriting import FakeV2, _page4
    d3 = S.create(db, paths, [_page4(tmp_path / "Kraefte 03-10-2026.png")], title="K3", subject="Physik")
    asyncio.run(PL.process(db, FakeV2(db), paths, d3, lambda *a, **kw: None))
    it3 = next(i for i in S.items(db, d3, "open") if i["kind"] == "display_math")
    lr = it3["meta"].get("learned")
    assert lr and lr["samples"] and lr["decision"] == "suggest"           # one document: offered, not applied
    assert "b" in it3["alternatives"][0]
    assert db.one("SELECT * FROM hw_learning_uses WHERE item_id=?", (it3["id"],))
    # the user takes the learned reading → the example helped
    PL.resolve_item(db, paths, it3["id"], "correct", "F = m b", recompile=False)
    assert db.one("SELECT helped FROM hw_samples WHERE id=?", (lr["samples"][0],))["helped"] == 1


def test_rollback_and_disabling(paths, tmp_path):
    db, PL, S, (d1, d2) = _two_documents(paths, tmp_path)
    it = next(i for i in S.items(db, d1, "open") if i["kind"] == "display_math")
    sid = PL.resolve_item(db, paths, it["id"], "correct", "F = m b", recompile=False)["sample_id"]
    assert L.examples(db, exclude_doc=d2, family="math")
    L.set_active(db, sid, False, "falsch gelernt")
    assert L.examples(db, exclude_doc=d2, family="math") == []
    assert db.one("SELECT action FROM hw_learning_log WHERE sample_id=? ORDER BY id DESC", (sid,))["action"] == "disable"
    L.set_active(db, sid, True)
    db.set_setting("hw.learning", "off")
    assert L.learning_mode(db) == "off"
    from test_handwriting import FakeV2, _page4
    d3 = S.create(db, paths, [_page4(tmp_path / "Kraefte 04-10-2026.png")], title="K4", subject="Physik")
    asyncio.run(PL.process(db, FakeV2(db), paths, d3, lambda *a, **kw: None))
    assert not any(i["meta"].get("learned") for i in S.items(db, d3))      # personalisation off: nothing used


def test_reclassify_text_as_formula_is_a_learning_example(paths, tmp_path):
    db, PL, S, (d1, _) = _two_documents(paths, tmp_path)
    it = next(i for i in S.items(db, d1, "open") if i["kind"] == "word")
    out = PL.resolve_item(db, paths, it["id"], "reclassify", "v_0", new_kind="formula", recompile=False)
    assert out["kind"] == "inline_math" and "$v_0$" in S.read_source(paths, S.get(db, d1))
    row = db.one("SELECT * FROM hw_samples WHERE id=?", (out["sample_id"],))
    assert row["category"] == "classification" and row["kind"] == "equation" and row["origin"] == "reclassification"


def test_evaluation_is_not_established_without_enough_real_corrections_and_counts_regressions(paths, tmp_path):
    db, PL, S, (d1, d2) = _two_documents(paths, tmp_path)
    r = L.evaluate(db)
    assert r["status"] == "NOT ESTABLISHED" and r["corrections"] == 0
    # doc1: a → b (correction); doc2: the same reading confirmed as right → would the doc1 pattern change it?
    i1 = next(i for i in S.items(db, d1, "open") if i["kind"] == "display_math")
    PL.resolve_item(db, paths, i1["id"], "correct", "F = m b", recompile=False)
    i2 = next(i for i in S.items(db, d2, "open") if i["kind"] == "display_math")
    PL.resolve_item(db, paths, i2["id"], "confirm", recompile=False)
    r = L.evaluate(db)
    assert r["corrections"] == 1 and r["status"] == "NOT ESTABLISHED"
    assert r["checked_confirmations"] >= 1 and r["regressions"] == 0     # one document only suggests, never applies
    rep = L.report(db)
    assert rep["corrections"] == 1 and rep["math"] == 1 and rep["evaluation"]["status"] == "NOT ESTABLISHED"


def test_regression_is_detected_when_learned_patterns_would_change_a_correct_reading(paths, tmp_path):
    from test_handwriting import FakeV2, _page4
    db, PL, S, (d1, d2) = _two_documents(paths, tmp_path)
    d3 = S.create(db, paths, [_page4(tmp_path / "Kraefte 05-10-2026.png")], title="K5", subject="Physik")
    asyncio.run(PL.process(db, FakeV2(db), paths, d3, lambda *a, **kw: None))
    for d in (d1, d2):                                  # two documents: "a" was really "b"
        i = next(x for x in S.items(db, d, "open") if x["kind"] == "display_math")
        PL.resolve_item(db, paths, i["id"], "correct", "F = m b", recompile=False)
    i3 = next(x for x in S.items(db, d3, "open") if x["kind"] == "display_math")
    PL.resolve_item(db, paths, i3["id"], "confirm", recompile=False)   # here "a" was right
    r = L.evaluate(db)
    assert r["regressions"] == 1                       # the learned pattern would have changed a correct reading
    # each correction, judged without its own document, has one other document as evidence → suggested, not applied
    assert r["fixed_suggested"] == 2 and r["fixed_applied"] == 0 and r["wrong"] == 0
