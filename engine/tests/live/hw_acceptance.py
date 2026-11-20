"""Acceptance workflow of the handwritten-notes studio against the real engine server (HTTP, like the app).

    PYTHONPATH=. .venv/bin/python -u tests/live/hw_acceptance.py <fresh scratch data dir>

 1  start the engine (as the app does: random port, bearer token)
 2  import a handwritten university PDF (multipart upload)
 3  processing: handwriting, maths, drawings → TikZ → LaTeX → PDF (job polled until done)
 4  .tex and .pdf saved; the PDF is readable and contains the recognised text
 5  edit the LaTeX source, recompile, the change is in the new PDF
 6  a broken edit: understandable error with line number, the last good PDF is kept
 7  a correction of an uncertain reading → confirmed sample in the personal profile
 8  a second document is processed with the profile (examples / vocabulary / misreadings are used)
 9  the original files are unchanged (checksums)
Writes hw_acceptance_results.json.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
SRC = Path(os.environ.get("ATLAS_HW_SOURCE", Path.home() / "Downloads" / "handwritting"))
REF = json.loads((ROOT / "tests" / "data" / "handwriting" / "reference.json").read_text())
R: dict = {"steps": []}
OUT = ROOT / "tests" / "live" / "hw_acceptance_results.json"


def step(n, name, ok, **kw):
    R["steps"].append({"n": n, "name": name, "ok": bool(ok), **kw})
    OUT.write_text(json.dumps(R, ensure_ascii=False, indent=1))
    print(f"{'ok  ' if ok else 'FAIL'} {n} {name} {json.dumps(kw, ensure_ascii=False)[:300]}", flush=True)


def md5s(files):
    return {f.name: hashlib.md5(f.read_bytes()).hexdigest() for f in files}


def wait(c, job_id, limit=3600):
    t0 = time.time()
    while time.time() - t0 < limit:
        j = c.get(f"/jobs/{job_id}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(3)
    return {"status": "timeout"}


def pdf_text(data: bytes) -> str:
    import pymupdf
    d = pymupdf.open(stream=data, filetype="pdf")
    return "".join(p.get_text() for p in d)


def main(data_dir: str) -> None:
    files = sorted(SRC.glob("*.pdf"))
    before = md5s(files)
    port = (lambda s: (s.bind(("127.0.0.1", 0)), s.getsockname()[1], s.close())[1])(socket.socket())
    token = secrets.token_hex(16)
    env = {**os.environ, "ATLAS_DATA_DIR": data_dir, "ATLAS_TOKEN": token, "ATLAS_NO_BACKGROUND": "1", "PYTHONPATH": str(ROOT)}
    proc = subprocess.Popen([sys.executable, "-m", "atlas_engine", "--port", str(port)], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=open(Path(data_dir) / "engine.log", "w"))
    try:
        c = httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"Authorization": f"Bearer {token}"}, timeout=600)
        for _ in range(120):
            try:
                if c.get("/health").status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.5)
        st = c.get("/hw/status").json()
        step(1, "engine started", st.get("latex") is not None, vision_model=st.get("vision_model"), texteller=st.get("texteller"))
        # 2 import
        f = SRC / "Test.pdf"
        r = c.post("/hw/documents", files=[("files", (f.name, f.read_bytes(), "application/pdf"))], data={"subject": "Chemie"})
        did, job = r.json()["doc_id"], r.json()["job_id"]
        step(2, "import", r.status_code == 200, doc_id=did)
        t0 = time.time()
        j = wait(c, job)
        doc = c.get(f"/hw/documents/{did}").json()
        rec = doc["recognition"]
        step(3, "processing", j["status"] == "done" and doc["status"] == "ready", seconds=round(time.time() - t0),
             pages=doc["page_count"], figures=[(x["status"], x.get("score")) for x in rec.get("figures") or []],
             review_open=doc["review_open"], confidence=doc["confidence"], error=j.get("error"))
        tex_file, pdf_file = Path(doc["tex_file"]), Path(doc["pdf_file"] or "")
        pdf = c.get(f"/hw/documents/{did}/pdf").content
        txt = pdf_text(pdf)
        step(4, ".tex and .pdf saved, PDF readable", tex_file.exists() and pdf_file.exists() and "Elektronengas" in txt.replace("\n", " "),
             tex=str(tex_file), pdf=str(pdf_file), pdf_pages=txt.count("\f") + 1, tikz="\\begin{tikzpicture}" in tex_file.read_text())
        # 5 edit + recompile
        src = c.get(f"/hw/documents/{did}/source").text
        marker = "Ergänzung beim Lernen: Metallgitter sind dicht gepackt."
        head, _, tail = src.rpartition("\\listofunsicher\n\\end{document}")      # the call at the end, not the definition
        edited = head + marker + "\n\n\\listofunsicher\n\\end{document}" + tail
        res = c.post(f"/hw/documents/{did}/compile", json={"text": edited}).json()
        pdf2 = c.get(f"/hw/documents/{did}/pdf").content
        step(5, "edit and recompile", res["ok"] and "dicht gepackt" in pdf_text(pdf2).replace("\n", " ") and pdf2 != pdf,
             seconds=res["seconds"])
        # 6 broken edit keeps the PDF
        broken = edited.replace(marker, marker + " \\frac{1}{", 1)
        bad = c.post(f"/hw/documents/{did}/compile", json={"text": broken}).json()
        pdf3 = c.get(f"/hw/documents/{did}/pdf").content
        step(6, "broken edit: error shown, last PDF kept", (not bad["ok"]) and pdf3 == pdf2 and bool(bad["errors"]),
             error=bad["errors"][0] if bad["errors"] else None)
        c.post(f"/hw/documents/{did}/compile", json={"text": edited})
        # 7 correction → profile
        doc = c.get(f"/hw/documents/{did}").json()
        words = [i for i in doc["items"] if i["status"] == "open" and i["kind"] == "word" and i["crop"]]
        ref_words = re.findall(r"[A-Za-zÄÖÜäöüß-]{3,}", " ".join(next(p for p in REF["pages"] if p["file"] == "Test.pdf")["text"]))
        done = []
        for it in words[:4]:
            reading = it["reading"]
            if reading in ref_words:
                rr = c.post(f"/hw/items/{it['id']}/resolve", json={"action": "confirm"}).json()
                done.append(("confirm", reading, None))
            else:
                best = difflib.get_close_matches(reading, ref_words, n=1, cutoff=0.5)
                if not best:
                    continue
                rr = c.post(f"/hw/items/{it['id']}/resolve", json={"action": "correct", "text": best[0]}).json()
                done.append(("correct", reading, best[0]))
        prof = c.get("/hw/profile").json()
        step(7, "corrections stored as confirmed samples", prof["confirmed"] >= len(done) and len(done) > 0, actions=done,
             confirmed=prof["confirmed"], misreadings=prof["misreadings"][:5], open_words=len(words))
        # 8 second document uses the profile
        f2 = SRC / "21-10-2026 Religion H.pdf"
        r2 = c.post("/hw/documents", files=[("files", (f2.name, f2.read_bytes(), "application/pdf"))], data={"subject": "Religion"}).json()
        j2 = wait(c, r2["job_id"])
        d2 = c.get(f"/hw/documents/{r2['doc_id']}").json()
        rc2 = d2["recognition"]
        acts = [a for pg in rc2.get("pages", []) for b in pg.get("bands", []) for a in b.get("profile_actions", [])]
        step(8, "next document read with the profile", j2["status"] == "done" and rc2.get("profile_confirmed_samples", 0) >= 1
             and bool(rc2.get("profile_examples")), profile_samples=rc2.get("profile_confirmed_samples"),
             examples=rc2.get("profile_examples"), profile_actions=acts[:8], compile_ok=d2["compile_ok"])
        after = md5s(files)
        step(9, "originals unchanged", before == after, files=len(files))
    finally:
        proc.terminate()
        proc.wait(timeout=30)
    R["passed"] = sum(s["ok"] for s in R["steps"])
    R["total"] = len(R["steps"])
    OUT.write_text(json.dumps(R, ensure_ascii=False, indent=1))
    print(f"{R['passed']}/{R['total']} steps passed", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
