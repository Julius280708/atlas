"""Synthetic hand-drawn engineering figures with known content (for the TikZ reconstruction test).

The user's own notes contain graphs, a set diagram and a lattice, but no force diagrams, stress–strain curves or
mechanical sketches. These are drawn here with wobbly pen strokes and a handwriting font on squared paper, with ground
truth: kind, labels, arrows (label + direction in image coordinates, y downwards).

    .venv/bin/python tests/data/make_hw_drawings.py <outdir>
"""
from __future__ import annotations

import json
import math
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

INK = (30, 40, 120)
FONT = "/System/Library/Fonts/Noteworthy.ttc"


def paper(w, h):
    img = Image.new("RGB", (w, h), (247, 246, 240))
    d = ImageDraw.Draw(img)
    for x in range(0, w, 40):
        d.line((x, 0, x, h), fill=(205, 210, 215), width=1)
    for y in range(0, h, 40):
        d.line((0, y, w, y), fill=(205, 210, 215), width=1)
    return img, ImageDraw.Draw(img)


class Pen:
    def __init__(self, d, seed):
        self.d, self.r = d, random.Random(seed)
        try:
            self.font = ImageFont.truetype(FONT, 46)
            self.small = ImageFont.truetype(FONT, 34)
        except OSError:
            self.font = self.small = ImageFont.load_default()

    def line(self, a, b, w=4, color=INK):
        (x0, y0), (x1, y1) = a, b
        n = max(2, int(math.hypot(x1 - x0, y1 - y0) / 25))
        pts = []
        for i in range(n + 1):
            t = i / n
            j = self.r.uniform(-1.8, 1.8) if 0 < i < n else 0
            nx, ny = -(y1 - y0), x1 - x0
            L = math.hypot(nx, ny) or 1
            pts.append((x0 + (x1 - x0) * t + nx / L * j, y0 + (y1 - y0) * t + ny / L * j))
        self.d.line(pts, fill=color, width=w, joint="curve")

    def poly(self, pts, w=4, color=INK):
        for a, b in zip(pts, pts[1:]):
            self.line(a, b, w, color)

    def arrow(self, a, b, w=4, color=INK):
        self.line(a, b, w, color)
        ang = math.atan2(b[1] - a[1], b[0] - a[0])
        for s in (2.6, -2.6):
            self.line(b, (b[0] + 28 * math.cos(ang + s), b[1] + 28 * math.sin(ang + s)), w, color)

    def text(self, xy, s, small=False):
        self.d.text(xy, s, fill=INK, font=self.small if small else self.font, anchor="mm")

    def circle(self, c, r, w=4):
        pts = [(c[0] + r * math.cos(t / 30 * 2 * math.pi) + self.r.uniform(-1.5, 1.5),
                c[1] + r * math.sin(t / 30 * 2 * math.pi) + self.r.uniform(-1.5, 1.5)) for t in range(31)]
        self.d.line(pts, fill=INK, width=w, joint="curve")

    def hatch(self, a, b):
        self.line(a, b, 5)
        x0, x1 = sorted((a[0], b[0]))
        for x in range(int(x0) + 10, int(x1), 26):
            self.line((x, a[1]), (x - 18, a[1] + 22), 3)


def force_diagram(out):
    img, d = paper(900, 900)
    p = Pen(d, 1)
    p.hatch((150, 600), (750, 600))
    p.poly([(350, 420), (550, 420), (550, 600), (350, 600), (350, 420)])
    p.text((450, 510), "m")
    p.arrow((450, 510), (450, 800)); p.text((500, 790), "F_G", True)
    p.arrow((450, 420), (450, 180)); p.text((500, 190), "F_N", True)
    p.arrow((550, 470), (800, 470)); p.text((790, 425), "F", True)
    p.arrow((350, 560), (140, 560)); p.text((160, 515), "F_R", True)
    img.save(out)
    return {"kind": "force_diagram", "labels": ["m", "F_G", "F_N", "F", "F_R"],
            "arrows": [{"label": "F_G", "dir": [0, 1]}, {"label": "F_N", "dir": [0, -1]}, {"label": "F", "dir": [1, 0]},
                       {"label": "F_R", "dir": [-1, 0]}]}


def stress_strain(out):
    img, d = paper(1000, 760)
    p = Pen(d, 2)
    p.arrow((120, 680), (940, 680)); p.text((930, 720), "ε")
    p.arrow((120, 680), (120, 60)); p.text((80, 80), "σ")
    p.poly([(120, 680), (300, 300), (330, 290), (420, 300), (520, 250), (640, 200), (760, 210), (860, 300)])
    p.line((120, 300), (300, 300), 2); p.text((70, 300), "R_e", True)
    p.line((120, 200), (640, 200), 2); p.text((70, 200), "R_m", True)
    p.text((880, 340), "x", True)
    img.save(out)
    return {"kind": "stress_strain", "labels": ["σ", "ε", "R_e", "R_m"],
            "arrows": [{"label": "ε", "dir": [1, 0]}, {"label": "σ", "dir": [0, -1]}],
            "shape": "rises linearly, short plateau, rises to a maximum, falls to fracture"}


