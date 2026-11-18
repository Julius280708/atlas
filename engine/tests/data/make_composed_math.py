"""New handwritten-maths test set composed from real human pen strokes (NEWLY CREATED DATA).

Why: the public TexTeller 3.0 weights were trained on existing handwriting datasets
*including their test sets*; 160 of our 200 MathWriting benchmark expressions were
found among TexTeller's training labels after scanning only 39 % of them. Scores on
MathWriting are therefore not a fair measure for TexTeller.

What: new expressions (matrices, fractions, complex fractions, Greek, super/subscripts,
multi-line, mixed text + maths, long expressions) built by placing whole human-written
MathWriting inks (test/valid excerpt, CC BY-NC-SA 4.0, evaluation use only) into new
layouts. Brackets, fraction bars, matrix delimiters and operators are drawn
procedurally with hand-like jitter; the few words in the mixed category are rendered
with a handwriting font. Everything is rendered with one pen on paper-coloured
background, like the existing benchmark images.

Caveat (stated in the report): the expression labels are new, but the individual
components are MathWriting inks that TexTeller may have seen in training. This set
removes whole-expression memorisation, not component familiarity.

    .venv/bin/python tests/data/make_composed_math.py      # writes generated/composed_math/*.png + labels.json
"""
from __future__ import annotations

import json
import math
import random
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from make_testdocs import FONTS, load_ink  # noqa: E402

MW = HERE / "mathwriting" / "mathwriting-2024-excerpt"
OUT = HERE / "generated" / "composed_math"
PEN = (25, 30, 70)
PAPER = (252, 251, 247)
GREEK = re.compile(r"\\(alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta|theta|lambda|mu|nu|xi|pi|rho|sigma|tau|phi|varphi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Pi|Sigma|Phi|Psi|Omega)\b")

Trace = list[tuple[float, float]]


# ---------------------------------------------------------------------------- geometry helpers
def bbox(traces: list[Trace]):
    xs = [x for t in traces for x, _ in t]
    ys = [y for t in traces for _, y in t]
    return min(xs), min(ys), max(xs), max(ys)


def place(traces: list[Trace], x: float, y: float, h: float) -> tuple[list[Trace], tuple]:
    """Scale an ink to height h and put its top-left corner at (x, y). Returns traces and new bbox."""
    x0, y0, x1, y1 = bbox(traces)
    s = h / max(1e-6, y1 - y0)
    out = [[((px - x0) * s + x, (py - y0) * s + y) for px, py in t] for t in traces]
    return out, (x, y, x + (x1 - x0) * s, y + h)


class Hand:
    """Procedural strokes with small, smooth jitter (a hand never draws a perfect line)."""

    def __init__(self, rnd: random.Random):
        self.r = rnd

    def _j(self, a=1.2):
        return self.r.uniform(-a, a)

    def line(self, x0, y0, x1, y1, n=12) -> Trace:
        bow = self._j(2.5)
        pts = []
        for i in range(n + 1):
            t = i / n
            pts.append((x0 + (x1 - x0) * t + self._j(0.5), y0 + (y1 - y0) * t + bow * math.sin(math.pi * t) + self._j(0.5)))
        return pts

    def paren(self, x, y0, y1, left=True) -> Trace:
        h = y1 - y0
        w = h * 0.16
        pts = []
        for i in range(17):
            t = i / 16
            dx = w * math.sin(math.pi * t)
            pts.append(((x + w - dx) if left else (x + dx), y0 + h * t + self._j(0.6)))
        return pts

    def bracket(self, x, y0, y1, left=True) -> list[Trace]:
        w = (y1 - y0) * 0.12
        a, b = (x + w, x) if left else (x, x + w)
        return [self.line(a, y0, b, y0, 4) + self.line(b, y0, b, y1, 10)[1:] + self.line(b, y1, a, y1, 4)[1:]]

    def bar(self, x, y0, y1) -> list[Trace]:
        return [self.line(x, y0, x + self._j(1.5), y1, 10)]

    def plus(self, cx, cy, s) -> list[Trace]:
        return [self.line(cx - s, cy, cx + s, cy, 5), self.line(cx, cy - s, cx, cy + s, 5)]

    def equals(self, cx, cy, s) -> list[Trace]:
        return [self.line(cx - s, cy - s * 0.35, cx + s, cy - s * 0.35, 5), self.line(cx - s, cy + s * 0.35, cx + s, cy + s * 0.35, 5)]


