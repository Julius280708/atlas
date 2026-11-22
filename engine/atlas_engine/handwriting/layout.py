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


def char_height(m: np.ndarray, comps: list | None = None) -> int:
    """Typical height of written characters / word pieces (75th percentile of component heights, mask px). Independent
    of whether lines are already separated — the run-based estimate is not (a page that forms one run has a 'line
    height' of the whole page: measured on a Religion page, 294 px instead of ~30)."""
    if comps is None:
        comps, _ = components(m)
    hs = sorted(c[2] - c[0] for c in comps if c[4] >= 12 and c[2] - c[0] >= 4)
    return max(6, hs[int(0.75 * len(hs))]) if hs else 12


def split_large(m: np.ndarray) -> tuple[np.ndarray, list[tuple[int, int, int, int]], list[tuple[int, int, int, int]]]:
    """Separates components that are not characters from the text mask:
      * sketches / doodles: taller than 4 character heights, wider than 2, not sparse → returned as sketch boxes (they are
        content: the pipeline keeps them as drawings, never drops them);
      * long thin or sparse structures (page-edge shadows, fold lines, margin rules, long brackets and arrows spanning
        several lines) → removed from the line profile only (returned as 'structure' boxes for the record).
    Without this, a single tall component joins every line it spans into one region."""
    comps, lab = components(m)
    hc = char_height(m, comps)
    keep = np.ones(len(comps) + 1, dtype=bool)
    keep[0] = False
    sketches, structures = [], []
    for i, (y0, x0, y1, x1, a) in enumerate(comps, 1):
        h, w = y1 - y0, x1 - x0
        if h <= 4 * hc:
            continue
        keep[i] = False
        if w > 2 * hc and a / max(1, h * w) >= 0.04:
            sketches.append((x0, y0, x1, y1))
        else:
            structures.append((x0, y0, x1, y1))
    return keep[lab], sketches, structures


def columns(m: np.ndarray, hc: int) -> list[tuple[int, int]]:
    """Text columns of a page: x ranges separated by a vertical gutter (≥ 3 character heights wide, no ink) that runs
    through most of the written height, with substantial writing on both sides. One column → [(0, W)]."""
    H, W = m.shape
    rows = np.where(m.sum(axis=1) > 0)[0]
    if len(rows) < 10:
        return [(0, W)]
    occ = m.sum(axis=0)
    total = occ.sum()
    xs = np.where(occ > 0)[0]
    x_lo, x_hi = int(xs[0]), int(xs[-1]) + 1
    empty = occ == 0
    best = None
    x = x_lo
    while x < x_hi:
        if empty[x]:
            s = x
            while x < x_hi and empty[x]:
                x += 1
            left, right = occ[:s].sum(), occ[x:].sum()
            if x - s >= 3 * hc and min(left, right) >= 0.2 * total:
                lr = np.where(m[:, :s].sum(axis=1) > 0)[0]
                rr = np.where(m[:, x:].sum(axis=1) > 0)[0]
                span = rows[-1] - rows[0] + 1
                if len(lr) and len(rr) and (lr[-1] - lr[0]) >= 0.5 * span and (rr[-1] - rr[0]) >= 0.5 * span:
                    if best is None or x - s > best[1] - best[0]:
                        best = (s, x)
        else:
            x += 1
    if best is None:
        return [(0, W)]
    mid = (best[0] + best[1]) // 2
    return [(0, mid), (mid, W)]


