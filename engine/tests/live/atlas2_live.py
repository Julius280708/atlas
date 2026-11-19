"""Live tests for ATLAS 2.0 (real model, real internet). Writes atlas2_<part>_results.json.

    ATLAS_DATA_DIR=<scratch copy with TUM catalogue> .venv/bin/python -u tests/live/atlas2_live.py discover
    ATLAS_DATA_DIR=<scratch> .venv/bin/python -u tests/live/atlas2_live.py research
    ATLAS_DATA_DIR=<scratch> .venv/bin/python -u tests/live/atlas2_live.py organise
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "tests" / "live"

DISCOVER = ["Elektromagnetische Felder", "Quantenmechanik", "Lineare Algebra", "Geldpolitik", "Künstliche Intelligenz",
            "Europäische Geschichte"]
RESEARCH = ["Elektromagnetische Felder", "Quantenmechanik", "Geldpolitik", "Künstliche Intelligenz", "Europäische Wirtschaftsgeschichte"]
GERMAN = re.compile(r"\b(der|die|das|und|ist|mit|von|für|eine?|werden|wird|nicht|auf|zur|zum|des)\b", re.I)
ENGLISH = re.compile(r"\b(the|and|is|with|of|for|this|that|are|to)\b", re.I)


def is_german(t: str) -> bool:
    return len(GERMAN.findall(t or "")) >= max(1, len(ENGLISH.findall(t or "")))


async def discover():
    from atlas_engine.engine import Engine
    from atlas_engine.learning import discover as D
    eng = Engine()
    results = []
    for q in ([t.strip() for t in os.environ.get("ATLAS_TOPICS", "").split(",") if t.strip()] or DISCOVER):
        t = time.time()
        try:
            res = await D.suggest(eng.db, eng.llm, query=q, store=False)
            err = None
        except Exception as e:  # noqa: BLE001
            res, err = [], repr(e)
        hidden = eng.db.get_setting("discover.last", {}).get("hidden", [])
        srcs = [s for r in res for s in r["sources"]]
        out = {"query": q, "seconds": round(time.time() - t), "error": err,
               "shown": [{"topic": r["topic"], "topic_en": r["topic_en"], "relevance": r["relevance"], "relation": r["relation"],
                          "group": r["assessment"].get("group"), "group_reason": r["assessment"].get("group_reason"),
                          "similarity": r["assessment"]["similarity"], "criteria": r["assessment"]["criteria"],
                          "reason": r["why_interesting"], "sources": [(s["kind"], s["title"], s["institution"], s["url"], s.get("match")) for s in r["sources"]]}
                         for r in res],
               "hidden": [{"topic": h["topic"], "similarity": h["similarity"], "criteria": h["criteria"], "verified": h["verified"],
                           "log": (h.get("verification_log") or [])[-2:]} for h in hidden],
               "groups": {g: sum(1 for r in res if r["assessment"].get("group") == g) for g in ("direkt", "verwandt", "voraussetzung", "ergaenzend")},
               "checks": {
                   "german_text": all(is_german(r["why_interesting"] + " " + r["introduction"]) for r in res) if res else None,
                   "english_sources": any(ENGLISH.search(s["title"]) for s in srcs),
                   "german_sources": any(GERMAN.search(s["title"]) or s["source"] == "tumonline" for s in srcs),
                   "all_verified": all(r["sources"] for r in res),
                   "no_wikipedia": not any("wikipedia" in (s.get("url") or "") for s in srcs),
                   "loose_filtered": any(h["criteria"].get("conceptual") == "lose" or not h["verified"] for h in hidden) if hidden else None}}
        results.append(out)
        print(f"== {q}: {len(res)} gezeigt ({', '.join(r['relevance'] for r in res)}) in {out['seconds']} s · {out['checks']}", flush=True)
        for r in out["shown"]:
            print(f"     {r['group'] or '-':13} {r['relevance']:10} {r['similarity']} {r['topic']} | {[s[1][:40] for s in r['sources']][:2]}", flush=True)
        (OUT / f"atlas2_discover_results{os.environ.get('ATLAS_RESULTS_SUFFIX', '')}.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))
    print("DISCOVER_DONE", flush=True)


async def research():
    from atlas_engine.engine import Engine
    from atlas_engine.learning import curriculum
    from atlas_engine.research import papers, report, search, wikipedia
    touched = []

    def trip(name):
        async def f(*a, **k):
            touched.append(name)
            return []
        return f
    # literature must come only from LMU/BSB: OpenAlex, Crossref, arXiv and Wikipedia are tripwired
    # (web_search stays: it is used for university course pages, not for literature)
    for mod, name in ((papers, "openalex"), (papers, "crossref"), (papers, "arxiv"), (wikipedia, "search"),
                      (wikipedia, "summary"), (wikipedia, "resolve")):
        setattr(mod, name, trip(f"{mod.__name__}.{name}"))
    eng = Engine()
    results = []
    first_completed = None
    topics = [t.strip() for t in os.environ.get("ATLAS_TOPICS", "").split(",") if t.strip()] or RESEARCH
    suffix = os.environ.get("ATLAS_RESULTS_SUFFIX", "")
    for q in topics:
        rid = report.create(eng.db, q)
        t = time.time()
        try:
            await report.run(eng.db, eng.llm, rid, lambda p, m, **k: print(f"   [{time.time() - t:5.0f}s] {m}", flush=True))
        except Exception as e:  # noqa: BLE001
            print("   -> failed:", e, flush=True)
        r = report.get(eng.db, rid)
        m = r["meta"]
        res = m.get("resources") or {}
        rec = m.get("recommendation") or {}
        rid_titles = {x["rid"]: x["title"] for v in res.values() for x in v}
        out = {"topic": q, "report_id": rid, "status": r["status"], "seconds": round(time.time() - t), "error": r.get("error"),
               "literature": m.get("literature"), "institutions": m.get("institutions"), "counts": m.get("counts"),
               "resource_search": m.get("resource_search"),
               "resources": {k: [(x["rid"], x["title"], x.get("institution"), x["access_label"], x["language_label"], x["evaluation"]) for x in v]
                             for k, v in res.items()},
               "recommendation": {k: rid_titles.get(v) for k, v in rec.items()},
               "evidence": {x["title"]: x.get("topic_evidence") for v in res.values() for x in v},
               "plan_broader": [(m.get("plan") or {}).get("broader_de"), (m.get("plan") or {}).get("broader_en")],
               "prohibited_literature_calls": list(touched),
               "checks": {"categories_searched": len(m.get("resource_search") or {}) >= 4,
                          "both_libraries_queried": set((m.get("institutions") or {})) == {"lmu", "bsb"},
                          "german_report": is_german(r.get("report") or ""),
                          "has_recommendation": any(rec.values()),
                          "no_prohibited_literature_source": not touched}}
        touched.clear()
        results.append(out)
        if r["status"] == "completed" and first_completed is None:
            first_completed = rid
        print(f"== {q}: {r['status']} in {out['seconds']} s · Ressourcen {[(k, len(v)) for k, v in res.items()]} · "
              f"Empfehlung {out['recommendation']} · {out['checks']}", flush=True)
        (OUT / f"atlas2_research_results{suffix}.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))
    # programme from research
    if first_completed and not os.environ.get("ATLAS_SKIP_PROGRAMME"):
        q = report.get(eng.db, first_completed)["query"]
        pid = curriculum.create_programme_row(eng.db, f"Lernprogramm aus der Recherche „{q}“", q, "foundation", "de")
        t = time.time()
        try:
            await curriculum.generate_from_research(eng.db, eng.llm, pid, first_completed, lambda *a, **k: None)
        except Exception as e:  # noqa: BLE001
            print("programme failed:", e, flush=True)
        mods = eng.db.q("SELECT id, position, title, estimated_hours, objectives, exercises FROM modules WHERE programme_id=? ORDER BY position", (pid,))
        assigned = eng.db.q("SELECT pr.module_id, r.title, r.kind FROM programme_resources pr JOIN resources r ON r.id=pr.resource_id WHERE pr.programme_id=?", (pid,))
        prog = {"report_id": first_completed, "programme_id": pid, "seconds": round(time.time() - t),
                "modules": [{"title": m["title"], "hours": m["estimated_hours"], "objectives": len(json.loads(m["objectives"] or "[]")),
                             "exercises": len(json.loads(m["exercises"] or "[]")),
                             "resources": [a["title"] for a in assigned if a["module_id"] == m["id"]]} for m in mods]}
        prog["checks"] = {"modules_have_research_resources": sum(1 for m in prog["modules"] if m["resources"]) >= max(1, len(mods) // 2),
                          "objectives_and_exercises": all(m["objectives"] and m["exercises"] for m in prog["modules"])}
        print("== Lernprogramm aus Recherche:", json.dumps(prog, ensure_ascii=False)[:1500], flush=True)
        results.append({"programme_from_research": prog})
        (OUT / "atlas2_research_results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))
    print("RESEARCH_DONE", flush=True)


def _port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def _engine(data: str):
    p = _port()
    env = {**os.environ, "ATLAS_DATA_DIR": data, "PYTHONPATH": str(ROOT), "ATLAS_NO_BACKGROUND": "1"}
    proc = subprocess.Popen([str(ROOT / ".venv/bin/python"), "-m", "atlas_engine", "--port", str(p)], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{p}"
    for _ in range(300):
        try:
            if httpx.get(base + "/health", timeout=1).status_code == 200:
                return proc, base
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError("engine did not start")


def _wait_idle(base: str, timeout: int = 1800):
    t = time.time()
    while time.time() - t < timeout:
        active = httpx.get(base + "/jobs", timeout=30).json()
        if not [j for j in active if j["status"] in ("queued", "running")]:
            return
        time.sleep(3)


def organise():
    data = os.environ["ATLAS_DATA_DIR"]
    docs = ROOT / "tests" / "data" / "generated" / "organize"
    expected = {"analysis_folgen.pdf": "Mathematik", "physik_mechanik.jpg": "Physik", "reichsgruendung.pdf": "Geschichte",
                "attention_paper.pdf": "Informatik", "qm_mathematik.pdf": "Physik", "analysis_folgen_kopie.pdf": "Mathematik"}
    proc, base = _engine(data)
    ids = {}
    t0 = time.time()
    for name in expected:
        with open(docs / name, "rb") as fh:
            r = httpx.post(base + "/notes/import", files={"files": (name, fh.read())}, timeout=120).json()
        ids[name] = r["note_id"]
        print(f"   importiert {name} → Notiz {r['note_id']}", flush=True)
        _wait_idle(base)
    results = {"seconds": round(time.time() - t0), "documents": {}}
    for name, nid in ids.items():
        v = httpx.get(f"{base}/notes/{nid}/organisation", timeout=30).json()
        c = v["classification"]
        prim = next((s for s in v["subjects"] if s["role"] == "primary"), None)
        results["documents"][name] = {
            "note_id": nid, "expected": expected[name], "fach": c.get("fach"), "teilgebiet": c.get("teilgebiet"),
            "confidence": c.get("confidence"), "model_confidence": c.get("model_confidence"), "check": c.get("check"),
            "state": prim["state"] if prim else None, "label": prim["label"] if prim else None,
            "secondary": [s["label"] for s in v["subjects"] if s["role"] == "secondary"], "tags": c.get("tags"),
            "duplicates": c.get("duplicates"), "concepts": [x["name"] for x in v["concepts"] if x.get("evidence")],
            "reason": c.get("reason"), "correct_primary": (c.get("fach") or "").lower().startswith(expected[name].lower()[:6])}
        print(f"== {name}: {c.get('fach')} › {c.get('teilgebiet')} ({c.get('confidence')}, {prim['state'] if prim else 'nicht zugeordnet'}) "
              f"Neben: {results['documents'][name]['secondary']} Dubletten: {[d['title'] for d in c.get('duplicates') or []]}", flush=True)
    # manual reassignment + restart persistence
    target = ids["reichsgruendung.pdf"]
    httpx.put(f"{base}/notes/{target}/subjects", json={"primary": {"fach": "Geschichte", "teilgebiet": "Deutsches Kaiserreich"}}, timeout=30)
    httpx.post(f"{base}/notes/{target}/organise", timeout=30)
    _wait_idle(base)
    proc.terminate(); proc.wait()
    proc, base = _engine(data)
    after = httpx.get(f"{base}/notes/{target}/organisation", timeout=30).json()
    tree = httpx.get(f"{base}/subjects", timeout=30).json()
    results["manual_reassignment"] = {"after_restart": [s["label"] + " (" + s["state"] + ")" for s in after["subjects"]],
                                      "kept": any(s["label"] == "Geschichte › Deutsches Kaiserreich" and s["state"] == "user" for s in after["subjects"])}
    results["tree"] = [(t["name"], t["total"], [c["name"] for c in t["children"]]) for t in tree["tree"]]
    results["unassigned"] = tree["unassigned"]
    proc.terminate(); proc.wait()
    print("== manuell:", results["manual_reassignment"], "Baum:", results["tree"], flush=True)
    (OUT / "atlas2_organise_results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))
    print("ORGANISE_DONE", flush=True)


def organise_hard():
    """Difficult documents (tests/data/make_organize_hard.py): classification, secondary subjects, subtopics,
    duplicates, confidence handling, knowledge-graph links with evidence, manual reassignment, restart persistence,
    and that the original files are never modified."""
    import hashlib
    sys.path.insert(0, str(ROOT / "tests" / "data"))
    from make_organize_hard import EXPECTED
    data = os.environ["ATLAS_DATA_DIR"]
    docs = ROOT / "tests" / "data" / "generated" / "organize_hard"
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    before = {n: sha(docs / n) for n in EXPECTED}
    proc, base = _engine(data)
    ids, t0, timing = {}, time.time(), {}
    for name in EXPECTED:
        t = time.time()
        if name.endswith(".txt"):
            body = (docs / name).read_text()
            r = httpx.post(base + "/notes", json={"title": "", "body": body}, timeout=120).json()
            ids[name] = r.get("id") or r.get("note_id")
        else:
            with open(docs / name, "rb") as fh:
                r = httpx.post(base + "/notes/import", files={"files": (name, fh.read())}, timeout=120).json()
            ids[name] = r["note_id"]
        _wait_idle(base)
        timing[name] = round(time.time() - t)
        print(f"   {name} → Notiz {ids[name]} ({timing[name]} s)", flush=True)
    results = {"seconds": round(time.time() - t0), "timing": timing, "documents": {}}
    for name, nid in ids.items():
        exp = EXPECTED[name]
        v = httpx.get(f"{base}/notes/{nid}/organisation", timeout=30).json()
        c = v["classification"] or {}
        prim = next((s for s in v["subjects"] if s["role"] == "primary"), None)
        state = prim["state"] if prim else "unassigned"
        fach, sub = c.get("fach") or "", c.get("teilgebiet") or ""
        d = {"note_id": nid, "what": exp["what"], "fach": fach, "teilgebiet": sub, "confidence": c.get("confidence"),
             "model_confidence": c.get("model_confidence"), "check": c.get("check"), "state": state,
             "label": prim["label"] if prim else None, "secondary": [s["label"] for s in v["subjects"] if s["role"] == "secondary"],
             "duplicates": [x.get("title") for x in c.get("duplicates") or []], "reason": c.get("reason"),
             "concepts_with_evidence": [(x["name"], (x.get("evidence") or "")[:80]) for x in v["concepts"] if x.get("evidence")]}
        if "duplicate_of" in exp:
            d["checks"] = {"duplicate_detected": bool(d["duplicates"])}
        else:
            ok_f = exp["fach"] is None or any(fach.lower().startswith(x.lower()[:6]) for x in [exp["fach"]] + exp["alt"])
            d["checks"] = {
                "primary": ok_f if exp["fach"] else None,
                "subtopic": any(w.lower() in sub.lower() for w in exp["sub"]) if exp["sub"] and ok_f else None,
                "secondary": (bool(d["secondary"]) if exp["sec"] == "any" else any(s.startswith(exp["sec"]) for s in d["secondary"]))
                             if exp["sec"] else None,
                "confidence_handling": state in exp["conf"],
                "graph_links": bool(d["concepts_with_evidence"]) if exp["fach"] else None}
        results["documents"][name] = d
        print(f"== {name}: {fach} › {sub} ({c.get('confidence')}, {state}) Neben: {d['secondary']} Dubletten: {d['duplicates']} "
              f"Konzepte mit Beleg: {len(d['concepts_with_evidence'])} · {d['checks']}", flush=True)
    g = httpx.get(base + "/graph", timeout=60).json()
    covers = [e for e in g.get("edges", []) if e.get("type") == "covers"]
    results["graph"] = {"nodes": len(g.get("nodes", [])), "covers_edges": len(covers),
                        "covers_with_explanation": sum(1 for e in covers if e.get("explanation"))}
    # manual reassignment of the note the system did not file automatically, then restart
    target = ids["notiz_kurz.txt"]
    httpx.put(f"{base}/notes/{target}/subjects", json={"primary": {"fach": "Organisatorisches", "teilgebiet": "Termine"}}, timeout=30)
    httpx.post(f"{base}/notes/{target}/organise", timeout=30)
    _wait_idle(base)
    proc.terminate(); proc.wait()
    proc, base = _engine(data)
    after = httpx.get(f"{base}/notes/{target}/organisation", timeout=30).json()
    results["manual_reassignment"] = {"after_restart": [s["label"] + " (" + s["state"] + ")" for s in after["subjects"]],
                                      "kept": any(s["label"] == "Organisatorisches › Termine" and s["state"] == "user" for s in after["subjects"])}
    tree = httpx.get(f"{base}/subjects", timeout=30).json()
    results["tree"] = [(t["name"], t["total"], [c["name"] for c in t["children"]]) for t in tree["tree"]]
    results["unassigned"] = tree["unassigned"]
    proc.terminate(); proc.wait()
    results["originals_unchanged"] = all(sha(docs / n) == h for n, h in before.items())
    stored = list((Path(data) / "notes").rglob("originals/*")) if (Path(data) / "notes").exists() else []
    results["stored_originals_identical"] = sorted(n for n in before if any(sha(p) == before[n] for p in stored))
    print("== manuell:", results["manual_reassignment"], "| Graph:", results["graph"], "| Originale unverändert:",
          results["originals_unchanged"], "| Baum:", results["tree"], flush=True)
    (OUT / "atlas2_organise_hard_results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))
    print("ORGANISE_HARD_DONE", flush=True)


if __name__ == "__main__":
    part = sys.argv[1]
    if part == "organise":
        organise()
    elif part == "organise_hard":
        organise_hard()
    else:
        asyncio.run({"discover": discover, "research": research}[part]())
