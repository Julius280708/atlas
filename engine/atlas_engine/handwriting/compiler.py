"""LaTeX compilation for handwritten-note documents.

latexmk + pdflatex in a private build directory next to the document. Errors are parsed from the log with
file:line information so the editor can mark the offending source line. The visible PDF is replaced only after a
successful build (atomic rename) — a failed compilation never destroys the last good PDF.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

TEXBIN = "/Library/TeX/texbin"
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()

# messages that matter to the learner even when the build succeeds
WARN_PATTERNS = [
    (re.compile(r"LaTeX Warning: Reference `([^']+)' on page \d+ undefined"), "Verweis „{0}“ ist nicht definiert."),
    (re.compile(r"LaTeX Warning: Citation `([^']+)'"), "Literaturverweis „{0}“ ist nicht definiert."),
    (re.compile(r"Overfull \\hbox \((\d+(?:\.\d+)?)pt too wide\)[^\n]*lines (\d+)--(\d+)"), None),
]

HINTS = [
    (re.compile(r"Undefined control sequence"), "Unbekannter Befehl — Tippfehler im Befehlsnamen oder fehlendes Paket."),
    (re.compile(r"Missing \$ inserted"), "Mathematik außerhalb einer Mathe-Umgebung (fehlendes $ … $ oder \\[ … \\])."),
    (re.compile(r"Missing \} inserted|Extra \}, or forgotten|Extra alignment tab"), "Klammern oder & passen nicht zusammen."),
    (re.compile(r"Runaway argument|File ended while scanning"), "Eine geschweifte Klammer wurde nicht geschlossen."),
    (re.compile(r"Environment (\S+) undefined"), "Unbekannte Umgebung."),
    (re.compile(r"\\begin\{(\S+)\} on input line (\d+) ended by \\end\{(\S+)\}"), "\\begin und \\end passen nicht zusammen."),
    (re.compile(r"Package pgfplots Error|Package tikz Error|Package pgf Error"), "Fehler in einer TikZ-Zeichnung."),
    (re.compile(r"Misplaced alignment tab character &"), "& außerhalb einer Tabelle oder align-Umgebung."),
    (re.compile(r"Double superscript|Double subscript"), "Doppelter Hoch- oder Tiefstellungsoperator (^^ oder __) — Klammern setzen."),
]


def tex_available() -> str | None:
    for cand in (shutil.which("latexmk"), f"{TEXBIN}/latexmk"):
        if cand and Path(cand).exists():
            return cand
    return None


def _lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def parse_log(log: str, tex_name: str) -> list[dict]:
    """Errors from a pdflatex log produced with -file-line-error."""
    errors: list[dict] = []
    lines = log.splitlines()
    pat = re.compile(r"^(?:\./)?(.+?\.tex):(\d+): (.*)$")
    for i, ln in enumerate(lines):
        m = pat.match(ln)
        if not m:
            continue
        msg = m.group(3).strip()
        ctx = " ".join(x.strip() for x in lines[i + 1:i + 4] if x.strip() and not x.startswith("!"))[:240]
        hint = next((h for p, h in HINTS if p.search(msg) or p.search(ctx)), None)
        errors.append({"file": Path(m.group(1)).name, "line": int(m.group(2)), "message": msg, "context": ctx,
                       "hint": hint, "in_main": Path(m.group(1)).name == tex_name})
    if not errors:
        for i, ln in enumerate(lines):
            if ln.startswith("! "):
                ctx = " ".join(x.strip() for x in lines[i + 1:i + 4])[:240]
                lm = re.search(r"l\.(\d+)", ctx)
                hint = next((h for p, h in HINTS if p.search(ln) or p.search(ctx)), None)
                errors.append({"file": tex_name, "line": int(lm.group(1)) if lm else None, "message": ln[2:].strip(),
                               "context": ctx, "hint": hint, "in_main": True})
    # one entry per (line, message)
    seen, out = set(), []
    for e in errors:
        k = (e["line"], e["message"])
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out[:30]


def parse_warnings(log: str) -> list[str]:
    out = []
    for pat, fmt in WARN_PATTERNS:
        for m in pat.finditer(log):
            if fmt:
                out.append(fmt.format(*m.groups()))
    return list(dict.fromkeys(out))[:20]


def compile_document(tex_path: Path, *, timeout: int = 240, passes_hint: bool = True) -> dict:
    """Compile tex_path (in place, build files under <dir>/.build). On success the PDF next to the .tex is replaced
    atomically; on failure it is left untouched. Returns {"ok", "errors", "warnings", "seconds", "pdf", "log_tail"}."""
    tex_path = Path(tex_path)
    exe = tex_available()
    if not exe:
        return {"ok": False, "errors": [{"line": None, "message": "Keine LaTeX-Installation gefunden (MacTeX oder BasicTeX installieren).",
                                         "context": "", "hint": None, "in_main": True}], "warnings": [], "seconds": 0,
                "pdf": None, "log_tail": ""}
    build = tex_path.parent / ".build"
    build.mkdir(exist_ok=True)
    pdf_target = tex_path.with_suffix(".pdf")
    t0 = time.time()
    env = {**os.environ, "PATH": f"{TEXBIN}:{os.environ.get('PATH', '')}", "max_print_line": "1000"}
    with _lock(str(tex_path)):
        # a stale PDF in the build dir must not be mistaken for a fresh success
        built = build / (tex_path.stem + ".pdf")
        if built.exists():
            built.unlink()
        cmd = [exe, "-pdf", "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", "-f-",
               f"-outdir={build}", tex_path.name]
        try:
            r = subprocess.run(cmd, cwd=tex_path.parent, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
            rc = r.returncode
        except subprocess.TimeoutExpired:
            subprocess.run(["pkill", "-f", f"outdir={build}"], capture_output=True)
            return {"ok": False, "errors": [{"line": None, "message": f"Die Übersetzung hat länger als {timeout} s gedauert und wurde abgebrochen.",
                                             "context": "", "hint": "Oft eine Endlosschleife in einer TikZ-Zeichnung.", "in_main": True}],
                    "warnings": [], "seconds": round(time.time() - t0, 1), "pdf": None, "log_tail": ""}
        logf = build / (tex_path.stem + ".log")
        log = logf.read_text(errors="replace") if logf.exists() else (r.stdout + r.stderr)
        ok = rc == 0 and built.exists() and built.stat().st_size > 0
        errors = [] if ok else parse_log(log, tex_path.name)
        if not ok and not errors:
            errors = [{"line": None, "message": "Die Übersetzung ist fehlgeschlagen.", "context": log[-600:], "hint": None, "in_main": True}]
        if ok:
            fd, tmp = tempfile.mkstemp(dir=tex_path.parent, suffix=".pdf.tmp")
            os.close(fd)
            shutil.copy2(built, tmp)
            os.replace(tmp, pdf_target)
        return {"ok": ok, "errors": errors, "warnings": parse_warnings(log) if ok else [],
                "seconds": round(time.time() - t0, 1), "pdf": str(pdf_target) if pdf_target.exists() else None,
                "log_tail": "\n".join(log.splitlines()[-40:]) if not ok else ""}


def compile_snippet(tex: str, workdir: Path, name: str = "snippet", timeout: int = 90) -> dict:
    """Compile a standalone document (used for TikZ previews). Returns {"ok", "pdf", "errors"}."""
    workdir.mkdir(parents=True, exist_ok=True)
    p = workdir / f"{name}.tex"
    p.write_text(tex)
    exe = tex_available()
    if not exe:
        return {"ok": False, "pdf": None, "errors": [{"message": "Keine LaTeX-Installation gefunden."}]}
    env = {**os.environ, "PATH": f"{TEXBIN}:{os.environ.get('PATH', '')}", "max_print_line": "1000"}
    out = workdir / f"{name}.pdf"
    if out.exists():
        out.unlink()
    try:
        r = subprocess.run([f"{TEXBIN}/pdflatex", "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", p.name],
                           cwd=workdir, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "pdf": None, "errors": [{"message": "Zeitüberschreitung beim Übersetzen der Zeichnung."}]}
    logf = workdir / f"{name}.log"
    log = logf.read_text(errors="replace") if logf.exists() else r.stdout
    ok = r.returncode == 0 and out.exists()
    return {"ok": ok, "pdf": str(out) if ok else None, "errors": [] if ok else parse_log(log, p.name)}


def render_pdf_page(pdf: Path, dest: Path, dpi: int = 150, page: int = 0) -> Path:
    import pymupdf
    d = pymupdf.open(str(pdf))
    d[page].get_pixmap(dpi=dpi, alpha=False).save(str(dest))
    d.close()
    return dest
