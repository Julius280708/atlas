"""Performance on the real machine (MacBook Pro M1 Pro, 16 GB). Writes bench_perf_results.json.

    .venv/bin/python -u tests/live/bench_perf.py
"""
from __future__ import annotations

import asyncio
import json
import os
import resource
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ATLAS_DATA_DIR", tempfile.mkdtemp(prefix="atlas-perf-"))
os.environ.setdefault("ATLAS_VISION_HELPER", str(ROOT.parent / "app/.build/release/atlas-vision"))
OLLAMA = "http://127.0.0.1:11434"
OUT = ROOT / "tests" / "live" / "bench_perf_results.json"
R: dict = {}


def log(k, v):
    R[k] = v
    print(f"{k}: {v}", flush=True)


def rss_mb(pid: int) -> float | None:
    try:
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        return round(int(out) / 1024, 1)
    except ValueError:
        return None


def free_pct() -> int | None:
    import re
    out = subprocess.run(["memory_pressure", "-Q"], capture_output=True, text=True).stdout
    m = re.search(r"free percentage:\s*(\d+)%", out)
    return int(m.group(1)) if m else None


def engine_startup() -> dict:
    res = {}
    for label in ("cold", "warm"):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        d = tempfile.mkdtemp() if label == "cold" else os.environ["ATLAS_DATA_DIR"]
        env = {**os.environ, "ATLAS_DATA_DIR": d, "ATLAS_NO_BACKGROUND": "1", "PYTHONPATH": str(ROOT)}
        t = time.time()
        p = subprocess.Popen([str(ROOT / ".venv/bin/python"), "-m", "atlas_engine", "--port", str(port)], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        while True:
            try:
                if httpx.get(f"http://127.0.0.1:{port}/health", timeout=0.5).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.05)
        res[label + "_s"] = round(time.time() - t, 2)
        res[label + "_rss_mb"] = rss_mb(p.pid)
        p.terminate(); p.wait()
    return res


def ollama_chat(model, prompt, num_predict=200, ctx=8192, keep="10m"):
    t = time.time()
    r = httpx.post(f"{OLLAMA}/api/chat", json={"model": model, "messages": [{"role": "user", "content": prompt}],
                                               "stream": False, "think": False, "keep_alive": keep,
                                               "options": {"num_predict": num_predict, "num_ctx": ctx, "temperature": 0}},
                   timeout=900).json()
    wall = time.time() - t
    return {"wall_s": round(wall, 2), "load_s": round(r.get("load_duration", 0) / 1e9, 2),
            "prompt_tokens": r.get("prompt_eval_count"),
            "prompt_tok_s": round(r.get("prompt_eval_count", 0) / max(1e-9, r.get("prompt_eval_duration", 1) / 1e9), 1),
            "gen_tokens": r.get("eval_count"),
            "gen_tok_s": round(r.get("eval_count", 0) / max(1e-9, r.get("eval_duration", 1) / 1e9), 1)}


