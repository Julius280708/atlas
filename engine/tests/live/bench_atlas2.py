"""ATLAS 2.0 performance measurements that the live runs do not cover (M1 Pro, 16 GB). Writes bench_atlas2_results.json.

    .venv/bin/python -u tests/live/bench_atlas2.py <scratch data dir with content>

  1. App start → engine ready (debug app in inspection mode; the app launches the engine itself)
  2. TexTeller: cold load + first formula, warm formula, resident memory before / loaded / after unload
  3. Responsiveness: latency of light API calls (notes, programmes, graph) while a Discover job runs
  4. Ollama: memory of the loaded models (read-only /api/ps)
"""
from __future__ import annotations

import json
import os
import re
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "tests" / "live" / "bench_atlas2_results.json"
R: dict = {"machine": "Apple M1 Pro, 16 GB"}


def log(k, v):
    R[k] = v
    print(f"{k}: {v}", flush=True)
    OUT.write_text(json.dumps(R, indent=1, ensure_ascii=False))


def rss_mb(pid: int) -> float | None:
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return round(int(out) / 1024, 1) if out.isdigit() else None


def app_start(data: str) -> None:
    subprocess.run(["pkill", "-x", "ATLAS"], capture_output=True)
    time.sleep(1)
    env = {**os.environ, "ATLAS_INSPECT": "1", "ATLAS_NO_BACKGROUND": "1", "ATLAS_DATA_DIR": data}
    t0 = time.time()
    app = subprocess.Popen([str(ROOT.parent / "app/.build/debug/ATLAS")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    port = None
    while time.time() - t0 < 60 and port is None:
        out = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True).stdout
        for ln in out.splitlines():
            m = re.match(r"\s*(\d+)\s+(\d+)\s+.*atlas_engine --port (\d+)", ln)
            if m and int(m.group(2)) == app.pid:
                port, eng_pid = int(m.group(3)), int(m.group(1))
        time.sleep(0.05)
    t_spawn = time.time() - t0
    while time.time() - t0 < 60:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code in (200, 401, 403):
                break
        except httpx.HTTPError:
            time.sleep(0.05)
    t_ready = time.time() - t0
    time.sleep(3)
    log("app_start", {"engine_spawned_s": round(t_spawn, 2), "engine_ready_s": round(t_ready, 2),
                      "app_rss_mb": rss_mb(app.pid), "engine_rss_mb": rss_mb(eng_pid)})
    app.terminate()
    subprocess.run(["pkill", "-x", "ATLAS"], capture_output=True)


def texteller() -> None:
    from PIL import Image, ImageDraw, ImageFont
    from atlas_engine.notebook.texteller import TexTeller, available
    if not available():
        log("texteller", "not installed")
        return
    me = os.getpid()
    before = rss_mb(me)
    img = Image.new("RGB", (900, 160), "white")
    ImageDraw.Draw(img).text((20, 40), "E = m c^2 + ∫ f(x) dx", fill="black",
                             font=ImageFont.truetype("/System/Library/Fonts/Supplemental/Times New Roman.ttf", 64))
    t = time.time()
    tt = TexTeller.get()
    r1 = tt.recognize(img)
    cold = time.time() - t
    loaded = rss_mb(me)
    t = time.time()
    tt.recognize(img)
    warm = time.time() - t
    TexTeller.unload()
    import gc
    gc.collect()
    time.sleep(2)
    after = rss_mb(me)
    log("texteller", {"cold_load_plus_first_formula_s": round(cold, 2), "warm_formula_s": round(warm, 2),
                      "rss_before_mb": before, "rss_loaded_mb": loaded, "rss_after_unload_mb": after,
                      "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024 / 1024, 1),
                      "latex": (r1 or {}).get("latex")})


def responsiveness(data: str) -> None:
    from tests.live.atlas2_live import _engine
    proc, base = _engine(data)
    def lat(path):
        t = time.time()
        httpx.get(base + path, timeout=120)
        return round((time.time() - t) * 1000)
    idle = {p: statistics.median(lat(p) for _ in range(5)) for p in ("/notes", "/programmes", "/graph")}
    httpx.post(base + "/discover/suggest", json={"query": "Thermodynamik", "count": 8}, timeout=60)
    time.sleep(8)
    busy = {p: [] for p in idle}
    for _ in range(6):
        for p in busy:
            busy[p].append(lat(p))
        time.sleep(4)
    log("responsiveness_ms", {"idle_median": idle, "during_discover_median": {p: statistics.median(v) for p, v in busy.items()},
                              "during_discover_max": {p: max(v) for p, v in busy.items()}})
    proc.terminate(); proc.wait()


def ollama_models() -> None:
    try:
        d = httpx.get("http://127.0.0.1:11434/api/ps", timeout=5).json()
        log("ollama_loaded", [{"name": m["name"], "gb": round(m.get("size_vram", 0) / 1e9, 2), "ctx": m.get("context_length")}
                              for m in d.get("models", [])])
    except Exception as e:  # noqa: BLE001
        log("ollama_loaded", repr(e))


if __name__ == "__main__":
    data = sys.argv[1]
    app_start(data)
    texteller()
    responsiveness(data)
    ollama_models()
    print("BENCH_DONE", flush=True)
