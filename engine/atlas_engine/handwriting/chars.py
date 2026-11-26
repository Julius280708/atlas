"""V7: single handwritten characters from verified corrections — only where their boundaries are certain.

A corrected word or formula gives character-level examples ONLY when the ink of its crop separates into exactly as
many glyphs as the verified text has characters (formulas: atoms that are single glyphs), and no glyph is suspiciously
wide (two letters joined) — then glyph k is character k. Cursive words whose letters touch do not separate: they stay
word-level examples (no guessing of letter boundaries). Every character example keeps its image, its box inside the
crop, and its neighbours (context)."""
from __future__ import annotations

import re

import numpy as np
from PIL import Image

from . import layout as L
from . import learning as LE

MAX_WIDTH_RATIO = 2.2      # a glyph wider than 2.2× the median glyph width is probably two letters → unreliable


def glyph_mask(img: Image.Image) -> np.ndarray:
    from .vectorize import drawing_mask
    return drawing_mask(img.convert("RGB"))


def glyphs(img: Image.Image, mask: np.ndarray | None = None) -> list[tuple[int, int, int, int]]:
    """Glyph boxes (x0, y0, x1, y1) left to right: ink components without specks; components that overlap in x by
    ≥ 50 % of the narrower one are one glyph (i-dot, umlaut, '=', ':', 'ä')."""
    m = glyph_mask(img) if mask is None else mask
    comps, _ = L.components(m)
    if not comps:
        return []
    biggest = max(c[4] for c in comps)
    boxes = [[x0, y0, x1, y1] for (y0, x0, y1, x1, a) in comps if a >= max(6, 0.003 * biggest)]
    boxes.sort(key=lambda b: b[0])
    merged: list[list[int]] = []
    for b in boxes:
        for g in merged:
            ov = min(g[2], b[2]) - max(g[0], b[0])
            if ov >= 0.5 * min(g[2] - g[0], b[2] - b[0]):
                g[0], g[1], g[2], g[3] = min(g[0], b[0]), min(g[1], b[1]), max(g[2], b[2]), max(g[3], b[3])
                break
        else:
            merged.append(b)
    merged.sort(key=lambda b: b[0])
    return [tuple(b) for b in merged]


SINGLE_GLYPH_CMDS = set(LE.GREEK) | {"cdot", "times", "pm", "mp", "leq", "geq", "le", "ge", "neq", "ne", "approx", "in",
                                     "to", "infty", "partial", "nabla", "int", "sum", "prod", "Rightarrow", "rightarrow",
                                     "equiv", "div", "ast", "circ", "cup", "cap", "subset", "setminus"}


FUNCTION_NAMES = {"sin", "cos", "tan", "cot", "arg", "ln", "log", "exp", "lim", "max", "min", "Re", "Im", "det"}


def text_units(word: str) -> list[str]:
    return [c for c in (word or "") if not c.isspace()]


def math_units(tex: str) -> list[str] | None:
    """Atoms of a formula, or None when an atom is not a single glyph (fractions, roots, \\mathbb, multi-character
    scripts): such expressions stay expression-level examples."""
    out = []
    for a in LE.tex_atoms(tex):
        if a[1:] in FUNCTION_NAMES:
            out += list(a[1:])                     # \cos is written as three letters c, o, s
            continue
        if len(a) == 1 and a not in "{}":
            out.append(a)
        elif re.fullmatch(r"\\([A-Za-z]+)", a) and a[1:] in SINGLE_GLYPH_CMDS:
            out.append(a)
        elif re.fullmatch(r"[\^_]\{(.)\}", a):
            out.append(a)                          # a single raised / lowered glyph keeps its structure
        else:
            return None
    return out


