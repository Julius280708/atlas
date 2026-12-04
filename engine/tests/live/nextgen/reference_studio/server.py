"""Reference studio: the writer transcribes and verifies the independent test pages (Phase 3).

    python3 server.py [work_dir]            # default ~/ATLAS-Dev/verified-set/work, then open http://127.0.0.1:8765

Shows the original page image next to an editor. Nothing is ever pre-filled: no ATLAS, Chandra or Claude reading is
read or shown here, so the reference stays independent. Saving writes the kit's .txt format (hw_reference_kit.py
build reads it); every earlier version of a file is kept in <work_dir>/.history/. Standard library only, local only.

Text conventions (also explained in the page):
  one handwritten line per line · formulas as $…$ · uncertain passage as [?…?] · drawings as "% figure: label label"
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

HERE = Path(__file__).resolve().parent
KATEX = HERE.parents[4] / "app" / "Sources" / "ATLAS" / "Resources" / "web" / "katex"
WORK = Path(sys.argv[1] if len(sys.argv) > 1 else "~/ATLAS-Dev/verified-set/work").expanduser()
HEAD_KEYS = ("file", "page", "subject", "transcribed_by", "verified_by_user", "frames", "graphs", "diagrams")
NAME = re.compile(r"^[\w.-]+$")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".png": "image/png",
         ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf"}


BLK_START = re.compile(r"^\s*% latex(?::\s*(\w+))?\s*$")
BLK_END = re.compile(r"^\s*% end latex\s*$")


def open_blocks(body: str) -> int:
    """Number of LaTeX blocks ("% latex: kind" … "% end latex") left without their closing line."""
    inside = False
    for ln in body.splitlines():
        if not inside and BLK_START.match(ln):
            inside = True
        elif inside and BLK_END.match(ln):
            inside = False
    return int(inside)


def parse(txt: str) -> dict:
    head, body, inside = {}, [], False
    for ln in txt.splitlines():
        m = re.match(r"#\s*(\w+):\s*(.*)$", ln)
        if inside or (not inside and BLK_START.match(ln)):  # inside a LaTeX block every line is kept verbatim
            inside = not BLK_END.match(ln) if inside else True
            body.append(ln.rstrip())
        elif m and m.group(1) in HEAD_KEYS:
            head[m.group(1)] = m.group(2).strip()
        elif ln.startswith("#"):
            continue
        else:
            body.append(ln.rstrip())
    while body and not body[-1].strip():
        body.pop()
    while body and not body[0].strip():
        body.pop(0)
    return {"head": head, "body": "\n".join(body)}


def render(head: dict, body: str, template: str) -> str:
    """Keep the template's comment lines (instructions), replace the header values and the body."""
    out = []
    for ln in template.splitlines():
        m = re.match(r"#\s*(\w+):", ln)
        if m and m.group(1) in HEAD_KEYS:
            out.append(f"# {m.group(1)}: {head.get(m.group(1), '')}")
        elif ln.startswith("#"):
            out.append(ln)
    return "\n".join(out) + "\n" + body.strip("\n") + "\n"


def status(p: Path) -> str:
    d = parse(p.read_text())
    if d["head"].get("verified_by_user", "no").lower() in ("yes", "ja", "true"):
        return "verified"
    return "draft" if d["body"].strip() else "empty"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, data: bytes, ctype: str = "application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode())

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path == "/":
            return self._send(200, (HERE / "index.html").read_bytes(), TYPES[".html"])
        if path == "/api/pages":
            return self._json([{"stem": p.stem, "status": status(p)} for p in sorted(WORK.glob("*.txt"))])
        m = re.match(r"^/api/page/([^/]+)$", path)
        if m and NAME.match(m.group(1)) and (WORK / f"{m.group(1)}.txt").exists():
            d = parse((WORK / f"{m.group(1)}.txt").read_text())
            orig = WORK / "latex-originals" / f"{m.group(1)}.tex"  # the writer's own full LaTeX, before conversion
            d["latex_original"] = orig.read_text() if orig.is_file() else None
            return self._json(d)
        m = re.match(r"^/image/([^/]+)\.png$", path)
        if m and NAME.match(m.group(1)) and (WORK / f"{m.group(1)}.png").exists():
            return self._send(200, (WORK / f"{m.group(1)}.png").read_bytes(), "image/png")
        if path.startswith("/katex/"):
            f = (KATEX / path[len("/katex/"):]).resolve()
            if KATEX.resolve() in f.parents and f.is_file():
                return self._send(200, f.read_bytes(), TYPES.get(f.suffix, "application/octet-stream"))
        self._send(404, b"not found", "text/plain")

    def do_POST(self):
        m = re.match(r"^/api/page/([^/]+)$", unquote(urlparse(self.path).path))
        if not (m and NAME.match(m.group(1)) and (WORK / f"{m.group(1)}.txt").exists()):
            return self._send(404, b"not found", "text/plain")
        if self.headers.get("Origin") not in (None, f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return self._send(403, b"forbidden", "text/plain")
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        p = WORK / f"{m.group(1)}.txt"
        old = p.read_text()
        cur = parse(old)["head"]
        head = {k: cur.get(k, "") for k in HEAD_KEYS}
        for k in ("subject", "frames", "graphs", "diagrams"):
            head[k] = str(d.get("head", {}).get(k, head[k])).strip()
        head["transcribed_by"] = "writer (reference studio)"
        verified = bool(d.get("verified"))
        if verified and not d.get("body", "").strip():
            return self._json({"error": "An empty page cannot be marked verified."}, 400)
        if verified and open_blocks(d.get("body", "")):
            return self._json({"error": "A LaTeX block has no closing line “% end latex”."}, 400)
        head["verified_by_user"] = "yes" if verified else "no"
        hist = WORK / ".history"
        hist.mkdir(exist_ok=True)
        (hist / f"{p.stem}-{time.strftime('%Y%m%d-%H%M%S')}.txt").write_text(old)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(render(head, d.get("body", ""), old))
        os.replace(tmp, p)
        self._json({"saved": p.name, "status": status(p)})


PORT = int(os.environ.get("REF_STUDIO_PORT", "8765"))

if __name__ == "__main__":
    if not WORK.is_dir():
        sys.exit(f"no work folder: {WORK}")
    print(f"Reference studio: http://127.0.0.1:{PORT}  ({len(list(WORK.glob('*.txt')))} pages in {WORK})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
