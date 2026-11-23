"""V5: segmentation first (crop masking, frames, graphs, adaptive segmentation)."""
from __future__ import annotations

from PIL import Image, ImageDraw

from atlas_engine.handwriting import lines as LN
from atlas_engine.handwriting.layout import Region


def _ink(img) -> int:
    return sum(1 for p in img.convert("L").getdata() if p < 128)


def test_crop_never_erases_its_own_region():
    """A narrow neighbour spanning the region's rows (a frame side kept as a sketch) must not blank the region."""
    img = Image.new("RGB", (1200, 400), "white")
    d = ImageDraw.Draw(img)
    d.rectangle((300, 150, 1000, 190), fill="black")          # the region's writing
    d.rectangle((100, 100, 140, 300), fill="black")           # frame side, its own region
    line = Region(rid="p1-r02", page=1, box=(160, 140, 1100, 200))
    side = Region(rid="p1-r01", page=1, box=(90, 90, 150, 310))
    above = Region(rid="p1-r00", page=1, box=(160, 60, 1100, 120))
    c = LN.crop_for(img, line, [side, line, above])
    assert _ink(c) >= 0.95 * 700 * 40                          # the writing is fully there
    # the frame side (outside the region's x-range) is painted white, the line above as before
    left = c.crop((0, 0, 160 - (160 - 25), c.height))
    assert _ink(left) == 0


# ---- page analysis: frames and graphs ----------------------------------------------------------------------------------

import math  # noqa: E402

from PIL import ImageFont  # noqa: E402


def _font(size=44):
    try:
        return ImageFont.truetype("/System/Library/Fonts/Noteworthy.ttc", size)
    except OSError:
        return ImageFont.load_default()


def _page():
    img = Image.new("RGB", (1700, 2300), (250, 250, 246))
    return img, ImageDraw.Draw(img)


def _write(d, y, text, x=200):
    d.text((x, y), text, fill=(30, 35, 120), font=_font())


def _analyse(img):
    from atlas_engine.handwriting import pages as P
    from atlas_engine.handwriting import structure as ST
    mask, sc = P.ink_mask(img)
    return ST.analyse(img, mask, sc), mask, sc


def test_framed_theorem_is_a_frame_with_its_contents():
    img, d = _page()
    for i, t in enumerate(["Satz 8: Jede komplexe Zahl hat eine", "Darstellung der Form z = r e hoch i phi",
                           "Dabei ist r der Betrag von z und", "Diese Darstellung heisst Polarform"]):
        _write(d, 300 + i * 90, t)
    d.rounded_rectangle((150, 270, 1450, 680), radius=30, outline=(150, 60, 40), width=6)
    for i in range(6):
        _write(d, 900 + i * 90, "Ein gewoehnlicher Absatz ohne Rahmen hier")
    res, mask, sc = _analyse(img)
    assert len(res["frames"]) == 1 and not res["graphs"]
    f = res["frames"][0]
    assert f.box[1] < 300 and f.box[3] > 640 and len(f.sides) >= 3


def test_sketched_graph_is_one_graph_not_text():
    img, d = _page()
    _write(d, 200, "Ableitung von Sinus und Kosinus")
    ox, oy = 300, 700
    d.line((ox - 60, oy, ox + 1100, oy), fill=(40, 40, 40), width=4)                  # x-axis
    d.line((ox + 300, oy - 260, ox + 300, oy + 260), fill=(40, 40, 40), width=4)      # y-axis
    pts = [(ox + x, oy - 180 * math.sin(x / 1000 * 4 * math.pi)) for x in range(0, 1000, 4)]
    d.line(pts, fill=(90, 180, 60), width=5)                                          # green sine
    _write(d, 1200, "Es gilt die Ableitung des Sinus ist der Kosinus")
    res, mask, sc = _analyse(img)
    assert len(res["graphs"]) == 1
    g = res["graphs"][0].box
    assert g[0] <= ox and g[2] >= ox + 990 and g[1] <= oy - 170 and g[3] >= oy + 170
    assert g[3] < 1200 and g[1] > 260                    # the text lines above and below are not part of it


def test_underlined_headings_and_empty_grid_are_neither_frames_nor_graphs():
    img, d = _page()
    for y in range(0, 2300, 50):                                                      # printed grid
        d.line((0, y, 1700, y), fill=(200, 205, 210), width=1)
    for x in range(0, 1700, 50):
        d.line((x, 0, x, 2300), fill=(200, 205, 210), width=1)
    for i in range(5):
        _write(d, 200 + i * 300, "Definition und eine Ueberschrift")
        d.line((200, 260 + i * 300, 900, 262 + i * 300), fill=(30, 35, 120), width=4)  # underline
        _write(d, 300 + i * 300, "Text darunter mit mehreren Woertern")
    res, mask, sc = _analyse(img)
    assert res["frames"] == [] and res["graphs"] == []


def test_frame_strokes_leave_the_text_mask_but_the_writing_stays():
    from atlas_engine.handwriting import layout as L
    from atlas_engine.handwriting import structure as ST
    img, d = _page()
    _write(d, 330, "Dabei ist r der Betrag von z", x=175)             # first letters close to the frame side
    d.rectangle((150, 280, 1400, 430), outline=(150, 60, 40), width=6)
    for i in range(6):
        _write(d, 700 + i * 90, "Weitere Zeile ohne Rahmen")
    res, mask, sc = _analyse(img)
    assert len(res["frames"]) == 1
    m2 = ST.remove_frame_strokes(mask, res["frames"], res["hc"])
    fb = res["frames"][0].mask_box
    inner = m2[fb[1] + res["hc"]:fb[3] - res["hc"], fb[0] + res["hc"]:fb[2] - res["hc"]]
    assert inner.sum() >= 0.9 * mask[fb[1] + res["hc"]:fb[3] - res["hc"], fb[0] + res["hc"]:fb[2] - res["hc"]].sum()
    regions = L.text_regions(m2, sc, legacy=True)
    # the framed line is a region of its own, not the whole frame (V2 made the frame and its contents one region)
    assert any(r.box[1] >= 300 and r.box[3] <= 420 and r.box[0] >= 160 for r in regions)
    assert not any(r.box[1] <= 285 and r.box[3] >= 425 for r in regions)