# ---------------------------------------------------------------------------- layout primitives
class Canvas:
    def __init__(self, hand: Hand):
        self.traces: list[Trace] = []
        self.texts: list[tuple[float, float, float, str]] = []      # (x, y, height, word) rendered with a font
        self.hand = hand

    def ink(self, comp, x, y, h):
        t, b = place(comp[0], x, y, h)
        self.traces += t
        return b

    def add(self, strokes):
        self.traces += strokes


def comp_h(label: str, base: float) -> float:
    """Taller components for labels with fractions/sums (they occupy more vertical space)."""
    return base * (1.6 if (r"\frac" in label or r"\sum" in label or r"\int" in label) else 1.0)


def width_of(comp, h):
    x0, y0, x1, y1 = bbox(comp[0])
    return (x1 - x0) * h / max(1e-6, y1 - y0)


# ---------------------------------------------------------------------------- templates
def t_fraction(cv: Canvas, a, b, x=0.0, y=0.0, h=60.0):
    ha, hb = comp_h(a[1], h), comp_h(b[1], h)
    wa, wb = width_of(a, ha), width_of(b, hb)
    w = max(wa, wb) + 20
    cv.ink(a, x + (w - wa) / 2, y, ha)
    bar_y = y + ha + 12
    cv.add([cv.hand.line(x, bar_y, x + w, bar_y)])
    cv.ink(b, x + (w - wb) / 2, bar_y + 12, hb)
    return (x, y, x + w, bar_y + 12 + hb), rf"\frac{{{a[1]}}}{{{b[1]}}}"


def t_complex_fraction(cv: Canvas, a, b, c, h=50.0):
    (x0, y0, x1, y1), inner = t_fraction(cv, a, b, 0, 0, h)
    hc = comp_h(c[1], h)
    wc = width_of(c, hc)
    w = max(x1 - x0, wc) + 30
    bar_y = y1 + 16
    cv.add([cv.hand.line(-15, bar_y, -15 + w, bar_y)])
    cv.ink(c, -15 + (w - wc) / 2, bar_y + 14, hc)
    return rf"\frac{{{inner}}}{{{c[1]}}}"


def _single(label: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9]|\\[A-Za-z]+", label))


def t_script(cv: Canvas, base, sup=None, sub=None, h=70.0):
    """Scripts on a multi-character base get handwritten parentheses — otherwise the image is ambiguous
    (a superscript on 'ab' looks exactly like one on 'b')."""
    hb = comp_h(base[1], h)
    if _single(base[1]):
        x0, y0, x1, y1 = cv.ink(base, 0, 0, hb)
        lab = base[1]
    else:
        cv.add([cv.hand.paren(0, -6, hb + 6, True)])
        x0, y0, x1, y1 = cv.ink(base, 22, 0, hb)
        cv.add([cv.hand.paren(x1 + 6, -6, hb + 6, False)])
        x1 += 24
        lab = "(" + base[1] + ")"
    if sup:
        cv.ink(sup, x1 + 6, y0 - h * 0.45, h * 0.5)
        lab += "^{" + sup[1] + "}"
    if sub:
        cv.ink(sub, x1 + 6, y1 - h * 0.15, h * 0.5)
        lab = lab.replace("^{", "_{" + sub[1] + "}^{", 1) if sup else lab + "_{" + sub[1] + "}"
    return lab


