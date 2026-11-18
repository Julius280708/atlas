"""Live reliability of Library → Research (real catalogues, real local model).

Outages are simulated without touching the real network or the user's Ollama server:
  * ATLAS_BLOCK_HOSTS makes requests to the named hosts fail like a network outage (test hook in research/http.py)
  * "Ollama stops" = ATLAS's own model client is pointed at a dead port in the middle of a report
Scenarios
  1 LMU unreachable            → report completes from BSB, LMU shown as not reachable
  2 BSB unreachable            → LMU still searched; BSB shown as not reachable (completes or fails with a clear cause)
  3 both unreachable           → failed, code both_unavailable, visible cause
  4 internet down              → failed, code offline
  5 Ollama stops while reading → failed (model_unavailable), catalogue kept; Retry with Ollama back → completed
  6 engine killed mid-report   → after restart: failed (interrupted) with stage; Retry → completed
  7 window closed mid-report   → ATLAS keeps running and finishes the report
    ATLAS_DATA_DIR=<scratch> .venv/bin/python -u tests/live/research_reliability_live.py
"""
from __future__ import annotations

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
TOPIC = "Geschichte der Besteuerung"
LMU_HOSTS = "bvbr.bib-bvb.de"
BSB_HOSTS = "opacplus.bsb-muenchen.de,www.digitale-sammlungen.de,api.digitale-sammlungen.de"
RESULTS: dict = {}


def log(k, v):
    RESULTS[k] = v
    print(f"{k}: {json.dumps(v, ensure_ascii=False)[:600]}", flush=True)


async def run_report(block: str | None, topic=TOPIC, kill_model_at: str | None = None):
    from atlas_engine.engine import Engine
    from atlas_engine.research import report
    if block:
        os.environ["ATLAS_BLOCK_HOSTS"] = block
    else:
        os.environ.pop("ATLAS_BLOCK_HOSTS", None)
    eng = Engine()
    live = eng.llm.base_url
    rid = report.create(eng.db, topic)

    def pr(p, m, **k):
        if kill_model_at and m.startswith(kill_model_at):
            eng.llm.base_url = "http://127.0.0.1:9"        # Ollama "stops" for this client
    try:
        await report.run(eng.db, eng.llm, rid, pr)
    except Exception:  # noqa: BLE001
        pass
    os.environ.pop("ATLAS_BLOCK_HOSTS", None)
    r = report.get(eng.db, rid)
    return eng, rid, r, live


def summary(r):
    m = r["meta"]
    return {"status": r["status"], "failure": (m.get("failure") or {}).get("code"), "stage": (m.get("failure") or {}).get("stage"),
            "error": r.get("error"), "lmu": m.get("institutions", {}).get("lmu", {}).get("status"),
            "bsb": m.get("institutions", {}).get("bsb", {}).get("status"), "used": m.get("counts", {}).get("used"),
            "kept_entries": len(m.get("catalogue", []))}


async def scenarios_in_process():
    _, _, r, _ = await run_report(LMU_HOSTS)
    s = summary(r)
    log("1_lmu_unreachable", {**s, "ok": s["lmu"] == "unavailable" and s["bsb"] in ("ok", "partial") and s["status"] == "completed"})
    _, _, r, _ = await run_report(BSB_HOSTS)
    s = summary(r)
    log("2_bsb_unreachable", {**s, "ok": s["bsb"] == "unavailable" and s["lmu"] in ("ok", "no_results") and
                              (s["status"] == "completed" or s["failure"] in ("no_fulltext", "no_findings", "no_results"))})
    _, _, r, _ = await run_report(LMU_HOSTS + "," + BSB_HOSTS)
    s = summary(r)
    log("3_both_unreachable", {**s, "ok": s["status"] == "failed" and s["failure"] in ("both_unavailable", "offline")})
    _, _, r, _ = await run_report("*")
    s = summary(r)
    log("4_offline", {**s, "ok": s["status"] == "failed" and s["failure"] == "offline"})
    eng, rid, r, live = await run_report(None, kill_model_at="Reading document")
    s = summary(r)
    from atlas_engine.research import report
    eng.llm.base_url = live
    report.reset_for_retry(eng.db, rid)
    try:
        await report.run(eng.db, eng.llm, rid, lambda *a, **k: None)
    except Exception:  # noqa: BLE001
        pass
    r2 = report.get(eng.db, rid)
    log("5_ollama_stops_then_retry", {"first": s, "retry": summary(r2),
                                      "ok": s["failure"] == "model_unavailable" and s["kept_entries"] > 0 and r2["status"] == "completed"})


