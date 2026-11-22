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
