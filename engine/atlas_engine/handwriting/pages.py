"""Page images: import, ink mask, reading bands and crops.

Handwritten pages here are typically phone scans of squared paper with coloured pens and highlighters. The ink mask
separates pen strokes from the paper grid and from highlighter (light, saturated) so that blank rows between lines can
be found, drawing boxes can be refined to their actual strokes, and reconstructed drawings can be compared with the
original geometrically. Everything is numpy + PIL (no OpenCV dependency).
"""
from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

Image.MAX_IMAGE_PIXELS = 80_000_000
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".heic", ".heif", ".tif", ".tiff", ".webp", ".bmp"}
WORK_SIDE = 1100           # long side of the downscaled copy used for ink analysis


def import_pages(files: list[Path], dest: Path) -> list[Path]:
    """Copy every page of the given PDFs / images into dest as JPEG/PNG page images (originals are only read).
    PDF scans keep their embedded image at full resolution; vector or text PDFs are rendered at 220 dpi."""
    import pymupdf
    dest.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []
    n = 0
    for f in files:
        f = Path(f)
        ext = f.suffix.lower()
        if ext == ".pdf":
            doc = pymupdf.open(str(f))
            try:
                for pg in doc:
                    n += 1
                    imgs = pg.get_images(full=True)
                    target = dest / f"page-{n:03d}"
                    big = None
                    if len(imgs) == 1 and not pg.get_text().strip():
                        info = doc.extract_image(imgs[0][0])
                        if info and info.get("width", 0) >= 1200 and info.get("ext") in ("jpeg", "jpg", "png"):
                            big = info
                    if big:
                        p = target.with_suffix("." + ("jpg" if big["ext"] in ("jpeg", "jpg") else "png"))
                        p.write_bytes(big["image"])
                        _apply_page_rotation(p, pg.rotation)
                    else:
                        p = target.with_suffix(".png")
                        pg.get_pixmap(dpi=220, alpha=False).save(str(p))
                    out.append(p)
            finally:
                doc.close()
        elif ext in IMAGE_EXT:
            n += 1
            target = dest / f"page-{n:03d}.png"
            if ext in (".heic", ".heif"):
                subprocess.run(["sips", "-s", "format", "png", str(f), "--out", str(target)], check=True,
                               capture_output=True, timeout=60)
                img = Image.open(target)
            else:
                img = Image.open(f)
            img = ImageOps.exif_transpose(img)
            if img.mode not in ("RGB", "L"):
                bg = Image.new("RGB", img.size, "white")
                rgba = img.convert("RGBA")
                bg.paste(rgba, mask=rgba.split()[-1])
                img = bg
            img.convert("RGB").save(target)
            out.append(target)
        else:
            raise ValueError(f"Nicht unterstütztes Format: {f.name} (PDF oder Bild erwartet)")
    if not out:
        raise ValueError("Keine Seiten gefunden.")
    return out


def _apply_page_rotation(p: Path, rotation: int) -> None:
    if rotation % 360:
        img = Image.open(p)
        img.rotate(-rotation, expand=True).save(p)


def load(p: Path) -> Image.Image:
    return ImageOps.exif_transpose(Image.open(p)).convert("RGB")


