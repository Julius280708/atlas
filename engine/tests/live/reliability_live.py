"""Live reliability checks with the real model:
  1. hard kill of the engine during curriculum generation → restart resumes the remaining modules
  2. app window closed while background work runs → ATLAS stays alive and finishes the work
"""
import json, os, secrets, signal, socket, sqlite3, subprocess, sys, tempfile, time
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT.parent / "scripts" / "tools"


def port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def engine(data, background=True):
    p, tok = port(), secrets.token_hex(8)
    env = {**os.environ, "ATLAS_DATA_DIR": str(data), "ATLAS_TOKEN": tok, "PYTHONPATH": str(ROOT)}
    if not background:
        env["ATLAS_NO_BACKGROUND"] = "1"
    else:
        env.pop("ATLAS_NO_BACKGROUND", None)
    proc = subprocess.Popen([str(ROOT / ".venv/bin/python"), "-m", "atlas_engine", "--port", str(p)], env=env,
                            stdout=open(Path(data) / "engine.out", "a"), stderr=subprocess.STDOUT)
    c = httpx.Client(base_url=f"http://127.0.0.1:{p}", headers={"Authorization": f"Bearer {tok}"}, timeout=600)
    for _ in range(100):
        try:
            if c.get("/health").status_code == 200:
                return proc, c
        except httpx.HTTPError:
            time.sleep(0.2)
    raise RuntimeError("engine did not start")


def restart_during_curriculum():
    data = Path(tempfile.mkdtemp(prefix="atlas-rel-"))
    proc, c = engine(data, background=False)
    r = c.post("/programmes", json={"subject": "Optics", "depth": "foundation"}).json()
    pid = r["programme_id"]
    t = time.time()
    while True:
        mods = c.get(f"/programmes/{pid}").json()["modules"]
        if mods and mods[0]["status"] != "pending":
            break
        time.sleep(3)
    pending_before = sum(m["status"] == "pending" for m in mods)
    os.kill(proc.pid, signal.SIGKILL)                    # crash: no clean shutdown
    print(f"killed engine after {time.time()-t:.0f}s with {pending_before} of {len(mods)} modules unwritten", flush=True)
    proc, c = engine(data, background=True)              # normal start → recovery
    rec = c.get("/recovery").json()
    jobs = c.get("/jobs").json()
    ok_resumed = pid in rec.get("programmes", []) and any(j["kind"] == "curriculum" for j in jobs)
    t = time.time()
    while time.time() - t < 900:
        mods = c.get(f"/programmes/{pid}").json()["modules"]
        if sum(m["status"] == "pending" for m in mods) < pending_before:
            break
        time.sleep(5)
    progressed = sum(m["status"] == "pending" for m in mods) < pending_before
    proc.terminate()
    print(f"RESTART: recovery={rec} resumed_job={ok_resumed} progressed={progressed}", flush=True)
    return ok_resumed and progressed


def window_close_during_work(data_dir):
    nid = sqlite3.connect(Path(data_dir) / "atlas.db").execute("SELECT id FROM notes LIMIT 1").fetchone()[0]
    subprocess.run(["pkill", "-x", "ATLAS"])
    time.sleep(1)
    env = {**os.environ, "ATLAS_INSPECT": "1", "ATLAS_NO_BACKGROUND": "1", "ATLAS_DATA_DIR": str(data_dir)}
    app = subprocess.Popen([str(ROOT.parent / "app/.build/debug/ATLAS")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(10)
    before = sqlite3.connect(Path(data_dir) / "atlas.db").execute("SELECT count(*) FROM exams").fetchone()[0]
    subprocess.run([str(TOOLS / "inspect"), "nav", f"debug/exam/{nid}"])
    time.sleep(4)
    subprocess.run([str(TOOLS / "inspect"), "nav", "window/close"])
    time.sleep(5)
    alive_after_close = app.poll() is None
    t = time.time()
    done = False
    while time.time() - t < 600 and app.poll() is None:
        st = sqlite3.connect(Path(data_dir) / "atlas.db").execute("SELECT status FROM exams ORDER BY id DESC LIMIT 1").fetchone()
        if st and st[0] in ("open", "failed") and sqlite3.connect(Path(data_dir) / "atlas.db").execute("SELECT count(*) FROM exams").fetchone()[0] > before:
            done = st[0] == "open"
            break
        time.sleep(3)
    app.terminate()
    print(f"WINDOW CLOSE: alive_after_close={alive_after_close} work_finished={done}", flush=True)
    return alive_after_close and done


if __name__ == "__main__":
    ok1 = restart_during_curriculum()
    ok2 = window_close_during_work(sys.argv[1])
    print("RELIABILITY LIVE", "PASSED" if ok1 and ok2 else "FAILED")
