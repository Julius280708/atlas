"""Live checks of the model manager's safety rules (needs Ollama, the own Chandra conversion; ~4 min).

    python3 tests/live/nextgen/test_models_live.py
1. yield: while Chandra reads, another program loads an Ollama model → Chandra is stopped within seconds, its process
   is gone, the call raises Yielded (the production reading would stay).
2. critical pressure → the watchdog stops the worker.
3. not enough memory → Chandra is refused (MemoryUnavailable), nothing is loaded.
4. switching: Chandra → qwen3-vl (Chandra's process gone before Ollama loads) → qwen3-vl released afterwards.
"""
from __future__ import annotations

import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import models as M  # noqa: E402

LOG = Path.home() / "ATLAS-Dev" / "runs" / "phase3" / "models-live-test"
PAGE = Path.home() / "ATLAS-Dev" / "hwbench" / "pages" / "16-09-2026_Mathe_H_p1.png"
results = {}


def other_program_loads(model: str, after: float):
    time.sleep(after)
    req = urllib.request.Request(M.OLLAMA + "/api/generate", json.dumps({"model": model, "keep_alive": "20s"}).encode(),
                                 {"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=120).read()


def main():
    LOG.mkdir(parents=True, exist_ok=True)
    with M.ModelManager(LOG) as mm:
        # 1 yield (threshold lowered for the test so a 1 GB model counts as "large")
        M.SMALL_OLLAMA_GB = 0.5
        threading.Thread(target=other_program_loads, args=("qwen2.5:1.5b", 25), daemon=True).start()
        t0 = time.time()
        try:
            mm.chandra_read(PAGE)
            results["1_yield"] = "FAIL: read finished, Chandra did not yield"
        except M.Yielded as e:
            stop = [h for h in mm.history if h["event"] == "chandra_stopped"][-1]
            results["1_yield"] = {"ok": stop["process_gone"], "reason": str(e), "after_s": round(time.time() - t0, 1)}
        M.SMALL_OLLAMA_GB = 1.5
        M.unload_ollama()

        # 2 critical pressure (simulated reading handed to the watchdog)
        mm.start_chandra()
        time.sleep(3)
        mm._watch({"pressure": 4})
        try:
            mm.chandra_read(PAGE)
            results["2_pressure"] = "FAIL"
        except M.Yielded as e:
            results["2_pressure"] = {"ok": "pressure" in str(e), "reason": str(e)}

        # 3 not enough memory
        need = M.CHANDRA_NEED_GB
        M.CHANDRA_NEED_GB = 1000
        try:
            mm.start_chandra(wait_for_memory_s=3)
            results["3_refused"] = "FAIL: started"
        except M.MemoryUnavailable as e:
            results["3_refused"] = {"ok": mm.proc is None, "reason": str(e)}
        M.CHANDRA_NEED_GB = need

        # 4 switching Chandra → qwen3-vl → released
        r = mm.chandra_read(PAGE)
        with mm.ollama_model("qwen3-vl:8b-instruct"):
            chandra_alive = mm.proc is not None
            req = urllib.request.Request(M.OLLAMA + "/api/generate",
                                         json.dumps({"model": "qwen3-vl:8b-instruct", "prompt": "Say OK.", "stream": False,
                                                     "options": {"num_predict": 4}}).encode(),
                                         {"Content-Type": "application/json"})
            json.loads(urllib.request.urlopen(req, timeout=300).read())
            during = M.ollama_loaded()
        results["4_switch"] = {"ok": r.get("ok") and not chandra_alive and not M.ollama_loaded(),
                               "chandra_alive_during_qwen": chandra_alive, "ollama_during": during,
                               "ollama_after": M.ollama_loaded()}
        results["peak"] = mm.mon.peak
    print(json.dumps(results, indent=1))
    (LOG / "result.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
