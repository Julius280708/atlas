"""Frame / graph detection against page-level counts (offline, page images of stored runs).

    PYTHONPATH=. .venv/bin/python tests/live/hw_structure_eval.py labels.json run_dir [run_dir ...] [--draw out_dir]

Labels: tests/data/handwriting/structure_labels_dev.json (counts per page, by the assistant — development labels).
Per page: detected vs labelled count; totals: matched = Σ min(detected, labelled), precision = matched / detected,
recall = matched / labelled. Count-based (no box matching): a wrong box on a page with a real one counts as matched."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw


def main(labels: str, dirs: list[str], draw: str | None) -> None:
    from atlas_engine.handwriting import pages as P
    from atlas_engine.handwriting import structure as ST
    lab = {(p["file"], p["page"]): p for p in json.loads(Path(labels).read_text())["pages"]}
    tot = {"frames": [0, 0, 0], "graphs": [0, 0, 0]}
    for d in dirs:
        for doc in sorted(Path(d, "handwritten").iterdir()):
            png = doc / "pages" / "page-001.png"
            if not png.exists():
                continue
            m = re.match(r"\d{4}-(.+)_S(\d+)$", doc.name)
            name, page = m.group(1), int(m.group(2))
            key = next((k for k in lab if k[1] == page and k[0].replace(" ", "_").replace(".pdf", "") == name), None)
            if key is None:
                continue
            img = Image.open(png).convert("RGB")
            mask, sc = P.ink_mask(img)
            res = ST.analyse(img, mask, sc)
            row = []
            for kind, found in (("frames", res["frames"]), ("graphs", res["graphs"])):
                want = lab[key][kind]
                t = tot[kind]
                t[0] += len(found); t[1] += want; t[2] += min(len(found), want)
                row.append(f"{kind} {len(found)}/{want}")
            print(f"{key[0][:26]:26} p{key[1]}  " + "  ".join(row))
            if draw:
                im = img.copy()
                dr = ImageDraw.Draw(im)
                for f in res["frames"]:
                    dr.rectangle(f.box, outline=(0, 160, 0), width=12)
                for g in res["graphs"]:
                    dr.rectangle(g.box, outline=(220, 0, 220), width=12)
                im.thumbnail((700, 900))
                Path(draw).mkdir(parents=True, exist_ok=True)
                im.save(Path(draw) / f"{doc.name}.png")
    for kind, (det, want, ok) in tot.items():
        print(f"{kind}: detected {det}, labelled {want}, matched {ok}, precision {ok / max(1, det):.2f}, recall {ok / max(1, want):.2f}")


if __name__ == "__main__":
    a = sys.argv[1:]
    out = None
    if "--draw" in a:
        i = a.index("--draw"); out = a[i + 1]; a = a[:i] + a[i + 2:]
    main(a[0], a[1:], out)
