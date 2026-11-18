"""Offline operation: internet unreachable, local Ollama reachable.

All outbound HTTP(S) is routed to a dead proxy (127.0.0.1:9); localhost is exempt, so
local inference keeps working. Checks that local features work and online features
fail with a clear message instead of hanging or crashing.
"""
import os
import secrets
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(tempfile.mkdtemp(prefix="atlas-offline-"))
TOKEN = secrets.token_hex(8)


def main():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    env = {**os.environ, "ATLAS_DATA_DIR": str(DATA), "ATLAS_TOKEN": TOKEN, "PYTHONPATH": str(ROOT),
           "HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "ALL_PROXY": "http://127.0.0.1:9",
           "NO_PROXY": "127.0.0.1,localhost", "ATLAS_NO_BACKGROUND": "1"}
    proc = subprocess.Popen([str(ROOT / ".venv/bin/python"), "-m", "atlas_engine", "--port", str(port)], env=env,
                            stdout=open(DATA / "engine.out", "w"), stderr=subprocess.STDOUT)
    c = httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"Authorization": f"Bearer {TOKEN}"}, timeout=600)
    for _ in range(100):
        try:
            if c.get("/health").status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    ok = True
    try:
        st = c.get("/ai/status").json()
        print("local AI reachable offline:", st["ollama"]); ok &= st["ollama"]
        n = c.post("/notes", json={"title": "Offline", "body": "Definition (Entropie): $S = k_B \\ln \\Omega$.\n\n$$\\Delta S \\geq 0$$"}).json()
        time.sleep(1)
        for _ in range(120):
            if not c.get("/jobs").json():
                break
            time.sleep(1)
        note = c.get(f"/notes/{n['id']}").json()
        print("note + LaTeX offline:", note["latex_status"]); ok &= note["latex_status"] == "ok"
        s = c.post("/tutor/sessions", json={}).json()
        t = time.time()
        lines = c.post(f"/tutor/sessions/{s['id']}/ask", json={"text": "Explain entropy in two sentences."}).text.strip().splitlines()
        print(f"tutor offline: {'done' in lines[-1]} ({time.time() - t:.0f}s)"); ok &= '"done"' in lines[-1]
        t = time.time()
        r = c.post("/discover/suggest", json={"count": 3}).json()
        while True:
            j = c.get(f"/jobs/{r['job_id']}").json()
            if j["status"] != "running":
                break
            time.sleep(2)
        sugg = (j.get("result") or {}).get("suggestions", [])
        print(f"discovery offline: status={j['status']} suggestions={len(sugg)} (unverifiable topics are withheld) ({time.time() - t:.0f}s)")
        ok &= len(sugg) == 0
        rr = c.post("/library/url", json={"url": "https://example.org/x"})
        print("add link offline:", rr.status_code, rr.json().get("detail")); ok &= rr.status_code == 400
    finally:
        proc.terminate()
    print("OFFLINE CHECK", "PASSED" if ok else "FAILED", DATA)


if __name__ == "__main__":
    main()
