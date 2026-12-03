"""Model manager for Phase 3 (development only): one large model at a time, RAM watched, memory always given back.

Rules it enforces
- Chandra and a large Ollama model never run together: before Chandra starts, every loaded Ollama model is unloaded
  (keep_alive 0) and the manager waits until Ollama reports none; Ollama models are only used after the Chandra worker
  process has exited.
- Chandra runs in its own process (chandra_worker.py, isolated MLX venv). Unloading = the process ends, so the operating
  system takes back all of its memory; the manager checks that the process is gone.
- Load only when needed: the worker loads the model on its first page, not before.
- RAM is sampled every second (kernel memory-pressure level, % memory available, swap, physical footprint of the worker and
  of the Ollama runner, which counts GPU memory) and logged as JSON lines next to each run.
- Memory pressure is handled, not ignored: Chandra does not start unless enough memory is available; at critical
  pressure the worker is stopped at once and the page is reported as not read (the production reading stays).
- ATLAS stays usable: if anything else (production ATLAS) loads an Ollama model while Chandra runs, Chandra yields —
  the worker is stopped and the caller is told to retry later. Production always wins.
- One development job at a time: an exclusive lock file guards the models.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import threading
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

DEV = Path.home() / "ATLAS-Dev"
CHANDRA_MODEL = DEV / "models" / "chandra-ocr-2-8bit-mlx-own"
MLX_PY = DEV / "venv-mlx" / "bin" / "python"
WORKER = Path(__file__).resolve().parent / "chandra_worker.py"
OLLAMA = "http://127.0.0.1:11434"
LOCK = DEV / "run" / "models.lock"

CHANDRA_NEED_GB = 7.5          # 4.8 GB weights + measured working memory on a 2000 px page (peak 6.9 GB in Phase 2)
CHANDRA_MEM_LIMIT_GB = 9.0     # hard MLX limit inside the worker
SMALL_OLLAMA_GB = 1.5          # e.g. the 0.6 GB embedding model ATLAS uses for search may run next to Chandra


class MemoryUnavailable(RuntimeError):
    """Not enough memory to start a model, even after unloading Ollama models."""


class Yielded(RuntimeError):
    """Chandra was stopped because something else (production ATLAS) needed Ollama, or memory pressure became critical."""


# ---- RAM ---------------------------------------------------------------------------------------------------------------

def _sysctl(name: str) -> str:
    return subprocess.run(["sysctl", "-n", name], capture_output=True, text=True).stdout.strip()


def memory() -> dict:
    """System memory now. pressure: 1 normal, 2 warning, 4 critical (kernel). available_gb: the kernel's
    memorystatus level (% of RAM it can hand out, counting file cache and compression)."""
    vm = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
    page = int(re.search(r"page size of (\d+)", vm).group(1))
    pages = {k.strip().lower(): int(v.strip().rstrip(".")) for k, v in re.findall(r"^(Pages [^:]+):\s+(\d+)\.", vm, re.M)}
    avail = sum(pages.get(k, 0) for k in ("pages free", "pages inactive", "pages purgeable", "pages speculative"))
    swap = re.search(r"used = ([\d.]+)M", _sysctl("vm.swapusage"))
    level = int(_sysctl("kern.memorystatus_level") or 0)
    total = int(_sysctl("hw.memsize"))
    return {"pressure": int(_sysctl("kern.memorystatus_vm_pressure_level") or 1),
            "level_pct": level,
            "available_gb": round(level / 100 * total / 2**30, 2),      # the kernel's own estimate (what jetsam uses)
            "free_now_gb": round(avail * page / 2**30, 2),               # pages handed out without any reclaiming
            "swap_used_gb": round(float(swap.group(1)) / 1024, 2) if swap else None,
            "total_gb": round(int(_sysctl("hw.memsize")) / 2**30, 1)}


def rss_gb(pid: int | None) -> float | None:
    if not pid:
        return None
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return round(int(out) / 2**20, 2) if out else None


def footprint_gb(pid: int | None) -> float | None:
    """Physical footprint of a process (includes Metal/GPU buffers on Apple silicon, which RSS does not count)."""
    if not pid:
        return None
    out = subprocess.run(["footprint", "-p", str(pid)], capture_output=True, text=True).stdout
    m = re.search(r"Footprint: ([\d.]+) (KB|MB|GB)", out)
    if not m:
        return None
    return round(float(m.group(1)) / {"KB": 2**20, "MB": 2**10, "GB": 1}[m.group(2)], 2)


def ollama_runner_pids() -> list[int]:
    # older Ollama: "ollama runner"; Ollama ≥ 0.30 (Homebrew): libexec/lib/ollama/llama-server
    out = subprocess.run(["pgrep", "-f", "ollama runner|lib/ollama/llama-server"], capture_output=True,
                         text=True).stdout.split()
    return [int(p) for p in out]


class RamMonitor(threading.Thread):
    """Samples memory every `every` seconds into a JSON-lines log; keeps the worst values seen."""

    def __init__(self, log: Path, every: float = 1.0):
        super().__init__(daemon=True)
        self.log, self.every, self.stop_ev = log, every, threading.Event()
        self.worker_pid: int | None = None
        self.peak = {"worker_gb": 0.0, "ollama_gb": 0.0, "swap_used_gb": 0.0, "min_available_gb": 1e9,
                     "max_pressure": 1}
        self.last: dict = {}
        self.listeners: list = []

    def run(self):
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with self.log.open("a") as f:
            while not self.stop_ev.is_set():
                m = memory()
                m["t"] = round(time.time(), 1)
                m["worker_gb"] = footprint_gb(self.worker_pid)
                m["ollama_gb"] = round(sum(x["gb"] for x in ollama_loaded()), 2)     # Ollama's own figure (weights
                # are mapped files on the GPU, so the runner's process footprint understates them)
                self.last = m
                p = self.peak
                p["worker_gb"] = max(p["worker_gb"], m["worker_gb"] or 0)
                p["ollama_gb"] = max(p["ollama_gb"], m["ollama_gb"])
                p["swap_used_gb"] = max(p["swap_used_gb"], m["swap_used_gb"] or 0)
                p["min_available_gb"] = min(p["min_available_gb"], m["available_gb"])
                p["max_pressure"] = max(p["max_pressure"], m["pressure"])
                f.write(json.dumps(m) + "\n")
                f.flush()
                for cb in list(self.listeners):
                    cb(m)
                self.stop_ev.wait(self.every)

    def stop(self):
        self.stop_ev.set()


# ---- Ollama --------------------------------------------------------------------------------------------------------------

def _ollama(path: str, body: dict | None = None, timeout: float = 30):
    req = urllib.request.Request(OLLAMA + path, json.dumps(body).encode() if body is not None else None,
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def ollama_loaded() -> list[dict]:
    try:
        return [{"name": m["name"], "gb": round(m.get("size", 0) / 1e9, 2)} for m in _ollama("/api/ps").get("models", [])]
    except OSError:
        return []                                   # Ollama not running: nothing loaded


def unload_ollama(timeout: float = 60) -> list[str]:
    """Unload every model Ollama holds; wait until it reports none. Returns the names unloaded."""
    names = [m["name"] for m in ollama_loaded()]
    for n in names:
        try:
            _ollama("/api/generate", {"model": n, "keep_alive": 0})
        except OSError:
            pass
    t0 = time.time()
    while ollama_loaded():
        if time.time() - t0 > timeout:
            raise MemoryUnavailable(f"Ollama still holds {ollama_loaded()} after {timeout:.0f} s")
        time.sleep(1)
    return names


# ---- the manager ---------------------------------------------------------------------------------------------------------

class ModelManager:
    def __init__(self, log_dir: Path, events=print):
        self.log_dir = log_dir
        self.events = events
        self.mon = RamMonitor(log_dir / "ram.jsonl")
        self.proc: subprocess.Popen | None = None
        self.stop_reason: str | None = None
        self._lockf = None
        self.history: list[dict] = []

    # lifecycle
    def __enter__(self):
        LOCK.parent.mkdir(parents=True, exist_ok=True)
        self._lockf = LOCK.open("w")
        try:
            fcntl.flock(self._lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("another Phase-3 job holds the model lock") from None
        self.mon.start()
        self.mon.listeners.append(self._watch)
        return self

    def __exit__(self, *exc):
        self.stop_chandra("end of job")
        self.mon.stop()
        self.mon.join(timeout=5)
        fcntl.flock(self._lockf, fcntl.LOCK_UN)
        self._lockf.close()

    def _event(self, kind: str, **kw):
        e = {"t": round(time.time(), 1), "event": kind, **kw, "mem": self.mon.last or memory()}
        self.history.append(e)
        with (self.log_dir / "events.jsonl").open("a") as f:
            f.write(json.dumps(e) + "\n")
        self.events(f"[models] {kind} {json.dumps(kw)}")

    # watchdog: runs on the monitor thread every second while a job is active
    def _watch(self, m: dict):
        if not self.proc or self.proc.poll() is not None:
            return
        if m["pressure"] >= 4:
            self.stop_reason = "critical memory pressure"
        elif big := [x for x in ollama_loaded() if x["gb"] >= SMALL_OLLAMA_GB]:
            self.stop_reason = (f"{big[0]['name']} was loaded in Ollama by another program "
                                "(production ATLAS has priority)")
        if self.stop_reason:
            self.proc.kill()

    # Chandra
    def start_chandra(self, wait_for_memory_s: float = 120):
        if self.proc and self.proc.poll() is None:
            return
        unloaded = unload_ollama()
        if unloaded:
            self._event("ollama_unloaded", models=unloaded)
        t0 = time.time()
        while (m := memory())["available_gb"] < CHANDRA_NEED_GB or m["pressure"] >= 2:
            if time.time() - t0 > wait_for_memory_s:
                self._event("chandra_refused", reason="not enough memory", need_gb=CHANDRA_NEED_GB)
                raise MemoryUnavailable(f"only {m['available_gb']} GB available (need {CHANDRA_NEED_GB}), "
                                        f"pressure level {m['pressure']}")
            time.sleep(2)
        env = {**os.environ, "CHANDRA_MODEL": str(CHANDRA_MODEL), "CHANDRA_MEM_LIMIT_GB": str(CHANDRA_MEM_LIMIT_GB)}
        self.stop_reason = None
        self.proc = subprocess.Popen([str(MLX_PY), "-I", str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=open(self.log_dir / "chandra_worker.stderr", "a"), text=True, env=env)
        self.mon.worker_pid = self.proc.pid
        self._event("chandra_started", pid=self.proc.pid)

    def chandra_read(self, image: Path, max_side: int = 2000, max_tokens: int = 4096) -> dict:
        if self.stop_reason or (self.proc and self.proc.poll() is not None):   # stopped by the watchdog: no silent restart
            reason = self.stop_reason or f"worker ended (exit {self.proc.poll()})"
            if self.proc:
                self._finish_proc(reason)
            self.stop_reason = None
            raise Yielded(reason)
        self.start_chandra()
        try:
            self.proc.stdin.write(json.dumps({"cmd": "read", "image": str(image), "max_side": max_side,
                                              "max_tokens": max_tokens}) + "\n")
            self.proc.stdin.flush()
            while True:
                line = self.proc.stdout.readline()
                if not line:
                    raise BrokenPipeError
                msg = json.loads(line)
                if msg.get("event") == "loaded":
                    self._event("chandra_loaded", seconds=msg["seconds"], active_gb=msg["active_gb"])
                    continue
                return msg
        except (BrokenPipeError, OSError):
            reason = self.stop_reason or f"worker ended (exit {self.proc.poll()})"
            self._finish_proc(reason)
            self.stop_reason = None
            raise Yielded(reason) from None

    def stop_chandra(self, why: str = "done"):
        if not self.proc:
            return
        if self.proc.poll() is None:
            try:
                self.proc.stdin.write('{"cmd": "quit"}\n')
                self.proc.stdin.flush()
                self.proc.wait(timeout=20)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
                self.proc.wait(timeout=10)
        self._finish_proc(why)

    def _finish_proc(self, why: str):
        pid = self.proc.pid
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)
        self.proc = None
        self.mon.worker_pid = None
        gone = rss_gb(pid) is None
        time.sleep(1.5)
        self._event("chandra_stopped", reason=why, process_gone=gone)

    # Ollama models (qwen3-vl witness): only with Chandra gone
    @contextmanager
    def ollama_model(self, name: str):
        self.stop_chandra("switching to Ollama")
        self._event("ollama_use", model=name)
        try:
            yield
        finally:
            try:
                _ollama("/api/generate", {"model": name, "keep_alive": 0})
            except OSError:
                pass
            t0 = time.time()
            while any(m["name"] == name for m in ollama_loaded()) and time.time() - t0 < 30:
                time.sleep(1)
            self._event("ollama_released", model=name)
