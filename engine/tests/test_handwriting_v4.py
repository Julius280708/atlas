"""V4: adaptive recognition (paragraph units, classification, arbitration, line order)."""
from __future__ import annotations

from atlas_engine.handwriting import arbitrate as A
from atlas_engine.handwriting.layout import Region


def _r(rid, y0, y1, x0=100, x1=1500, lines=1, **meta):
    return Region(rid=rid, page=1, box=(x0, y0, x1, y1), lines=lines, meta=meta)


def test_classify_prose_mixed_math():
    assert A.classify("Gott ist das, was uns unbedingt angeht") == "prose"
    assert A.classify("Beispiel: $z_1 = 3+2i$ und weitere Worte im Satz hier") == "mixed"
    assert A.classify("$f'(x) = 3x^2 - 3a$") == "math"
    # a formula one reader wrote as text does not make the unit prose
    assert A.classify("f strich von x gleich drei", "$f'(x) = 3$") == "math"


def test_paragraphs_join_close_units_and_stop_at_gaps_noise_and_size():
    rs = [_r("p1-r01", 100, 160), _r("p1-r02", 170, 230, lines=3), _r("p1-r03", 240, 300, lines=3),
          _r("p1-r04", 600, 660),                                     # paragraph gap
          _r("p1-r05", 670, 730, noise=True), _r("p1-r06", 740, 800)]
    groups = [[r.rid for r in g] for g in A.paragraphs(rs, hc_px=30, max_lines=8)]
    assert groups == [["p1-r01", "p1-r02", "p1-r03"], ["p1-r04"], ["p1-r05"], ["p1-r06"]]
    small = [[r.rid for r in g] for g in A.paragraphs(rs[:3], hc_px=30, max_lines=4)]
    assert small == [["p1-r01", "p1-r02"], ["p1-r03"]]


def test_split_lines_keeps_display_maths_whole():
    t = "Erste Zeile\\\\\nZweite $a=b$ Zeile\n\\[ x = \\frac{1}{2} \\\\ y = 2 \\]\nDritte"
    out = A.split_lines(t)
    assert out[:2] == ["Erste Zeile", "Zweite $a=b$ Zeile"] and out[3] == "Dritte" and len(out) == 4
    assert "\\frac{1}{2}" in out[2] and "y = 2" in out[2]          # the two-row display stays one line


def test_assign_puts_a_moved_line_back_to_its_unit():
    units = ["Bindung zu Gott in Beziehung stehen mit Gott", "sich nicht selbst gesetzt haben",
             "Gott = Woher des Gefühls vollkommener Abhängigkeit"]
    para = ["Gott = Woher des Gefühls vollkommener Abhängigkeit", "Bindung zu Gott in Beziehung stehen mit Gott",
            "sich nicht selbst gesetzt haben"]
    per, idx = A.assign(para, units)
    assert idx == [2, 0, 1] and A.moved_lines(idx) == 1
    assert per[2] == ["Gott = Woher des Gefühls vollkommener Abhängigkeit"]


def test_assign_ignores_lines_that_fit_no_unit():
    per, idx = A.assign(["völlig anderer erfundener Satz ohne Bezug"], ["Gott ist das, was uns angeht"])
    assert idx == [None] and per == [[]]


def test_take_formulas_from_block_reading():
    p = "Der Betrag $|z| = |a+bi| = \\sqrt{a^2+6^2}$ heißt Länge"
    b = "Der Betrog $|z| = |a+bi| = \\sqrt{a^2+b^2}$ heißt Lange"
    out, n = A.take_formulas(p, b)
    assert out == "Der Betrag $|z| = |a+bi| = \\sqrt{a^2+b^2}$ heißt Länge" and n == 1


def test_decide_routes_by_class():
    block = "1. Gebot: Vertrauen aus dem einen Gott, solle keine Erbarmungslosigkeit"
    para = "1. Gebot: Vertraue nur dem einen Gott, schaffe keine Ersatzgötter"
    sec = "1. Gebot: Vertrauen aus dem einen Gott, schaffe keine Ersatzgötter"
    d = A.decide("prose", block, para, sec)
    assert d["source"] == "paragraph" and d["text"] == para
    assert A.decide("math", "$x=1$", "$x=7$", "$x=1$")["source"] == "block"
    assert A.decide("prose", block, "", sec)["source"] == "block"            # paragraph missed the unit
    assert A.decide("prose", block, "Ganz anderer Inhalt hier drin", sec)["source"] == "block"   # does not fit


