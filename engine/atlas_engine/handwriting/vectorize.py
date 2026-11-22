"""Hand-drawn figure → geometric primitives traced from the actual ink (V2 drawing reconstruction, step 1).

The V1 reconstruction asked the vision model for coordinates; it got slopes, curve shapes and arrow directions wrong.
Here the geometry comes from the pen strokes themselves, the model is only asked what the strokes *mean*:

  ink mask (grid removed) → colour of every stroke → text-like components (labels) separated from strokes →
  skeleton (Zhang–Suen) → stroke graph → polylines between end/junction points → straight lines merged across
  crossings → arrow heads detected geometrically at line ends (direction = where the head is) → axes (long
  horizontal + vertical lines that cross) with tick marks → circles fitted to closed strokes → simplified curves.

Everything is numpy/PIL. Coordinates are crop pixels (y down); tikz.py turns them into an editable TikZ picture.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from . import layout as L
from . import pages as P

WORK = 900                     # long side of the analysed crop


@dataclass
class Stroke:
    kind: str                                  # line | curve | circle | closed
    points: list[tuple[float, float]]          # crop px (y down)
    color: str = "ink"
    arrow_end: bool = False                    # head at points[-1]
    arrow_start: bool = False                  # head at points[0]
    role: str = ""                             # x_axis | y_axis | tick | ""
    radius: float = 0.0
    length: float = 0.0
    meta: dict = field(default_factory=dict)


@dataclass
class TextBlob:
    box: tuple[int, int, int, int]             # crop px
    color: str = "ink"
    text: str = ""
    confidence: float | None = None


@dataclass
class Trace:
    size: tuple[int, int]
    strokes: list[Stroke]
    texts: list[TextBlob]
    mask: np.ndarray                           # ink mask at work scale
    scale: float                               # work px → crop px
    stats: dict = field(default_factory=dict)
    stroke_mask: np.ndarray | None = None      # strokes only (labels removed) — for the geometric comparison
    content: np.ndarray | None = None          # liberal content mask, labels removed (independent recall check)


# ---- colour ------------------------------------------------------------------------------------------------------------

def _colour_name(h: float, s: float, v: float) -> str:
    """HSV (PIL scale 0–255) → one of the palette names used by tikz.COLORS."""
    if s < 70 or v < 60:
        return "ink"
    deg = h / 255 * 360
    if deg < 18 or deg >= 330:
        return "red" if s > 120 else "pink"
    if deg < 45:
        return "orange"
    if deg < 70:
        return "yellow"
    if deg < 165:
        return "green"
    if deg < 200:
        return "lightblue"
    if deg < 255:
        return "blue"
    if deg < 300:
        return "purple"
    return "pink"


def _dominant_colour(hsv: np.ndarray, sel: np.ndarray) -> str:
    if sel.sum() == 0:
        return "ink"
    h, s, v = (hsv[..., i][sel] for i in range(3))
    sat = s > 70
    if sat.mean() < 0.35:
        return "ink"
    hh = np.median(h[sat])
    deg = float(hh) / 255 * 360
    if 200 <= deg < 265 and float(np.median(v[sat])) < 115:
        return "ink"                        # dark blue ballpoint is the normal pen in these notes
    return _colour_name(float(hh), float(np.median(s[sat])), float(np.median(v[sat])))


def strong_grid_lines(diff: np.ndarray, grid: np.ndarray) -> np.ndarray:
    """Lines found by the grid detector that are not printed grid: clearly darker (≥ 1.35× the median line's darkness) or
    thicker (≥ 2× its width and ≥ 1.15× as dark) than the typical grid line, at most four per direction — axes drawn with a pencil or pen along the grid. V3 removed
    them with the grid, so photographed pencil graphs lost their axes."""
    keep = np.zeros_like(grid)
    for ax in (0, 1):
        cnt = grid.sum(axis=1 - ax)                       # ax 0: per row (horizontal lines), ax 1: per column
        on = cnt > 0.3 * max(1, cnt.max())
        runs, i = [], 0
        while i < len(on):
            if on[i]:
                j = i
                while j < len(on) and on[j]:
                    j += 1
                runs.append((i, j))
                i = j
            else:
                i += 1
        if len(runs) < 5:
            continue
        stats = []
        for a, b in runs:
            sl = (slice(a, b), slice(None)) if ax == 0 else (slice(None), slice(a, b))
            g = grid[sl]
            stats.append((a, b, float(diff[sl][g].mean()) if g.any() else 0.0, b - a))
        md = float(np.median([s_[2] for s_ in stats]))
        mw = float(np.median([s_[3] for s_ in stats]))
        sel = [(a, b) for a, b, dk, w in stats if dk >= 1.35 * md or (w >= 2 * mw and w >= 3 and dk >= 1.15 * md)]
        if len(sel) > 4:
            continue                                      # many "strong" lines: an irregular grid, not axes
        for a, b in sel:
            sl = (slice(a, b), slice(None)) if ax == 0 else (slice(None), slice(a, b))
            keep[sl] |= grid[sl] & (diff[sl] >= 1.3 * md)   # only the drawn part, not the grid line it lies on
    return keep


def drawing_mask(work: Image.Image) -> np.ndarray:
    """Pen and coloured-pencil strokes of a drawing crop; the printed grid is left out.

    Different from the text mask (pages.ink_mask): in drawings the coloured pencil lines are the content (function
    graphs), so saturated strokes are kept even when they are light; dark strokes are separated from the printed grid
    by an Otsu threshold on darkness (a photo's grid lines are mid-grey, pen strokes darker)."""
    from PIL import ImageFilter
    g = work.convert("L")
    gray = np.asarray(g, dtype=np.float32)
    bg = np.asarray(g.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(12)), dtype=np.float32)
    diff = bg - gray
    hsv = np.asarray(work.convert("HSV"), dtype=np.float32)
    sat = hsv[..., 1]
    cand = diff > 25
    level = max(38.0, P.otsu(diff[cand])) if cand.sum() > 50 else 38.0
    dark = diff > level
    # printed grid: rows/columns that run through the whole crop; kept only where clearly darker (a pen stroke
    # crossing the grid) or coloured
    grid = P.grid_lines(diff > 25, strips=4, cover=0.45)
    strong = strong_grid_lines(diff, grid)
    dark &= ~grid | (diff > 1.6 * level) | strong
    dark |= strong & (diff > 25)                  # pencil axes drawn along the grid: lighter than pen, still content
    # coloured pencil: chroma clearly different from the paper's own tint (phone photos give paper a colour cast)
    rgb = np.asarray(work.convert("RGB"), dtype=np.float32)
    paper = np.median(rgb[diff < 8].reshape(-1, 3), axis=0) if (diff < 8).sum() > 100 else np.array([235, 235, 235.0])
    chroma = rgb - rgb.mean(axis=2, keepdims=True)
    pchroma = paper - paper.mean()
    cdist = np.linalg.norm(chroma - pchroma, axis=2)
    colour = (cdist > 18) & (diff > 6)
    colour = np.asarray(Image.fromarray(colour.astype(np.uint8) * 255).filter(ImageFilter.MedianFilter(3))) > 127
    m = dark | colour
    closed = np.asarray(Image.fromarray(m.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(3))
                        .filter(ImageFilter.MinFilter(3))) > 127
    m = m | closed
    comps, lab = L.components(m)
    keep = np.zeros(len(comps) + 1, dtype=bool)
    for i, (y0, x0, y1, x1, a) in enumerate(comps, 1):
        keep[i] = a >= 12 and (a >= 40 or max(y1 - y0, x1 - x0) >= 6)
    return keep[lab]


def content_mask(work: Image.Image) -> np.ndarray:
    """Liberal mask of everything that differs from the paper (minus the printed grid) — independent of the stroke
    detection, so the geometric check can notice strokes the trace missed (e.g. faint coloured pencil)."""
    from PIL import ImageFilter
    g = work.convert("L")
    gray = np.asarray(g, dtype=np.float32)
    bg = np.asarray(g.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(12)), dtype=np.float32)
    diff = bg - gray
    rgb = np.asarray(work.convert("RGB"), dtype=np.float32)
    paper = np.median(rgb[diff < 8].reshape(-1, 3), axis=0) if (diff < 8).sum() > 100 else np.array([235, 235, 235.0])
    cdist = np.linalg.norm((rgb - rgb.mean(axis=2, keepdims=True)) - (paper - paper.mean()), axis=2)
    grid = P.grid_lines(diff > 20, strips=4, cover=0.45)
    m = ((diff > 20) & ~grid) | ((cdist > 18) & (diff > 6))
    m = np.asarray(Image.fromarray(m.astype(np.uint8) * 255).filter(ImageFilter.MedianFilter(3))) > 127
    return m