def segment(img: Image.Image, units: list[str] | None) -> list[dict] | None:
    """[{"char", "box", "left", "right"}] when glyphs and units match one to one, else None (no character examples)."""
    if not units:
        return None
    boxes = glyphs(img)
    if len(boxes) != len(units) or not boxes:
        return None
    widths = sorted(b[2] - b[0] for b in boxes)
    med = widths[len(widths) // 2]
    if len(boxes) >= 3 and max(widths) > MAX_WIDTH_RATIO * max(1, med):
        return None
    out = []
    for k, (u, b) in enumerate(zip(units, boxes)):
        out.append({"char": u, "box": list(b), "left": units[k - 1] if k else "", "right": units[k + 1] if k + 1 < len(units) else ""})
    return out


def char_descriptor(img: Image.Image, box) -> np.ndarray:
    """Descriptor of one glyph: HOG of its ink at 32×32 (4×4 cells × 9 orientations) + aspect."""
    x0, y0, x1, y1 = box
    m = glyph_mask(img)[y0:y1, x0:x1].astype(np.float32)
    return LE.descriptor_of_ink(m, 32, 32)


# ---- the personal handwriting dictionary --------------------------------------------------------------------------------

CHAR_STRONG = 0.85     # nearest verified examples of one character must reach this similarity to vote
VOTE_K = 3             # ... and be the majority of the 3 nearest examples


def capture(db, profile_dir, sample_id: int, img: Image.Image, text: str, family: str, doc_id: int | None) -> int:
    """Character examples of one verified sample (only when its boundaries are certain, see segment). Returns the
    number stored. Glyph images are kept in the profile folder with their box and neighbours."""
    from ..db import now_iso
    units = text_units(text) if family == "text" else math_units(text)
    seg = segment(img, units)
    if not seg:
        return 0
    profile_dir.mkdir(parents=True, exist_ok=True)
    m = glyph_mask(img)
    n = 0
    for k, c in enumerate(seg):
        x0, y0, x1, y1 = c["box"]
        name = f"char-{sample_id:06d}-{k:02d}.png"
        img.crop((max(0, x0 - 2), max(0, y0 - 2), x1 + 2, y1 + 2)).save(profile_dir / name)
        desc = LE.descriptor_of_ink(m[y0:y1, x0:x1].astype(np.float32), 32, 32)
        db.exec("INSERT INTO hw_char_examples(sample_id, doc_id, family, char, left_ctx, right_ctx, box, image, descriptor, "
                "created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (sample_id, doc_id, family, c["char"], c["left"], c["right"], f"{x0},{y0},{x1},{y1}", name,
                 LE.to_blob(desc), now_iso()))
        n += 1
    return n


def examples(db, family: str, exclude_doc: int | None) -> list[dict]:
    rows = db.q("SELECT id, sample_id, doc_id, char, descriptor FROM hw_char_examples WHERE family=? AND active=1", (family,))
    out = []
    for r in rows:
        if exclude_doc is not None and r["doc_id"] == exclude_doc:
            continue
        r["desc"] = LE.from_blob(r["descriptor"])
        out.append(r)
    return out


def dictionary(db) -> dict:
    """Overview per family and character: examples, documents, and contradictions (two examples from different
    documents that look almost identical (≥ CHAR_STRONG) but were verified as different characters)."""
    rows = db.q("SELECT id, doc_id, family, char, descriptor, image, active FROM hw_char_examples")
    out: dict = {"text": {}, "math": {}, "contradictions": []}
    for r in rows:
        e = out[r["family"]].setdefault(r["char"], {"examples": 0, "documents": set(), "image": r["image"]})
        e["examples"] += 1
        e["documents"].add(r["doc_id"])
    act = [dict(r, desc=LE.from_blob(r["descriptor"])) for r in rows if r["active"]]
    for i, a in enumerate(act):
        for b in act[i + 1:]:
            if a["family"] == b["family"] and a["char"] != b["char"] and a["doc_id"] != b["doc_id"] \
                    and LE.similarity(a["desc"], b["desc"]) >= CHAR_STRONG:
                out["contradictions"].append({"a": a["id"], "b": b["id"], "chars": [a["char"], b["char"]]})
    for fam in ("text", "math"):
        for e in out[fam].values():
            e["documents"] = len(e["documents"])
    return out


def votes(img: Image.Image, reading: str, family: str, exs: list[dict]) -> list[dict]:
    """Character evidence for an uncertain reading: its crop is segmented by the reading's own characters (same rule:
    only one-to-one); a glyph whose VOTE_K nearest verified examples (other documents) agree on another character with
    similarity ≥ CHAR_STRONG is a vote {"pos", "read", "voted", "sim", "support"}. Votes are evidence only — they never
    change a reading on their own."""
    if not exs:
        return []
    units = text_units(reading) if family == "text" else math_units(reading)
    seg = segment(img, units)
    if not seg:
        return []
    m = glyph_mask(img)
    out = []
    for k, c in enumerate(seg):
        x0, y0, x1, y1 = c["box"]
        d = LE.descriptor_of_ink(m[y0:y1, x0:x1].astype(np.float32), 32, 32)
        near = sorted(exs, key=lambda e: -LE.similarity(d, e["desc"]))[:VOTE_K]
        if len(near) < VOTE_K or LE.similarity(d, near[-1]["desc"]) < CHAR_STRONG:
            continue
        labels = {e["char"] for e in near}
        if len(labels) == 1 and near[0]["char"] != c["char"]:
            out.append({"pos": k, "read": c["char"], "voted": near[0]["char"], "sim": round(LE.similarity(d, near[0]["desc"]), 3),
                        "support": [e["id"] for e in near]})
    return out
