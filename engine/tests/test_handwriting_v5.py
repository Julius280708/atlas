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


# ---- pipeline end to end: frame container, graph preserved, V2-style regions ------------------------------------------

import asyncio  # noqa: E402
import base64  # noqa: E402
import io  # noqa: E402
import re  # noqa: E402

from test_handwriting import FakeV2  # noqa: E402


class FakeReader(FakeV2):
    """Every crop is read as one generic line; records crop sizes (the graph must never be read as text)."""

    def __init__(self, db):
        super().__init__(db)
        self.crops = []

    async def chat_detailed(self, role, messages, *, options=None, timeout=900, top_logprobs=4, model=None):
        for m in messages:
            for b in m.get("images") or []:
                self.crops.append(Image.open(io.BytesIO(base64.b64decode(b))).size)
        t = "Eine gelesene Zeile mit Text"
        return {"text": t, "tokens": [(w, 0.97, []) for w in re.findall(r"\S+\s*", t)]}


def _v5_page(path):
    img, d = _page()
    _write(d, 150, "Ableitung von Sinus und Kosinus")
    ox, oy = 300, 600
    d.line((ox - 60, oy, ox + 1100, oy), fill=(40, 40, 40), width=4)
    d.line((ox + 300, oy - 260, ox + 300, oy + 260), fill=(40, 40, 40), width=4)
    d.line([(ox + x, oy - 180 * math.sin(x / 1000 * 4 * math.pi)) for x in range(0, 1000, 4)], fill=(90, 180, 60), width=5)
    for i, t in enumerate(["Satz 8: Jede komplexe Zahl hat eine", "Dabei ist r der Betrag von z",
                           "Diese Darstellung heisst Polarform"]):
        _write(d, 1050 + i * 90, t, x=175)
    d.rounded_rectangle((150, 1020, 1450, 1340), radius=30, outline=(150, 60, 40), width=6)
    for i in range(4):
        _write(d, 1500 + i * 90, "Ein gewoehnlicher Absatz ohne Rahmen hier")
    img.save(path)
    return path


def test_pipeline_v5_keeps_frame_contents_and_the_graph(paths, tmp_path):
    from atlas_engine.db import Database
    from atlas_engine.handwriting import pipeline as PL
    from atlas_engine.handwriting import store as S
    db = Database(paths)
    db.set_setting("hw.texteller_check", False)
    did = S.create(db, paths, [_v5_page(tmp_path / "Mathe 02-10-2026.png")], title="V5", subject="Mathematik")
    fake = FakeReader(db)
    asyncio.run(PL.process(db, fake, paths, did, lambda *a, **k: None))
    rec = S.load_recognition(paths, S.get(db, did))
    pg = rec["pages"][0]
    assert pg["structure"]["segmentation"] == "v5"
    assert len(pg["structure"]["frames"]) == 1 and len(pg["structure"]["graphs"]) == 1
    gbox = pg["structure"]["graphs"][0]["box"]
    assert any(f["kind"] == "graph" for f in pg["figures"])
    read = [r for r in pg["regions"] if r.get("status") == "read"]
    # no text region inside the graph
    assert not any(r["box"][1] >= gbox[1] and r["box"][3] <= gbox[3] and not r.get("in_figure") for r in read)
    framed = [r for r in read if r.get("frame")]
    assert len(framed) >= 1 and all(1000 <= r["box"][1] and r["box"][3] <= 1360 for r in framed)
    tex = S.read_source(paths, S.get(db, did))
    assert tex.count("\\begin{atlasrahmen}") == 1 and tex.count("\\end{atlasrahmen}") == 1
    assert rec["verification"]["compilation"] == "PASS"          # the frame box compiles with real pdflatex


# ---- independent evaluation kit --------------------------------------------------------------------------------------

