"""V4 adaptive recognition: paragraph units, unit classification and arbitration between two readings of the same lines.

Measured on the 16 development pages (docs/handwriting-v4.md, Phase 1):
  * the main reader reads prose better with paragraph context (V2 regions: prose-line CER 0.112) than in blocks of ≤ 3
    lines (V3: 0.190) or single lines (0.168) — the language context of whole sentences matters;
  * formulas are read best in small blocks (V3 blocks: 51 % exact vs 36 % for V2 regions on the same pages);
  * on lines that mix words and maths, choosing the reading that agrees better with the independent second reader is
    close to the oracle (0.071 vs 0.069); on pure prose the same rule is harmful (0.144 vs 0.112), because the second
    reader reads the same small blocks and shares their errors — so prose keeps the paragraph reading.

Structure (line boxes, roles, ledger ids) never depends on which reading is chosen: the blocks stay the units of the
document; a paragraph reading only supplies text for the blocks it covers."""
from __future__ import annotations

import difflib
import re

from . import latexfix as LF
from .layout import Region

MATH_SHARE_MATH = 0.6       # > 60 % of the characters inside maths → maths unit
MATH_SHARE_MIXED = 0.05     # > 5 % → mixed (thresholds of the Phase-1 line analysis)
MAX_PARA_LINES = 8
PROSE_MARGIN = None         # off. Tried 0.15 (prose keeps the block reading when the second reader agrees with it by
                            # ≥ 0.15 more): on the dev pages it helped once (11-11 r09) and hurt once (21-10 r17, "acht"
                            # kept where the paragraph read "geht") — no evidence for it, the simpler rule stays
MATH_GROUP_SHARE = 1 / 3    # a paragraph group is a formula-annotated layout when ≥ 1/3 of its units are maths units
                            # (16-09 Mathe: 1 of 3 and 1 of 2; 21-10 Religion: one symbol line among 5 prose units)


# ---- classification -----------------------------------------------------------------------------------------------------

def _connector(seg: str) -> bool:
    """Not a formula for the classification: a maths segment without letters or digits ($\\Rightarrow$, $\\rightarrow \\hat{=}$, $\\heartsuit$): arrows and
    symbols that notes use as punctuation in prose — they do not make a unit mixed (measured on the dev pages: Religion
    lines with arrows were sent to the block path and lost their paragraph context)."""
    inner = re.sub(r"\\[A-Za-z]+\*?", " ", seg)
    if not re.search(r"[A-Za-z0-9]", inner):
        return True
    # prose wrapped in maths delimiters (second reader: "$\\Rightarrow Gott ist das, was uns …$", "$$\\text{mit} …$$"):
    # two or more words of ≥ 4 letters are text, not a formula (dev page 21-10 Religion: such units made whole
    # paragraph groups "maths", so the paragraph reading was never used)
    return len(re.findall(r"[A-Za-zÄÖÜäöüß]{4,}", inner)) >= 2


def math_share(tex: str) -> float:
    t = (tex or "").strip()
    if not t:
        return 0.0
    m = sum(len(x.group(0)) for x in LF._MATH_SEG.finditer(t) if not _connector(x.group(0)))
    return m / max(1, len(t))


def illegible(primary: str) -> bool:
    """The main reader saw nothing legible (empty or only \\unleserlich): such a unit is noise for classification."""
    return not re.sub(r"\\unleserlich(\{\})?|\s", "", primary or "")


def classify(primary: str, second: str = "") -> str:
    """prose / mixed / math from the readings of one unit (both readers: the larger maths share counts — a formula one
    reader wrote as text must not send the unit to the prose path)."""
    s = max(math_share(primary), math_share(LF.sanitize(second)) if second else 0.0)
    return "math" if s > MATH_SHARE_MATH else "mixed" if s > MATH_SHARE_MIXED else "prose"


# ---- paragraph units ----------------------------------------------------------------------------------------------------