def t_matrix(cv: Canvas, cells, rows, cols, kind, h=50.0):
    widths = [max(width_of(cells[r * cols + c], h) for r in range(rows)) for c in range(cols)]
    gap, vgap = 34, 26
    x = 30.0
    xs = []
    for c in range(cols):
        xs.append(x)
        x += widths[c] + gap
    total_w = x - gap + 30
    for r in range(rows):
        for c in range(cols):
            comp = cells[r * cols + c]
            w = width_of(comp, h)
            cv.ink(comp, xs[c] + (widths[c] - w) / 2, r * (h + vgap), h)
    y1 = rows * (h + vgap) - vgap
    hd = cv.hand
    if kind == "pmatrix":
        cv.add([hd.paren(0, -12, y1 + 12, True), hd.paren(total_w - 10, -12, y1 + 12, False)])
    elif kind == "bmatrix":
        cv.add(hd.bracket(4, -12, y1 + 12, True) + hd.bracket(total_w - 8, -12, y1 + 12, False))
    else:   # vmatrix (determinant)
        cv.add(hd.bar(8, -12, y1 + 12) + hd.bar(total_w - 8, -12, y1 + 12))
    body = r"\\".join("&".join(cells[r * cols + c][1] for c in range(cols)) for r in range(rows))
    return rf"\begin{{{kind}}}{body}\end{{{kind}}}"


def t_lines(cv: Canvas, comps, h=60.0):
    y = 0.0
    for comp in comps:
        hh = comp_h(comp[1], h)
        cv.ink(comp, 0, y, hh)
        y += hh + 34
    return r"\begin{aligned}" + r"\\".join(c[1] for c in comps) + r"\end{aligned}"


def t_long(cv: Canvas, comps, ops, h=60.0):
    x = 0.0
    lab = ""
    for i, comp in enumerate(comps):
        hh = comp_h(comp[1], h)
        x0, y0, x1, y1 = cv.ink(comp, x, (h - hh) / 2, hh)
        lab += comp[1]
        x = x1 + 18
        if i < len(ops):
            if ops[i] == "+":
                cv.add(cv.hand.plus(x + 14, h / 2, 12))
            else:
                cv.add(cv.hand.equals(x + 14, h / 2, 13))
            lab += ops[i]
            x += 46
    return lab


def t_text(cv: Canvas, word: str, comp, h=60.0, after=False):
    if not after:
        cv.texts.append((0, h * 0.15, h * 0.75, word))
        cv.ink(comp, len(word) * h * 0.42 + 24, 0, comp_h(comp[1], h))
        return rf"\text{{{word}}}" + comp[1]
    x0, y0, x1, y1 = cv.ink(comp, 0, 0, comp_h(comp[1], h))
    cv.texts.append((x1 + 24, h * 0.15, h * 0.75, word))
    return comp[1] + rf"\text{{{word}}}"


# ---------------------------------------------------------------------------- render
def render(cv: Canvas, rnd: random.Random, target_h: int = 110) -> Image.Image:
    x0, y0, x1, y1 = bbox(cv.traces)
    for tx, ty, th, word in cv.texts:
        x1 = max(x1, tx + len(word) * th * 0.55)
    s = target_h / max(1.0, y1 - y0) if (y1 - y0) < target_h * 1.2 else 1.0
    s = min(max(s, 0.6), 2.0)
    W, H = int((x1 - x0) * s) + 100, int((y1 - y0) * s) + 100
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)
    for t in cv.traces:
        pts = [((x - x0) * s + 50, (y - y0) * s + 50) for x, y in t]
        if len(pts) == 1:
            x, y = pts[0]
            d.ellipse([x - 1.5, y - 1.5, x + 1.5, y + 1.5], fill=PEN)
        else:
            d.line(pts, fill=PEN, width=3, joint="curve")
    for tx, ty, th, word in cv.texts:
        font = ImageFont.truetype(FONTS[rnd.randrange(len(FONTS))], int(th * s * 1.25))
        d.text(((tx - x0) * s + 50, (ty - y0) * s + 50), word, font=font, fill=PEN)
    return img


