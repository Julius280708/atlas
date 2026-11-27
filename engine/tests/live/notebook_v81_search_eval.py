"""V8.1 search evaluation — V8 ranking (tag v8-deployed) vs V8.1 ranking on the same data, real local embeddings.

    python -m tests.live.notebook_v81_search_eval <copy-of-real-data-dir> <out.json>

Two labelled sets, reported separately:
  synthetic — corpus C of the V8 evaluation (12 Markdown documents written for testing), indexed only (no
              classification, so category signals play no part); labels written together with the corpus.
  real      — the six documents of the user's notebook (copy); labels written by the assistant from reading the
              documents, NOT confirmed by the user.
Grades: 2 = the document treats the topic, 1 = it mentions it. Negative queries have no relevant document.
Metrics: P@1 (top result has grade 2), MRR (first grade-2 result), nDCG@5 (graded), "noise above" = results with
grade 0 ranked above the last relevant one, and for negative queries the number of results shown.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

from atlas_engine.config import Paths
from atlas_engine.engine import Engine
from atlas_engine.knowledge.index import index_note
from atlas_engine.notebook import notes as N
from atlas_engine.notebook import search as SR_NEW
from tests.live.notebook_v8_eval import C_DOCS

SYN_QUERIES = [  # query, {doc: grade}
    ("Angebot und Nachfrage", {"mikro_vl3.md": 2, "mikro_vl4.md": 1}),
    ("Wo habe ich über das Marktgleichgewicht geschrieben?", {"mikro_vl3.md": 2}),
    ("Preiselastizität", {"mikro_vl4.md": 2}),
    ("Monopol", {"mikro_vl4.md": 2}),
    ("Inflation und Geldmenge", {"makro_geldpolitik.md": 2}),
    ("Kettenregel", {"analysis_drei_themen.md": 2}),
    ("Kurvendiskussion Wendepunkte", {"analysis_drei_themen.md": 2}),
    ("Satz von Bayes", {"bedingte_wk_theorie.md": 2, "stochastik_uebungsblatt.md": 2}),
    ("Übungen zur bedingten Wahrscheinlichkeit", {"stochastik_uebungsblatt.md": 2, "bedingte_wk_theorie.md": 1}),
    ("kinetische Energie", {"energie_erklaerung.md": 2, "formelsammlung_mechanik.md": 2}),
    ("E_{kin} = \\frac{1}{2} m v^2", {"energie_erklaerung.md": 2, "formelsammlung_mechanik.md": 2}),
    ("Matrixmultiplikation", {"matrizen_multiplikation.md": 2}),
    ("Lösung lineares Gleichungssystem", {"gauss_loesung.md": 2}),
    ("harmonischer Oszillator Differentialgleichung", {"schwingung_dgl.md": 2}),
    ("Federkonstante", {"schwingung_dgl.md": 2}),
    ("explain conditional probability", {"bedingte_wk_theorie.md": 2, "stochastik_uebungsblatt.md": 1}),
    ("Photosynthese", {}),                                   # negative: nothing about it
    ("Französische Revolution", {}),
]

REAL_QUERIES = [  # note ids of the real notebook; 3, 5 and 6 are three readings of Test.pdf
    ("komplexe Zahlen Betrag", {1: 2}),
    ("Gaußsche Zahlenebene", {1: 2}),
    ("Addition von Vektoren in der Zahlenebene", {1: 2}),
    ("konjugiert komplexe Zahl", {1: 2}),
    ("Schleiermacher", {2: 2}),
    ("Gefühl der Abhängigkeit", {2: 2}),
    ("Wo habe ich über Religion geschrieben?", {2: 2}),
    ("metallische Bindung", {3: 2, 5: 2, 6: 2}),
    ("Elektronengas", {3: 2, 5: 2, 6: 2}),
    ("plastischer Bereich", {3: 2, 5: 2, 6: 2}),
    ("Funktionsschar", {4: 2}),
    ("Nullstellen in Abhängigkeit von a", {4: 2}),
    ("x^3 - 3ax", {4: 2}),
    ("Angebot und Nachfrage", {}),                          # negative (the query from the V8 inspection)
    ("Kettenregel", {}),
    ("Photosynthese", {}),
]


def load_v8_search():
    src = subprocess.run(["git", "show", "v8-deployed:engine/atlas_engine/notebook/search.py"], capture_output=True, text=True,
                         check=True, cwd=Path(__file__).resolve().parents[2]).stdout
    tmp = Path(tempfile.mkdtemp()) / "_search_v8.py"
    tmp.write_text(src)
    spec = importlib.util.spec_from_file_location("atlas_engine.notebook._search_v8", tmp,
                                                  submodule_search_locations=None)
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "atlas_engine.notebook"
    spec.loader.exec_module(mod)
    return mod


def metrics(ranked: list, rel: dict) -> dict:
    grades = [rel.get(x, 0) for x in ranked]
    if not rel:
        return {"negative": True, "shown": len(ranked)}
    first = next((i for i, g in enumerate(grades) if g == 2), None)
    dcg = sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(grades[:5]))
    ideal = sorted(rel.values(), reverse=True)
    idcg = sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(ideal[:5]))
    last_rel = max((i for i, g in enumerate(grades) if g > 0), default=-1)
    return {"p_at_1": int(bool(grades) and grades[0] == 2), "rr": 1 / (first + 1) if first is not None else 0.0,
            "ndcg5": round(dcg / idcg, 3) if idcg else 0.0, "noise_above": sum(1 for g in grades[:last_rel] if g == 0),
            "found": sum(1 for x in rel if x in ranked), "of": len(rel)}


def summary(rows: list[dict]) -> dict:
    pos = [r for r in rows if not r["m"].get("negative")]
    neg = [r for r in rows if r["m"].get("negative")]
    n = max(1, len(pos))
    return {"queries": len(pos), "negative_queries": len(neg),
            "p_at_1": f"{sum(r['m']['p_at_1'] for r in pos)}/{len(pos)}",
            "mrr": round(sum(r["m"]["rr"] for r in pos) / n, 3),
            "ndcg5": round(sum(r["m"]["ndcg5"] for r in pos) / n, 3),
            "noise_above_relevant": sum(r["m"]["noise_above"] for r in pos),
            "negative_results_shown": [r["m"]["shown"] for r in neg]}


async def run_set(db, llm, queries, key_of, mod, new: bool) -> list[dict]:
    rows = []
    for q, rel in queries:
        r = await mod.search(db, llm, q)
        ranked = [key_of(x["note_id"]) for x in r["results"]]
        row = {"query": q, "ranked": ranked[:8], "m": metrics(ranked, rel)}
        if new:
            row["roles"] = [x.get("role") for x in r["results"][:8]]
            row["pages"] = [x.get("page") for x in r["results"][:8]]
        rows.append(row)
    return rows


async def main(real_dir: str, out: str) -> None:
    old = load_v8_search()
    res: dict = {}
    # synthetic
    syn = Path(tempfile.mkdtemp()) / "data"
    syn.mkdir(parents=True)
    eng = Engine(Paths(syn))
    eng.db.migrate()
    ids = {}
    for name, (text, _) in C_DOCS.items():
        nid = N.create_typed(eng.db, title=text.splitlines()[0].lstrip("# ").strip() or name, body=text)
        await index_note(eng.db, eng.llm, nid)
        ids[nid] = name
    for label, mod, new in (("v8", old, False), ("v8.1", SR_NEW, True)):
        rows = await run_set(eng.db, eng.llm, SYN_QUERIES, lambda i: ids.get(i, i), mod, new)
        res.setdefault("synthetic", {})[label] = {"summary": summary(rows), "rows": rows}
    # real (copy)
    eng2 = Engine(Paths(Path(real_dir)))
    for label, mod, new in (("v8", old, False), ("v8.1", SR_NEW, True)):
        rows = await run_set(eng2.db, eng2.llm, REAL_QUERIES, lambda i: i, mod, new)
        res.setdefault("real", {})[label] = {"summary": summary(rows), "rows": rows}
    Path(out).write_text(json.dumps(res, ensure_ascii=False, indent=1))
    for s in ("synthetic", "real"):
        for v in ("v8", "v8.1"):
            print(s, v, res[s][v]["summary"])


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2]))