def test_decide_mixed_follows_the_second_reader():
    block = "Beispiel: $z_1 = 3+2i$ liegt auf dem Kreis"
    para = "Beispiel: $z_1 = 3+2i$ liegt auf dem Kreuz"
    assert A.decide("mixed", block, para, "Beispiel: $z_1 = 3+2i$ liegt auf dem Kreis")["source"] == "block"
    assert A.decide("mixed", block, para, "Beispiel: $z_1 = 3+2i$ liegt auf dem Kreuz")["source"] == "paragraph"


def test_order_by_second_reorders_only_clear_cases():
    main = "Gott = Woher des Gefühls vollkommener Abhängigkeit\nBindung zu Gott in Beziehung stehen\nsich nicht selbst gesetzt haben"
    sec = "Bindung zu Gott in Beziehung stehen\nsich nicht selbst gesetzt haben\nGott = Wahrer des Gefühls vollkommener Abhängigkeit"
    out, changed = A.order_by_second(main, sec)
    assert changed and out.split("\n")[0].startswith("Bindung") and out.split("\n")[2].startswith("Gott = Woher")
    same, ch2 = A.order_by_second("Zeile eins hier\nZeile zwei dort", "Zeile eins hier\nZeile zwei dort")
    assert not ch2
    # a second reading with other content: nothing is reordered
    _, ch3 = A.order_by_second(main, "Etwas völlig anderes\nNoch etwas")
    assert not ch3


# ---- pipeline: paragraph reading and arbitration end to end ------------------------------------------------------------

import asyncio  # noqa: E402
import base64  # noqa: E402
import io  # noqa: E402
import re  # noqa: E402

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from test_handwriting import FakeV2  # noqa: E402

PROSE = ["Gott geht uns unbedingt an trotzdem", "können wir uns ihm nicht konkret", "annähern und ihn nicht erfassen",
         "aber Gott kann uns begegnen und", "transzendiert unsere Wirklichkeit"]


class FakeAdaptive(FakeV2):
    """Answers by crop height: the paragraph crop (5 lines) gets the right text; the blocks get misread words; the second
    reader reads the blocks like the main reader but with the moved line in place."""

    def __init__(self, db):
        super().__init__(db)
        self.reads = {"paragraph": 0, "block": 0}

    async def chat_detailed(self, role, messages, *, options=None, timeout=900, top_logprobs=4, model=None):
        img = None
        for m in messages:
            for b in m.get("images") or []:
                img = Image.open(io.BytesIO(base64.b64decode(b)))
        h = img.height if img else 0          # crop heights here: paragraph ~450, blocks ~265 / ~175
        if model == "fake-hw":
            if h > 380:
                self.reads["paragraph"] += 1
                t = "\n".join(PROSE)
            elif h > 220:
                self.reads["block"] += 1
                t = "Gott acht uns unbedingt an trotzdem\nkönnen wir uns ihm nicht konkret\nannähern und ihn nicht erfassen"
            else:
                self.reads["block"] += 1
                t = "aber Gott kann uns begegnen und\ntranszendiert unsere Wirklichkeit"
            toks = [(w, 0.97, []) for w in re.findall(r"\S+\s*", t)]
        else:
            t = ("Gott acht uns unbedingt an trotzdem\nkönnen wir uns ihm nicht konkret\nannähern und ihn nicht erfassen"
                 if h > 220 else "aber Gott kann uns begegnen und\ntranszendiert unsere Wirklichkeit")
            toks = [(t, 0.97, [])]
        return {"text": t, "tokens": toks}


def _prose_page(path):
    img = Image.new("RGB", (1600, 1400), "white")
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype("/System/Library/Fonts/Noteworthy.ttc", 46)
    except OSError:
        f = ImageFont.load_default()
    for i, t in enumerate(PROSE):
        d.text((160, 200 + i * 62), t, fill=(25, 30, 110), font=f)
    img.save(path)
    return path


