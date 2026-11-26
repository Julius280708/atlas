"""V7: personal handwriting dictionary (characters only where certain), insertions / deletions, confidence model,
A/B evaluation with snapshots, original recognition preserved."""
from __future__ import annotations

import asyncio

from PIL import Image, ImageDraw, ImageFont

from atlas_engine.handwriting import chars as C
from atlas_engine.handwriting import learning as L


def _font(size=60):
    try:
        return ImageFont.truetype("/System/Library/Fonts/Noteworthy.ttc", size)
    except OSError:
        return ImageFont.load_default()


def _glyph_row(chars: list[str], gap=40, join=False, size=60) -> Image.Image:
    img = Image.new("RGB", (80 + len(chars) * (size + gap), 140), (250, 250, 246))
    d = ImageDraw.Draw(img)
    x = 30
    for c in chars:
        d.text((x, 30), c, fill=(30, 35, 120), font=_font(size))
        x += size + gap
    if join:
        d.line((30, 85, x - gap, 85), fill=(30, 35, 120), width=5)      # a stroke joining all letters (cursive)
    return img


# ---- character extraction: only where boundaries are certain -----------------------------------------------------------

def test_separate_letters_give_characters_joined_writing_does_not():
    img = _glyph_row(list("nuv"))
    seg = C.segment(img, C.text_units("nuv"))
    assert seg and [s["char"] for s in seg] == ["n", "u", "v"] and seg[1]["left"] == "n" and seg[1]["right"] == "v"
    assert C.segment(_glyph_row(list("nuv"), join=True), C.text_units("nuv")) is None    # cursive: no guessing
    assert C.segment(img, C.text_units("nu")) is None                                    # counts differ: none


def test_maths_units_keep_structure_and_refuse_multi_glyph_atoms():
    assert C.math_units("x^2 = \\nu") == ["x", "^{2}", "=", "\\nu"]
    assert C.math_units("x_2") == ["x", "_{2}"] and C.math_units("x2") == ["x", "2"]
    assert C.math_units("\\cos x") == ["c", "o", "s", "x"]
    assert C.math_units("\\frac{1}{2}") is None and C.math_units("x^{10}") is None and C.math_units("\\mathbb{R}") is None


def test_capture_dictionary_and_contradictions(paths):
    from atlas_engine.db import Database
    db = Database(paths)
    img = _glyph_row(list("nuv"))
    assert C.capture(db, paths.hw_profile, 1, img, "nuv", "text", 10) == 3
    rows = db.q("SELECT * FROM hw_char_examples ORDER BY id")
    assert [r["char"] for r in rows] == ["n", "u", "v"] and all((paths.hw_profile / r["image"]).exists() for r in rows)
    assert rows[0]["right_ctx"] == "u" and rows[0]["box"]
    # the same handwriting verified as other characters in another document → contradiction (not overwritten)
    assert C.capture(db, paths.hw_profile, 2, img, "nuy", "text", 11) == 3
    d = C.dictionary(db)
    assert d["text"]["n"]["examples"] == 2 and d["text"]["n"]["documents"] == 2
    assert any(set(c["chars"]) == {"v", "y"} for c in d["contradictions"])


def test_character_votes_are_evidence_only(paths):
    from atlas_engine.db import Database
    db = Database(paths)
    img = _glyph_row(list("nuv"))
    for doc in (10, 11, 12):
        C.capture(db, paths.hw_profile, doc, img, "nuy", "text", doc)      # verified: the last glyph is a 'y'
    v = C.votes(img, "nuv", "text", C.examples(db, "text", exclude_doc=99))
    assert v and v[0]["pos"] == 2 and v[0]["read"] == "v" and v[0]["voted"] == "y"
    s = L.suggest("nuv", "text", [], None, alternatives=[], char_votes=v)
    assert s["text"] == "nuy" and s["decision"] == "suggest"              # never applied on looks alone
    s2 = L.suggest("nuv", "text", [], None, alternatives=["nuy"], char_votes=v)
    assert s2["decision"] == "apply" and "Alternative" in s2["rule"]      # + the reader's own alternative
    assert C.examples(db, "text", exclude_doc=10) and all(e["doc_id"] != 10 for e in C.examples(db, "text", exclude_doc=10))


# ---- insertions, deletions, confidence -----------------------------------------------------------------------------------

