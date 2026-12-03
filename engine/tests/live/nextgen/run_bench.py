"""Run one engine over one crop set of the isolated benchmark (~/ATLAS-Dev/hwbench) — resumable.

    python tests/live/nextgen/run_bench.py <engine> <regions|lines|pages> [task] [--only KEY]

Output: ~/ATLAS-Dev/hwbench/runs/<engine>_<set>_<task>.json  {page key: [{id, text, seconds, confidence, meta}]}
plus a "_resources" entry (peak RSS of this process; for Ollama engines the server's model size is reported separately).
"""
from __future__ import annotations

import json
import os
import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PIL import Image  # noqa: E402

import engines as E  # noqa: E402

BENCH = Path.home() / "ATLAS-Dev" / "hwbench"


def main():
    eng_key, crop_set = sys.argv[1], sys.argv[2]
    task = sys.argv[3] if len(sys.argv) > 3 and not sys.argv[3].startswith("--") else "text"
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None
    man = json.loads((BENCH / "manifest.json").read_text())
    eng = E.ENGINES[eng_key]()
    out = BENCH / "runs" / f"{eng_key}_{crop_set}_{task}.json"
    out.parent.mkdir(exist_ok=True)
    res = json.loads(out.read_text()) if out.exists() else {}
    t_load = time.time()
    eng.load()
    res["_engine"] = {"name": eng.name, "load_s": round(time.time() - t_load, 1), "task": task, "set": crop_set}
    for pg in man["pages"]:
        if only and only not in pg["key"]:
            continue
        if pg["key"] in res and not only:
            continue
        items = [{"id": 0, "crop": pg["image"]}] if crop_set == "pages" else pg[crop_set]
        outs = []
        for it in items:
            r = eng.read(Image.open(BENCH / it["crop"]), task)
            outs.append({"id": it["id"], "text": r.text, "seconds": round(r.seconds, 2), "confidence": r.confidence,
                         "meta": r.meta})
        res[pg["key"]] = outs
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**30          # macOS: bytes
        res["_resources"] = {"peak_rss_gb": round(rss, 2)}
        out.write_text(json.dumps(res, ensure_ascii=False, indent=1))
        print(pg["key"], len(outs), "crops", round(sum(o["seconds"] for o in outs), 1), "s", flush=True)
    eng.unload()


if __name__ == "__main__":
    main()