# ---- skeleton ----------------------------------------------------------------------------------------------------------

def skeletonize(m: np.ndarray) -> np.ndarray:
    """Zhang–Suen thinning, vectorised."""
    img = np.pad(m.astype(np.uint8), 1)
    changed = True
    while changed:
        changed = False
        for step in (0, 1):
            P2 = img[:-2, 1:-1]; P3 = img[:-2, 2:]; P4 = img[1:-1, 2:]; P5 = img[2:, 2:]      # noqa: E702
            P6 = img[2:, 1:-1]; P7 = img[2:, :-2]; P8 = img[1:-1, :-2]; P9 = img[:-2, :-2]    # noqa: E702
            c = img[1:-1, 1:-1]
            nb = [P2, P3, P4, P5, P6, P7, P8, P9]
            B = sum(n.astype(np.int16) for n in nb)
            seq = nb + [P2]
            A = sum(((seq[i] == 0) & (seq[i + 1] == 1)).astype(np.int16) for i in range(8))
            if step == 0:
                cond = (P2 * P4 * P6 == 0) & (P4 * P6 * P8 == 0)
            else:
                cond = (P2 * P4 * P8 == 0) & (P2 * P6 * P8 == 0)
            rm = (c == 1) & (B >= 2) & (B <= 6) & (A == 1) & cond
            if rm.any():
                changed = True
                img[1:-1, 1:-1][rm] = 0
    return img[1:-1, 1:-1].astype(bool)