def test_pipeline_reads_prose_paragraphs_and_arbitrates(paths, tmp_path):
    from atlas_engine.db import Database
    from atlas_engine.handwriting import pipeline as PL
    from atlas_engine.handwriting import store as S
    db = Database(paths)
    db.set_setting("hw.texteller_check", False)
    db.set_setting("hw.segmentation", "v3")               # V4 adaptive recognition works on the V3 blocks
    did = S.create(db, paths, [_prose_page(tmp_path / "Religion 21-10-2026.png")], title="V4", subject="Religion")
    fake = FakeAdaptive(db)
    asyncio.run(PL.process(db, fake, paths, did, lambda *a, **k: None))
    rec = S.load_recognition(paths, S.get(db, did))
    regs = [r for r in rec["pages"][0]["regions"] if r.get("status") == "read"]
    assert fake.reads["paragraph"] == 1                         # one paragraph reading for the two blocks
    arb = [r["arbitration"] for r in regs]
    assert all(a and a["class"] == "prose" and a["source"] == "paragraph" for a in arb)
    tex = S.read_source(paths, S.get(db, did))
    # the paragraph reading supplies the words; where the second reader disagrees the word stays marked (uncertainty kept)
    assert "Gott \\unsicher[acht]{geht} uns unbedingt an" in tex
    assert "Gott acht uns" not in tex
    # V3 behaviour stays selectable
    db.set_setting("hw.recognition", "blocks")
    did2 = S.create(db, paths, [_prose_page(tmp_path / "Religion 22-10-2026.png")], title="V3", subject="Religion")
    fake2 = FakeAdaptive(db)
    asyncio.run(PL.process(db, fake2, paths, did2, lambda *a, **k: None))
    assert fake2.reads["paragraph"] == 0


def test_drawing_needs_written_strokes_and_strong_axes_survive():
    from atlas_engine.handwriting import layout as LY
    from atlas_engine.handwriting import pages as P
    from atlas_engine.handwriting import vectorize as VZ
    import numpy as np
    img = Image.new("RGB", (1200, 1200), (245, 243, 236))
    d = ImageDraw.Draw(img)
    for k in range(0, 1200, 40):                                    # printed grid
        d.line((k, 0, k, 1200), fill=(200, 200, 205), width=2)
        d.line((0, k, 1200, k), fill=(200, 200, 205), width=2)
    d.line((100, 400, 560, 400), fill=(95, 95, 100), width=3)        # pencil axis on a grid line
    d.line((120, 160, 120, 560), fill=(95, 95, 100), width=3)
    d.arc((150, 180, 520, 560), 200, 340, fill=(30, 40, 140), width=4)
    try:
        f = ImageFont.truetype("/System/Library/Fonts/Noteworthy.ttc", 40)
    except OSError:
        f = ImageFont.load_default()
    for i in range(4):                                              # some handwriting: the character height
        d.text((620, 120 + 60 * i), "Parabel mit Scheitel", fill=(25, 30, 110), font=f)
    mask, sc = P.ink_mask(img)
    assert LY.drawing_has_content(mask, sc, (90, 150, 580, 580))
    assert not LY.drawing_has_content(mask, sc, (700, 700, 1150, 1150))   # grid only
    m = VZ.drawing_mask(img)
    # the pencil axis is kept (V3 removed it with the grid), the plain grid line beyond it is not
    assert m[400, 300] or m[401, 300] or m[399, 300]
    assert not (m[400, 900] or m[401, 900] or m[399, 900])


def test_personalisation_is_unvalidated_without_enough_real_corrections(paths):
    from atlas_engine.db import Database
    from atlas_engine.handwriting import training as TR
    db = Database(paths)
    v = TR.validation_status(db)
    assert v["status"] == "UNVALIDATED" and v["samples"] == 0 and not v["ready"]
    db.set_setting("hw.evaluations", [{"summary": {"error_base": 0.2, "error_all": 0.18, "n": 8, "documents": 2}}])
    assert TR.validation_status(db)["status"] == "MEASURED"


def test_arrows_in_prose_do_not_make_a_unit_mixed():
    assert A.classify("$\\Rightarrow$ Gott ist das, was uns unbedingt angeht") == "prose"
    assert A.classify("$\\rightarrow \\hat{=}$ Sinn des Lebens und mehr Worte hier") == "prose"
    assert A.classify("Für alle $x \\in \\mathbb{R}$ gilt die Gleichung hier sicher") == "mixed"