def ink_mask(img: Image.Image, side: int = WORK_SIDE, despeckle: bool = True, grid_pct: float = 90) -> tuple[np.ndarray, float]:
    """Boolean pen-stroke mask of a downscaled copy and the scale factor (mask px → image px).

    Background is estimated with a large median-like blur, so uneven phone lighting does not matter. A pixel is ink
    when it is clearly darker than its background; light saturated colour (highlighter) and faint grid lines are not."""
    scale = max(img.size) / side if max(img.size) > side else 1.0
    small = img.resize((max(1, round(img.width / scale)), max(1, round(img.height / scale))), Image.LANCZOS) if scale > 1 else img
    gray = np.asarray(small.convert("L"), dtype=np.float32)
    bg = np.asarray(small.convert("L").filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(12)), dtype=np.float32)
    diff = bg - gray
    hsv = np.asarray(small.convert("HSV"), dtype=np.float32)
    sat, val = hsv[..., 1], hsv[..., 2]
    m0 = diff > 38
    grid = grid_lines(m0)
    if grid.sum() > 0.002 * grid.size:
        # squared paper: pen strokes are clearly darker than the printed grid on the same photo
        if grid_pct > 0:
            level = float(np.percentile(diff[grid & m0], grid_pct))
            ink = (m0 & ~grid) | (diff > max(38.0, level * 1.25))
        else:
            # drawing crops: long pen strokes (box edges, axes) are themselves detected as "grid" rows, so the grid
            # level cannot be taken from those rows; pen vs printed grid by Otsu on darkness instead
            ink = (m0 & ~grid) | (diff > max(38.0, otsu(diff[m0])))
    else:
        ink = m0
    # coloured pen: saturated and reasonably dark; highlighter is saturated but bright → excluded
    ink |= (sat > 110) & (val < 170) & (diff > 22) & ~grid
    if not despeckle:                   # drawings: a median filter erases thin pen lines; callers drop specks by area
        return ink, scale
    # remove isolated specks
    m = Image.fromarray((ink * 255).astype(np.uint8)).filter(ImageFilter.MedianFilter(3))
    return np.asarray(m) > 127, scale


def otsu(values: np.ndarray) -> float:
    """Otsu threshold of a 1-D sample (0–255 scale)."""
    if values.size == 0:
        return 0.0
    hist, edges = np.histogram(values, bins=64, range=(0, 255))
    w = hist.cumsum()
    m = (hist * (edges[:-1] + edges[1:]) / 2).cumsum()
    total, mt = w[-1], m[-1]
    w1 = total - w
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (mt * w / total - m) ** 2 / (w * w1)
    between[~np.isfinite(between)] = 0
    return float(edges[int(np.argmax(between)) + 1])


def grid_lines(m: np.ndarray, strips: int = 6, cover: float = 0.55) -> np.ndarray:
    """Pixels on printed grid lines: within each strip of the page, rows (resp. columns) whose ink covers most of the
    strip are paper lines, not writing (writing never fills a whole strip). Strips keep slightly rotated or
    dewarped scans working."""
    H, W = m.shape
    g = np.zeros_like(m)
    hlines = 0
    for k in range(strips):                       # horizontal lines: vertical strips
        a, b = W * k // strips, W * (k + 1) // strips
        cov = m[:, a:b].mean(axis=1)
        rows = cov > cover
        hlines = max(hlines, int(np.count_nonzero(rows[1:] & ~rows[:-1])))
        rows = rows | np.roll(rows, 1) | np.roll(rows, -1)
        g[rows, a:b] |= m[rows, a:b]
    vs = max(2, int(strips * H / max(W, 1)))
    vlines = 0
    for k in range(vs):                           # vertical lines: horizontal strips
        a, b = H * k // vs, H * (k + 1) // vs
        cov = m[a:b, :].mean(axis=0)
        cols = cov > cover
        vlines = max(vlines, int(np.count_nonzero(cols[1:] & ~cols[:-1])))
        cols = cols | np.roll(cols, 1) | np.roll(cols, -1)
        g[a:b, cols] |= m[a:b, cols]
    # squared or lined paper repeats its lines; one or two long strokes (axes, underlines) are not a grid
    if max(hlines, vlines) < 5:
        return np.zeros_like(m)
    return g


def row_profile(mask: np.ndarray, x0: float = 0.08, x1: float = 0.97) -> np.ndarray:
    """Ink per row, ignoring the binding/punch-hole margin."""
    w = mask.shape[1]
    return mask[:, int(w * x0):int(w * x1)].sum(axis=1)