_RING = [(-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1)]
_NB = _RING


def trace_paths(sk: np.ndarray) -> list[list[tuple[int, int]]]:
    """Skeleton → pixel paths (y, x) between end points / junctions. Junctions are found by the crossing number
    (number of separate branches around a pixel), not by the neighbour count: on 8-connected diagonal staircases a
    pixel has three neighbours but is part of one line."""
    pts = set(zip(*np.nonzero(sk)))

    def nbrs(p):
        y, x = p
        return [(y + dy, x + dx) for dy, dx in _NB if (y + dy, x + dx) in pts]

    def crossings(p):
        y, x = p
        ring = [(y + dy, x + dx) in pts for dy, dx in _RING]
        return sum(1 for i in range(8) if ring[i] and not ring[(i + 1) % 8])

    nodes = {p for p in pts if crossings(p) != 2}
    visited: set = set()
    paths: list[list[tuple[int, int]]] = []

    def walk(start, first):
        path = [start, first]
        prev, cur = start, first
        while cur not in nodes:
            visited.add(cur)
            cand = [q for q in nbrs(cur) if q != prev and q not in visited and q not in path[-3:]]
            if not cand:
                break
            # prefer 4-neighbours (straight continuation), then nodes
            cand.sort(key=lambda q: (abs(q[0] - cur[0]) + abs(q[1] - cur[1]), q not in nodes))
            prev, cur = cur, cand[0]
            path.append(cur)
            if cur == start:
                break
        return path

    for n in sorted(nodes):
        for q in nbrs(n):
            if q in visited or (q in nodes and (q, n) in _pairs):
                continue
            if q in nodes:
                _pairs.add((n, q))
                continue                      # adjacent junction pixels are one junction
            paths.append(walk(n, q))
    for p in sorted(pts):                     # closed loops without any node (circles)
        if p in visited or p in nodes:
            continue
        nb = nbrs(p)
        if nb:
            visited.add(p)
            nodes.add(p)
            paths.append(walk(p, nb[0]))
            nodes.discard(p)
    _pairs.clear()
    return [p for p in paths if len(p) >= 2]


_pairs: set = set()


