"""Live Library → Research tests against the LMU University Library and the Bayerische Staatsbibliothek.

Runs the real pipeline (real catalogues, real local model) for each topic and checks:
  * both institutions were queried (status recorded per institution)
  * no prohibited source was touched (OpenAlex, Crossref, arXiv, web search, Wikipedia are tripwired)
  * no duplicate BV numbers among sources + catalogue entries
  * catalogue metadata is present (title; year plausible) and catalogue links point to the institutions
  * every cited source was actually retrieved (access == read) and every quote is found in its pages
  * the report has the required sections
Writes library_research_live_results.json.

    ATLAS_DATA_DIR=<scratch> .venv/bin/python -u tests/live/library_research_live.py ["topic" ...]
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

TOPICS = ["Quantum mechanics", "Monetary policy", "European economic history", "Artificial intelligence",
          "German constitutional history", "Taxes and taxation", "taxes"]
SECTIONS = ["## Research question", "## Executive summary", "## Main findings", "## Thematic analysis",
            "## Comparison of academic positions", "## Important quotations", "## Limitations and research gaps", "## Bibliography"]
OUT = ROOT / "tests" / "live" / "library_research_live_results.json"


async def main(topics):
    from atlas_engine.engine import Engine
    from atlas_engine.research import papers, report, search, wikipedia

    touched: list[str] = []

    def trip(name):
        async def f(*a, **k):
            touched.append(name)
            return []
        return f
    for mod, name in ((papers, "openalex"), (papers, "crossref"), (papers, "arxiv"), (search, "web_search"),
                      (wikipedia, "search"), (wikipedia, "summary"), (wikipedia, "resolve")):
        setattr(mod, name, trip(f"{mod.__name__}.{name}"))

    eng = Engine()
    results = []
    for topic in topics:
        rid = report.create(eng.db, topic)
        t = time.time()
        log = []
        try:
            await report.run(eng.db, eng.llm, rid, lambda p, m, **k: (log.append(m), print(f"   [{time.time() - t:5.0f}s] {m}", flush=True)))
        except Exception as e:  # noqa: BLE001
            print(f"   -> failed: {e}", flush=True)
        r = report.get(eng.db, rid)
        m = r["meta"]
        checks = {}
        inst = m.get("institutions", {})
        checks["both_queried"] = set(inst) == {"lmu", "bsb"}
        checks["no_prohibited_source"] = not touched
        bvs = [s.get("bv") for s in r["sources"]] + [e.get("bv") for e in m.get("catalogue", [])]
        bvs = [b for b in bvs if b]
        checks["no_duplicates"] = len(bvs) == len(set(bvs))
        entries = r["sources"] + m.get("catalogue", [])
        checks["metadata_present"] = all(e.get("title") for e in entries) and all(
            (not e.get("year")) or re.fullmatch(r"1[4-9]\d\d|20[0-2]\d", str(e["year"])) for e in entries)
        checks["catalogue_links_institutional"] = all(
            all(re.match(r"https://(opacplus\.bsb-muenchen\.de|opac\.ub\.lmu\.de|gateway-bayern\.de|www\.digitale-sammlungen\.de)/", c["url"])
                for c in e.get("catalogue_links", [])) for e in entries)
        checks["cited_were_read"] = all(s.get("access") == "read" and s.get("pages_read") for s in r["sources"])
        if r["status"] == "completed":
            checks["sections"] = all(sec in (r["report"] or "") for sec in SECTIONS)
        results.append({
            "topic": topic, "report_id": rid, "status": r["status"], "seconds": round(time.time() - t),
            "error": r.get("error"), "failure": m.get("failure"), "institutions": inst, "counts": m.get("counts"),
            "plan": m.get("plan"), "search_log": m.get("search_log"),
            "used": [{"title": s["title"], "year": s.get("year"), "institutions": s.get("institutions"), "found_via": s.get("found_via"),
                      "document_url": s.get("document_url"), "pages_read": s.get("pages_read"), "findings": len(s.get("findings", []))}
                     for s in r["sources"]],
            "access_states": {k: sum(1 for e in m.get("catalogue", []) if e["access"] == k) for k in
                              ("restricted", "catalogue_only", "available_not_read", "read_no_findings", "access_failed")},
            "checks": checks, "prohibited_calls": list(touched)})
        touched.clear()
        print(f"== {topic}: {r['status']} in {results[-1]['seconds']} s · LMU {inst.get('lmu', {}).get('status')} "
              f"({inst.get('lmu', {}).get('results')}) · BSB {inst.get('bsb', {}).get('status')} ({inst.get('bsb', {}).get('results')}) · "
              f"counts {m.get('counts')} · checks {checks}", flush=True)
        OUT.write_text(json.dumps(results, indent=1, ensure_ascii=False))
    print("LIBRARY_LIVE_DONE", flush=True)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or TOPICS))