def paragraphs(regions: list[Region], hc_px: float, max_lines: int = MAX_PARA_LINES) -> list[list[Region]]:
    """Consecutive text units of one column joined into paragraphs (vertical gap ≤ 1.2 character heights, horizontal
    overlap ≥ 30 % of the narrower unit, ≤ max_lines written lines). Noise bands, sketches and lines inside drawings stay
    alone. Returns groups in reading order; a group of one unit needs no paragraph reading."""
    out: list[list[Region]] = []
    cur: list[Region] = []
    for r in regions:
        alone = r.kind != "text" or r.meta.get("noise") or r.meta.get("in_figure") or r.meta.get("from_sketch")
        if alone:
            if cur:
                out.append(cur)
            out.append([r])
            cur = []
            continue
        if cur:
            p = cur[-1]
            gap = r.box[1] - p.box[3]
            ov = min(p.box[2], r.box[2]) - max(p.box[0], r.box[0])
            narrow = min(p.box[2] - p.box[0], r.box[2] - r.box[0])
            if gap > 1.2 * hc_px or ov < 0.3 * narrow or sum(page_lines(x) for x in cur) + page_lines(r) > max_lines:
                out.append(cur)
                cur = []
        cur.append(r)
    if cur:
        out.append(cur)
    return out


def page_lines(r: Region) -> int:
    """Written lines of a unit from the page's line pitch (layout meta), else the region's own estimate."""
    return int(r.meta.get("page_lines") or r.lines or 1)


def union_region(group: list[Region], rid: str) -> Region:
    x0 = min(r.box[0] for r in group); y0 = min(r.box[1] for r in group)
    x1 = max(r.box[2] for r in group); y1 = max(r.box[3] for r in group)
    return Region(rid=rid, page=group[0].page, box=(x0, y0, x1, y1), kind="text", lines=sum(r.lines for r in group),
                  meta={"members": [r.rid for r in group]})


# ---- splitting and assigning a paragraph reading ------------------------------------------------------------------------

def split_lines(tex: str) -> list[str]:
    """Lines of a reading: newlines and LaTeX line breaks outside maths; display maths stays one line."""
    t = LF.sanitize(tex or "")
    protected, out = [], []

    def keep(m):
        protected.append(m.group(0))
        return f"\x00{len(protected) - 1}\x00"
    t = LF._MATH_SEG.sub(keep, t)
    for piece in re.split(r"\n+|\\\\(?:\[[^\]]*\])?", t):
        piece = re.sub(r"\x00(\d+)\x00", lambda m: protected[int(m.group(1))], piece).strip()
        if piece:
            out.append(piece)
    return out


def _tokens(tex: str) -> list[str]:
    """Comparable tokens: words (lower case) and the letter/digit signature of each formula."""
    t = tex or ""
    toks = []
    for m in LF._MATH_SEG.finditer(t):
        sig = "".join(re.findall(r"[A-Za-z0-9]", re.sub(r"\\[A-Za-z]+", " ", m.group(0))))
        if sig:
            toks.append("§" + sig)
    words = re.sub(r"\\[A-Za-z]+\*?", " ", LF._MATH_SEG.sub(" ", t))
    toks += [w.lower() for w in re.findall(r"[A-Za-zÄÖÜäöüß0-9]{2,}", words)]
    return toks