def rdp(pts: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    if len(pts) < 3:
        return pts
    a, b = np.array(pts[0], float), np.array(pts[-1], float)
    ab = b - a
    L2 = float(ab @ ab)
    arr = np.array(pts, float)
    if L2 == 0:
        d = np.linalg.norm(arr - a, axis=1)
    else:
        v = arr - a
        d = np.abs(ab[0] * v[:, 1] - ab[1] * v[:, 0]) / math.sqrt(L2)
    i = int(np.argmax(d))
    if d[i] > eps:
        return rdp(pts[: i + 1], eps)[:-1] + rdp(pts[i:], eps)
    return [pts[0], pts[-1]]


def _length(pts) -> float:
    return sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def _angle(p, q) -> float:
    return math.degrees(math.atan2(q[1] - p[1], q[0] - p[0]))


def _angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % 360
    return min(d, 360 - d)


# ---- main --------------------------------------------------------------------------------------------------------------

def trace(crop: Image.Image) -> Trace:
    crop = crop.convert("RGB")
    s = max(crop.size) / WORK if max(crop.size) > WORK else 1.0
    work = crop.resize((round(crop.width / s), round(crop.height / s)), Image.LANCZOS) if s > 1 else crop
    mask = drawing_mask(work)
    H, W = mask.shape
    hsv = np.asarray(work.convert("HSV"))
    comps, lab = L.components(mask)
    diag = math.hypot(W, H)
    # text-like components: small and compact; strokes: long or large
    text_ids, stroke_ids = [], []
    small_h = sorted(y1 - y0 for y0, x0, y1, x1, a in comps if a >= 8 and max(y1 - y0, x1 - x0) < 0.12 * diag)
    ch = small_h[len(small_h) // 2] if small_h else 0.04 * diag          # typical character height
    for i, (y0, x0, y1, x1, a) in enumerate(comps, 1):
        h, w = y1 - y0, x1 - x0
        if a < 8:
            continue
        long_thin = max(h, w) > 2.2 * ch and max(h, w) / max(1, min(h, w)) > 3.5
        big = max(h, w) > 3.2 * ch or max(h, w) > 0.16 * min(H, W) or long_thin
        if big:
            stroke_ids.append(i)
        else:
            text_ids.append(i)
    stroke_mask = np.isin(lab, stroke_ids)
    # small components that line up with a long stroke (dashes of a dashed line, tick marks) stay strokes
    texts = _text_blobs([comps[i - 1] for i in text_ids], lab, hsv, W, H)
    sk = skeletonize(stroke_mask)
    raw = [[(float(x), float(y)) for y, x in p] for p in trace_paths(sk)]
    raw = [p for p in raw if _length(p) >= 0.008 * diag]
    eps = max(1.5, 0.006 * diag)
    strokes: list[Stroke] = []
    for p in raw:
        simp = rdp(p, eps)
        sel = np.zeros_like(stroke_mask)
        for x, y in p[:: max(1, len(p) // 40)]:
            sel[max(0, int(y) - 1):int(y) + 2, max(0, int(x) - 1):int(x) + 2] = True
        col = _dominant_colour(hsv, sel & stroke_mask)
        closed = math.dist(p[0], p[-1]) < 0.03 * diag and len(p) > 20
        kind = "line" if len(simp) == 2 else ("closed" if closed else "curve")
        strokes.append(Stroke(kind=kind, points=simp if kind != "curve" else _resample(p, eps), color=col,
                              length=_length(p)))
    strokes = _merge_collinear(strokes, diag)
    _arrow_heads(strokes, diag)
    _fit_circles(strokes, diag)
    _rectangles(strokes, diag)
    _axes(strokes, W, H, diag)
    strokes = [s_ for s_ in strokes if s_.length >= 0.025 * diag or s_.role == "tick" or s_.kind == "circle"]
    st = {"components": len(comps), "text_blobs": len(texts), "strokes": len(strokes),
          "arrows": sum(s_.arrow_end or s_.arrow_start for s_ in strokes)}
    # back to crop pixel coordinates
    for s_ in strokes:
        s_.points = [(x * s, y * s) for x, y in s_.points]
        s_.radius *= s
        s_.length *= s
    for t in texts:
        t.box = tuple(int(v * s) for v in t.box)
    content = content_mask(work)
    for t in texts:
        x0, y0, x1, y1 = (int(v / s) for v in t.box)
        content[max(0, y0 - 2):y1 + 2, max(0, x0 - 2):x1 + 2] = False
    return Trace(size=crop.size, strokes=strokes, texts=texts, mask=mask, scale=s, stats=st, stroke_mask=stroke_mask,
                 content=content)


def _resample(p, eps) -> list[tuple[float, float]]:
    """A curve as ≤ 24 points along its length (smooth plot in TikZ)."""
    L_ = _length(p)
    n = int(min(24, max(4, L_ / (6 * eps))))
    out, acc, k = [p[0]], 0.0, 1
    step = L_ / n
    for i in range(len(p) - 1):
        seg = math.dist(p[i], p[i + 1])
        while acc + seg >= k * step and k < n:
            t = (k * step - acc) / seg if seg else 0
            out.append((p[i][0] + t * (p[i + 1][0] - p[i][0]), p[i][1] + t * (p[i + 1][1] - p[i][1])))
            k += 1
        acc += seg
    out.append(p[-1])
    return out


def _text_blobs(comps, lab, hsv, W, H) -> list[TextBlob]:
    """Group small components into label blobs (characters of one label are close together)."""
    boxes = [[x0, y0, x1, y1] for y0, x0, y1, x1, a in comps]
    if not boxes:
        return []
    hs = sorted(b[3] - b[1] for b in boxes)
    ch = max(4, hs[len(hs) // 2])
    groups: list[list[int]] = []
    for b in boxes:
        placed = False
        for g in groups:
            if b[0] <= g[2] + 0.9 * ch and b[2] >= g[0] - 0.9 * ch and b[1] <= g[3] + 0.5 * ch and b[3] >= g[1] - 0.5 * ch:
                g[0], g[1], g[2], g[3] = min(g[0], b[0]), min(g[1], b[1]), max(g[2], b[2]), max(g[3], b[3])
                placed = True
                break
        if not placed:
            groups.append(list(b))
    # merge groups that now overlap
    merged = True
    while merged:
        merged = False
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                a, b = groups[i], groups[j]
                if a[0] <= b[2] + 0.6 * ch and b[0] <= a[2] + 0.6 * ch and a[1] <= b[3] + 0.3 * ch and b[1] <= a[3] + 0.3 * ch:
                    groups[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    groups.pop(j)
                    merged = True
                    break
            if merged:
                break
    out = []
    for g in groups:
        if (g[2] - g[0]) * (g[3] - g[1]) < 30:
            continue
        sel = np.zeros(lab.shape, bool)
        sel[g[1]:g[3], g[0]:g[2]] = lab[g[1]:g[3], g[0]:g[2]] > 0
        out.append(TextBlob(box=(g[0], g[1], g[2], g[3]), color=_dominant_colour(hsv, sel)))
    return out


def _merge_collinear(strokes: list[Stroke], diag: float) -> list[Stroke]:
    """Straight pieces split at a crossing (axes cross each other and curves) → one line."""
    lines = [s for s in strokes if s.kind == "line"]
    others = [s for s in strokes if s.kind != "line"]
    changed = True
    while changed:
        changed = False
        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                a, b = lines[i], lines[j]
                if a.color != b.color:
                    continue
                for pa in (0, -1):
                    for pb in (0, -1):
                        if math.dist(a.points[pa], b.points[pb]) > 0.025 * diag:
                            continue
                        A = a.points[::-1] if pa == 0 else a.points
                        B = b.points if pb == 0 else b.points[::-1]
                        if _angle_diff(_angle(A[0], A[-1]), _angle(B[0], B[-1])) < 9 and \
                                _angle_diff(_angle(A[0], A[-1]), _angle(A[0], B[-1])) < 6:
                            lines[i] = Stroke("line", [A[0], B[-1]], a.color, length=a.length + b.length)
                            lines.pop(j)
                            changed = True
                            break
                    if changed:
                        break
                if changed:
                    break
            if changed:
                break
    return lines + others


def _arrow_heads(strokes: list[Stroke], diag: float) -> None:
    """A head = two short straight pieces meeting at a line end, symmetric about the line, pointing backwards."""
    lines = [s for s in strokes if s.kind == "line"]
    short = [s for s in lines if s.length < 0.09 * diag]
    for s in sorted(lines, key=lambda s: -s.length):
        if s.length < 0.08 * diag or s in short:
            continue
        for end in (-1, 0):
            tip = s.points[end]
            back = s.points[0 if end == -1 else -1]
            direction = _angle(back, tip)
            wings = []
            for w in short:
                if w is s or w.meta.get("head_of"):
                    continue
                for we in (0, -1):
                    if math.dist(w.points[we], tip) < 0.03 * diag:
                        other = w.points[-1 if we == 0 else 0]
                        rel = _angle_diff(_angle(tip, other), direction + 180)
                        if 12 <= rel <= 65:
                            wings.append((w, _angle(tip, other)))
            if len(wings) >= 2 or (len(wings) == 1 and s.length > 0.25 * diag):
                # two wings on opposite sides, or one clear wing on a long line
                if len(wings) >= 2:
                    a1, a2 = wings[0][1], wings[1][1]
                    side = math.sin(math.radians(a1 - direction - 180)) * math.sin(math.radians(a2 - direction - 180))
                    if side > 0:
                        continue
                for w, _ in wings[:2]:
                    w.meta["head_of"] = id(s)
                if end == -1:
                    s.arrow_end = True
                else:
                    s.arrow_start = True
    strokes[:] = [s for s in strokes if not s.meta.get("head_of")]


def _fit_circles(strokes: list[Stroke], diag: float) -> None:
    for s in strokes:
        if s.kind not in ("closed", "curve") or len(s.points) < 6:
            continue
        arr = np.array(s.points, float)
        c = arr.mean(axis=0)
        r = np.linalg.norm(arr - c, axis=1)
        if s.kind == "closed" and r.mean() > 0.02 * diag and r.std() / r.mean() < 0.12:
            s.kind = "circle"
            s.radius = float(r.mean())
            s.points = [(float(c[0]), float(c[1]))]


def _rectangles(strokes: list[Stroke], diag: float) -> None:
    """Four lines forming an axis-parallel box (flowchart box, mass block) → one rectangle."""
    tol = 0.03 * diag

    def hv(s):
        a = _angle(s.points[0], s.points[-1])
        if _angle_diff(a, 0) < 10 or _angle_diff(a, 180) < 10:
            return "h"
        if _angle_diff(a, 90) < 10 or _angle_diff(a, -90) < 10:
            return "v"
        return None
    # a closed outline split by a junction (an arrow attached to a box) → join the two halves
    curves = [s for s in strokes if s.kind in ("curve", "closed")]
    for i, a in enumerate(curves):
        for b in curves[i + 1:]:
            if a.kind != "curve" or b.kind != "curve" or a.meta.get("joined") or b.meta.get("joined"):
                continue
            if (math.dist(a.points[0], b.points[-1]) < tol and math.dist(a.points[-1], b.points[0]) < tol) or \
                    (math.dist(a.points[0], b.points[0]) < tol and math.dist(a.points[-1], b.points[-1]) < tol):
                pts = a.points + (b.points if math.dist(a.points[-1], b.points[0]) < tol else b.points[::-1])
                a.points, a.kind, a.length = pts, "closed", a.length + b.length
                b.meta["joined"] = True
    strokes[:] = [s for s in strokes if not s.meta.get("joined")]
    # a closed outline that runs along its bounding box → rectangle
    for s in strokes:
        if s.kind != "closed" or len(s.points) < 4:
            continue
        xs, ys = [p[0] for p in s.points], [p[1] for p in s.points]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        if x1 - x0 < 2 * tol or y1 - y0 < 2 * tol:
            continue
        near = sum(1 for x, y in s.points if min(abs(x - x0), abs(x - x1), abs(y - y0), abs(y - y1)) < tol)
        if near >= 0.9 * len(s.points):
            s.kind, s.points = "rect", [(x0, y0), (x1, y1)]
    lines = [s for s in strokes if s.kind == "line" and not s.arrow_start and not s.arrow_end]
    hs = [s for s in lines if hv(s) == "h"]
    vs = [s for s in lines if hv(s) == "v"]
    used: set[int] = set()
    rects = []
    for i, top in enumerate(hs):
        for bot in hs[i + 1:]:
            if id(top) in used or id(bot) in used:
                continue
            tx = sorted(p[0] for p in top.points)
            bx = sorted(p[0] for p in bot.points)
            if abs(tx[0] - bx[0]) > tol or abs(tx[-1] - bx[-1]) > tol:
                continue
            ty = sum(p[1] for p in top.points) / 2
            by = sum(p[1] for p in bot.points) / 2
            if abs(by - ty) < 2 * tol:
                continue
            y0, y1 = min(ty, by), max(ty, by)
            x0, x1 = (tx[0] + bx[0]) / 2, (tx[-1] + bx[-1]) / 2
            side = []
            for v in vs:
                if id(v) in used:
                    continue
                vx = sum(p[0] for p in v.points) / 2
                vy = sorted(p[1] for p in v.points)
                if (abs(vx - x0) < tol or abs(vx - x1) < tol) and vy[0] < y0 + tol and vy[-1] > y1 - tol:
                    side.append(v)
            lefts = [v for v in side if abs(sum(p[0] for p in v.points) / 2 - x0) < tol]
            rights = [v for v in side if abs(sum(p[0] for p in v.points) / 2 - x1) < tol]
            if lefts and rights:
                for x in (top, bot, lefts[0], rights[0]):
                    used.add(id(x))
                rects.append(Stroke("rect", [(x0, y0), (x1, y1)], top.color, length=2 * (x1 - x0 + y1 - y0)))
    if rects:
        strokes[:] = [s for s in strokes if id(s) not in used] + rects


def _axes(strokes: list[Stroke], W: int, H: int, diag: float) -> None:
    """Coordinate axes: the longest near-horizontal and near-vertical lines that cross; short lines across an axis
    are its tick marks."""
    lines = [s for s in strokes if s.kind == "line"]
    hor = [s for s in lines if _angle_diff(_angle(*s.points[:2]), 0) < 8 or _angle_diff(_angle(*s.points[:2]), 180) < 8]
    ver = [s for s in lines if _angle_diff(_angle(*s.points[:2]), 90) < 8 or _angle_diff(_angle(*s.points[:2]), -90) < 8]
    hx = max(hor, key=lambda s: s.length, default=None)
    vy = max(ver, key=lambda s: s.length, default=None)
    if not hx or not vy or hx.length < 0.35 * W or vy.length < 0.3 * H:
        return
    xs = sorted(p[0] for p in hx.points)
    ys = sorted(p[1] for p in vy.points)
    vx = sum(p[0] for p in vy.points) / 2
    hy = sum(p[1] for p in hx.points) / 2
    if not (xs[0] - 0.03 * diag <= vx <= xs[-1] + 0.03 * diag and ys[0] - 0.03 * diag <= hy <= ys[-1] + 0.03 * diag):
        return
    hx.role, vy.role = "x_axis", "y_axis"
    # orient: x axis left→right, y axis bottom→top (TikZ convention), keep head flags consistent
    if hx.points[0][0] > hx.points[-1][0]:
        hx.points.reverse()
        hx.arrow_start, hx.arrow_end = hx.arrow_end, hx.arrow_start
    if vy.points[0][1] < vy.points[-1][1]:
        vy.points.reverse()
        vy.arrow_start, vy.arrow_end = vy.arrow_end, vy.arrow_start
    tick = 0.05 * diag
    for s in lines:
        if s in (hx, vy) or s.length > tick:
            continue
        mx, my = (s.points[0][0] + s.points[1][0]) / 2, (s.points[0][1] + s.points[1][1]) / 2
        if abs(my - hy) < tick and _angle_diff(_angle(*s.points[:2]), 90) < 25 or \
                abs(mx - vx) < tick and _angle_diff(_angle(*s.points[:2]), 0) < 25:
            s.role = "tick"


def compare_masks(original: np.ndarray, rendered: np.ndarray, tol: int = 3) -> dict:
    """Geometric agreement of two ink masks of the same size: precision = rendered ink near original ink,
    recall = original ink near rendered ink (tolerance in px via dilation)."""
    from PIL import ImageFilter

    def dil(m):
        return np.asarray(Image.fromarray((m * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(2 * tol + 1))) > 127
    o, r = original.astype(bool), rendered.astype(bool)
    if r.sum() == 0 or o.sum() == 0:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0}
    prec = float((r & dil(o)).sum() / r.sum())
    rec = float((o & dil(r)).sum() / o.sum())
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 3)}