def test_decide_group_keeps_blocks_when_the_group_has_formulas():
    us = [{"rid": "a", "cls": "math", "block": "$f_k(x) = 2x + k$", "para": "$g_k(x)=2x+k$", "second": "$f_k(x)=2x+k$"},
          {"rid": "b", "cls": "prose", "block": "Parameter Variable Schar aller Geraden",
           "para": "(Parameter) (Variable)", "second": "Parameter Variable Schar aller Geraden"}]
    d = A.decide_group(us)
    assert d["a"]["source"] == d["b"]["source"] == "block"


def test_decide_group_drops_a_paragraph_line_the_block_neighbour_already_gives():
    us = [{"rid": "a", "cls": "prose", "block": "Gott gibt mir Mut, sich der Angst zu stellen",
           "para": "Gott gibt Mut, sich der Angst zu stellen\nGott ist das, was uns unbedingt angeht",
           "second": "Gott gibt Mut, sich der Angst zu stellen"},
          {"rid": "b", "cls": "mixed", "block": "Sinn des Lebens $x_1$\nGott ist das, was uns unbedingt angeht",
           "para": None, "second": "Sinn des Lebens $x_1$\nGott ist das, was uns unbedingt angeht"}]
    d = A.decide_group(us)
    assert d["a"]["source"] == "paragraph" and d["a"]["text"] == "Gott gibt Mut, sich der Angst zu stellen"
    assert d["a"]["dropped_lines"] == 1 and d["b"]["source"] == "block"


def test_prose_keeps_paragraph_even_when_second_reader_prefers_block():
    # the margin rule was measured without benefit on the dev pages (one gain, one loss) and is off
    block = "Besondere Verantwortung und Stellung des Herzens hier"
    para = "Gesamte Verantwortung und Stellung des Kindes dort"
    assert A.PROSE_MARGIN is None
    assert A.decide("prose", block, para, block)["source"] == "paragraph"


def test_short_readings_are_found_page_relative():
    lb = [[0, 0, 1000, 50]] * 3                     # 60 width units
    d = {"a": A.reading_density("x" * 120, lb), "b": A.reading_density("y" * 110, lb),
         "c": A.reading_density("z" * 130, lb), "d": A.reading_density("Gott = Warum der Welt", lb)}
    assert A.short_readings(d) == ["d"]
    assert A.short_readings({"a": 1.0, "d": 0.1}) == []          # too few units for a page median
    assert A.merge_line_readings("Gott = Warum", ["Gott = Warum der Welt", "", "Mensch ist gewollt von Gott"]) \
        == "Gott = Warum der Welt\nMensch ist gewollt von Gott"
    assert A.merge_line_readings("Gott = Warum der Welt steht", ["Gott = Warum der Welt"]) is None


LONG = ["Die Schöpfungstexte wollen keine naturwissenschaftliche", "Erklärung geben sondern sie drücken Sinn und",
        "Wert der Welt religiös aus und zeigen den Glauben"]
SHORT = ["Gott Warum der Welt", "Mensch ist gewollt", "steht in Beziehung"]


class FakeSkips(FakeV2):
    """Blocks of the long paragraphs are read fully; the block of short lines (narrow crop) is read as its first line
    only by both readers; single-line crops (low) are read correctly."""

    def __init__(self, db):
        super().__init__(db)
        self.line_reads = 0

    async def chat_detailed(self, role, messages, *, options=None, timeout=900, top_logprobs=4, model=None):
        img = None
        for m in messages:
            for b in m.get("images") or []:
                img = Image.open(io.BytesIO(base64.b64decode(b)))
        w, h = (img.width, img.height) if img else (0, 0)
        if h < 160:                                   # one line
            self.line_reads += 1
            t = SHORT[(self.line_reads - 1) % 3]
        elif w < 900:
            t = SHORT[0]
        else:
            t = "\n".join(LONG)
        return {"text": t, "tokens": [(x, 0.97, []) for x in re.findall(r"\S+\s*", t)] if model == "fake-hw" else [(t, 0.97, [])]}


