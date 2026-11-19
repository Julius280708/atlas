"""Samples memory of ATLAS processes and the system every few seconds (read-only: ps, vm_stat, Ollama /api/ps).

    .venv/bin/python -u tests/live/mem_sampler.py <out.jsonl> [interval_s]

Each line: time, RSS (MB) of the ATLAS app, every ATLAS engine process, each Ollama model runner, free/wired/
compressed system memory (GB), loaded models. Stop with Ctrl-C / kill; summarise with mem_summary.py.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time

import httpx

PAGE = 16384


def procs() -> dict:
    out = subprocess.run(["ps", "-axo", "pid=,rss=,command="], capture_output=True, text=True).stdout
    r = {"app": 0.0, "engines": [], "runners": [], "ollama_serve": 0.0}
    for ln in out.splitlines():
        m = re.match(r"\s*(\d+)\s+(\d+)\s+(.*)", ln)
        if not m:
            continue
        pid, rss, cmd = int(m.group(1)), int(m.group(2)) / 1024, m.group(3)
        if cmd.endswith("/ATLAS") or "/ATLAS.app/Contents/MacOS/ATLAS" in cmd:
            r["app"] += rss
        elif "atlas_engine" in cmd or "atlas2_live.py" in cmd or "e2e_workflow.py" in cmd:
            r["engines"].append({"pid": pid, "mb": round(rss), "cmd": cmd[-60:]})
        elif "llama-server" in cmd or "ollama runner" in cmd:
            model = re.search(r"sha256-([0-9a-f]{8})", cmd)
            r["runners"].append({"pid": pid, "mb": round(rss), "model": model.group(1) if model else "?"})
        elif cmd.endswith("ollama serve"):
            r["ollama_serve"] = round(rss)
    r["app"] = round(r["app"])
    return r


def vm() -> dict:
    out = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
    v = {k.strip(): int(n) for k, n in re.findall(r"^(.+?):\s+(\d+)\.", out, re.M)}
    g = lambda k: round(v.get(k, 0) * PAGE / 1e9, 2)
    return {"free_gb": round(g("Pages free") + g("Pages speculative"), 2), "inactive_gb": g("Pages inactive"),
            "wired_gb": g("Pages wired down"), "compressed_gb": g("Pages occupied by compressor"),
            "swapouts": v.get("Swapouts", 0)}


def models() -> list:
    try:
        d = httpx.get("http://127.0.0.1:11434/api/ps", timeout=3).json()
        return [{"name": m["name"], "gb": round(m.get("size_vram", m.get("size", 0)) / 1e9, 2)} for m in d.get("models", [])]
    except Exception:  # noqa: BLE001
        return []


def main():
    out = open(sys.argv[1], "a")
    every = float(sys.argv[2]) if len(sys.argv) > 2 else 5
    while True:
        rec = {"t": round(time.time(), 1), **procs(), **vm(), "models": models()}
        out.write(json.dumps(rec) + "\n")
        out.flush()
        time.sleep(every)


if __name__ == "__main__":
    main()