def bands(img: Image.Image, mask: np.ndarray, scale: float, blocked: list[tuple[int, int]] | None = None,
          max_frac: float = 0.36, min_frac: float = 0.12) -> list[tuple[int, int]]:
    """Split the page into horizontal reading bands (image px), cutting only through blank rows and never through
    a drawing (blocked = list of (y0, y1) in image px). Each band is at most max_frac of the page height."""
    H = mask.shape[0]
    prof = row_profile(mask)
    thr = max(2, int(0.002 * mask.shape[1]))
    blank = prof <= thr
    blocked_rows = np.zeros(H, dtype=bool)
    for y0, y1 in blocked or []:
        blocked_rows[max(0, int(y0 / scale) - 2):min(H, int(y1 / scale) + 2)] = True
    ok = blank & ~blocked_rows
    # content extent
    rows = np.where(~blank)[0]
    if len(rows) == 0:
        return [(0, img.height)]
    top, bottom = max(0, rows[0] - 8), min(H, rows[-1] + 8)
    cuts = [top]
    maxh, minh = int(max_frac * H), int(min_frac * H)
    pos = top
    while bottom - pos > maxh:
        lo, hi = pos + minh, min(bottom - minh, pos + maxh)
        cand = [y for y in range(hi, lo, -1) if ok[y]]
        if not cand:
            # no blank row: the least-ink row in the window that is not inside a drawing
            window = [(prof[y], -y) for y in range(lo, hi) if not blocked_rows[y]]
            if not window:
                break
            y = -min(window)[1]
        else:
            # prefer the middle of a long blank run near the far end of the window
            y = cand[0]
            run_end = y
            while run_end - 1 > lo and ok[run_end - 1]:
                run_end -= 1
            y = (y + run_end) // 2
        cuts.append(y)
        pos = y
    cuts.append(bottom)
    return [(int(a * scale), int(min(img.height, b * scale))) for a, b in zip(cuts, cuts[1:]) if b - a > 6]


def refine_box(mask: np.ndarray, scale: float, box: tuple[int, int, int, int], grow: float = 0.06) -> tuple[int, int, int, int]:
    """Fit a detected drawing box to its strokes: shrink to the ink inside the box (plus a margin of at most `grow`
    of the box size where strokes continue past the border). It never grows further — handwriting next to a drawing
    must stay in the text, not disappear behind the figure."""
    H, W = mask.shape
    x0, y0, x1, y1 = [v / scale for v in box]
    gx, gy = (x1 - x0) * grow, (y1 - y0) * grow
    a0, b0 = max(0, int(x0 - gx)), max(0, int(y0 - gy))
    a1, b1 = min(W, int(x1 + gx)), min(H, int(y1 + gy))
    inner = mask[max(0, int(y0)):int(y1), max(0, int(x0)):int(x1)]
    if not inner.any():
        return box
    ys, xs = np.where(inner)
    ix0, iy0, ix1, iy1 = int(x0) + xs.min(), int(y0) + ys.min(), int(x0) + xs.max() + 1, int(y0) + ys.max() + 1
    # strokes touching the original border may continue a little beyond it
    sub = mask[b0:b1, a0:a1]
    ys2, xs2 = np.where(sub)
    if len(xs2):
        ox0, oy0, ox1, oy1 = a0 + xs2.min(), b0 + ys2.min(), a0 + xs2.max() + 1, b0 + ys2.max() + 1
        if ix0 - x0 < 3:
            ix0 = ox0
        if iy0 - y0 < 3:
            iy0 = oy0
        if x1 - ix1 < 3:
            ix1 = ox1
        if y1 - iy1 < 3:
            iy1 = oy1
    pad = 5
    return (max(0, int((ix0 - pad) * scale)), max(0, int((iy0 - pad) * scale)),
            min(int(W * scale), int((ix1 + pad) * scale)), min(int(H * scale), int((iy1 + pad) * scale)))


def crop(img: Image.Image, box: tuple[int, int, int, int], dest: Path | None = None, pad: int = 0) -> Image.Image:
    x0, y0, x1, y1 = box
    c = img.crop((max(0, x0 - pad), max(0, y0 - pad), min(img.width, x1 + pad), min(img.height, y1 + pad)))
    if dest:
        dest.parent.mkdir(parents=True, exist_ok=True)
        c.save(dest, quality=92) if dest.suffix.lower() in (".jpg", ".jpeg") else c.save(dest)
    return c


