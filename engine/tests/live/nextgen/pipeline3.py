"""Phase 3 hybrid recognition of one handwritten page (development only, ~/ATLAS-Dev).

    page image (original untouched)
     ├─ PRIMARY  Chandra OCR 2 reads the WHOLE page (own MLX conversion) → blocks: box (0–1000 page scale), label, HTML.
     │           Whole-page reading is the only mode; no cut-out reading by Chandra (it invented long digit runs there).
     ├─ INK      ATLAS ink analysis checks every block against the handwriting under its box:
     │             no ink under a block              → REJECTED (text without supporting handwriting)
     │             more letters than the ink can hold → REJECTED (runaway / invented text)
     │             generation loop                   → REJECTED
     │           and finds handwriting no block covers → review item "not read" (with its box)
     ├─ WITNESS  qwen3-vl (production reader and prompt) reads each surviving text block's crop — a second opinion only:
     │           words where it disagrees are marked \\unsicher[its reading]{Chandra's word}; its text never replaces
     │           Chandra's automatically. Equation blocks: TexTeller as a further opinion.
     └─ OUTPUT   LaTeX body in the production format (\\unsicher marks → existing formula ledger and review screens),
                 blocks with boxes (every passage traceable to the image), review list, overlay picture.
    Nothing is ever "verified" here: agreement only means "no reader disagreed"; acceptance stays with the writer.
    If Chandra cannot run (memory, production busy) or loops on the page, the production reading is used unchanged.

Phases are separate so each model is loaded once per batch (run3.py): chandra → texteller → witness → combine.
"""
from __future__ import annotations

import difflib
import html
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE.parent), str(HERE)]

from atlas_engine.handwriting import layout as L  # noqa: E402
from atlas_engine.handwriting import pages as P  # noqa: E402
from atlas_engine.handwriting.latexfix import _esc_alt  # noqa: E402
from atlas_engine.handwriting.training import norm_text  # noqa: E402
from atlas_engine.notebook.recognize import norm_tex, tex_distance  # noqa: E402
from score_bench import looping, to_body  # noqa: E402

ATTRIBUTION = ("Recognised with Chandra OCR 2 by Datalab (https://huggingface.co/datalab-to/chandra-ocr-2), modified "
               "OpenRAIL-M licence; local 8-bit MLX conversion, not endorsed by Datalab.")
FIGURE_LABELS = {"Figure", "Image", "Diagram", "Chart", "Picture"}
EQUATION_LABELS = {"Equation-Block", "Formula"}

# Ink-support limits, set on the 26 development pages (calibrate_ink.py; never on the independent test pages)
MIN_INK_CHARS = 0.6            # a block needs ink worth at least this many characters (1 unit = 0.35 hc² of ink)
MATH_CONFIRM_DIST = 0.0        # a formula counts as confirmed only when another reader matches it after normalisation
                               # (flag_variants.py, dev pages: 0.25 → 0.0 cut silent formula errors 23 → 13, +6 marks)
MARK_DELETIONS = True          # mark Chandra words the witness did not read at all (see calibration in the report)
MAX_LETTERS_PER_INK = 25.0     # letters ≤ this × ink units. Measured (calibrate_ink.py): genuine handwriting ≤ 8.7
                               # (349 blocks, median 1.4); Phase-2 runaway cut-out readings 79 … 7000 (5 of 5)


@dataclass
class Block:
    bid: str
    label: str
    box: tuple[int, int, int, int]               # page pixels
    html: str
    body: str                                    # LaTeX body of Chandra's reading
    status: str = "unchecked"                    # rejected | figure | crossed_out | agrees | disputed | unchecked
    reasons: list[str] = field(default_factory=list)
    ink: dict = field(default_factory=dict)
    witness: dict = field(default_factory=dict)
    formula: dict = field(default_factory=dict)
    marked: str = ""                             # body with \unsicher marks (what goes into the document)


# ---- Chandra output → blocks -----------------------------------------------------------------------------------------

BLOCK_RE = re.compile(r'<div data-bbox="(\d+) (\d+) (\d+) (\d+)" data-label="([^"]+)">(.*?)</div>\s*(?=<div data-bbox=|\Z)',
                      re.S)