def similarity(a: str, b: str) -> float:
    """Agreement of two readings, 0..1: words must match exactly (in order); formulas get partial credit by the
    character-level similarity of their letter/digit signatures ("F = m a" vs "F = m · b": 0.67, not 0), each formula
    weighted like (signature length / 4) words."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    wa, wb = [t for t in ta if not t.startswith("§")], [t for t in tb if not t.startswith("§")]
    ma, mb = [t[1:] for t in ta if t.startswith("§")], [t[1:] for t in tb if t.startswith("§")]
    num = den = 0.0
    if wa or wb:
        sm = difflib.SequenceMatcher(None, wa, wb, autojunk=False)
        num += 2 * sum(x.size for x in sm.get_matching_blocks())
        den += len(wa) + len(wb)
    if ma or mb:
        used: set[int] = set()
        for x in ma:
            best, bj = 0.0, None
            for j, y in enumerate(mb):
                if j in used:
                    continue
                r = difflib.SequenceMatcher(None, x, y, autojunk=False).ratio()
                if r > best:
                    best, bj = r, j
            if bj is not None:
                used.add(bj)
            num += 2 * best * max(1.0, len(x) / 4)
        den += sum(max(1.0, len(x) / 4) for x in ma) + sum(max(1.0, len(y) / 4) for y in mb)
    return num / den if den else 0.0


def _containment(line: str, unit_text: str) -> float:
    """Share of the line's tokens found (in order) in the unit's text."""
    tl, tu = _tokens(line), _tokens(unit_text)
    if not tl or not tu:
        return 0.0
    sm = difflib.SequenceMatcher(None, tl, tu, autojunk=False)
    return sum(x.size for x in sm.get_matching_blocks()) / len(tl)


def assign(para_lines: list[str], unit_texts: list[str]) -> tuple[list[list[str]], list[int | None]]:
    """Each line of the paragraph reading → the unit whose readings contain it best (unit_texts: main + second reading
    of each unit). Lines that fit no unit (containment < 0.34) are returned as None in the index list and not used.
    The assignment may be non-monotone: that is how a line the reader moved is put back at its place on the page."""
    out: list[list[str]] = [[] for _ in unit_texts]
    idx: list[int | None] = []
    for ln in para_lines:
        scores = [_containment(ln, u) for u in unit_texts]
        best = max(range(len(scores)), key=lambda i: scores[i]) if scores else None
        if best is None or scores[best] < 0.34:
            idx.append(None)
            continue
        out[best].append(ln)
        idx.append(best)
    return out, idx


def moved_lines(idx: list[int | None]) -> int:
    """Lines of the paragraph reading that came out of geometric order (number of descents in the unit sequence)."""
    seq = [i for i in idx if i is not None]
    return sum(1 for a, b in zip(seq, seq[1:]) if b < a)


# ---- formulas from the block reading into the paragraph text ------------------------------------------------------------

def take_formulas(p_text: str, b_text: str) -> tuple[str, int]:
    """The paragraph reading supplies the words, the block reading the formulas (measured: blocks read maths better).
    Each formula of the paragraph text is replaced by the most similar formula of the block reading (normalised edit
    distance ≤ 0.6, each used once, in order). Formulas of the block reading that found no partner are not added here —
    the formula ledger restores them (marked) if they are missing from the result."""
    from ..notebook.recognize import tex_distance
    b_math = [m.group(0) for m in LF._MATH_SEG.finditer(LF.strip_sentinels(b_text or ""))]
    if not b_math:
        return p_text, 0
    used: set[int] = set()
    n = 0

    def inner(seg: str) -> str:
        return re.sub(r"^\$|\$$|^\\\[|\\\]$", "", seg.strip()).strip()

    def rep(m):
        nonlocal n
        best, bd = None, 9.0
        for j, s in enumerate(b_math):
            if j in used:
                continue
            d = tex_distance(inner(m.group(0)), inner(s))
            if d < bd:
                best, bd = j, d
        if best is None or bd > 0.6:
            return m.group(0)
        used.add(best)
        if bd > 0:
            n += 1
        seg = b_math[best]
        # keep the paragraph reading's display/inline form
        if m.group(0).startswith("$") and not seg.startswith("$"):
            seg = "$" + inner(seg) + "$"
        elif m.group(0).startswith("\\[") and not seg.startswith("\\["):
            seg = "\\[ " + inner(seg) + " \\]"
        return seg
    return LF._MATH_SEG.sub(rep, p_text), n


# ---- the decision for one unit -------------------------------------------------------------------------------------------

def decide(cls: str, block_text: str, para_text: str | None, second: str, margin: bool = True) -> dict:
    """Which reading supplies the unit's text. Returns {"source", "text", "reason", "p_sim", "b_sim"}.
      math  → block reading (V3 strength);
      prose → paragraph reading with the block's formulas, unless it does not fit the unit (similarity to both the
              block and the second reading < 0.3: misassigned or hallucinated) or is empty;
      mixed → the reading that agrees better with the second reader (tie → paragraph)."""
    b_sim = similarity(block_text, second) if second else None
    if not para_text or not para_text.strip():
        return {"source": "block", "text": block_text, "reason": "no paragraph text for this unit", "p_sim": None,
                "b_sim": b_sim}
    merged, n = take_formulas(para_text, block_text)
    p_sim = similarity(merged, second) if second else None
    fit = max(similarity(merged, block_text), p_sim or 0.0)
    if cls == "math":
        return {"source": "block", "text": block_text, "reason": "maths unit", "p_sim": p_sim, "b_sim": b_sim}
    if fit < 0.3:
        return {"source": "block", "text": block_text, "reason": "paragraph text does not fit this unit",
                "p_sim": p_sim, "b_sim": b_sim}
    if margin and PROSE_MARGIN is not None and cls == "prose" and b_sim is not None and p_sim is not None \
            and b_sim - p_sim >= PROSE_MARGIN:
        return {"source": "block", "text": block_text, "p_sim": p_sim, "b_sim": b_sim,
                "reason": "prose unit: the second reader clearly confirms the block reading"}
    if cls == "mixed" and second and b_sim is not None and p_sim is not None and b_sim > p_sim:
        return {"source": "block", "text": block_text, "reason": "mixed unit: block reading agrees better with the second reader",
                "p_sim": p_sim, "b_sim": b_sim}
    return {"source": "paragraph", "text": merged, "reason": ("prose unit" if cls == "prose" else
                                                             "mixed unit: paragraph reading agrees at least as well"),
            "p_sim": p_sim, "b_sim": b_sim, "formulas_from_block": n}


def decide_group(units: list[dict]) -> dict[str, dict]:
    """Decisions for the units of one paragraph group (units: {"rid", "cls", "block", "para", "second"}, page order).
      * a group with a maths unit is a formula-annotated layout (labels under formulas, arrows, short lines): there the
        paragraph reader restructures and drops words (dev page 16-09 Mathe: CER 0.07 → 0.27) — all units keep the
        block reading;
      * otherwise each unit is decided by `decide`; then a paragraph line that a unit taking its block reading already
        contains (containment ≥ 0.7) is removed from the paragraph units — the same line must not appear twice
        (dev page 21-10 Religion: a line assigned to the neighbour unit was output twice)."""
    out: dict[str, dict] = {}
    if units and sum(u["cls"] == "math" for u in units) >= MATH_GROUP_SHARE * len(units):
        for u in units:
            b_sim = similarity(u["block"], u["second"]) if u["second"] else None
            out[u["rid"]] = {"source": "block", "text": u["block"], "p_sim": None, "b_sim": b_sim,
                             "reason": ("maths unit" if u["cls"] == "math"
                                        else "paragraph with formulas: block readings kept")}
        return out
    # pass 1 without the prose margin (a paragraph text still holding a neighbour's line agrees less with the second
    # reading of its own unit); pass 2: duplicates removed, final decision with the margin
    for u in units:
        out[u["rid"]] = decide(u["cls"], u["block"], u.get("para"), u["second"], margin=False)
    blocks = [u["block"] for u in units if out[u["rid"]]["source"] == "block"]
    for u in units:
        d = out[u["rid"]]
        if d["source"] != "paragraph":
            continue
        ls = split_lines(u.get("para") or "")
        keep = [ln for ln in ls if not blocks or max(_containment(ln, b) for b in blocks) < 0.7 or len(_tokens(ln)) < 2]
        if not keep:
            out[u["rid"]] = dict(d, source="block", text=u["block"],
                                 reason="paragraph lines already given by the neighbouring block reading")
            continue
        d2 = decide(u["cls"], u["block"], "\n".join(keep), u["second"])
        if len(keep) < len(ls):
            d2["dropped_lines"] = len(ls) - len(keep)
        out[u["rid"]] = d2
    # a unit without paragraph lines of its own whose block reading a neighbour's paragraph text already contains (the
    # paragraph reader gave the line to the neighbour — typically a line cut at a block border): not output twice
    # (dev page 21-10 Religion: "dir aus aller Not helfen" from the paragraph, then "dir aus alter Not helfer" again)
    paras = [out[u["rid"]]["text"] for u in units if out[u["rid"]]["source"] == "paragraph"]
    for u in units:
        d = out[u["rid"]]
        if d["source"] == "block" and not (u.get("para") or "").strip() and u["cls"] != "math" and paras \
                and len(_tokens(u["block"])) >= 2 and max(_containment(u["block"], t) for t in paras) >= 0.7:
            out[u["rid"]] = dict(d, source="contained", text="",
                                 reason="contained in the neighbouring unit's paragraph reading")
    return out


# ---- omissions: a block reading much shorter than the writing ---------------------------------------------------------

SHORT_READING = 0.5     # < half the page's median letters per line width → lines were skipped (dev: 0.29 of median on
                        # 11-11 Religion, where both readers read 1 of 3 lines; correct prose units ≥ 0.5 of median)


def reading_density(text: str, line_boxes: list) -> float:
    """Letters/digits of a reading per unit of written line length (line width / line height, summed over lines)."""
    units = sum((b[2] - b[0]) / max(1, b[3] - b[1]) for b in line_boxes)
    letters = len(re.findall(r"[A-Za-zÄÖÜäöüß0-9]", re.sub(r"\\[A-Za-z]+", " ", LF._MATH_SEG.sub(" ", text or ""))))
    return letters / max(1e-6, units)


def short_readings(dens: dict[str, float]) -> list[str]:
    """Units whose reading is short for their writing (page-relative; needs ≥ 3 units for a page median)."""
    if len(dens) < 3:
        return []
    vals = sorted(dens.values())
    med = vals[len(vals) // 2]
    return [rid for rid, d in dens.items() if med > 0 and d < SHORT_READING * med]


def merge_line_readings(orig: str, lines: list[str]) -> str | None:
    """Text from single-line readings, used when it is clearly longer (≥ 1.5×) than the block reading."""
    ok = [ln for ln in lines if ln and ln.strip()]
    if not ok:
        return None
    joined = "\n".join(ok)
    def n(t):
        return len(re.findall(r"[A-Za-zÄÖÜäöüß0-9]", t or ""))
    return joined if n(joined) >= 1.5 * max(1, n(orig)) else None


# ---- line order inside a unit ------------------------------------------------------------------------------------------

def order_by_second(main_text: str, second: str) -> tuple[str, bool]:
    """Reorder the lines of a reading to the order in which the second reader gives them, when both readers have the same
    lines but in a different order (each main line matched to its most similar second line, similarity ≥ 0.5, all
    lines matched, matches distinct). Returns (text, changed). Otherwise the text is returned unchanged."""
    ml, sl = split_lines(main_text), split_lines(second)
    if len(ml) < 2 or len(sl) < 2:
        return main_text, False
    pos = []
    for m in ml:
        sc = [similarity(m, s) for s in sl]
        j = max(range(len(sc)), key=lambda i: sc[i])
        if sc[j] < 0.5:
            return main_text, False
        pos.append(j)
    if len(set(pos)) != len(pos) or pos == sorted(pos):
        return main_text, False
    ordered = [m for _, m in sorted(zip(pos, ml))]
    return "\n".join(ordered), True