# ---------------------------------------------------------------------------- pool + build
def pool():
    items = []
    for split in ("test", "valid"):
        for f in sorted((MW / split).glob("*.inkml")):
            tr, lab = load_ink(f)
            if not lab or r"\\" in lab or "matrix" in lab or len(tr) == 0:
                continue
            items.append((tr, lab, f.stem))
    return items


def build(seed: int = 2026, out: Path = OUT, per: dict | None = None) -> list[dict]:
    rnd = random.Random(seed)
    P = pool()
    short = [c for c in P if len(c[1]) <= 8]
    mid = [c for c in P if 3 <= len(c[1]) <= 14]
    greek = [c for c in P if GREEK.search(c[1]) and len(c[1]) <= 16]
    per = per or {"matrix": 12, "fraction": 8, "complex_fraction": 4, "greek": 12, "script": 12, "multiline": 8,
                  "mixed_text": 6, "long": 6}
    words_de = ["für alle", "wobei", "also", "mit", "falls", "sonst"]
    words_en = ["for all", "where", "hence", "with", "if", "else"]
    out.mkdir(parents=True, exist_ok=True)
    items = []

    cycles: dict[int, list] = {}

    def pick(src):
        """Cycle through a shuffled copy of each pool, so components rarely repeat."""
        q = cycles.setdefault(id(src), [])
        if not q:
            q.extend(rnd.sample(src, len(src)))
        return q.pop()

    for cat, n in per.items():
        for i in range(n):
            cv = Canvas(Hand(rnd))
            if cat == "matrix":
                rows, cols = rnd.choice([(2, 2), (2, 2), (2, 3), (3, 2), (2, 1), (3, 3)])
                kind = rnd.choice(["pmatrix", "bmatrix", "vmatrix"])
                lab = t_matrix(cv, [pick(short) for _ in range(rows * cols)], rows, cols, kind)
            elif cat == "fraction":
                (_, lab) = t_fraction(cv, pick(mid), pick(mid))
            elif cat == "complex_fraction":
                lab = t_complex_fraction(cv, pick(short), pick(short), pick(mid))
            elif cat == "greek":
                g = pick(greek)
                lab = rnd.choice([
                    lambda: t_script(cv, g, sup=pick(short)),
                    lambda: t_fraction(cv, g, pick(mid))[1],
                    lambda: t_long(cv, [g, pick(mid)], ["="]),
                ])()
            elif cat == "script":
                mode = rnd.choice(["sup", "sub", "both"])
                lab = t_script(cv, pick(mid), sup=pick(short) if mode in ("sup", "both") else None,
                               sub=pick(short) if mode in ("sub", "both") else None)
            elif cat == "multiline":
                lab = t_lines(cv, [pick(mid) for _ in range(rnd.choice([2, 2, 3]))])
            elif cat == "mixed_text":
                words = words_de if i % 2 == 0 else words_en
                lab = t_text(cv, rnd.choice(words), pick(mid), after=rnd.random() < 0.4)
            else:   # long
                k = rnd.choice([3, 4])
                lab = t_long(cv, [pick(mid) for _ in range(k)], [rnd.choice(["=", "+"]) for _ in range(k - 1)])
            img = render(cv, rnd)
            key = f"{cat}_{i:02d}"
            img.save(out / f"{key}.png")
            items.append({"id": key, "category": cat, "label": lab})
    (out / "labels.json").write_text(json.dumps(items, indent=1, ensure_ascii=False))
    return items


if __name__ == "__main__":
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 2026
    dest = Path(sys.argv[2]) if len(sys.argv) > 2 else OUT
    its = build(seed, dest)
    print(len(its), "expressions →", dest)