def parse_blocks(text: str, size: tuple[int, int]) -> list[Block]:
    W, H = size
    out = []
    for k, m in enumerate(BLOCK_RE.finditer(text.strip())):
        x0, y0, x1, y1 = (int(v) for v in m.groups()[:4])
        box = (int(x0 * W / 1000), int(y0 * H / 1000), int(x1 * W / 1000), int(y1 * H / 1000))
        label, inner = m.group(5), m.group(6)
        if re.fullmatch(r"\s*(<p>\s*)?<img\b[^>]*/?>\s*(</p>\s*)?", inner):
            label = "Figure"                       # any block that is only a picture (e.g. Chemical-Block) is a drawing
        body = "" if label in FIGURE_LABELS else to_body(f"<div>{inner}</div>").strip()
        body = re.sub(r"\n{3,}", "\n\n", body)
        out.append(Block(f"b{k + 1:02d}", label, box, inner.strip(), body))
    return out


def letters(t: str) -> int:
    """Written characters of a reading: letters and digits, LaTeX command names (\\operatorname, \\frac …) not counted."""
    t = re.sub(r"\\[A-Za-z]+", " ", t)
    return len(re.findall(r"[A-Za-zÄÖÜäöüß0-9]", t))


# ---- ink analysis ---------------------------------------------------------------------------------------------------

class Ink:
    def __init__(self, img: Image.Image):
        self.mask, self.scale = P.ink_mask(img)
        self.wm = L.writing_mask(self.mask)
        self.hc = L.char_height(self.wm)

    def support(self, box) -> dict:
        s = self.scale
        x0, y0, x1, y1 = int(box[0] / s), int(box[1] / s), int(np.ceil(box[2] / s)), int(np.ceil(box[3] / s))
        sub = self.wm[max(0, y0):y1, max(0, x0):x1]
        if sub.size == 0:
            return {"ink_chars": 0.0, "lines": 0, "room": 0.0}
        hc = self.hc
        rows = sub.sum(1) > max(1, 0.01 * sub.shape[1])
        bands, start = [], None
        for i, r in enumerate(list(rows) + [False]):
            if r and start is None:
                start = i
            elif not r and start is not None:
                bands.append((start, i))
                start = None
        merged = []                                    # gaps shorter than 0.3 hc belong to the same written line
        for a, b in bands:
            if merged and a - merged[-1][1] < 0.3 * hc:
                merged[-1] = (merged[-1][0], b)
            else:
                merged.append((a, b))
        lines = sum(1 for a, b in merged if b - a >= 0.5 * hc) or (1 if sub.any() else 0)
        width = int(sub.any(0).sum())
        return {"ink_chars": round(float(sub.sum()) / (0.35 * hc * hc), 2),   # ink area in "characters" (~0.35 hc² each)
                "lines": lines, "room": round(lines * width / hc, 1), "hc": hc}

    def uncovered(self, boxes) -> list[tuple[int, int, int, int]]:
        """Handwriting no read block covers. Leaves out what is not writing: marks in the outer 6 % of the page width
        (margin rule, binding shadow), solid near-square blobs (punch holes) and spots with less ink than ~2 characters
        (grid, fold shadows)."""
        W = self.wm.shape[1] * self.scale
        out = []
        for b in L.uncovered_ink(self.mask, self.scale, list(boxes)):
            if b[2] < 0.06 * W or b[0] > 0.94 * W:
                continue
            if self.support(b)["ink_chars"] < 2.0:
                continue
            s_ = self.scale
            sub = self.mask[int(b[1] / s_):int(b[3] / s_) + 1, int(b[0] / s_):int(b[2] / s_) + 1]
            w, h = b[2] - b[0], b[3] - b[1]
            square = 0.6 <= w / max(h, 1) <= 1.6
            if sub.size and sub.mean() > 0.5 and square:
                continue                                   # solid round/square blob: punch hole, not writing
            if square and 0.015 * W <= max(w, h) <= 0.045 * W and (b[2] < 0.15 * W or b[0] > 0.85 * W):
                continue                                   # hole-sized round blob near the page edge (desk shows through)
            out.append(b)
        return out