async def main():
    from atlas_engine.engine import Engine
    from atlas_engine.learning import curriculum
    from atlas_engine.notebook import latex as L
    from atlas_engine.notebook import notes as N
    from atlas_engine.notebook import recognize as Rz
    from atlas_engine.notebook.structure import parse
    from atlas_engine.research import books, papers, youtube
    from atlas_engine.research.http import fetch

    log("machine", subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
        + f", {int(subprocess.run(['sysctl', '-n', 'hw.memsize'], capture_output=True, text=True).stdout) // 2**30} GB")
    log("engine_startup", engine_startup())

    model = "qwen3.5:9b"
    httpx.post(f"{OLLAMA}/api/generate", json={"model": model, "keep_alive": 0}, timeout=60)
    time.sleep(2)
    log("free_memory_pct_model_unloaded", free_pct())
    log("model_cold_load", ollama_chat(model, "Say OK.", num_predict=3))
    log("model_warm_short", ollama_chat(model, "Say OK.", num_predict=3))
    ps = httpx.get(f"{OLLAMA}/api/ps").json()["models"]
    log("model_memory_gb", [{"name": m["name"], "vram_gb": round(m.get("size_vram", 0) / 2**30, 2), "ctx": m.get("context_length")} for m in ps])
    log("free_memory_pct_model_loaded", free_pct())
    filler = "The second law of thermodynamics states that entropy never decreases in an isolated system. " * 20
    log("inference_short_prompt", ollama_chat(model, "Explain entropy in about 150 words.", num_predict=220))
    log("inference_2k_prompt", ollama_chat(model, filler * 1 + "\nSummarise in 100 words.", num_predict=150))
    log("inference_6k_prompt", ollama_chat(model, filler * 3 + "\nSummarise in 100 words.", num_predict=150))

    # context-size switches: Ollama restarts the runner when num_ctx changes between requests
    sw = []
    for ctx in (8192, 16384, 8192, 16384):
        r = ollama_chat(model, "Say OK.", num_predict=3, ctx=ctx)
        sw.append({"num_ctx": ctx, "wall_s": r["wall_s"], "load_s": r["load_s"]})
    same = [ollama_chat(model, "Say OK.", num_predict=3, ctx=16384)["wall_s"] for _ in range(2)]
    log("context_switch", {"alternating": sw, "same_ctx_wall_s": same})

    eng = Engine()
    t = time.time()
    pid = curriculum.create_programme_row(eng.db, "I want to understand thermodynamics", "Thermodynamics", "foundation", "en")
    outline_done = {}

    def pr(p, m, **k):
        if "module 1" in m and "outline" not in outline_done:
            outline_done["outline"] = round(time.time() - t, 1)
    task = asyncio.create_task(curriculum.generate(eng.db, eng.llm, pid, pr))
    while True:
        await asyncio.sleep(1)
        mods = eng.db.q("SELECT status FROM modules WHERE programme_id=? ORDER BY position", (pid,))
        if mods and mods[0]["status"] != "pending":
            break
    first_module = round(time.time() - t, 1)
    task.cancel()
    log("curriculum", {"outline_s": outline_done.get("outline"), "first_module_ready_s": first_module, "modules_planned": len(mods)})

    # research retrieval (network only, model excluded): one call per connector
    rr = {}
    for name, coro in [("openlibrary_verify", books.openlibrary_lookup("Introduction to Quantum Mechanics", "Griffiths")),
                       ("openalex_search", papers.openalex("entropy statistical mechanics", kind="review", limit=5)),
                       ("arxiv_search", papers.arxiv("entropy", 5)),
                       ("youtube_search", youtube.search("thermodynamics lecture", "playlist", 6)),
                       ("wikipedia_summary", fetch("https://en.wikipedia.org/api/rest_v1/page/summary/Entropy", ttl=0))]:
        t = time.time(); await coro; rr[name + "_s"] = round(time.time() - t, 2)
    log("research_retrieval_network", rr)

    gen = ROOT / "tests" / "data" / "generated"
    t = time.time()
    nid = N.create_import(eng.db, eng.paths, [gen / "long_typed.pdf"], title="Perf")
    t_import = time.time() - t
    t = time.time()
    await N.process(eng.db, eng.llm, nid, lambda *a, **k: None)
    log("pdf_12_pages", {"import_render_s": round(t_import, 2), "process_s": round(time.time() - t, 1)})

    t = time.time()
    res = await Rz.recognize_image(eng.llm, gen / "notes_de_p1.jpg")
    log("handwriting_page", {"seconds": round(time.time() - t, 1), "equations": len(res.get("math_checks", [])),
                             "statuses": [c["status"] for c in res.get("math_checks", [])]})

    tex, _ = L.build({"blocks": parse(open(gen.parent / "../../tests/test_notebook.py").read().split('SAMPLE = r"""')[1].split('"""')[0])}, lang="de")
    times = []
    for _ in range(3):
        t = time.time(); L.compile_tex(tex); times.append(round(time.time() - t, 2))
    log("latex_compile_s", times)

    # concurrency: tutor first token while background work runs vs idle
    async def ttft(label):
        t = time.time()
        async for _ in eng.llm.stream("tutor", [{"role": "user", "content": "In one sentence, what is entropy?"}]):
            return round(time.time() - t, 1)
    idle = await ttft("idle")
    pid2 = curriculum.create_programme_row(eng.db, "x", "Optics", "foundation", "en")
    bg1 = asyncio.create_task(curriculum.generate(eng.db, eng.llm, pid2, lambda *a, **k: None))
    from atlas_engine.research import resource_engine
    await asyncio.sleep(25)
    busy = await ttft("busy")
    t = time.time()
    await asyncio.sleep(1)
    bg1.cancel()
    log("concurrency", {"tutor_first_token_idle_s": idle, "tutor_first_token_during_curriculum_s": busy,
                        "ollama_parallel_slots": "1 (runner started with -np 1)", "engine_rss_mb": rss_mb(os.getpid()),
                        "free_memory_pct": free_pct()})
    OUT.write_text(json.dumps(R, indent=1))
    print("WROTE", OUT)


if __name__ == "__main__":
    asyncio.run(main())
