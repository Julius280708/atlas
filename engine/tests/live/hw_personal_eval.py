"""Personalisation on REAL corrections only (Phase 4 of Handwriting V3).

    PYTHONPATH=. .venv/bin/python tests/live/hw_personal_eval.py [--exclude-window START END] [--data DIR]

Copies the app database (read-only, SQLite backup API) and the profile crops into a scratch directory — the user's data
is never opened for writing — and runs training.evaluate_profile there (leave one document out; arms: no
personalisation / all corrections of other documents / relevant corrections only). Samples created inside
--exclude-window (ISO times) are excluded: on 2026-11-20 20:18–20:21 UTC the development assistant itself clicked
"Stimmt"/"Korrigieren" during the visual test — those are not the writer's corrections.
If too few real corrections exist, it says so and stops; nothing is simulated.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main(argv: list[str]) -> None:
    src = Path(argv[argv.index("--data") + 1]) if "--data" in argv else Path.home() / "Library" / "Application Support" / "ATLAS"
    win = (argv[argv.index("--exclude-window") + 1], argv[argv.index("--exclude-window") + 2]) if "--exclude-window" in argv else None
    work = Path(tempfile.mkdtemp(prefix="atlas-personal-eval-"))
    ro = sqlite3.connect(f"file:{src / 'atlas.db'}?mode=ro", uri=True)
    dst = sqlite3.connect(work / "atlas.db")
    ro.backup(dst)
    ro.close()
    dst.close()
    if (src / "handwriting-profile").exists():
        shutil.copytree(src / "handwriting-profile", work / "handwriting-profile")
    import os
    os.environ["ATLAS_DATA_DIR"] = str(work)
    from atlas_engine.engine import Engine
    from atlas_engine.handwriting import training as TR
    eng = Engine()
    rows = eng.db.q("SELECT id, kind, origin, created_at, doc_id, source FROM hw_samples WHERE status='confirmed'")
    excluded = {r["id"] for r in rows if win and win[0] <= (r["created_at"] or "") <= win[1]}
    real = [r for r in rows if r["id"] not in excluded]
    docs = {(r["doc_id"], r["source"]) for r in real}
    report = {"confirmed_samples": len(rows), "excluded_assistant_samples": len(excluded), "real_samples": len(real),
              "real_documents": len(docs), "by_kind": {k: sum(1 for r in real if r["kind"] == k) for k in {r["kind"] for r in real}}}
    try:
        report["evaluation"] = asyncio.run(TR.evaluate_profile(eng.db, eng.llm, eng.paths, lambda *a, **k: None,
                                                               exclude_ids=excluded))
    except ValueError as e:
        report["evaluation"] = None
        report["not_possible"] = str(e)
    out = ROOT / "tests" / "live" / "hw_personal_eval_results.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str))
    print(json.dumps({k: v for k, v in report.items() if k != "evaluation" or v is None}, ensure_ascii=False, default=str))
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main(sys.argv[1:])
