"""End-to-end check of ATLAS's definition of success, against a real engine process.

Launches the engine on a fresh data directory (real Ollama, real internet, real Apple
Vision helper), then walks the 17-step workflow through the HTTP API the app uses.
Each step is asserted; timings and key outputs are printed.

    .venv/bin/python -u tests/live/e2e_workflow.py
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
GEN = ROOT / "tests" / "data" / "generated"
DATA = Path(tempfile.mkdtemp(prefix="atlas-e2e-"))
TOKEN = secrets.token_hex(16)
RESULTS: list[tuple[str, bool, str]] = []


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start_engine(port: int, catalogue_from: Path | None = None) -> subprocess.Popen:
    env = {**os.environ, "ATLAS_DATA_DIR": str(DATA), "ATLAS_TOKEN": TOKEN, "PYTHONPATH": str(ROOT),
           "ATLAS_VISION_HELPER": str(ROOT.parent / "app/.build/release/atlas-vision"), "ATLAS_NO_BACKGROUND": "1"}
    proc = subprocess.Popen([str(ROOT / ".venv/bin/python"), "-m", "atlas_engine", "--port", str(port)], env=env,
                            stdout=open(DATA / "engine.out", "a"), stderr=subprocess.STDOUT)
    for _ in range(100):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                return proc
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError("engine did not start")


class Client:
    def __init__(self, port):
        self.c = httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"Authorization": f"Bearer {TOKEN}"}, timeout=900)

    def get(self, p, **kw):
        r = self.c.get(p, **kw); r.raise_for_status(); return r.json()

    def post(self, p, json_=None, **kw):
        r = self.c.post(p, json=json_ or {}, **kw); r.raise_for_status(); return r.json()

    def put(self, p, json_):
        r = self.c.put(p, json=json_); r.raise_for_status(); return r.json()

    def wait(self, job_id, label="", until=None):
        last = ""
        while True:
            j = self.get(f"/jobs/{job_id}")
            if j.get("message") != last:
                last = j.get("message") or ""
                print(f"      … {last}", flush=True)
            if j["status"] in ("done", "failed"):
                return j
            if until and until():
                return j
            time.sleep(2)


def step(n, name, ok, detail=""):
    ok = bool(ok)
    RESULTS.append((f"{n:02d} {name}", ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {n:02d} {name} — {detail}", flush=True)


def main():
    port = free_port()
    t0 = time.time()
    # reuse a synced TUM catalogue if one exists (a fresh sync takes ~7 minutes)
    cat = os.environ.get("ATLAS_CATALOGUE_DB")
    if cat and Path(cat).exists():
        import sqlite3
        DATA.mkdir(exist_ok=True)
    proc = start_engine(port)
    api = Client(port)
    if cat and Path(cat).exists():
        import sqlite3
        con = sqlite3.connect(DATA / "atlas.db")
        from atlas_engine.research.tumonline import DDL
        for stmt in [s for s in DDL.split(";\n") if s.strip()]:
            con.execute(stmt)
        con.execute(f"ATTACH '{cat}' AS t")
        con.execute("INSERT OR IGNORE INTO catalogue_courses SELECT * FROM t.catalogue_courses")
        con.execute("INSERT OR REPLACE INTO settings SELECT * FROM t.settings WHERE key LIKE 'catalogue.%'")
        con.execute("INSERT INTO catalogue_fts(catalogue_fts) VALUES('rebuild')")
        con.commit(); con.close()
    try:
        step(1, "Open ATLAS (engine healthy, local AI reachable)", api.get("/ai/status")["ollama"], f"data dir {DATA}")

        t = time.time()
        r = api.post("/intent", {"text": "I want to understand quantum mechanics."})
        step(2, "Natural-language request understood", r["action"] == "programme", json.dumps(r.get("interpretation")))
        pid, job = r["programme_id"], r["job_id"]

        def first_module_ready():
            p = api.get(f"/programmes/{pid}")
            return p["modules"] and p["modules"][0]["status"] != "pending" and p["modules"][1]["status"] != "pending"
        api.wait(job, until=first_module_ready)
        p = api.get(f"/programmes/{pid}")
        m1 = p["modules"][0]
        step(3, "Learning roadmap", len(p["modules"]) >= 5 and len(m1["objectives"]) >= 3 and len(m1["concepts"]) >= 3,
             f"{p['title']}: {len(p['modules'])} modules after {time.time()-t:.0f}s (rest continue in background): "
             + " | ".join(m["title"] for m in p["modules"]))

        t = time.time()
        rj = api.post(f"/programmes/{pid}/resources/find", {})
        api.wait(rj["job_id"])
        res = api.get(f"/programmes/{pid}/resources")["resources"]
        books = [x for x in res if x["kind"] == "book"]
        vids = [x for x in res if x["kind"] in ("video", "playlist")]
        unis = [x for x in res if x["source"] in ("tumonline", "university", "vhb", "mooc")]
        munich = [x for x in unis if any(k in (x.get("institution") or "") for k in ("TUM", "LMU", "Munich", "München"))]
        step(4, "High-quality books (catalogue-verified)", len(books) >= 2, "; ".join(f"{b['title']} — {b['authors']}" for b in books[:5]))
        step(5, "YouTube lectures (oEmbed-verified)", len(vids) >= 2, "; ".join(f"{v['title'][:50]} [{v['metadata'].get('channel')}]" for v in vids[:4]))
        step(6, "TUM/LMU courses and material", len(munich) >= 1,
             "; ".join(f"{u['title'][:50]} ({u['institution']}, {u['access']}, lecturer: {u['metadata'].get('lecturer')})" for u in unis[:5])
             + f" — {time.time()-t:.0f}s")

        t = time.time()
        s = api.post("/tutor/sessions", {"programme_id": pid, "module_id": m1["id"]})
        lines = api.c.post(f"/tutor/sessions/{s['id']}/ask", json={"text": "Why did classical physics fail to explain blackbody radiation?"}).text.strip().splitlines()
        answer = api.get(f"/tutor/sessions/{s['id']}")["messages"][-1]["content"]
        step(7, "AI Professor teaches in context", '"done"' in lines[-1] and len(answer) > 300, f"{len(answer)} chars in {time.time()-t:.0f}s: {answer[:160]!r}")

        t = time.time()
        files = [("files", (n, open(GEN / n, "rb"), "image/jpeg")) for n in ("notes_en_p1.jpg", "notes_en_p2.jpg")]
        r = api.c.post("/notes/import", files=files, data={"programme_id": str(pid)}).json()
        nid = r["note_id"]
        step(8, "Upload handwritten notes (2 pages)", bool(nid), f"note {nid}")
        api.wait(r["job_id"])
        note = api.get(f"/notes/{nid}")
        step(9, "Converted into a structured academic document", len(note["document"]["blocks"]) >= 5,
             f"title '{note['title']}', block types {sorted({b['type'] for b in note['document']['blocks']})}, "
             f"{sum(1 for p in note['pages'] if p['needs_review'])} page(s) flagged for review, {time.time()-t:.0f}s")
        step(10, "Valid LaTeX (compiled locally)", note["latex_status"] == "ok", f"validation {note['validation']}")
        ov = api.c.get(f"/notes/{nid}/export/overleaf").text
        z = api.c.get(f"/notes/{nid}/export/zip")
        step(11, "Overleaf / ZIP export", "overleaf.com/docs" in ov and z.status_code == 200 and z.content[:2] == b"PK",
             f"zip {len(z.content)} bytes")

        t = time.time()
        r = api.post("/exams", {"kind": "quick", "note_id": nid})
        api.wait(r["job_id"])
        ex = api.get(f"/exams/{r['exam_id']}")
        grounded = all(q["source_ref"].get("note_id") == nid for q in ex["questions"])
        step(12, "Questions generated from the uploaded notes", len(ex["questions"]) >= 3 and grounded,
             " | ".join(f"[{q['qtype']}] {q['prompt'][:70]}" for q in ex["questions"]) + f" ({time.time()-t:.0f}s)")
        # answer: MCQs with option 0, open questions with a plausible attempt
        for q in ex["questions"]:
            resp = "0" if q["qtype"] == "mcq" else ("A linear map preserves addition and scalar multiplication; "
                                                    "eigenvectors for different eigenvalues are linearly independent.")
            api.put(f"/exams/{ex['id']}/answers/{q['id']}", {"response": resp, "confidence": 3})
        step(13, "Complete examination", True, f"{len(ex['questions'])} answers saved")
        t = time.time()
        g = api.post(f"/exams/{ex['id']}/submit")
        api.wait(g["job_id"])
        res = api.get(f"/exams/{ex['id']}")
        rr = res["result"]
        step(14, "Evaluation", res["status"] == "graded" and "dimensions" in rr,
             f"overall {rr['overall']}, dimensions {rr['dimensions']}, weaknesses {rr['weaknesses']} ({time.time()-t:.0f}s)")
        due = api.get("/revision/due", params={"horizon_days": 60})
        fc = api.get("/revision/forecast")
        step(15, "Weak concepts scheduled for revision (FSRS)", len(due) >= 1,
             f"{fc['stats']['cards']} cards; next: " + ", ".join(f"{d['name']} ({d['due'][:10]})" for d in due[:4]))

        gph = api.get("/graph")
        concept_nodes = [n for n in gph["nodes"] if n["type"] == "concept"]
        note_nodes = [n for n in gph["nodes"] if n["type"] == "note"]
        assessed = [n for n in concept_nodes if n.get("level") not in (None, "unassessed")]
        step(16, "Concepts appear in the knowledge graph", len(concept_nodes) >= 5 and note_nodes and assessed,
             f"{len(gph['nodes'])} nodes, {len(gph['edges'])} edges, {len(assessed)} assessed concepts")

        # 17: restart and continue
        proc.terminate(); proc.wait(10)
        port2 = free_port()
        proc = start_engine(port2)
        api = Client(port2)
        h = api.get("/home")
        cont = h["continue"]
        ok = cont and cont[0]["id"] == pid and api.get(f"/notes/{nid}")["latex_status"] == "ok" and h["stats"]["assessments"] >= 1
        step(17, "Return later and continue where you left off", bool(ok),
             f"continue: {cont[0]['title'] if cont else None} → module {cont[0]['current_module'] if cont else None}; stats {h['stats']['assessments']} assessments, "
             f"{h['stats']['learning_hours']} h")
    finally:
        proc.terminate()
    print(f"\nTotal {time.time()-t0:.0f}s — {sum(ok for _, ok, _ in RESULTS)}/{len(RESULTS)} steps passed. Data: {DATA}")
    (ROOT / "tests" / "live" / "e2e_last.json").write_text(json.dumps(RESULTS, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    main()