def text_regions(mask: np.ndarray, scale: float, page: int = 1,
                 figures: list[tuple[int, int, int, int]] | None = None, legacy: bool = False,
                 group: int = 3) -> list[Region]:
    """Written lines/blocks of a page in reading order (figures = drawing boxes in image px, excluded).

    V3 (default): line height from character components, tall non-character components kept out of the line profile
    (dense ones returned as kind='sketch' regions so they are preserved), a page-wide column gutter splits the page into
    columns read one after the other. legacy=True: the V2 segmentation (hw.segmentation = v2)."""
    H, W = mask.shape
    ex = [(int(x0 / scale), int(y0 / scale), int(x1 / scale) + 1, int(y1 / scale) + 1) for x0, y0, x1, y1 in figures or []]
    m = writing_mask(mask, ex)
    if legacy:
        return _line_regions(m, None, scale, page, H, W)
    m, sketches, structures = split_large(m)
    hc = char_height(m)
    out: list[Region] = []
    for c0, c1 in columns(m, hc):
        cm = np.zeros_like(m)
        cm[:, c0:c1] = m[:, c0:c1]
        out += _line_regions(cm, hc, scale, page, H, W)
    for x0, y0, x1, y1 in sketches:
        out.append(Region(rid="", page=page, box=(int(x0 * scale), int(y0 * scale), int(x1 * scale), int(y1 * scale)),
                          kind="sketch", lines=0, meta={"source": "layout", "ink": 0, "density": 0, "edge": False,
                                                        "noise": False}))
    ncol = len(columns(m, hc))
    # number of written lines per region from the page's typical line height (median height of the found lines),
    # meta['page_lines']. The run-based estimate (r.lines) uses the character-height line model (≈ 2.2 character
    # heights), which for this handwriting is below the real line pitch: most single lines count as 2–3 lines. r.lines
    # stays what the V3 blocks were built (and measured) with — building the blocks from page_lines made them larger and
    # was worse (dev formulas exact 45 % → 32 %, V3-test CER 0.160 → 0.190); the V4 paragraph grouping uses page_lines.
    texts = [r for r in out if r.kind == "text" and not r.meta.get("noise")]
    if texts:
        hs = sorted(r.box[3] - r.box[1] for r in texts)
        mh = max(hs[len(hs) // 2], 2.2 * hc * scale)
        for r in out:
            if r.kind == "text":
                r.meta["page_lines"] = max(1, round((r.box[3] - r.box[1]) / mh))
    if group > 1:
        out = reading_blocks(out, hc * scale, group)
    if ncol == 1:
        out.sort(key=lambda r: (r.box[1], r.box[0]))
    for k, r in enumerate(out):
        r.rid = f"p{page}-r{k + 1:02d}"
        r.meta["columns"] = ncol
    if structures:
        for r in out:
            r.meta.setdefault("structures_removed", len(structures))
    return out


def _line_regions(m: np.ndarray, hc: int | None, scale: float, page: int, H: int, W: int) -> list[Region]:
    """Row profile → runs → split at deep valleys → merge small fragments (V2 algorithm; hc: character height from
    components, None = V2 estimate from the runs themselves)."""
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
    if hc is not None:
        # a written line is ~2 character heights (ascenders/descenders); runs that are much taller are merged lines,
        # so they must not define the line height (measured run/char ratio on well separated pages: 1.6–2.0)
        med = min(med, int(round(2.2 * hc))) if len(hs) >= 4 else int(round(2.2 * hc))
    if hc is not None:
        merged = _split_v3(runs, sm, med)
    else:
        merged = _split_v2(runs, sm, med)
    return _regions_from_runs(m, merged, med, scale, page, H, trim=hc is not None)


def reading_blocks(lines: list[Region], hc_px: float, max_lines: int = 3) -> list[Region]:
    """Consecutive written lines of one column grouped into reading blocks of at most `max_lines` lines.

    The lines are found individually (so structure, margins and sketches are separated), but the reader gets a few
    lines together: measured with single-line crops (V3 first run), prose pages lost context and the main reader made
    more word errors (holdout CER 0.136 → 0.193). Lines join a block when the vertical gap is at most 1.2 character
    heights and they overlap horizontally by at least 30 % of the narrower line; noise bands and sketches stay alone.
    The line boxes stay in meta['line_boxes']."""
    out: list[Region] = []
    cur: list[Region] = []

    def flush() -> None:
        if not cur:
            return
        if len(cur) == 1:
            out.append(cur[0])
        else:
            x0 = min(r.box[0] for r in cur); y0 = min(r.box[1] for r in cur)
            x1 = max(r.box[2] for r in cur); y1 = max(r.box[3] for r in cur)
            ink = sum(int(r.meta.get("ink", 0)) for r in cur)
            area = sum(max(1, (r.box[2] - r.box[0]) * (r.box[3] - r.box[1])) for r in cur)
            dens = sum(float(r.meta.get("density", 0)) * (r.box[2] - r.box[0]) * (r.box[3] - r.box[1]) for r in cur)
            meta = dict(cur[0].meta)
            meta.update({"ink": ink, "density": round(dens / area, 4), "edge": any(r.meta.get("edge") for r in cur),
                         "noise": False, "line_boxes": [list(r.box) for r in cur],
                         "page_lines": sum(int(r.meta.get("page_lines", r.lines)) for r in cur)})
            out.append(Region(rid="", page=cur[0].page, box=(x0, y0, x1, y1), kind="text",
                              lines=sum(r.lines for r in cur), meta=meta))
        cur.clear()

    for r in lines:
        # sketches, noise bands and tall bands (fractions, stacked formulas: ≥ 2 line heights) are read on their own
        alone = r.kind != "text" or r.meta.get("noise") or r.lines > 1
        if alone:
            flush()
            out.append(r)
            continue
        if cur:
            p = cur[-1]
            gap = r.box[1] - p.box[3]
            ov = min(p.box[2], r.box[2]) - max(p.box[0], r.box[0])
            narrow = min(p.box[2] - p.box[0], r.box[2] - r.box[0])
            if gap > 1.2 * hc_px or ov < 0.3 * narrow or len(cur) >= max_lines:
                flush()
        cur.append(r)
    flush()
    return out


def _split_v3(runs: list[list[int]], sm: np.ndarray, med: int) -> list[list[int]]:
    """Each run taller than a line is cut recursively at its deepest valley (≤ 30 % of the lower neighbouring peak, at
    least 0.5 line from either end). Cuts are kept; only fragments smaller than half a line (dots, accents, an exponent
    above the line) are joined to the nearer neighbour. Fixes two V2 defects: the cut pieces touched and were merged
    back (gap ≤ 1), and only the last piece of a run was ever cut again."""
    def cut(a: int, b: int) -> list[list[int]]:
        if b - a < 1.55 * med:
            return [[a, b]]
        lo, hi = a + int(0.5 * med), b - int(0.5 * med)
        if hi <= lo:
            return [[a, b]]
        yv = lo + int(np.argmin(sm[lo:hi]))
        peak = min(sm[a:yv].max(), sm[yv:b].max())
        if sm[yv] > 0.30 * peak:
            return [[a, b]]
        return cut(a, yv) + cut(yv, b)

    pieces: list[list[int]] = []
    for a, b in runs:
        pieces += cut(a, b)
    out: list[list[int]] = []
    for r in pieces:
        if out and (r[1] - r[0] < 0.45 * med) and r[0] - out[-1][1] <= 0.3 * med:
            out[-1][1] = r[1]                           # small fragment below a line → that line
            continue
        if out and (out[-1][1] - out[-1][0] < 0.45 * med) and r[0] - out[-1][1] <= 0.3 * med:
            out[-1][1] = r[1]                           # small fragment above a line (exponent, accent) → that line
            continue
        out.append(list(r))
    return out


def _split_v2(runs: list[list[int]], sm: np.ndarray, med: int) -> list[list[int]]:
    """V2 behaviour, kept unchanged for hw.segmentation = v2 (comparisons)."""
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
    return merged


def _trim_cols(colsum: np.ndarray, med: int) -> np.ndarray:
    """Columns with ink of a band without small outlying clusters (specks at the binding or page edge 3+ lines away from
    the writing, < 3 % of the band's ink) — they stretched the region box and the review crop over the whole page."""
    cols = np.where(colsum > 0)[0]
    if len(cols) == 0:
        return cols
    groups, start = [], 0
    for i in range(1, len(cols) + 1):
        if i == len(cols) or cols[i] - cols[i - 1] > 3 * med:
            groups.append(cols[start:i])
            start = i
    total = colsum.sum()
    keep = [g for g in groups if colsum[g].sum() >= 0.03 * total]
    return np.concatenate(keep) if keep else cols


def _regions_from_runs(m: np.ndarray, merged: list[list[int]], med: int, scale: float, page: int, H: int,
                       trim: bool = False) -> list[Region]:
    out: list[Region] = []
    for a, b in merged:
        ink = int(m[a:b].sum())
        if b - a < 0.3 * med or ink < 30:
            continue
        cols = _trim_cols(m[a:b].sum(axis=0), med) if trim else np.where(m[a:b].sum(axis=0) > 0)[0]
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


def drawing_has_content(mask: np.ndarray, scale: float, box: tuple[int, int, int, int]) -> bool:
    """A box the vision model calls a drawing must contain written strokes: share of writing ink ≥ 0.02 or a stroke at
    least 1.5 character heights tall. Measured on the 16 development pages: the one false drawing (an empty corner of
    printed grid, 01-10 Mathe) had 0.009 / 0.76; every real drawing ≥ 0.032 or ≥ 1.86 (one dense coloured sketch has
    short strokes but 0.12 ink)."""
    m = writing_mask(mask)
    hc = char_height(m)
    x0, y0, x1, y1 = (int(v / scale) for v in box)
    sub = m[max(0, y0):y1, max(0, x0):x1]
    if sub.size == 0:
        return False
    comps, _ = components(sub)
    tall = max((c[2] - c[0] for c in comps if c[4] >= 12), default=0) / max(1, hc)
    return float(sub.mean()) >= 0.02 or tall >= 1.5


def uncovered_ink(mask: np.ndarray, scale: float, boxes: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    """Written ink that no region and no drawing covers (page px boxes): content the layout would otherwise lose
    silently. Thin sparse structures (page edges, long rules; density < 0.03) and specks are ignored. Measured on the
    ten development pages: 0 findings apart from one page-edge shadow (density 0.01, ignored)."""
    m = writing_mask(mask)
    hc = char_height(m)
    cov = np.zeros_like(m)
    p = int(0.4 * hc)
    for x0, y0, x1, y1 in boxes:
        a, b, c, d = int(x0 / scale), int(y0 / scale), int(x1 / scale), int(y1 / scale)
        cov[max(0, b - p):d + p, max(0, a - p):c + p] = True
    comps, _ = components(m & ~cov)
    out = []
    for y0, x0, y1, x1, a in comps:
        h, w = y1 - y0, x1 - x0
        if a >= max(25, hc * hc // 3) and h >= 0.5 * hc and a / max(1, h * w) >= 0.03:
            out.append((int(x0 * scale), int(y0 * scale), int(x1 * scale), int(y1 * scale)))
    return out


def region_role(tex: str, box: tuple[int, int, int, int], page_w: int, left: int, char_px: float) -> tuple[str, int]:
    """Structure of a region from its final LaTeX and its position → (role, indent level). Roles: heading, numbered,
    bullet, formula, margin, paragraph. Indent = distance from the page's text margin in steps of ~3 characters.
    Tables are not recognised (not present in the available notes; reported as a limitation)."""
    import re as _re
    t = (tex or "").strip()
    t0 = _re.sub(r"^(\\pruefen\{(?:[^{}]|\{[^{}]*\})*\})+", "", t).strip()
    x0, _, x1, _ = box
    indent = max(0, int(round((x0 - left) / max(1.0, 3 * char_px))))
    if (x1 - x0) < 0.3 * page_w and x0 > 0.7 * page_w:
        return "margin", indent
    if _re.match(r"\\(n?(sub)*section)\b", t0):
        return "heading", indent
    if _re.match(r"(\\item\b|[-–•]\s|\$\\(bullet|cdot)\$)", t0):
        return "bullet", indent
    if _re.match(r"(\d+(\.\d+)*\.?\s|\(?[a-z]\)\s|[IVX]+\.?\s)", t0):
        return "numbered", indent
    from .lines import formula_only
    if formula_only(t0) is not None:
        return "formula", indent
    return "paragraph", indent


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
