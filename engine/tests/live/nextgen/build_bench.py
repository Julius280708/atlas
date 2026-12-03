"""Next-generation recognition study — isolated benchmark dataset (never touches the ATLAS data directory).

    PYTHONPATH=. .venv/bin/python tests/live/nextgen/build_bench.py [out_dir]   (default ~/ATLAS-Dev/hwbench)

For each of the 26 reference pages (reference*.json):
  * copies the source PDF (read only) to <out>/src and records its SHA-256,
  * renders the page exactly like the pipeline does (pages.import_pages), stores it as <out>/pages/<key>.png,
  * cuts two deterministic, model-free crop sets that every engine reads identically:
      regions  V5 page analysis (frames, graphs) + V2-style regions — the paragraph-sized units production reads
      lines    V3 single lines (group=1) — for line-level recognisers (CTC HTR models)
    Drawings found by the page analysis are excluded from both; no vision model is used, so the crops do not depend on
    any recogniser under test.
Writes <out>/manifest.json.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from atlas_engine.handwriting import layout as LY        # noqa: E402
from atlas_engine.handwriting import lines as LN         # noqa: E402
from atlas_engine.handwriting import pages as P          # noqa: E402
from atlas_engine.handwriting import structure as ST     # noqa: E402

REFS = ["reference.json", "reference_holdout.json", "reference_v3.json", "reference_v4.json"]
SOURCES = [Path.home() / "Downloads" / "handwritting",
           Path.home() / "Documents" / "Schule" / "Mathe" / "Q12 1:2" / "Heft",
           Path.home() / "Documents" / "Schule" / "Religion" / "Q12 1:2" / "Heft"]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def key(pg: dict) -> str:
    return f"{Path(pg['file']).stem.replace(' ', '_')}_p{pg['page']}"


def main(out: Path) -> None:
    (out / "src").mkdir(parents=True, exist_ok=True)
    (out / "pages").mkdir(exist_ok=True)
    manifest = {"about": __doc__, "pages": []}
    seen = set()
    for ref in REFS:
        for pg in json.loads((ROOT / "tests" / "data" / "handwriting" / ref).read_text())["pages"]:
            k = key(pg)
            if k in seen:
                continue
            seen.add(k)
            src = next(d / pg["file"] for d in SOURCES if (d / pg["file"]).exists())
            dst = out / "src" / pg["file"]
            if not dst.exists():
                shutil.copy2(src, dst)
            with tempfile.TemporaryDirectory() as td:
                imgs = P.import_pages([dst], Path(td))
                pimg = out / "pages" / f"{k}.png"
                P.load(imgs[pg["page"] - 1]).convert("RGB").save(pimg)
            img = P.load(pimg)
            mask, sc = P.ink_mask(img)
            structure = ST.analyse(img, mask, sc, 1)
            figs = [tuple(g.box) for g in structure["graphs"]]
            tmask = ST.remove_frame_strokes(mask, structure["frames"], structure["hc"])
            entry = {"key": k, "ref": ref, "file": pg["file"], "page": pg["page"], "subject": pg["subject"],
                     "source": str(src), "source_sha256": sha(dst), "image": f"pages/{k}.png", "image_sha256": sha(pimg),
                     "size": list(img.size), "drawings": [list(b) for b in figs]}
            for name, legacy, group in (("regions", True, 3), ("lines", False, 1)):
                regs = [r for r in LY.text_regions(tmask, sc, 1, list(figs), legacy=legacy, group=group) if r.kind != "sketch"]
                regs.sort(key=lambda r: (r.box[1], r.box[0]))
                d = out / name / k
                d.mkdir(parents=True, exist_ok=True)
                items = []
                for i, r in enumerate(regs, 1):
                    rel = f"{name}/{k}/{i:03d}.png"
                    LN.crop_for(img, r, regs).save(out / rel)
                    items.append({"id": i, "box": list(r.box), "lines": r.lines, "crop": rel})
                entry[name] = items
            manifest["pages"].append(entry)
            print(k, "regions", len(entry["regions"]), "lines", len(entry["lines"]), "drawings", len(figs), flush=True)
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "ATLAS-Dev" / "hwbench")
