"""Page layout for handwriting V2: every written line/block of a page becomes a region with an ID and page coordinates.

Regions are the unit of recognition, tracking and review:
  * every region is read on its own (a crop of one line is read far more faithfully than a strip of several lines);
  * every region must end up in the document — the completeness check (pipeline) flags regions without output;
  * the region box is the review crop, so no extra "where is this written" model call is needed.

Pure numpy/PIL (no OpenCV): connected components on the ink mask, printed-line and binding residue removed, row
profile → runs, tall runs split at deep valleys, small fragments (dots, accents, superscripts) merged into their line.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageFilter


@dataclass
class Region:
    rid: str                                  # "p1-r03": page 1, region 3 (top to bottom)
    page: int
    box: tuple[int, int, int, int]            # x0, y0, x1, y1 in page image pixels
    kind: str = "text"                        # text | figure
    lines: int = 1                            # estimated number of written lines inside the box
    meta: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"rid": self.rid, "page": self.page, "box": list(self.box), "kind": self.kind, "lines": self.lines, **self.meta}


def components(m: np.ndarray) -> tuple[list[tuple[int, int, int, int, int]], np.ndarray]:
    """8-connected components of a boolean mask → ([(y0, x0, y1, x1, area)], label image; label k ↔ index k-1)."""
    H, W = m.shape
    lab = np.zeros((H, W), dtype=np.int32)
    comps: list[tuple[int, int, int, int, int]] = []
    ys, xs = np.nonzero(m)
    n = 0
    for y, x in zip(ys.tolist(), xs.tolist()):
        if lab[y, x]:
            continue
        n += 1
        lab[y, x] = n
        q = deque([(y, x)])
        y0 = y1 = y
        x0 = x1 = x
        area = 0
        while q:
            cy, cx = q.popleft()
            area += 1
            y0, y1 = min(y0, cy), max(y1, cy)
            x0, x1 = min(x0, cx), max(x1, cx)
            for ny in (cy - 1, cy, cy + 1):
                if 0 <= ny < H:
                    for nx in (cx - 1, cx, cx + 1):
                        if 0 <= nx < W and m[ny, nx] and not lab[ny, nx]:
                            lab[ny, nx] = n
                            q.append((ny, nx))
        comps.append((y0, x0, y1 + 1, x1 + 1, area))
    return comps, lab


def writing_mask(mask: np.ndarray, exclude_small: list[tuple[int, int, int, int]] | None = None) -> np.ndarray:
    """Ink mask without binding holes, page borders and remnants of printed lines; exclude = boxes in mask px."""
    m = mask.copy()
    H, W = m.shape
    for x0, y0, x1, y1 in exclude_small or []:
        m[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = False
    comps, lab = components(m)
    keep = np.zeros(len(comps) + 1, dtype=bool)
    for i, (y0, x0, y1, x1, a) in enumerate(comps, 1):
        h, w = y1 - y0, x1 - x0
        cx = (x0 + x1) / 2
        if a < 6:
            continue
        if cx < 0.075 * W or cx > 0.985 * W:           # punch holes / spiral binding / page edge
            continue
        if (y0 < 0.012 * H or y1 > 0.988 * H) and h < 0.02 * H:
            continue                                    # top/bottom page border
        if h <= 4 and w > 0.3 * W:                      # remnant of a printed line
            continue
        if a / max(1, h * w) < 0.04 and w > 0.35 * W:   # long sparse residue (shadow edge)
            continue
        keep[i] = True
    return keep[lab]


def text_regions(mask: np.ndarray, scale: float, page: int = 1,
                 figures: list[tuple[int, int, int, int]] | None = None) -> list[Region]:
    """Written lines/blocks of a page, top to bottom (figures = drawing boxes in image px, excluded)."""
    H, W = mask.shape
    ex = [(int(x0 / scale), int(y0 / scale), int(x1 / scale) + 1, int(y1 / scale) + 1) for x0, y0, x1, y1 in figures or []]
    m = writing_mask(mask, ex)
    prof = m.sum(axis=1).astype(float)
    sm = np.convolve(prof, np.ones(3) / 3, mode="same")
    on = sm > max(1.0, 0.002 * W)
    runs: list[list[int]] = []
    y = 0
    while y < H:
        if on[y]:
            s = y
            while y < H and on[y]:
                y += 1
            runs.append([s, y])
        else:
            y += 1
    if not runs:
        return []
    hs = sorted(b - a for a, b in runs if b - a > 6)
    med = hs[len(hs) // 2] if hs else 12
    split: list[list[int]] = []
    for a, b in runs:                                   # split runs much taller than a line at deep valleys
        segs = [[a, b]]
        while True:
            a2, b2 = segs[-1]
            if b2 - a2 < 1.55 * med:
                break
            lo, hi = a2 + int(0.6 * med), b2 - int(0.6 * med)
            if hi <= lo:
                break
            yv = lo + int(np.argmin(sm[lo:hi]))
            peak = min(sm[a2:yv].max(), sm[yv:b2].max())
            if sm[yv] > 0.30 * peak:
                break
            segs[-1] = [a2, yv]
            segs.append([yv, b2])
        split += segs
    merged: list[list[int]] = []
    for r in split:                                     # dots, accents, superscripts → their line
        if merged:
            gap = r[0] - merged[-1][1]
            small = min(r[1] - r[0], merged[-1][1] - merged[-1][0]) < 0.45 * med
            if gap <= 1 or (small and gap <= 0.3 * med):
                merged[-1][1] = r[1]
                continue
        merged.append(r)
    out: list[Region] = []
    for a, b in merged:
        ink = int(m[a:b].sum())
        if b - a < 0.3 * med or ink < 30:
            continue
        cols = np.where(m[a:b].sum(axis=0) > 0)[0]
        box = (int(cols[0] * scale), int(a * scale), int((cols[-1] + 1) * scale), int(b * scale))
        lines = max(1, round((b - a) / max(1, med)))
        area = max(1, (b - a) * (int(cols[-1]) + 1 - int(cols[0])))
        density = ink / area
        edge = a < 0.035 * H or b > 0.965 * H
        # a wide, almost empty band (shadow at the page edge, specks along a fold) is not a written line
        out.append(Region(rid="", page=page, box=box, lines=lines,
                          meta={"ink": ink, "density": round(density, 4), "edge": edge, "noise": density < 0.012}))
    for k, r in enumerate(out):
        r.rid = f"p{page}-r{k + 1:02d}"
    return out


def region_crop(img: Image.Image, box: tuple[int, int, int, int], pad: float = 0.25) -> Image.Image:
    """Crop of a region with a margin (superscripts, descenders and fraction parts reach beyond the run)."""
    x0, y0, x1, y1 = box
    h = y1 - y0
    return img.crop((max(0, x0 - 25), max(0, int(y0 - pad * h) - 8), min(img.width, x1 + 25), min(img.height, int(y1 + pad * h) + 8)))


def enhance(img: Image.Image, gamma: float = 1.6) -> Image.Image:
    """Reader input: flatten uneven phone lighting per channel and apply a monotonic contrast curve.

    Non-destructive by construction — nothing is thresholded, thinned or removed, so fraction bars, minus signs,
    decimal points and small superscripts keep their strokes; the light printed grid only becomes fainter relative
    to pen strokes. (A grid-removing variant was tried and rejected: it erased pale pen strokes on light pages.)
    The original page image is never modified; this returns a new image."""
    s = max(img.size) / 1400 if max(img.size) > 1400 else 1.0
    small = img.resize((round(img.width / s), round(img.height / s))) if s > 1 else img
    bg = small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(10)).resize(img.size, Image.BILINEAR)
    rgb = np.asarray(img.convert("RGB"), dtype=np.float32)
    B = np.maximum(np.asarray(bg.convert("RGB"), dtype=np.float32), 1)
    d = np.clip(1 - rgb / B, 0, 1)
    top = max(float(np.percentile(d.max(axis=2), 99.7)), 0.2)
    d = np.clip(d / top, 0, 1) ** gamma * 0.92
    return Image.fromarray((255 * (1 - d)).astype(np.uint8))