def parabola(out):
    img, d = paper(800, 800)
    p = Pen(d, 3)
    ox, oy, u = 400, 520, 110
    p.arrow((60, oy), (760, oy)); p.text((745, oy + 40), "x")
    p.arrow((ox, 760), (ox, 40)); p.text((ox - 40, 60), "y")
    for k in (-2, -1, 1, 2):
        p.line((ox + k * u, oy - 10), (ox + k * u, oy + 10), 3); p.text((ox + k * u, oy + 40), str(k), True)
    for k in (1, 2, 3):
        p.line((ox - 10, oy - k * u), (ox + 10, oy - k * u), 3); p.text((ox - 40, oy - k * u), str(k), True)
    pts = [(ox + x * u, oy - (x * x - 1) * u) for x in [i / 10 for i in range(-21, 22)]]
    p.poly([q for q in pts if 30 < q[1] < 780])
    p.text((ox + 1.9 * u + 50, oy - 2.6 * u), "f", True)
    img.save(out)
    return {"kind": "function_graph", "labels": ["x", "y", "f"], "arrows": [{"label": "x", "dir": [1, 0]}, {"label": "y", "dir": [0, -1]}],
            "function": "x^2-1", "ticks_x": [-2, -1, 1, 2], "ticks_y": [1, 2, 3]}


def triangle(out):
    img, d = paper(900, 700)
    p = Pen(d, 4)
    A, B, C = (150, 600), (750, 600), (150, 180)
    p.poly([A, B, C, A])
    p.poly([(150, 560), (190, 560), (190, 600)], 3)
    p.text((450, 645), "a"); p.text((105, 390), "b"); p.text((480, 360), "c")
    p.d.arc((630, 540, 870, 660), 180, 215, fill=INK, width=3)
    try:
        greek = ImageFont.truetype("/System/Library/Fonts/Supplemental/Times New Roman Italic.ttf", 44)   # the handwriting fonts have no α
    except OSError:
        greek = p.small
    p.d.text((640, 570), "α", fill=INK, font=greek, anchor="mm")
    img.save(out)
    return {"kind": "geometry", "labels": ["a", "b", "c", "α"], "arrows": [], "shape": "right triangle, right angle bottom left"}


def spring_mass(out):
    img, d = paper(1000, 600)
    p = Pen(d, 5)
    p.line((100, 120), (100, 480), 5)
    for y in range(140, 480, 26):
        p.line((100, y), (78, y + 20), 3)
    pts = [(100, 300)] + [(130 + i * 28, 300 + (-30 if i % 2 else 30)) for i in range(12)] + [(480, 300)]
    p.poly(pts, 3)
    p.text((300, 230), "k")
    p.poly([(480, 220), (660, 220), (660, 380), (480, 380), (480, 220)])
    p.text((570, 300), "m")
    p.arrow((700, 300), (900, 300)); p.text((880, 255), "x", True)
    img.save(out)
    return {"kind": "mechanical_system", "labels": ["k", "m", "x"], "arrows": [{"label": "x", "dir": [1, 0]}],
            "shape": "wall (hatched) – spring k – mass m, arrow x to the right"}


def beam(out):
    img, d = paper(1100, 600)
    p = Pen(d, 6)
    p.poly([(150, 300), (950, 300), (950, 340), (150, 340), (150, 300)])
    p.poly([(150, 340), (115, 410), (185, 410), (150, 340)], 3); p.text((150, 450), "A")
    p.circle((950, 360), 20, 3); p.line((900, 385), (1000, 385), 3); p.text((950, 450), "B")
    p.arrow((550, 90), (550, 295)); p.text((600, 110), "F", True)
    p.line((150, 520), (550, 520), 2); p.text((350, 490), "l/2", True)
    img.save(out)
    return {"kind": "free_body_diagram", "labels": ["A", "B", "F", "l/2"], "arrows": [{"label": "F", "dir": [0, 1]}],
            "shape": "beam on fixed support A (triangle) and roller B, load F at the middle pointing down"}


def flowchart(out):
    img, d = paper(700, 1000)
    p = Pen(d, 7)
    for y, t in ((120, "Start"), (470, "Messen"), (820, "Ende")):
        p.poly([(200, y - 60), (500, y - 60), (500, y + 60), (200, y + 60), (200, y - 60)])
        p.text((350, y), t)
    p.arrow((350, 180), (350, 405)); p.arrow((350, 530), (350, 755))
    img.save(out)
    return {"kind": "flowchart", "labels": ["Start", "Messen", "Ende"],
            "arrows": [{"label": None, "dir": [0, 1]}, {"label": None, "dir": [0, 1]}]}


ALL = [("force_diagram", force_diagram), ("stress_strain", stress_strain), ("parabola", parabola), ("triangle", triangle),
       ("spring_mass", spring_mass), ("beam", beam), ("flowchart", flowchart)]


def main(outdir: Path) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    truth = {}
    for name, fn in ALL:
        truth[name] = fn(outdir / f"{name}.png")
    (outdir / "truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1))
    print(f"{len(truth)} drawings in {outdir}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
