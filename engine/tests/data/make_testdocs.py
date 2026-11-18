"""Generate realistic test documents with ground truth.

* Handwritten maths: real human pen strokes from Google's MathWriting dataset
  (test split, CC BY-NC-SA 4.0), rendered like ink on paper.
* Notebook pages: handwriting-style text (macOS handwriting fonts) + several real
  handwritten equations on ruled paper, slightly rotated, JPEG-compressed like a
  phone photo. German and English.
* A scanned PDF (images only, no text layer) and a long typed PDF (with text layer).

Run:  .venv/bin/python tests/data/make_testdocs.py
"""
from __future__ import annotations

import json
import random
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).parent
INK = HERE / "mathwriting" / "mathwriting-2024-excerpt" / "test"
OUT = HERE / "generated"
FONTS = ["/System/Library/Fonts/Noteworthy.ttc", "/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf",
         "/System/Library/Fonts/MarkerFelt.ttc"]
NS = {"i": "http://www.w3.org/2003/InkML"}


def load_ink(path: Path) -> tuple[list[list[tuple[float, float]]], str]:
    root = ET.parse(path).getroot()
    label = next((a.text for a in root.findall("i:annotation", NS) if a.get("type") == "normalizedLabel"), "")
    traces = []
    for t in root.findall("i:trace", NS):
        pts = []
        for p in t.text.strip().split(","):
            xs = p.split()
            pts.append((float(xs[0]), float(xs[1])))
        traces.append(pts)
    return traces, label or ""