def test_pipeline_rereads_lines_of_a_block_read_too_short(paths, tmp_path):
    from atlas_engine.db import Database
    from atlas_engine.handwriting import pipeline as PL
    from atlas_engine.handwriting import store as S
    db = Database(paths)
    db.set_setting("hw.texteller_check", False)
    db.set_setting("hw.segmentation", "v3")
    img = Image.new("RGB", (1600, 1900), "white")
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype("/System/Library/Fonts/Noteworthy.ttc", 46)
    except OSError:
        f = ImageFont.load_default()
    y = 150
    for block in (LONG, LONG, SHORT):
        for t in block:
            d.text((160, y), t, fill=(25, 30, 110), font=f)
            y += 62
        y += 300
    p = tmp_path / "Religion 23-10-2026.png"
    img.save(p)
    did = S.create(db, paths, [p], title="Skip", subject="Religion")
    fake = FakeSkips(db)
    asyncio.run(PL.process(db, fake, paths, did, lambda *a, **k: None))
    tex = S.read_source(paths, S.get(db, did))
    assert fake.line_reads == 3
    assert "Mensch ist gewollt" in tex and "steht in Beziehung" in tex
    assert "Zeilen einzeln nachgelesen" in tex


def test_placeholders_never_reach_the_latex():
    from atlas_engine.handwriting import latexfix as LF
    from atlas_engine.handwriting import verify as V
    raw = "NS bei $" + LF.S_OPEN + "0" + LF.S_SEP + LF.S_CLOSE + "x=0$"
    assert LF.strip_sentinels(raw) == "NS bei $x=0$"
    assert all(ch not in c["tex"] for c in V.formula_candidates(raw, "") for ch in LF.SENTINELS)
    out, _ = A.take_formulas("bei $x = 0$", raw)
    assert not any(ch in out for ch in LF.SENTINELS)


def test_prose_in_maths_delimiters_and_illegible_units_do_not_make_maths():
    assert A.classify("$\\Rightarrow$ Gott ist das, was uns angeht",
                      "$\\Rightarrow Gott ist das, was uns unbedingt angeht$") == "prose"
    assert A.classify("f strich von x gleich drei", "$f'(x) = 3$") == "math"      # a real formula still counts
    assert A.illegible("\\unleserlich \\unleserlich{}") and not A.illegible("Gott \\unleserlich")


def test_unit_contained_in_neighbours_paragraph_is_not_output_twice():
    us = [{"rid": "a", "cls": "prose", "block": "Im Gegenzug verspricht Gott: Ich will dir genug geben und",
           "para": "Im Gegenzug verspricht Gott: Ich will dir genug geben und dir aus aller Not helfen",
           "second": "Im Gegenzug verspricht Gott: Ich will dir genug geben und"},
          {"rid": "b", "cls": "prose", "block": "dir aus alter Not helfen", "para": None,
           "second": "dir aus aller Not helfen"}]
    d = A.decide_group(us)
    assert d["a"]["source"] == "paragraph" and d["b"]["source"] == "contained" and d["b"]["text"] == ""


def test_one_symbol_line_does_not_block_a_prose_group():
    prose = {"cls": "prose", "block": "Luther fordert Vertrauen auf Gott", "para": "Luther fordert Vertrauen auf Gott",
             "second": "Luther fordert Vertrauen auf Gott"}
    us = [dict(prose, rid=f"p{i}") for i in range(4)] + [{"rid": "m", "cls": "math", "block": "$x$", "para": None,
                                                          "second": "$x$"}]
    d = A.decide_group(us)
    assert d["p0"]["source"] == "paragraph" and d["m"]["source"] == "block"


def test_caption_never_contains_a_list():
    from atlas_engine.handwriting import tikz as T
    c = T.caption("\\begin{itemize} \\item Handel - Hintergrund \\end{itemize}")
    assert "itemize" not in c and "\\item" not in c and c.startswith("\\caption[")


def test_heading_wrapping_a_block_ends_after_its_first_line():
    from atlas_engine.handwriting import latexfix as LF
    out = LF.sanitize("\\section{Geschichtstheologie Israels\n- Krisenoffenbarungen des Volkes\nHintergrund des Gottes}")
    first = out.strip().split("\n")[0]
    assert first.startswith("\\nsection{}{Geschichtstheologie Israels}")
    assert "Krisenoffenbarungen" in out and "Krisenoffenbarungen" not in first
