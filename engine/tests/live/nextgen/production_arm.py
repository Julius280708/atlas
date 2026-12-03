"""Current production recognition (branch v8.1 = installed V8.2.1 code) on the benchmark pages, in an isolated data dir.

    PYTHONPATH=. <engine venv>/bin/python tests/live/nextgen/production_arm.py dev26
    PYTHONPATH=. <engine venv>/bin/python tests/live/nextgen/production_arm.py independent <reference.json>

Runs the unchanged production harness (tests/live/hw_eval.py → handwriting pipeline, qwen3-vl, TexTeller, pdflatex) with
ATLAS_DATA_DIR=~/ATLAS-Dev/data-production-arm (a fresh, empty data directory: default settings, no personal profile —
the user's profile was learned from Test.pdf, one of the 26 pages, so it would leak). The production installation, its
data and the original documents are never touched; sources come from the copies in ~/ATLAS-Dev.
Afterwards the production LaTeX of every page is collected into runs/phase3/<set>/production_bodies.json (fallback for
the hybrid and the production arm of the comparison).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[2]
DEV = Path.home() / "ATLAS-Dev"
DATA = DEV / "data-production-arm"
PY = Path(sys.executable)


def run(set_name: str, refs: list[tuple[str, Path]], source: Path) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    out = DEV / "runs" / "phase3" / set_name
    bodies = json.loads((out / "production_bodies.json").read_text()) if (out / "production_bodies.json").exists() else {}
    for suffix, ref in refs:
        res = ENGINE / "tests" / "live" / f"hw_eval_results_p3prod{suffix}.json"
        if not res.exists():
            env = {**os.environ, "PYTHONPATH": str(ENGINE), "ATLAS_DATA_DIR": str(DATA), "ATLAS_HW_SOURCE": str(source),
                   "HW_REF": str(ref)}
            subprocess.run([str(PY), "-u", str(ENGINE / "tests" / "live" / "hw_eval.py"), "run", f"_p3prod{suffix}"],
                           env=env, cwd=ENGINE, check=True)
        keys = {(q["file"], q["page"]): q.get("key") for q in json.loads(ref.read_text())["pages"]}
        for p in json.loads(res.read_text())["pages"]:
            key = keys.get((p["file"], p["page"])) or f"{Path(p['file']).stem.replace(' ', '_')}_p{p['page']}"
            tex = next(Path(p["dir"]).glob("*.tex"), None)
            src = (Path(p["dir"]) / "source.tex") if (Path(p["dir"]) / "source.tex").exists() else tex
            bodies[key] = {"tex": src.read_text() if src else "", "seconds": p["seconds"], "text_scores": p["text"]}
    (out / "production_bodies.json").write_text(json.dumps(bodies, ensure_ascii=False, indent=1))
    print(f"{len(bodies)} production readings → {out / 'production_bodies.json'}")


if __name__ == "__main__":
    s = sys.argv[1]
    if s == "dev26":
        D = ENGINE / "tests" / "data" / "handwriting"
        run("dev26", [("_dev", D / "reference.json"), ("_holdout", D / "reference_holdout.json"),
                      ("_v3", D / "reference_v3.json"), ("_v4", D / "reference_v4.json")], DEV / "hwbench" / "src")
    elif s == "independent":
        run("independent", [("_independent", Path(sys.argv[2]))], DEV / "verified-set" / "source")