def _font(size: int) -> ImageFont.ImageFont:
    for f in ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default()


def band_image(img: Image.Image, band: tuple[int, int], figures: list[dict], max_side: int = 2300) -> Image.Image:
    """The band with every drawing covered by a grey card "ABBILDUNG n" (the drawing goes through the TikZ pipeline).
    Measured: with only a frame the reader transcribed the drawing's contents as text/maths. Text that lies inside a
    drawing box is not lost: the drawing analysis returns it separately (tikz.reconstruct → "text_outside")."""
    y0, y1 = band
    b = img.crop((0, y0, img.width, y1)).copy()
    d = ImageDraw.Draw(b)
    for f in figures:
        x0, fy0, x1, fy1 = f["box"]
        if fy1 <= y0 or fy0 >= y1:
            continue
        r = (x0, max(0, fy0 - y0), x1, min(y1 - y0, fy1 - y0))
        d.rectangle(r, fill=(228, 228, 228), outline=(90, 90, 90), width=6)
        size = max(28, min(110, int((r[3] - r[1]) * 0.22)))
        d.text(((r[0] + r[2]) / 2, (r[1] + r[3]) / 2), f"ABBILDUNG {f['n']}", fill=(40, 40, 40), font=_font(size), anchor="mm")
    if max(b.size) > max_side:
        b.thumbnail((max_side, max_side), Image.LANCZOS)
    return b


def to_b64(img: Image.Image, fmt: str = "JPEG", quality: int = 90, max_side: int | None = None) -> str:
    import base64
    if max_side and max(img.size) > max_side:
        img = img.copy()
        img.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, fmt, quality=quality) if fmt == "JPEG" else img.save(buf, fmt)
    return base64.b64encode(buf.getvalue()).decode()


# ---- geometric comparison of a drawing with its reconstruction ---------------------------------------------------------

def _norm_mask(mask: np.ndarray, size: int = 160) -> np.ndarray:
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return np.zeros((size, size), dtype=bool)
    sub = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    im = Image.fromarray((sub * 255).astype(np.uint8))
    im.thumbnail((size, size), Image.BOX)               # area average: thin strokes survive as faint pixels
    canvas = Image.new("L", (size, size), 0)
    canvas.paste(im, ((size - im.width) // 2, (size - im.height) // 2))
    return np.asarray(canvas) > 18


def _dist(mask: np.ndarray, steps: int = 24) -> np.ndarray:
    """Approximate distance transform by repeated 3×3 dilation (cheap at 160 px)."""
    d = np.full(mask.shape, steps, dtype=np.float32)
    cur = mask.copy()
    d[cur] = 0
    im = Image.fromarray((cur * 255).astype(np.uint8))
    for k in range(1, steps):
        im = im.filter(ImageFilter.MaxFilter(3))
        a = np.asarray(im) > 127
        d[a & (d > k)] = k
    return d


def shape_similarity(original: Image.Image, rendered: Image.Image) -> float:
    """Symmetric chamfer similarity (0..1) between the ink of the original drawing and the rendered TikZ, after
    normalising both to the same box. 1 = strokes coincide; ~0.5 = clearly different layout."""
    m1, _ = ink_mask(original, side=1000)
    r = rendered.convert("L")
    if max(r.size) > 1000:
        r = r.copy()
        r.thumbnail((1000, 1000), Image.LANCZOS)
    m2 = np.asarray(r) < 170
    a, b = _norm_mask(m1), _norm_mask(m2)
    if not a.any() or not b.any():
        return 0.0
    da, db = _dist(a), _dist(b)
    d = (db[a].mean() + da[b].mean()) / 2
    return round(float(max(0.0, 1 - d / 12)), 3)


def keep_copy(src: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    return dest