def render_ink(traces, height: int = 90, width_px: float = 3.2, color=(25, 30, 70)) -> Image.Image:
    xs = [x for t in traces for x, _ in t]
    ys = [y for t in traces for _, y in t]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    h = max(maxy - miny, 1)
    scale = height / h
    w = int((maxx - minx) * scale) + 20
    img = Image.new("RGBA", (max(w, 20), height + 20), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for t in traces:
        pts = [((x - minx) * scale + 10, (y - miny) * scale + 10) for x, y in t]
        if len(pts) == 1:
            x, y = pts[0]
            d.ellipse([x - 1.5, y - 1.5, x + 1.5, y + 1.5], fill=color + (255,))
        else:
            d.line(pts, fill=color + (255,), width=int(width_px), joint="curve")
    return img


def inks(n: int, seed: int, min_len: int = 6, max_len: int = 40) -> list[tuple[Path, str]]:
    files = sorted(INK.glob("*.inkml"))
    rnd = random.Random(seed)
    rnd.shuffle(files)
    out = []
    for f in files:
        _, label = load_ink(f)
        if min_len <= len(label) <= max_len:
            out.append((f, label))
        if len(out) >= n:
            break
    return out


def paper(w=1700, h=2200) -> Image.Image:
    img = Image.new("RGB", (w, h), (250, 248, 240))
    d = ImageDraw.Draw(img)
    for y in range(220, h - 80, 72):
        d.line([(80, y), (w - 80, y)], fill=(190, 205, 225), width=2)
    d.line([(190, 0), (190, h)], fill=(230, 170, 170), width=2)
    return img


def handwrite(d: ImageDraw.ImageDraw, xy, text: str, font: ImageFont.FreeTypeFont, rnd: random.Random):
    x, y = xy
    for word in text.split(" "):
        jitter = rnd.uniform(-3, 3)
        d.text((x, y + jitter), word, font=font, fill=(25, 30, 70))
        x += d.textlength(word + " ", font=font) + rnd.uniform(-2, 4)
    return x


def page(lines: list, seed: int, font_path: str) -> Image.Image:
    """lines: list of ("h"|"t", text) or ("m", ink_path)."""
    rnd = random.Random(seed)
    img = paper()
    d = ImageDraw.Draw(img)
    font_h = ImageFont.truetype(font_path, 60)
    font_t = ImageFont.truetype(font_path, 44)
    y = 140
    for kind, val in lines:
        if kind == "h":
            handwrite(d, (230, y), val, font_h, rnd)
            y += 110
        elif kind == "t":
            # wrap
            words, line = val.split(), ""
            for w in words:
                if d.textlength(line + " " + w, font=font_t) > 1300:
                    handwrite(d, (230, y), line.strip(), font_t, rnd)
                    y += 72
                    line = ""
                line += " " + w
            if line.strip():
                handwrite(d, (230, y), line.strip(), font_t, rnd)
                y += 72
        elif kind == "m":
            traces, _ = load_ink(val)
            ink = render_ink(traces, height=rnd.randint(70, 95))
            if ink.width > 1300:
                ink = ink.resize((1300, int(ink.height * 1300 / ink.width)))
            img.paste(ink, (320, y - 10), ink)
            y += ink.height + 40
    # photo-like: slight rotation, blur, lighting gradient
    img = img.rotate(rnd.uniform(-1.5, 1.5), resample=Image.BICUBIC, expand=False, fillcolor=(235, 233, 225))
    grad = Image.linear_gradient("L").resize(img.size).point(lambda v: 255 - v // 10)
    img = Image.composite(img, Image.new("RGB", img.size, (215, 212, 205)), grad)
    return img.filter(ImageFilter.GaussianBlur(0.6))


def main():
    OUT.mkdir(exist_ok=True)
    truth = {}
    # 1) single-expression images for maths accuracy
    singles = inks(30, seed=7)
    sdir = OUT / "expressions"
    sdir.mkdir(exist_ok=True)
    for f, label in singles:
        traces, _ = load_ink(f)
        ink = render_ink(traces, height=110)
        bg = Image.new("RGB", (ink.width + 80, ink.height + 80), (252, 251, 247))
        bg.paste(ink, (40, 40), ink)
        bg.save(sdir / f"{f.stem}.png")
        truth[f"expressions/{f.stem}.png"] = {"latex": label}
    # 2) notebook pages (German + English)
    eqs = inks(12, seed=11, min_len=8, max_len=34)
    pages = {
        "notes_de_p1.jpg": ([("h", "Analysis II – Vorlesung 4"), ("t", "Definition: Eine Funktion f heißt stetig im Punkt a, wenn für jede Folge mit Grenzwert a auch die Bildfolge gegen f(a) konvergiert."),
                             ("m", eqs[0][0]), ("t", "Beispiel: Wir betrachten den folgenden Ausdruck und vereinfachen ihn schrittweise."),
                             ("m", eqs[1][0]), ("m", eqs[2][0]), ("t", "Merke: Stetige Funktionen auf kompakten Intervallen nehmen Maximum und Minimum an.")], FONTS[0]),
        "notes_de_p2.jpg": ([("h", "Satz von Taylor"), ("t", "Satz: Ist f genügend oft differenzierbar, so lässt sich f lokal durch ein Polynom annähern."),
                             ("m", eqs[3][0]), ("t", "Beweisidee: wiederholte partielle Integration des Restglieds."), ("m", eqs[4][0]),
                             ("t", "Bemerkung: Das Restglied wird für kleine Abstände schnell klein.")], FONTS[1]),
        "notes_en_p1.jpg": ([("h", "Linear Algebra – Lecture 7"), ("t", "Definition: A linear map preserves vector addition and scalar multiplication."),
                             ("m", eqs[5][0]), ("t", "Example: the determinant of a product equals the product of determinants."), ("m", eqs[6][0]),
                             ("m", eqs[7][0]), ("t", "Observation: eigenvectors for different eigenvalues are linearly independent.")], FONTS[0]),
        "notes_en_p2.jpg": ([("h", "Probability"), ("t", "Theorem: the expectation is linear, even for dependent random variables."),
                             ("m", eqs[8][0]), ("m", eqs[9][0]), ("t", "Remark: variance is not linear in general.")], FONTS[2]),
    }
    used = {}
    for name, (lines, font) in pages.items():
        img = page(lines, seed=hash(name) % 1000, font_path=font)
        img.save(OUT / name, "JPEG", quality=82)
        truth[name] = {"text": [v for k, v in lines if k in ("h", "t")],
                       "latex": [load_ink(v)[1] for k, v in lines if k == "m"]}
        used[name] = img
    # 3) scanned PDF: the two German pages as images, no text layer
    imgs = [used["notes_de_p1.jpg"].convert("RGB"), used["notes_de_p2.jpg"].convert("RGB")]
    imgs[0].save(OUT / "scan_de.pdf", save_all=True, append_images=imgs[1:], resolution=200)
    truth["scan_de.pdf"] = {"pages": 2, "text_layer": False}
    # 4) long typed PDF with a text layer (12 pages), compiled with LaTeX
    long_tex = [r"\documentclass{article}\usepackage[utf8]{inputenc}\usepackage{amsmath}\begin{document}",
                r"\section*{Lecture Notes: Thermodynamics}"]
    for i in range(1, 25):
        long_tex.append(rf"\section{{Topic {i}: {'Entropy' if i % 2 else 'Free energy'}}}")
        long_tex.append(("The second law of thermodynamics states that the entropy of an isolated system never decreases. " * 6))
        long_tex.append(rf"\begin{{equation}} dS \geq \frac{{\delta Q}}{{T}} + {i} \end{{equation}}")
        long_tex.append(("Free energy combines internal energy and entropy and determines spontaneity at constant temperature. " * 5))
    long_tex.append(r"\end{document}")
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "long.tex").write_text("\n".join(long_tex))
        subprocess.run(["/Library/TeX/texbin/pdflatex", "-interaction=nonstopmode", "long.tex"], cwd=td, capture_output=True)
        pdf = Path(td) / "long.pdf"
        if pdf.exists():
            (OUT / "long_typed.pdf").write_bytes(pdf.read_bytes())
    import pymupdf as fitz

    with fitz.open(OUT / "long_typed.pdf") as d:
        truth["long_typed.pdf"] = {"pages": d.page_count, "text_layer": True}
    (OUT / "truth.json").write_text(json.dumps(truth, indent=1, ensure_ascii=False))
    print(f"wrote {len(truth)} test documents to {OUT}")


if __name__ == "__main__":
    main()