def port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def start_engine(data: str):
    p = port()
    env = {**os.environ, "ATLAS_DATA_DIR": data, "PYTHONPATH": str(ROOT), "ATLAS_NO_BACKGROUND": "0"}
    env.pop("ATLAS_BLOCK_HOSTS", None)
    proc = subprocess.Popen([str(ROOT / ".venv/bin/python"), "-m", "atlas_engine", "--port", str(p)], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{p}"
    for _ in range(200):
        try:
            if httpx.get(base + "/health", timeout=1).status_code == 200:
                return proc, base
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError("engine did not start")


def restart_during_report(data: str):
    proc, base = start_engine(data)
    rid = httpx.post(base + "/research", json={"query": TOPIC}, timeout=30).json()["report_id"]
    t = time.time()
    while time.time() - t < 600:
        st = httpx.get(f"{base}/research/{rid}", timeout=30).json()["status"]
        if st in ("reading", "analysing"):
            break
        time.sleep(2)
    os.kill(proc.pid, signal.SIGKILL)
    proc.wait()
    proc, base = start_engine(data)
    after = httpx.get(f"{base}/research/{rid}", timeout=30).json()
    first = {"status_after_restart": after["status"], "failure": (after["meta"].get("failure") or {}).get("code"),
             "stage": (after["meta"].get("failure") or {}).get("stage")}
    job = httpx.post(f"{base}/research/{rid}/retry", timeout=30).json()["job_id"]
    t = time.time()
    while time.time() - t < 1200:
        j = httpx.get(f"{base}/jobs/{job}", timeout=30).json()
        if j["status"] in ("done", "failed"):
            break
        time.sleep(3)
    final = httpx.get(f"{base}/research/{rid}", timeout=30).json()
    proc.terminate()
    log("6_restart_during_report", {**first, "after_retry": final["status"], "attempts": len(final["meta"].get("attempts", [])),
                                    "ok": first["failure"] == "interrupted" and final["status"] == "completed"})


def window_close_during_report(data: str):
    tools = ROOT.parent / "scripts" / "tools"
    subprocess.run(["pkill", "-x", "ATLAS"])
    time.sleep(1)
    env = {**os.environ, "ATLAS_INSPECT": "1", "ATLAS_DATA_DIR": data}
    env.pop("ATLAS_BLOCK_HOSTS", None)
    app = subprocess.Popen([str(ROOT.parent / "app/.build/debug/ATLAS")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(8)
    import urllib.parse
    subprocess.run([str(tools / "inspect"), "nav", "debug/research/" + urllib.parse.quote("Geschichte der Zentralbanken")])
    import sqlite3
    db = Path(data) / "atlas.db"
    t = time.time()
    rid = None
    while time.time() - t < 120 and rid is None:
        time.sleep(2)
        with sqlite3.connect(db) as c:
            row = c.execute("SELECT id FROM research_reports WHERE query='Geschichte der Zentralbanken' ORDER BY id DESC LIMIT 1").fetchone()
            rid = row[0] if row else None
    subprocess.run([str(tools / "inspect"), "nav", "window/close"])
    time.sleep(3)
    alive = app.poll() is None
    status = None
    t = time.time()
    while time.time() - t < 1200:
        with sqlite3.connect(db) as c:
            status = c.execute("SELECT status FROM research_reports WHERE id=?", (rid,)).fetchone()[0]
        if status in ("completed", "failed"):
            break
        time.sleep(5)
    still = app.poll() is None
    subprocess.run(["pkill", "-x", "ATLAS"])
    log("7_window_closed_during_report", {"report_id": rid, "alive_after_close": alive, "final_status": status,
                                          "alive_until_done": still, "ok": alive and still and status in ("completed", "failed")})


if __name__ == "__main__":
    data = os.environ["ATLAS_DATA_DIR"]
    asyncio.run(scenarios_in_process())
    restart_during_report(tempfile.mkdtemp(prefix="atlas-rr-"))
    window_close_during_report(tempfile.mkdtemp(prefix="atlas-rw-"))
    (ROOT / "tests" / "live" / "research_reliability_results.json").write_text(json.dumps(RESULTS, indent=1, ensure_ascii=False))
    print("RESEARCH_RELIABILITY_DONE", all(v.get("ok") for v in RESULTS.values()), flush=True)