def ink_check(b: Block, ink: Ink) -> None:
    b.ink = ink.support(b.box)
    if b.label in FIGURE_LABELS:
        b.status = "figure"                      # the model's own picture description is not transcription: dropped
        return
    n = letters(b.body)
    b.ink["letters"] = n
    if not b.body.strip():
        if "<del>" in b.html:
            b.status, b.reasons = "crossed_out", []        # struck-out writing: left out, as in the references
        elif b.ink["ink_chars"] >= MIN_INK_CHARS:
            b.status, b.reasons = "rejected", ["handwriting here was not transcribed (empty reading)"]
        else:
            b.status, b.reasons = "rejected", ["empty reading"]
    elif looping(b.html) or looping(b.body):
        b.status, b.reasons = "rejected", ["generation loop (repeated text)"]
    elif b.ink["ink_chars"] < MIN_INK_CHARS and n > 0:
        b.status, b.reasons = "rejected", ["no handwriting under this passage"]
    elif n > MAX_LETTERS_PER_INK * max(b.ink["ink_chars"], 0.5) and n > 12:
        b.status, b.reasons = "rejected", [f"more text than the handwriting can hold ({n} letters on ink worth about "
                                           f"{b.ink['ink_chars']:.0f} characters)"]


# ---- witness comparison ----------------------------------------------------------------------------------------------

MATH_RE = re.compile(r"(?<!\\)\$((?:[^$\\]|\\.)+?)(?<!\\)\$|\\\[(.+?)\\\]", re.S)


def math_of(t: str) -> list[str]:
    return [(m.group(1) or m.group(2)).strip() for m in MATH_RE.finditer(t)]


def similarity(a: str, b: str) -> float:
    a, b = norm_text(a), norm_text(b)
    if not a and not b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def same_word(a: str, b: str) -> bool:
    """Same word up to case, umlaut spelling or an inflection ending (Parameter/Parametern) — not immer/nimmer."""
    f = lambda w: w.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")  # noqa: E731
    a, b = f(a), f(b)
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 5 and long_.startswith(short) and len(long_) - len(short) <= 2


def mark_words(body: str, witness_plain: str) -> tuple[str, int]:
    """Mark Chandra's words that the witness read differently: \\unsicher[witness]{word}. Maths and markup untouched."""
    wtoks = norm_text(witness_plain).split()
    wraw = re.sub(r"(?<!\\)\$(?:[^$\\]|\\.)*?(?<!\\)\$|\\\[.*?\\\]", " ", witness_plain, flags=re.S).split()
    # Chandra's plain words with their positions (outside maths and commands)
    spans, pos = [], 0
    for m in re.finditer(r"(?<!\\)\$(?:[^$\\]|\\.)*?(?<!\\)\$|\\\[.*?\\\]|\\[A-Za-z]+(\{[^{}]*\})?|([^\s$\\]+)", body, re.S):
        if m.group(2):
            w = norm_text(m.group(2)).strip()
            if w:
                spans.append((m.start(2), m.end(2), w))
        pos = m.end()
    ctoks = [w for _, _, w in spans]
    sm = difflib.SequenceMatcher(None, ctoks, wtoks, autojunk=False)
    marks = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op not in ("replace", "delete") or (op == "delete" and not MARK_DELETIONS):
            continue
        alt = " ".join(wtoks[j1:j2])
        for i in range(i1, i2):
            if op == "replace" and i2 - i1 == 1 and j2 - j1 == 1 and same_word(ctoks[i], alt):
                continue                                  # spelling-level variant of the same word: not a disagreement
            marks.append((i, alt))
    out, last, n = [], 0, 0
    for i, alt in marks:
        s, e, _ = spans[i]
        word = body[s:e]
        if "{" in word or "}" in word:
            continue
        out.append(body[last:s])
        out.append(f"\\unsicher[{_esc_alt(alt or '(nicht gelesen)')}]{{{word}}}")
        last, n = e, n + 1
    out.append(body[last:])
    return "".join(out), n


