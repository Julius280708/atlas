"""V5 page analysis: the physical structure of a page before any text region is made.

Finds, from the ink itself (no model call):
  * frames — hand-drawn boxes around a theorem or a formula: a top and a bottom stroke plus at least one side, with
    handwriting inside. A frame is a *container*: its strokes are taken out of the text mask (so they neither split nor
    join lines nor become narrow "sketch" regions), its contents stay text, and the regions inside remember the frame.
  * graphs — sketched coordinate systems and function plots: long smooth single strokes (curves) and/or crossing straight
    lines (axes). A graph is one object: its area is kept out of the text regions and preserved as a drawing (original
    image, TikZ only where the drawing check accepts it).

Why (V5 Phase 1, docs/handwriting-v5.md §1): the text mask (pages.ink_mask) is built for dark writing — light coloured
pencil curves vanish from it and pencil axes along the printed grid are removed with the grid, so graphs were cut into
"text lines"; frames were removed as tall components and their pieces became narrow regions that erased the framed lines
from the reader's crop. Here the colour-preserving drawing mask (vectorize.drawing_mask, with the V4 rule that keeps
pencil axes on grid lines) is used instead, at the text mask's scale.

All boxes returned are page pixels (x0, y0, x1, y1)."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from . import layout as L

EDGE = 0.02          # segments/components touching the page border within 2 % and spanning > half the page: page edges


@dataclass
class Frame:
    fid: str
    box: tuple[int, int, int, int]
    sides: list[str]                 # of "top", "bottom", "left", "right"
    closed: bool
    content: float                   # share of writing ink inside the frame
    mask_box: tuple[int, int, int, int] = (0, 0, 0, 0)

    def as_dict(self) -> dict:
        return {"fid": self.fid, "box": list(self.box), "sides": self.sides, "closed": self.closed,
                "content": round(self.content, 4)}


@dataclass
class Graph:
    gid: str
    box: tuple[int, int, int, int]
    evidence: list[str] = field(default_factory=list)      # "curve", "axes"
    mask_box: tuple[int, int, int, int] = (0, 0, 0, 0)

    def as_dict(self) -> dict:
        return {"gid": self.gid, "box": list(self.box), "evidence": self.evidence}


# ---- primitives ---------------------------------------------------------------------------------------------------------

def _runs(m: np.ndarray, minlen: int) -> list[list[int]]:
    """Horizontal straight strokes: row runs ≥ minlen (1 px vertical tolerance), merged over adjacent rows.
    Returns [x0, y0, x1, y1] in mask px."""
    d = m.copy()
    d[1:] |= m[:-1]
    d[:-1] |= m[1:]
    raw = []
    for y in range(d.shape[0]):
        idx = np.flatnonzero(np.diff(np.concatenate([[0], d[y].astype(np.int8), [0]])))
        for a, b in zip(idx[::2], idx[1::2]):
            if b - a >= minlen:
                raw.append((int(a), y, int(b), y + 1))
    segs: list[list[int]] = []
    for x0, y0, x1, y1 in raw:
        for s in segs:
            if y0 <= s[3] + 1 and min(x1, s[2]) - max(x0, s[0]) > 0.5 * min(x1 - x0, s[2] - s[0]):
                s[0], s[2], s[3] = min(s[0], x0), max(s[2], x1), y1
                break
        else:
            segs.append([x0, y0, x1, y1])
    return segs


def _page_edge(box: list[int] | tuple, shape: tuple[int, int]) -> bool:
    H, W = shape
    x0, y0, x1, y1 = box
    touches = x0 <= EDGE * W or y0 <= EDGE * H or x1 >= (1 - EDGE) * W or y1 >= (1 - EDGE) * H
    return touches and ((x1 - x0) > 0.5 * W or (y1 - y0) > 0.5 * H)


def segments(dm: np.ndarray, hc: int) -> tuple[list[list[int]], list[list[int]]]:
    """Straight horizontal (≥ 6 character heights) and vertical (≥ 3) strokes, page edges excluded."""
    hs = [s for s in _runs(dm, 6 * hc) if not _page_edge(s, dm.shape)]
    vs = [[s[1], s[0], s[3], s[2]] for s in _runs(np.ascontiguousarray(dm.T), 3 * hc)]
    vs = [s for s in vs if not _page_edge(s, dm.shape)]
    return hs, vs


def _single_stroke(sub: np.ndarray) -> float:
    """Share of columns crossed by exactly one stroke (a function curve: ~1; handwriting: loops, many strokes)."""
    cols = [c for c in sub.T if c.any()]
    if not cols:
        return 0.0
    ones = sum(1 for c in cols if np.count_nonzero(np.diff(np.concatenate([[0], c.astype(np.int8), [0]])) == 1) == 1)
    return ones / len(cols)


def curves(dm: np.ndarray, hc: int) -> list[tuple[int, int, int, int]]:
    """Long smooth single strokes: ≥ 10 character heights wide, ≥ 2.5 tall (underlines are flatter), one stroke per column
    in ≥ 80 % of the columns, thin (≤ 0.6 character heights of ink per column). Mask px boxes."""
    comps, lab = L.components(dm)
    out = []
    for i, (y0, x0, y1, x1, a) in enumerate(comps, 1):
        h, w = y1 - y0, x1 - x0
        if w < 10 * hc or h < 2.5 * hc or _page_edge((x0, y0, x1, y1), dm.shape):
            continue
        sub = lab[y0:y1, x0:x1] == i
        ncols = int(sub.any(axis=0).sum())
        if a / max(1, ncols) > 0.6 * hc:
            continue
        if _single_stroke(sub) >= 0.8:
            out.append((x0, y0, x1, y1))
    return out


def axis_crosses(hs: list[list[int]], vs: list[list[int]], hc: int) -> list[tuple[int, int, int, int]]:
    """A horizontal and a vertical straight stroke that cross away from their ends (coordinate axes). Frame corners and
    underlines do not cross."""
    out = []
    for h in hs:
        hy = (h[1] + h[3]) / 2
        for v in vs:
            vx = (v[0] + v[2]) / 2
            if h[0] + hc < vx < h[2] - hc and v[1] + 0.5 * hc < hy < v[3] - 0.5 * hc:
                out.append((min(h[0], v[0]), min(h[1], v[1]), max(h[2], v[2]), max(h[3], v[3])))
    return out


def _union(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _near(a, b, d) -> bool:
    return a[0] - d <= b[2] and b[0] - d <= a[2] and a[1] - d <= b[3] and b[1] - d <= a[3]


def _group(boxes: list[tuple], d: float) -> list[tuple]:
    boxes = [tuple(b) for b in boxes]
    changed = True
    while changed:
        changed = False
        out: list[tuple] = []
        for b in boxes:
            for i, o in enumerate(out):
                if _near(b, o, d):
                    out[i] = _union(o, b)
                    changed = True
                    break
            else:
                out.append(b)
        boxes = out
    return boxes


def long_strokes(dm: np.ndarray, hc: int) -> list[tuple[int, int, int, int]]:
    """Straight or gently curved strokes of any direction (vectors, axes fragments, circles, function lines): extent
    ≥ 5 character heights and a skeleton at most 1.8× the extent (open strokes) or 4.5× (a large closed curve, both sides
    ≥ 4 character heights). Handwritten words zig-zag: their skeleton is several times their width. Mask px."""
    from .vectorize import skeletonize
    comps, lab = L.components(dm)
    out = []
    for i, (y0, x0, y1, x1, a) in enumerate(comps, 1):
        h, w = y1 - y0, x1 - x0
        ext = max(w, h)
        if ext < 5 * hc or _page_edge((x0, y0, x1, y1), dm.shape):
            continue
        sub = lab[y0:y1, x0:x1] == i
        sk = int(skeletonize(sub).sum())
        if sk == 0 or a / sk > 0.6 * hc:              # thick blobs (highlighter, filled areas) are not strokes
            continue
        closed = min(w, h) >= 4 * hc
        if sk <= 1.8 * ext or (closed and sk <= 4.5 * ext):
            out.append((x0, y0, x1, y1))
    return out


def large_figures(dm: np.ndarray, hc: int) -> list[tuple[int, int, int, int]]:
    """One thin component at least 8 character heights in both directions with a moderate skeleton (≤ 10× its extent): a
    circle with spokes, a coordinate cross with its graph. Handwriting never forms a single component that tall. Mask px."""
    from .vectorize import skeletonize
    comps, lab = L.components(dm)
    out = []
    for i, (y0, x0, y1, x1, a) in enumerate(comps, 1):
        h, w = y1 - y0, x1 - x0
        H, W = dm.shape
        if min(w, h) < 8 * hc or x0 <= 0.01 * W or y0 <= 0.01 * H or x1 >= 0.99 * W or y1 >= 0.99 * H:
            continue                                      # touching the border: the photo's paper edge, not a drawing
        sub = lab[y0:y1, x0:x1] == i
        sk = int(skeletonize(sub).sum())
        if sk and a / sk <= 0.6 * hc and sk <= 10 * max(w, h):
            out.append((x0, y0, x1, y1))
    return out


def stroke_groups(strokes: list[tuple], hc: int) -> list[tuple[int, int, int, int]]:
    """Groups of ≥ 2 long strokes within 2 character heights that span ≥ 6 × 4 character heights and include a stroke
    that is not flat (an underline next to a heading is not a drawing; neither is a single arrow)."""
    out = []
    for g in _group(list(strokes), 2 * hc):
        members = [s for s in strokes if _inside(s, g)]
        if len(members) < 2 or (g[2] - g[0]) < 6 * hc or (g[3] - g[1]) < 4 * hc:
            continue
        if not any((s[3] - s[1]) >= 3 * hc for s in members):
            continue
        out.append(g)
    return out


# ---- frames -------------------------------------------------------------------------------------------------------------

def find_frames(dm: np.ndarray, wm: np.ndarray, hc: int, hs, vs) -> list[tuple[tuple[int, int, int, int], list[str], float]]:
    """Rectangles of a top and a bottom stroke (overlapping ≥ 70 %) and ≥ 1 side stroke near their ends, 1.5 character
    heights to 45 % of the page tall, with handwriting inside (≥ 0.5 % of the interior). Mask px."""
    H, W = dm.shape
    cands = []
    for i, t in enumerate(hs):
        for b in hs:
            if b is t or b[1] <= t[3]:
                continue
            hgt = b[3] - t[1]
            if hgt < 1.5 * hc or hgt > 0.45 * H:
                continue
            ov = min(t[2], b[2]) - max(t[0], b[0])
            if ov < 0.7 * min(t[2] - t[0], b[2] - b[0]):
                continue
            x0, x1 = min(t[0], b[0]), max(t[2], b[2])
            y0, y1 = t[1], b[3]

            def side(xx):
                return any(abs((v[0] + v[2]) / 2 - xx) <= 1.5 * hc and
                           min(v[3], y1) - max(v[1], y0) >= 0.5 * (y1 - y0) for v in vs)
            sides = ["top", "bottom"] + (["left"] if side(x0) else []) + (["right"] if side(x1) else [])
            if len(sides) < 3:
                continue
            ix0, iy0, ix1, iy1 = x0 + hc // 2, y0 + hc // 2, x1 - hc // 2, y1 - hc // 2
            content = float(wm[iy0:iy1, ix0:ix1].mean()) if ix1 > ix0 and iy1 > iy0 else 0.0
            if content < 0.005:
                continue
            cands.append(((x0, y0, x1, y1), sides, content))
    # the tightest rectangle wins among overlapping candidates (several stroke pairs can describe one frame)
    cands.sort(key=lambda c: (c[0][2] - c[0][0]) * (c[0][3] - c[0][1]))
    out = []
    for c in cands:
        if any(_iou(c[0], o[0]) > 0.3 or _inside(o[0], c[0]) for o in out):
            continue
        out.append(c)
    return out


def _iou(a, b) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua else 0.0


def _inside(inner, outer) -> bool:
    return inner[0] >= outer[0] and inner[1] >= outer[1] and inner[2] <= outer[2] and inner[3] <= outer[3]


# ---- graphs -------------------------------------------------------------------------------------------------------------

def _trim_text_rows(box: tuple, wm: np.ndarray, strokes: list, hc: int) -> tuple:
    """Text lines at the top or bottom edge of a drawing box that no drawing stroke passes through are cut off — a
    heading above a plot or a sentence below it stays text (V5 dev finding, 14-10 VK p1: "Addition und Subtraktion in
    der Gauß'schen Zahlenebene" and the annotation below the vectors were swallowed by the drawing)."""
    x0, y0, x1, y1 = box
    rows = wm[y0:y1, x0:x1].any(axis=1)
    covered = np.zeros(y1 - y0, dtype=bool)
    for s in strokes:
        if s[2] > x0 and s[0] < x1 and s[3] > y0 and s[1] < y1:
            covered[max(0, s[1] - y0):max(0, min(y1, s[3]) - y0)] = True
    # bands of text rows separated by ≥ 0.3 character heights of empty rows
    bands, start, gap = [], None, 0
    for i, r in enumerate(rows):
        if r:
            if start is None:
                start = i
            gap = 0
        elif start is not None:
            gap += 1
            if gap >= max(2, int(0.3 * hc)):
                bands.append((start, i - gap + 1))
                start, gap = None, 0
    if start is not None:
        bands.append((start, len(rows)))
    top, bot = 0, len(rows)
    for a, b in bands:                                        # from the top
        if covered[a:b].any():
            break
        top = b
    for a, b in reversed(bands):                              # from the bottom
        if covered[a:b].any() or b <= top:
            break
        bot = a
    if bot - top < 4 * hc:
        return box                                            # nothing sensible left: keep the box as it was
    return (x0, y0 + top, x1, y0 + bot)


def _whole_words(box: tuple, wm_comps: list, hc: int) -> tuple:
    """Extend a drawing box sideways so that it never cuts through a label written beside the plot ("Ableitung" left
    of a graph, V5 dev): text-mask components that cross the left or right border within the box's rows are taken in,
    then the letters next to them on the same row (half a character height apart), at most 8 character heights per
    side. Only sideways: growing at the top or bottom border pulled whole text lines into the drawing (25-09 Mathe,
    V5 dev run) — lines above and below are handled by _trim_text_rows."""
    x0, y0, x1, y1 = box
    lim0, lim1 = x0 - 8 * hc, x1 + 8 * hc
    nx0, nx1 = x0, x1
    for _ in range(3):
        changed = False
        for (cy0, cx0, cy1, cx1, a) in wm_comps:
            if (cx1 - cx0) > 12 * hc or (cy1 - cy0) > 3 * hc or cy0 < y0 or cy1 > y1:
                continue                                      # only writing inside the box's rows
            if cx0 < nx0 <= cx1 + 0.5 * hc and cx0 >= lim0:
                nx0, changed = cx0, True
            if cx0 - 0.5 * hc <= nx1 < cx1 and cx1 <= lim1:
                nx1, changed = cx1, True
        if not changed:
            break
    return (nx0, y0, nx1, y1)


def find_graphs(dm: np.ndarray, hc: int, hs, vs) -> list[tuple[tuple[int, int, int, int], list[str]]]:
    """Seeds (curves, axis crosses) grouped when within 2 character heights; each group grows over the drawing strokes
    that touch it (curve parts, ticks, arrows; components no larger than the group) and gets a margin of one character
    height for labels. Mask px."""
    strokes = long_strokes(dm, hc)
    seeds = ([(b, "curve") for b in curves(dm, hc)] + [(b, "axes") for b in axis_crosses(hs, vs, hc)]
             + [(b, "strokes") for b in stroke_groups(strokes, hc)] + [(b, "figure") for b in large_figures(dm, hc)])
    if not seeds:
        return []
    groups = _group([s[0] for s in seeds], 2 * hc)
    comps, _ = L.components(dm)
    out = []
    for g in groups:
        ev = sorted({k for b, k in seeds if _near(b, g, 2 * hc)})
        box = g
        # one pass, no chaining: labels and ticks (small components) and further long strokes touching the graph
        for (y0, x0, y1, x1, a) in comps:
            cb = (x0, y0, x1, y1)
            if not _near(cb, g, 1.0 * hc):
                continue
            small = (x1 - x0) <= 3 * hc and (y1 - y0) <= 2.5 * hc
            if small or cb in strokes:
                box = _union(box, cb)
        H, W = dm.shape
        box = (max(0, box[0] - hc), max(0, box[1] - hc), min(W, box[2] + hc), min(H, box[3] + hc))
        out.append((box, ev))
    out = [o for o in out if not any(o is not p and _inside(o[0], p[0]) for p in out)]
    return out


# ---- page analysis ------------------------------------------------------------------------------------------------------

def analyse(img: Image.Image, mask: np.ndarray, scale: float, page: int = 1) -> dict:
    """Frames and graphs of one page. mask = pages.ink_mask result (its scale: mask px × scale = page px)."""
    from . import vectorize as V
    H, W = mask.shape
    wm = L.writing_mask(mask)
    hc = L.char_height(wm)
    dm = V.drawing_mask(img.convert("RGB").resize((W, H)))
    hs, vs = segments(dm, hc)
    frames = find_frames(dm, wm, hc, hs, vs)
    # frame strokes out of the drawing mask before graphs are searched (a frame is a closed shape of long strokes too)
    dm2 = _without_sides(dm, frames, hc)
    hs2, vs2 = segments(dm2, hc)
    graphs = find_graphs(dm2, hc, hs2, vs2)
    wm_comps, _ = L.components(wm)
    # strokes with height (vectors, curves, axes, figures) — flat ones are underlines and strike-throughs of text
    strokes = [b for b in long_strokes(dm2, hc) + curves(dm2, hc) + large_figures(dm2, hc) + [tuple(x) for x in vs2]
               if b[3] - b[1] >= 2 * hc]
    graphs = [(_whole_words(_trim_text_rows(b, wm, strokes, hc), wm_comps, hc), e) for b, e in graphs]
    def ov(a, b) -> float:                                # share of a's area inside b
        ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
        iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
        return ix * iy / max(1, (a[2] - a[0]) * (a[3] - a[1]))
    graphs = [g for g in graphs if float(dm2[g[0][1]:g[0][3], g[0][0]:g[0][2]].mean()) >= 0.01]   # real strokes inside

    def plausible(b) -> bool:
        w, h = b[2] - b[0], b[3] - b[1]
        if min(w, h) < 4 * hc or max(w, h) > 6 * min(w, h):
            return False                                  # strips along page edges / frame sides are not drawings
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        return not any(f[0][0] <= cx <= f[0][2] and f[0][1] <= cy <= f[0][3] for f in frames)
    graphs = [g for g in graphs if plausible(g[0])]
    # only now: a frame that a remaining graph covers is part of that drawing (doing this before the plausibility filter
    # let a frame-side fragment, widened by the label rule, remove the real frame — 21-10 VK p2, V5 dev run)
    frames = [f for f in frames if not any(ov(f[0], g[0]) > 0.3 for g in graphs)]
    to_page = lambda b: (int(b[0] * scale), int(b[1] * scale), int(b[2] * scale), int(b[3] * scale))  # noqa: E731
    fr = [Frame(fid=f"p{page}-F{k + 1}", box=to_page(b), sides=s, closed=len(s) == 4, content=c, mask_box=b)
          for k, (b, s, c) in enumerate(sorted(frames, key=lambda f: (f[0][1], f[0][0])))]
    gr = [Graph(gid=f"p{page}-G{k + 1}", box=to_page(b), evidence=e, mask_box=b)
          for k, (b, e) in enumerate(sorted(graphs, key=lambda g: (g[0][1], g[0][0])))]
    return {"hc": hc, "frames": fr, "graphs": gr, "segments": {"h": len(hs), "v": len(vs)}}


def _without_sides(m: np.ndarray, frames: list, hc: int) -> np.ndarray:
    out = m.copy()
    H, W = m.shape
    b = max(2, int(0.7 * hc))
    for (x0, y0, x1, y1), sides, _ in frames:
        for side in sides:
            if side == "top":
                out[max(0, y0 - b):min(H, y0 + b), max(0, x0 - b):min(W, x1 + b)] = False
            elif side == "bottom":
                out[max(0, y1 - b):min(H, y1 + b), max(0, x0 - b):min(W, x1 + b)] = False
            elif side == "left":
                out[max(0, y0 - b):min(H, y1 + b), max(0, x0 - b):min(W, x0 + b)] = False
            elif side == "right":
                out[max(0, y0 - b):min(H, y1 + b), max(0, x1 - b):min(W, x1 + b)] = False
    return out


def remove_frame_strokes(mask: np.ndarray, frames: list[Frame], hc: int) -> np.ndarray:
    """The text mask without the frame strokes: ink within one character height of the frame's sides is removed, the
    interior (the framed writing, including letters that touch the frame) is kept."""
    m = mask.copy()
    H, W = m.shape
    for f in frames:
        x0, y0, x1, y1 = f.mask_box
        b = max(2, int(0.7 * hc))
        for side in f.sides:
            if side == "top":
                m[max(0, y0 - b):min(H, y0 + b), max(0, x0 - b):min(W, x1 + b)] = False
            elif side == "bottom":
                m[max(0, y1 - b):min(H, y1 + b), max(0, x0 - b):min(W, x1 + b)] = False
            elif side == "left":
                m[max(0, y0 - b):min(H, y1 + b), max(0, x0 - b):min(W, x0 + b)] = False
            elif side == "right":
                m[max(0, y0 - b):min(H, y1 + b), max(0, x1 - b):min(W, x1 + b)] = False
    return m