def test_insertions_and_deletions_need_both_neighbours():
    p = L.math_patterns("2x + 1", "2 \\cdot x + 1")
    assert p[0]["from"] == [] and p[0]["to"] == ["\\cdot"] and p[0]["left"] == "2" and p[0]["right"] == "x"
    ex = [{"id": i, "doc_id": d, "patterns": p, "desc": None} for i, d in ((1, 10), (2, 11))]
    s = L.suggest("y = 2x - 3", "math", ex)
    assert s["decision"] == "apply" and s["text"] == "y = 2 \\cdot x - 3"
    assert L.suggest("y = 2a - 3", "math", ex) is None                     # right neighbour differs: nothing
    d = L.math_patterns("a = b ' c", "a = b c")
    assert d and d[0]["to"] == [] and d[0]["from"] == ["'"]
    exd = [{"id": i, "doc_id": k, "patterns": d, "desc": None} for i, k in ((1, 10), (2, 11))]
    assert L.suggest("x = b ' c", "math", exd)["text"] == "x = b c"


def test_confidence_rules_by_independent_evidence():
    one = [{"id": 1, "doc_id": 10, "patterns": [{"type": "greek", "from": ["v"], "to": ["\\nu"], "left": ""}], "desc": None}]
    s = L.suggest("v + 1", "math", one)
    assert s["decision"] == "suggest" and s["signals"]["docs"] == 1
    s2 = L.suggest("v + 1", "math", one, alternatives=["\\nu + 1"])
    assert s2["decision"] == "apply" and s2["signals"]["reader"] is True
    contra = one + [{"id": 2, "doc_id": 11, "patterns": [{"type": "greek", "from": ["v"], "to": ["\\upsilon"], "left": ""}],
                     "desc": None}]
    s3 = L.suggest("v + 1", "math", contra, alternatives=["\\nu + 1"])
    assert s3["decision"] == "suggest" and s3["signals"]["contradiction"]


# ---- pipeline: original recognition kept, evaluation A/B, snapshots ------------------------------------------------------

def _docs(paths, tmp_path, n):
    from atlas_engine.db import Database
    from atlas_engine.handwriting import pipeline as PL
    from atlas_engine.handwriting import store as S
    from test_handwriting import FakeV2, _page4
    db = Database(paths)
    db.set_setting("hw.texteller_check", False)
    db.set_setting("hw.reading", "regions")
    out = []
    for k in range(n):
        did = S.create(db, paths, [_page4(tmp_path / f"Kraefte {k + 1:02d}-10-2026.png")], title=f"K{k}", subject="Physik")
        asyncio.run(PL.process(db, FakeV2(db), paths, did, lambda *a, **kw: None))
        out.append(did)
    return db, PL, S, out


def test_original_recognition_is_what_a_later_correction_learns_from(paths, tmp_path):
    from test_handwriting import FakeV2, _page4
    db, PL, S, (d1, d2) = _docs(paths, tmp_path, 2)
    for d in (d1, d2):
        i = next(x for x in S.items(db, d, "open") if x["kind"] == "display_math")
        PL.resolve_item(db, paths, i["id"], "correct", "F = m b", recompile=False)
    d3 = S.create(db, paths, [_page4(tmp_path / "Kraefte 09-10-2026.png")], title="K9", subject="Physik")
    asyncio.run(PL.process(db, FakeV2(db), paths, d3, lambda *a, **kw: None))
    i3 = next(x for x in S.items(db, d3, "open") if x["kind"] == "display_math")
    assert i3["meta"]["learned"]["decision"] == "apply" and "F = m a" in i3["alternatives"][0]
    out = PL.resolve_item(db, paths, i3["id"], "correct", "F = m c", recompile=False)
    row = db.one("SELECT machine, text FROM hw_samples WHERE id=?", (out["sample_id"],))
    assert row["machine"].replace(" ", "") == "F=ma" and row["text"] == "F = m c"   # learns from the ORIGINAL reading
    assert db.one("SELECT hurt FROM hw_samples WHERE id=(SELECT MIN(id) FROM hw_samples)")["hurt"] == 1


def test_evaluation_ab_rates_and_snapshots(paths, tmp_path):
    db, PL, S, docs = _docs(paths, tmp_path, 4)
    for d in docs[:3]:
        i = next(x for x in S.items(db, d, "open") if x["kind"] == "display_math")
        PL.resolve_item(db, paths, i["id"], "correct", "F = m b", recompile=False)
        w = next(x for x in S.items(db, d, "open") if x["kind"] == "word")
        PL.resolve_item(db, paths, w["id"], "correct", "konkret", recompile=False)
    ev = L.evaluate(db)
    assert ev["corrections"] == 6 and ev["documents"] == 3 and ev["status"] == "MEASURED"
    r = ev["rates"]
    assert r["formula_exact_a"] == 0.0 and r["formula_exact_b"] == 1.0       # each judged by the other two documents
    assert r["text_cer_b"] <= r["text_cer_a"]
    assert ev["by_category"] and ev["regressions"] == 0
    rep = L.report(db)
    assert rep["history"] and rep["history"][0]["corrections"] == 6
    L.report(db)
    assert len(rep["history"]) == len(L.report(db)["history"])               # no new snapshot without new corrections
