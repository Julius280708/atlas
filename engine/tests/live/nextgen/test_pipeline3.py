"""Unit checks of the Phase 3 pipeline logic without models (seconds).

    PYTHONPATH=. <engine venv>/bin/python tests/live/nextgen/test_pipeline3.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE)]
from PIL import Image, ImageDraw  # noqa: E402

import pipeline3 as PL  # noqa: E402

fails = []


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  {info}" if info and not cond else ""))
    if not cond:
        fails.append(name)


def page() -> Image.Image:
    """A synthetic page: two handwritten-like lines at the top, empty paper below."""
    img = Image.new("RGB", (1000, 1400), (245, 244, 238))
    d = ImageDraw.Draw(img)
    for row, y in enumerate((100, 170)):
        x = 80
        for k in range(14):                                     # word-like ink blobs
            w = 25 + (k * 7) % 30
            for j in range(0, w, 6):
                d.line([(x + j, y + (j % 12)), (x + j + 4, y + 28 - (j % 9))], fill=(30, 40, 110), width=3)
            x += w + 18
    return img


def main():
    img = page()
    ink = PL.Ink(img)
    html = ('<div data-bbox="60 60 940 145" data-label="Text"><p>Die Ableitung von <math>f(x)=x^2</math> ist '
            '<math>2x</math> und das gilt immer</p></div>\n'
            '<div data-bbox="60 400 940 440" data-label="Text"><p>1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18</p></div>\n'
            '<div data-bbox="300 600 700 900" data-label="Figure"><img alt="A graph of a parabola"/></div>')
    blocks = PL.parse_blocks(html, img.size)
    check("three blocks parsed", len(blocks) == 3, [b.label for b in blocks])
    check("box scaled from 0–1000 to pixels", blocks[0].box == (60, 84, 940, 203), blocks[0].box)
    check("maths converted", "$f(x)=x^2$" in blocks[0].body, blocks[0].body)
    for b in blocks:
        PL.ink_check(b, ink)
    check("real text on ink is kept", blocks[0].status == "unchecked", (blocks[0].status, blocks[0].reasons, blocks[0].ink))
    check("text on empty paper is rejected", blocks[1].status == "rejected" and "no handwriting" in blocks[1].reasons[0],
          (blocks[1].status, blocks[1].reasons, blocks[1].ink))
    check("figure description dropped", blocks[2].status == "figure" and blocks[2].body == "")

    # runaway: far more letters than the ink under the box can hold
    run = PL.Block("bx", "Text", (60, 84, 400, 140), "", "1" * 400)
    PL.ink_check(run, ink)
    check("runaway digit sequence rejected", run.status == "rejected", (run.reasons, run.ink))
    loop = PL.Block("by", "Text", (60, 84, 940, 203), "", " ".join(["Satz 4:"] * 20))
    PL.ink_check(loop, ink)
    check("generation loop rejected", loop.status == "rejected" and "loop" in loop.reasons[0], loop.reasons)

    # witness marks
    marked, n = PL.mark_words("Die Ableitung von $f(x)=x^2$ ist immer gleich", "Die Ableitung von $f(x)=x^2$ ist nimmer gleich")
    check("disagreeing word marked with the witness reading", n == 1 and "\\unsicher[nimmer]{immer}" in marked, marked)
    check("maths untouched by word marks", "$f(x)=x^2$" in marked)
    m2, n2 = PL.mark_words("Funktionen mit Parameter", "Funktionen mit Parametern")
    check("spelling-level variant not marked", n2 == 0, m2)
    mm, fm = PL.mark_math("es gilt $f'(x)=2x$ und $g(x)=3$", ["f'(x)=2x", "g(x)=8x"])
    check("confirmed formula stays, unconfirmed is marked",
          fm[0]["confirmed"] and not fm[1]["confirmed"] and mm.count("\\unsicher") == 1, mm)

    # combine: Chandra's text stays; nothing is 'verified'; rejected text never reaches the body
    b0 = PL.parse_blocks(html, img.size)
    for b in b0:
        PL.ink_check(b, ink)
    b0[0].witness = {"text": "Die Ableitung von $f(x)=x^2$ ist $2x$ und das gilt nimmer"}
    PL.combine(b0)
    res = PL.page_result("t", img, {"ok": True}, ink, b0, None)
    check("rejected text is not in the document", "11 12 13" not in res["body"], res["body"])
    check("rejected block listed for review with its box", any(r["kind"] == "rejected" and r["box"] for r in res["review"]))
    check("no status claims verification", not any(b["status"] == "verified" for b in res["blocks"]))
    check("Chandra's reading kept, witness only as mark", "\\unsicher[nimmer]{immer}" in res["body"], res["body"])
    check("attribution recorded", res["attribution"] and "Datalab" in res["attribution"])
    fb = PL.page_result("t", img, None, ink, [], "PRODUCTION TEXT")
    check("fallback uses the production reading unchanged", fb["mode"] == "fallback_production" and
          fb["body"] == "PRODUCTION TEXT")
    check("every kept passage has a box", all(len(b["box"]) == 4 for b in res["blocks"]))
    print(f"\n{len(fails)} failed" if fails else "\nall passed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
