"""Handwriting V3: segmentation, formula preservation, conversion verification (no models: fakes and synthetic pages)."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from atlas_engine.handwriting import compiler as C
from atlas_engine.handwriting import layout as LY
from atlas_engine.handwriting import pages as P
from atlas_engine.handwriting import pipeline as PL
from atlas_engine.handwriting import store as S
from atlas_engine.handwriting import verify as V

needs_tex = pytest.mark.skipif(C.tex_available() is None, reason="no LaTeX installation")
LINES = ["Gott ist das, was uns angeht", "Sinn und Geschmack fürs Unendliche", "nicht dogmatisch, nicht ethisch",
         "Bindung zu Gott und Beziehung", "Glaube ist Gefühl der Abhängigkeit"]


def _font(size=46):
    try:
        return ImageFont.truetype("/System/Library/Fonts/Noteworthy.ttc", size)
    except OSError:
        return ImageFont.load_default()


def _page(lines=LINES, gap=95, extra=None, x0=180, size=(1600, 2200)) -> Image.Image:
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    for i, t in enumerate(lines):
        d.text((x0, 200 + i * gap), t, fill=(25, 30, 110), font=_font())
    if extra:
        extra(d)
    return img


def _regions(img, legacy=False, group=1):
    mask, sc = P.ink_mask(img)
    return LY.text_regions(mask, sc, 1, legacy=legacy, group=group)


def test_edge_shadow_does_not_join_all_lines():
    """Regression: a thin shadow along the page edge touched every row; V2 made the whole page one region."""
    img = _page(extra=lambda d: d.line((1420, 0, 1430, 1100), fill=(90, 90, 90), width=3))
    v2 = [r for r in _regions(img, legacy=True) if r.kind == "text"]
    v3 = [r for r in _regions(img) if r.kind == "text"]
    assert len(v2) == 1
    assert len(v3) == len(LINES)


def test_valley_split_is_kept():
    """Regression: V2 cut a run at its valley and then merged the touching pieces again (gap ≤ 1)."""
    def speck_bridge(d):
        for y in range(200, 200 + 5 * 95, 3):
            d.point((1350, y), fill=(0, 0, 0))
            d.point((1351, y), fill=(0, 0, 0))
    img = _page(extra=speck_bridge)
    v3 = [r for r in _regions(img) if r.kind == "text"]
    assert len(v3) == len(LINES)
    assert all(r.lines == 1 for r in v3)


def test_margin_sketch_is_separated_and_kept():
    def doodle(d):
        d.ellipse((1250, 180, 1450, 560), outline=(20, 20, 120), width=7)
        d.line((1270, 250, 1430, 500), fill=(20, 20, 120), width=7)
        d.line((1270, 500, 1430, 250), fill=(20, 20, 120), width=7)
    regs = _regions(_page(extra=doodle))
    text = [r for r in regs if r.kind == "text"]
    sk = [r for r in regs if r.kind == "sketch"]
    assert len(sk) == 1 and sk[0].box[0] > 1150            # the doodle is kept as its own element
    assert len(text) == len(LINES)                          # and no longer joins the lines it spans


def test_two_columns_are_read_column_by_column():
    left = ["Erste Spalte Zeile eins", "Erste Spalte Zeile zwei", "Erste Spalte Zeile drei"]
    right = ["Zweite Spalte oben", "Zweite Spalte Mitte", "Zweite Spalte unten"]

    def cols(d):
        for i, t in enumerate(right):
            d.text((1000, 200 + i * 95), t, fill=(25, 30, 110), font=_font(40))
    img = _page(lines=left, x0=120, extra=cols, size=(1800, 1400))
    regs = [r for r in _regions(img) if r.kind == "text"]
    xs = [r.box[0] for r in regs]
    assert len(regs) == 6 and regs[0].meta["columns"] == 2
    assert xs[:3] == sorted(xs[:3]) and max(xs[:3]) < 900 and min(xs[3:]) > 900   # left column first


def test_lines_are_grouped_into_reading_blocks():
    """Lines are found one by one, then read in blocks of ≤ 3 (context for the reader); a paragraph gap, a second
    column and a noise band end a block; every line box is kept."""
    lines = LINES + ["Zweiter Absatz erste Zeile", "Zweiter Absatz zweite Zeile"]
    img = Image.new("RGB", (1600, 2200), "white")
    d = ImageDraw.Draw(img)
    for i, t in enumerate(lines):
        y = 200 + i * 62 + (260 if i >= 5 else 0)              # tight lines, then a paragraph gap
        d.text((180, y), t, fill=(25, 30, 110), font=_font())
    single = [r for r in _regions(img) if r.kind == "text"]
    blocks = [r for r in _regions(img, group=3) if r.kind == "text"]
    assert len(single) == 7
    assert [r.lines for r in blocks] == [3, 2, 2]
    assert blocks[0].meta["line_boxes"] == [list(r.box) for r in single[:3]]
    assert all(b.rid == f"p1-r{k + 1:02d}" for k, b in enumerate(blocks))


def test_second_reader_words_in_maths_are_not_noted_as_formulas():
    assert V.spelled_text(r"\Rightarrow m o g l i c h e E x t r e m")
    assert V.spelled_text(r"\text{Salz } S:")
    assert not V.spelled_text(r"x ( x ^ { 2 } - 3 a ) = 0")
    assert not V.spelled_text(r"\text{ und } x")
    cands = V.formula_candidates("Text ohne Formel", r"$\mathrm{~ i s t ~ e i n e ~ Z a h l}$ und $a^2+b^2=c^2$")
    band = {"tex": "Text ohne Formel"}
    assert V.ensure_formulas(band, cands) == 1                 # only the real formula is noted
    assert "a^2+b^2=c^2" in band["tex"] and "Z a h l" not in band["tex"]
    led = V.ledger([{"rid": "p1-r01", "formulas": cands}], {"p1-r01": band["tex"]})
    assert [e["status"] for e in led] == ["text", "unresolved"]
    cov = V.coverage(led)
    assert cov["second_as_text"] == 1 and cov["detected"] == 1


def test_detex_strips_nested_review_notes():
    tex = "\\begin{document}Wort \\pruefen{Mögliche Formel: ${ \\mathrm { ~ i s t } }$} weiter\\end{document}"
    assert PL.detex(tex).split() == ["Wort", "weiter"]


# ---- formula ledger --------------------------------------------------------------------------------------------------

def test_candidates_pair_readers_and_skip_single_letters():
    c = V.formula_candidates("Es gilt $F(x) = 3x^3 + 3x$ und $a$.", "Es gilt $F(x)=3x^3+3x$ und \\[ F'(x) = 9x^2 + 3 \\]")
    assert [x["sources"] for x in c] == [["primary", "second"], ["second"]]
    assert all(x["tex"] != "a" for x in c)


def test_locate_statuses():
    c = {"tex": "F'(x) = 9x^2 + 3", "sources": ["primary"], "second": None}
    assert V.locate(c, "\\[ F'(x) = 9x^2 + 3 \\]")[0] == "reconstructed"
    assert V.locate(c, "\\unsicher{$F'(x) = 9x^2 + 3$}")[0] == "uncertain"
    assert V.locate(c, "\\pruefen{Leser uneinig}\\[ F'(x) = 8x^2 + 3 \\]")[0] == "uncertain"
    assert V.locate(c, "F'(x) = 9x\\textasciicircum{}2 + 3") == ("uncertain", "as_text")
    assert V.locate(c, "\\pruefen{x}\\originalzeile{review/region-p1-r01.png}\n% \\[ F'(x) = 9x^2 + 3 \\]")[0] == "unresolved"
    assert V.locate(c, "Nein! ist nicht die Ableitung")[0] == "missing"
    assert V.locate(c, "% \\[ F'(x) = 9x^2 + 3 \\]")[0] == "missing"            # commented out = not in the PDF


def test_ensure_formulas_restores_primary_and_notes_second_only():
    band = {"tex": "Vorgehen: ableiten"}
    cands = [{"tex": "F(x) = 3x^3 + 3x", "sources": ["primary"], "second": None, "display": True},
             {"tex": "G(x) = 2", "sources": ["second"], "second": "G(x) = 2", "display": True}]
    assert V.ensure_formulas(band, cands) == 2
    assert "\\[ F(x) = 3x^3 + 3x \\]" in band["tex"] and "wieder eingesetzt" in band["tex"]
    assert "nur zweiter Leser" in band["tex"]
    regs = [{"rid": "p1-r01", "formulas": cands}]
    led = V.ledger(regs, {"p1-r01": band["tex"]})
    assert [e["fid"] for e in led] == ["p1-r01-f1", "p1-r01-f2"]
    assert led[0]["status"] == "uncertain" and led[1]["status"] == "unresolved"
    cov = V.coverage(led)
    assert cov["missing"] == 0 and cov["preserved"] == 1.0 and cov["coverage"] == 0.5


# ---- pipeline: verification and compile fallback -----------------------------------------------------------------------

from test_handwriting import FakeV2, _page4  # noqa: E402


@needs_tex
def test_pipeline_writes_verification_report(paths, tmp_path):
    from atlas_engine.db import Database
    db = Database(paths)
    db.set_setting("hw.texteller_check", False)
    did = S.create(db, paths, [_page4(tmp_path / "Kraefte 05-10-2026.png")], title="V3", subject="Physik")
    out = asyncio.run(PL.process(db, FakeV2(db), paths, did, lambda *a, **k: None))
    rec = S.load_recognition(paths, S.get(db, did))
    v = rec["verification"]
    assert out["compile_ok"] and v["compilation"] == "PASS"
    assert v["formulas"]["detected"] >= 1 and v["formulas"]["missing"] == 0
    assert all(re.fullmatch(r"p1-r\d\d-f\d+", e["fid"]) for e in v["formula_ledger"])
    assert v["text"]["coverage"] is not None and v["text"]["coverage"] >= 0.75
    assert v["overall"] in ("NEEDS REVIEW", "VERIFIED", "UNRELIABLE") and v["overall"] != "VERIFIED"   # open items exist
    assert 0 < v["score"] <= 100


class FakeBroken(FakeV2):
    """The main reader returns a formula line that does not compile (double superscript); the model repair returns the
    same broken text, so the line has to be preserved as the original."""
    PRIMARY = ["\\section{1.1 Kräfte}", "Die Kraft ist konkret gerichtet.", "\\[ F = m^a^b \\]", "%LEER"]
    SECOND = ["1.1 Kräfte", "Die Kraft ist konkret gerichtet.", "\\[ F = m^a^b \\]", "Zusatz am Rand"]


@needs_tex
def test_compile_failure_keeps_the_original_line(paths, tmp_path):
    from atlas_engine.db import Database
    db = Database(paths)
    db.set_setting("hw.texteller_check", False)
    did = S.create(db, paths, [_page4(tmp_path / "Kraefte 06-10-2026.png")], title="Broken", subject="Physik")
    out = asyncio.run(PL.process(db, FakeBroken(db), paths, did, lambda *a, **k: None))
    doc = S.get(db, did)
    tex = S.read_source(paths, doc)
    assert out["compile_ok"]
    assert "\\originalzeile{review/region-p1-r03.png}" in tex                 # handwriting stays in the PDF
    assert (S.doc_dir(paths, doc) / "review" / "region-p1-r03.png").exists()
    v = S.load_recognition(paths, doc)["verification"]
    assert v["formulas"]["missing"] == 0


class FakeFormula(FakeV2):
    """Formula pass: answers the formula prompt like the second reader (2 of 3 against the main reader)."""
    def __init__(self, db):
        super().__init__(db)
        self.formula_calls = 0

    async def chat_detailed(self, role, messages, *, options=None, timeout=900, top_logprobs=4, model=None):
        from atlas_engine.handwriting import lines as LN
        if model == "fake-hw" and messages[-1]["content"] == LN.FORMULA_PROMPT:
            self.formula_calls += 1
            return {"text": "F = m \\cdot b", "tokens": [("F = m \\cdot b", 0.9, [])]}
        return await super().chat_detailed(role, messages, options=options, timeout=timeout, top_logprobs=top_logprobs,
                                           model=model)


@needs_tex
def test_formula_pass_majority_only_on_isolated_formulas(paths, tmp_path):
    from atlas_engine.db import Database
    db = Database(paths)
    db.set_setting("hw.texteller_check", False)
    llm = FakeFormula(db)
    did = S.create(db, paths, [_page4(tmp_path / "Kraefte 07-10-2026.png")], title="C", subject="Physik")
    asyncio.run(PL.process(db, llm, paths, did, lambda *a, **k: None))
    assert llm.formula_calls == 0                                            # configuration C: no formula pass
    db.set_setting("hw.formula_pass", True)
    llm = FakeFormula(db)
    did = S.create(db, paths, [_page4(tmp_path / "Kraefte 08-10-2026.png")], title="Hybrid", subject="Physik")
    asyncio.run(PL.process(db, llm, paths, did, lambda *a, **k: None))
    doc = S.get(db, did)
    tex = S.read_source(paths, doc)
    rec = S.load_recognition(paths, doc)
    assert llm.formula_calls == 1                                            # only the isolated formula region
    assert "F = m \\cdot b" in tex and "F = m a" not in tex                   # majority of two independent readings
    assert "Die Kraft ist" in tex and "kontroll" in tex                       # text lines untouched by the formula pass
    fp = [r["formula_pass"] for pg in rec["pages"] for r in pg["regions"] if r.get("formula_pass")]
    assert fp and fp[0]["decision"] == "majority" and rec["completeness"]["formula_pass_majority"] == 1


# ---- personalisation from real corrections ---------------------------------------------------------------------------

def test_profile_dedup_contradiction_document_spread_and_off(paths):
    from atlas_engine.db import Database
    from atlas_engine.handwriting import personal as PS
    db = Database(paths)
    img = Image.new("RGB", (60, 20), "white")
    add = lambda **k: PS.add_sample(db, paths.hw_profile, image=img, status="confirmed", origin="correction", **k)  # noqa: E731
    add(kind="word", machine="kontroll", text="konkret", source="Dokument 1")
    add(kind="word", machine="kontroll", text="konkret", source="Dokument 1")                 # duplicate → counted once
    add(kind="word", machine="Geschick", text="Geschmack", source="Dokument 1")
    add(kind="word", machine="Geschick", text="Geschichte", source="Dokument 2")              # contradictory → excluded
    for d in (1, 1):
        add(kind="equation", machine="t + 1", text="t - 1", source=f"Dokument {d}")
    p = PS.load(db, paths.hw_profile)
    assert p.duplicates >= 2
    assert "Geschick" not in p.misreadings and any(c["machine"] == "Geschick" for c in p.contradictions)
    assert p.provenance["misreading:kontroll"]["docs"] == 1 and p.provenance["misreading:kontroll"]["ids"]
    # one document only: not applied unless the reader itself offers it; symbol confusion not active
    assert p.resolve("kontroll", [], 0.3) == ("kontroll", None)
    assert p.resolve("kontroll", ["konkret"], 0.3) == ("konkret", "misreading")
    assert p.confusions == {}
    add(kind="word", machine="kontroll", text="konkret", source="Dokument 2")
    add(kind="equation", machine="t + 1", text="t - 1", source="Dokument 2")
    p = PS.load(db, paths.hw_profile)
    assert p.resolve("kontroll", [], 0.3) == ("konkret", "misreading")
    assert p.confusions == {"+": "-"}
    db.set_setting("hw.profile_mode", "off")
    off = PS.load(db, paths.hw_profile)
    assert off.empty and off.mode == "off" and not off.prompt_block() and not off.confusions


def test_personalisation_evaluation_is_per_document_and_refuses_too_little(paths):
    from atlas_engine.db import Database
    from atlas_engine.handwriting import personal as PS
    from atlas_engine.handwriting import training as TR
    db = Database(paths)
    img = Image.new("RGB", (300, 60), "white")
    ImageDraw.Draw(img).text((10, 10), "Kraft", fill="black")
    for i in range(6):
        PS.add_sample(db, paths.hw_profile, kind="word", image=img, machine="kontroll", text="konkret", status="confirmed",
                      origin="correction", source="Dokument A")
    with pytest.raises(ValueError, match="2 Dokumenten"):
        asyncio.run(TR.evaluate_profile(db, FakeV2(db), paths, lambda *a, **k: None))
    for i in range(3):
        PS.add_sample(db, paths.hw_profile, kind="equation", image=img, machine="F = m a", text="F = m \\cdot a",
                      status="confirmed", origin="correction", source="Dokument B")
    seen = []
    real_load = PS.load

    def spy(db_, d, **kw):
        seen.append(kw.get("limit_ids"))
        return real_load(db_, d, **kw)
    PS.load = spy
    try:
        out = asyncio.run(TR.evaluate_profile(db, FakeV2(db), paths, lambda *a, **k: None))
    finally:
        PS.load = real_load
    assert out["documents"] == 2 and out["split"] == "leave-one-document-out" and out["n"] == 9
    assert {"error_base", "error_all", "error_relevant"} <= set(out)
    by_doc = {}
    for r in out["samples"]:
        by_doc.setdefault(r["doc"], set()).add(r["id"])
    assert len(seen) == 2 * len(out["samples"])                                   # 'all' and 'relevant' per sample
    for i, r in enumerate(out["samples"]):
        for ids in seen[2 * i:2 * i + 2]:
            assert not (ids & by_doc[r["doc"]])                                   # never its own document


def test_uncovered_ink_is_found_and_not_dropped():
    img = _page()
    mask, sc = P.ink_mask(img)
    regs = LY.text_regions(mask, sc, 1)
    assert LY.uncovered_ink(mask, sc, [r.box for r in regs]) == []           # all ink assigned
    first = regs[0]
    left = LY.uncovered_ink(mask, sc, [r.box for r in regs[1:]])              # a line the layout lost
    assert len(left) >= 1 and all(b[1] >= first.box[1] - 40 and b[3] <= first.box[3] + 40 for b in left)


def test_region_roles_and_indent():
    R = LY.region_role
    assert R("\\section{1.2 Definition}", (200, 0, 900, 40), 1600, 180, 18)[0] == "heading"
    assert R("- biblischer Gott", (200, 0, 900, 40), 1600, 180, 18)[0] == "bullet"
    assert R("a) Merkmale von Lebenssinn", (200, 0, 900, 40), 1600, 180, 18)[0] == "numbered"
    assert R("\\[ F(x) = 3x^3 \\]", (200, 0, 900, 40), 1600, 180, 18)[0] == "formula"
    assert R("Sinn = etwas, dass wir Dingen zuschreiben", (200, 0, 900, 40), 1600, 180, 18)[0] == "paragraph"
    assert R("Notiz", (1300, 0, 1500, 40), 1600, 180, 18)[0] == "margin"
    assert R("- eingerückt", (330, 0, 900, 40), 1600, 180, 18) == ("bullet", 3)   # 150 px / (3 · 18 px)


def test_reordered_line_is_not_inserted_twice():
    """Block reading: the main reader put the block's last line first; the second reader kept the order. The line is
    not missing — it must not be appended again as 'second reader only' (seen on a held-out page)."""
    from atlas_engine.handwriting import lines as LN
    from atlas_engine.handwriting import latexfix as LF
    main = LF.sanitize("Gott = Woher des Gefühls vollkommener Abhängigkeit $\\rightarrow$ Bindung zu Gott in Beziehung "
                       "stehen mit Gott $\\rightarrow$ sich nicht selbst gesetzt haben")
    second = ("$\\rightarrow$ Bindung zu Gott in Beziehung stehen mit Gott\n$\\rightarrow$ sich nicht selbst gesetzt "
              "haben\n\nGott = Woher des Gefühls vollkommener Abhängigkeit")
    tex, items, stats = LN.consensus(main, second, None)
    assert tex.count("vollkommener") == 1
    assert stats.get("text_second_only", 0) == 0 and stats.get("text_reordered") == 1
    assert tex.startswith("\\pruefen{Zeilenreihenfolge prüfen") and any(i["source"] == "line_order" for i in items)
    # a line the main reader really skipped is still kept
    tex2, _, st2 = LN.consensus(LF.sanitize("Bindung zu Gott"), "Bindung zu Gott\nganz neue Zeile mit Worten", None)
    assert st2.get("text_second_only") == 1 and "ganz neue Zeile" in tex2


def test_tex_umlaut_escapes_become_letters():
    from atlas_engine.handwriting import latexfix as LF
    assert LF.sanitize('Gef\\"uhl der Abh\\"{a}ngigkeit, Gru\\ss{}') == "Gefühl der Abhängigkeit, Gruß"
    assert PL.detex('\\begin{document}Fr\\"ommigkeit\\end{document}') == "Frömmigkeit"
