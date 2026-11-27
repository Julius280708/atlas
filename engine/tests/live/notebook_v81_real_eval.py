"""V8.1 — evaluation on the REAL notebook (a copy of ~/Library/Application Support/ATLAS; the original is never opened
for writing). Real measurements only: the six documents that exist. Synthetic tests are in tests/test_notebook_v81.py.

    python -m tests.live.notebook_v81_real_eval <copy-of-data-dir> <out.json> [runs=2]

Per run: migrate (schema 13) → retrospective duplicate scan → analyse every document (local model) → preview.
Between runs every analysis is discarded (analysed_hash = NULL), so run 2 classifies again from scratch: the
category paths of both runs are compared (stability). Nothing is applied.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from atlas_engine.config import Paths
from atlas_engine.engine import Engine
from atlas_engine.notebook import duplicates as DUP
from atlas_engine.notebook import reorganise as RO


async def one_run(eng) -> dict:
    db = eng.db
    # discard every earlier analysis so this run classifies from scratch
    db.exec("UPDATE notes SET analysed_hash=NULL, classification=json_set(classification, '$.version', 'reset') "
            "WHERE classification IS NOT NULL")
    t0 = time.time()
    res = await RO.analyse_all(db, eng.llm)
    t1 = time.time()
    pv = await RO.preview(db, eng.llm)
    t2 = time.time()
    docs = []
    for d in pv["documents"]:
        docs.append({k: d.get(k) for k in ("note_id", "title", "outcome", "recognition_level", "recognition_reasons", "open_items",
                                           "classification_level", "path", "model_path", "topics", "tags", "normalised",
                                           "decision_reasons", "version_of", "genre", "new_categories", "existing_path")})
    return {"analyse": res, "seconds": round(t2 - t0, 1), "seconds_analyse": round(t1 - t0, 1),
            "seconds_preview": round(t2 - t1, 1), "stats": pv["stats"],
            "new_categories": pv["new_categories"], "overlaps": pv["new_category_overlaps"],
            "matched_existing": pv["matched_existing"], "merge_candidates": pv["merge_candidates"],
            "duplicate_groups": [{"id": g["id"], "kind": g["kind"], "state": g["state"], "canonical": g["canonical_note_id"],
                                  "members": [m["id"] for m in g["members"]]} for g in pv["duplicate_groups"]],
            "documents": docs}


def stability(runs: list[dict]) -> dict:
    if len(runs) < 2:
        return {}
    a = {d["note_id"]: d for d in runs[0]["documents"]}
    b = {d["note_id"]: d for d in runs[1]["documents"]}
    same_path = same_subject = same_outcome = 0
    topic_jacc = []
    rows = []
    for nid in a:
        if nid not in b:
            continue
        pa, pb = a[nid]["path"] or [], b[nid]["path"] or []
        same_path += pa == pb
        same_subject += pa[:1] == pb[:1]
        same_outcome += a[nid]["outcome"] == b[nid]["outcome"]
        ta, tb = set(a[nid]["topics"] or []), set(b[nid]["topics"] or [])
        topic_jacc.append(len(ta & tb) / len(ta | tb) if ta | tb else 1.0)
        rows.append({"note_id": nid, "run1": pa, "run2": pb, "topics1": sorted(ta), "topics2": sorted(tb)})
    n = len(rows)
    cats = [set(c["path"] for c in r["new_categories"]) for r in runs[:2]]
    return {"documents": n, "same_subject": same_subject, "same_full_path": same_path, "same_outcome": same_outcome,
            "topic_jaccard_mean": round(sum(topic_jacc) / max(1, n), 2),
            "new_categories": [len(c) for c in cats], "new_categories_in_both": len(cats[0] & cats[1]), "rows": rows}


async def main(data: str, out: str, runs: int = 2) -> None:
    eng = Engine(Paths(Path(data)))
    eng.db.migrate()
    scan = DUP.scan(eng.db)
    result = {"data_dir": data, "schema": eng.db.scalar("PRAGMA user_version"),
              "duplicate_pairs": scan["pairs"], "runs": []}
    for i in range(runs):
        r = await one_run(eng)
        result["runs"].append(r)
        print(f"run {i + 1}: {r['stats']}  {r['seconds']} s", flush=True)
    result["stability"] = stability(result["runs"])
    Path(out).write_text(json.dumps(result, ensure_ascii=False, indent=1))
    print(json.dumps(result["stability"], ensure_ascii=False)[:600])


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 2))