def mark_math(body: str, others: list[str]) -> tuple[str, list[dict]]:
    """Flag Chandra's formulas that no other reader confirms (distance > 0.25 to every other reading)."""
    res, out, last = [], [], 0
    for m in MATH_RE.finditer(body):
        tex = (m.group(1) or m.group(2)).strip()
        best = min(((tex_distance(tex, o), o) for o in others), default=(1.0, ""))
        ok = best[0] <= MATH_CONFIRM_DIST
        res.append({"chandra": tex, "closest_other": best[1], "distance": round(best[0], 3), "confirmed": ok})
        if not ok and others and "\\unsicher" not in body[max(0, m.start() - 12):m.start()]:
            out.append(body[last:m.start()])
            out.append(f"\\unsicher[{_esc_alt('$' + best[1] + '$' if best[1] else 'anderer Leser: keine Formel')}]{{{m.group(0)}}}")
            last = m.end()
    out.append(body[last:])
    return "".join(out), res


def combine(blocks: list[Block]) -> None:
    for b in blocks:
        if b.status in ("rejected", "figure", "crossed_out"):
            b.marked = ""
            continue
        w = b.witness.get("text")
        if w is None:
            b.status, b.marked = "unchecked", b.body
            continue
        others = math_of(to_body(w)) + ([b.formula["texteller"]] if b.formula.get("texteller") else [])
        marked, flagged_words = mark_words(b.body, to_body(w))
        marked, fm = mark_math(marked, others) if math_of(b.body) else (marked, [])
        sim = similarity(b.body, to_body(w))
        b.witness.update({"similarity": round(sim, 3), "flagged_words": flagged_words,
                          "formulas": fm, "flagged_formulas": sum(1 for f in fm if not f["confirmed"])})
        b.marked = marked
        disputed = flagged_words or b.witness["flagged_formulas"] or sim < 0.6
        b.status = "disputed" if disputed else "agrees"
        if sim < 0.5 and letters(b.body) > 6:
            b.reasons.append(f"readers disagree strongly (similarity {sim:.2f}) — check against the original")


# ---- page result --------------------------------------------------------------------------------------------------

def page_result(key: str, img: Image.Image, chandra: dict | None, ink: Ink, blocks: list[Block],
                production_body: str | None) -> dict:
    review = []
    for b in blocks:
        if b.status == "rejected":
            review.append({"kind": "rejected", "block": b.bid, "box": b.box, "why": b.reasons, "chandra": b.body[:300]})
        elif b.reasons:
            review.append({"kind": "disagreement", "block": b.bid, "box": b.box, "why": b.reasons})
    covered = [b.box for b in blocks]
    for box in ink.uncovered(covered) if chandra else []:
        review.append({"kind": "not_read", "box": box, "why": ["handwriting here is not covered by any read block"]})
    if chandra is None:
        mode, body = "fallback_production", production_body or ""
    else:
        mode = "hybrid"
        body = "\n\n".join(b.marked for b in blocks if b.marked.strip())
    return {"key": key, "mode": mode, "attribution": ATTRIBUTION if mode == "hybrid" else None,
            "size": img.size, "hc_mask_px": ink.hc, "ink_scale": ink.scale,
            "chandra": {k: v for k, v in (chandra or {}).items() if k != "text"},
            "blocks": [asdict(b) for b in blocks], "review": review, "body": body,
            "counts": {s: sum(1 for b in blocks if b.status == s) for s in
                       ("agrees", "disputed", "unchecked", "rejected", "figure", "crossed_out")} | {"not_read": sum(
                           1 for r in review if r["kind"] == "not_read")}}


COLOURS = {"agrees": (46, 160, 67), "disputed": (230, 150, 0), "unchecked": (120, 120, 120), "rejected": (220, 30, 30),
           "figure": (60, 110, 220), "crossed_out": (160, 160, 160)}


def overlay(img: Image.Image, res: dict, dest: Path) -> None:
    a = img.convert("RGB").copy()
    d = ImageDraw.Draw(a, "RGBA")
    w = max(3, img.width // 500)
    for b in res["blocks"]:
        c = COLOURS[b["status"]]
        d.rectangle(b["box"], outline=c + (255,), width=w, fill=c + (40,) if b["status"] == "rejected" else None)
        d.text((b["box"][0] + 4, b["box"][1] + 2), b["bid"], fill=c + (255,))
    for r in res["review"]:
        if r["kind"] == "not_read":
            d.rectangle(r["box"], outline=(200, 0, 200, 255), width=w)
    s = 1600 / max(a.size)
    a.resize((int(a.width * s), int(a.height * s)), Image.LANCZOS).save(dest)