def test_reference_kit_refuses_dev_pages_and_unverified_transcriptions(tmp_path):
    import json
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent / "live"))
    import hw_reference_kit as K
    src = tmp_path / "neu"
    src.mkdir()
    img, d = _page()
    _write(d, 300, "Eine neue Seite")
    img.save(src / "Neue Mitschrift.png")
    img.save(src / "16-09-2026 Mathe H.pdf.png")       # not a dev file name (different name): accepted
    work = tmp_path / "work"
    K.prepare(str(src), str(work))
    txts = sorted(work.glob("*.txt"))
    assert len(txts) == 1                                 # the second file is the same image → refused
    t = txts[0].read_text().replace("# subject:", "# subject: Mathematik") + "Eine neue Seite $x = 1$\n"
    txts[0].write_text(t)
    out = tmp_path / "ref.json"
    K.build(str(work), str(out))
    assert json.loads(out.read_text())["pages"] == []    # not verified by the writer → left out
    txts[0].write_text(t.replace("verified_by_user: no", "verified_by_user: yes"))
    K.build(str(work), str(out))
    p = json.loads(out.read_text())["pages"][0]
    assert p["verified_by_user"] and p["math"][0]["tex"] == "x = 1" and p["text"] == ["Eine neue Seite $x = 1$"]


# ---- verification: stricter region confirmation ------------------------------------------------------------------------

def test_short_lines_and_printed_text_are_never_confirmed():
    from atlas_engine.handwriting import verify as V
    assert "zu kurz für eine Bestätigung" in V.strict_reasons("Man kann ab:", (0, 0, 500, 60), None)
    assert "gedruckter Text" in V.strict_reasons("MatheGrafix.de Koordinatensystem mit Gitter und Achsen",
                                                 (0, 0, 900, 60), None)
    assert V.strict_reasons("Die Kraft ist gerichtet und wirkt auf den Körper", (0, 0, 1500, 60), None) == []
    # a short line with a formula is judged by the formula ledger, not by the word count
    assert V.strict_reasons("Es gilt $f'(x) = 2x$", (0, 0, 900, 60), None) == []


def test_layout_view_kinds_frames_and_verdicts(tmp_path):
    from atlas_engine.handwriting.api import layout_view
    img = tmp_path / "page-001.png"
    Image.new("RGB", (1000, 1400), "white").save(img)
    rec = {"pages": [{"page": 1, "structure": {"segmentation": "v5", "frames": [{"fid": "p1-F1", "box": [10, 10, 900, 300]}],
                                                "graphs": [{"gid": "p1-G1", "box": [10, 400, 900, 800]}]},
                      "figures": [{"n": 1, "box": [10, 400, 900, 800], "kind": "graph"}],
                      "regions": [
                          {"rid": "p1-r01", "box": [20, 20, 800, 80], "status": "read", "frame": "p1-F1",
                           "final": "Jede komplexe Zahl hat eine Darstellung"},
                          {"rid": "p1-r02", "box": [20, 100, 800, 160], "status": "read", "final": "\\[ z = r e^{i\\varphi} \\]"},
                          {"rid": "p1-r03", "box": [20, 900, 800, 960], "status": "unread", "final": ""},
                          {"rid": "p1-r04", "box": [0, 0, 5, 5], "status": "noise"}]}],
           "verification": {"regions": {"items": [{"rid": "p1-r01", "verified": True, "reasons": []}]}}}
    v = layout_view(rec, [img])["pages"][0]
    assert (v["width"], v["height"]) == (1000, 1400) and v["segmentation"] == "v5"
    kinds = {r["rid"]: (r["kind"], r["frame"], r["verified"]) for r in v["regions"]}
    assert kinds == {"p1-r01": ("text", "p1-F1", True), "p1-r02": ("formula", None, False), "p1-r03": ("unread", None, False)}
    assert v["graphs"][0]["gid"] == "p1-G1" and v["figures"][0]["kind"] == "graph"


def test_word_crop_finds_the_line_of_a_multi_line_region():
    box = LN.word_box((100, 1000, 1700, 1300), "Die Zahlen z und z quer\nheißen zueinander komplex konjugiert\nBeispiele:",
                      "zueinander")
    assert 1100 <= box[1] < box[3] <= 1200                 # second of three lines
    assert box[2] - box[0] >= 0.15 * 1600                  # wide enough to show the word
    assert LN.word_box((0, 0, 1000, 60), "eine Zeile", "fehlt") == (0, 0, 1000, 60)
