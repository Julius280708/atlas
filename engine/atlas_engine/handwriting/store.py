"""Handwritten documents on disk and in the database.

<data>/handwritten/<id>-<name>/
    <name>.tex            the editable LaTeX source (the primary document)
    <name>.pdf            the last successfully compiled PDF
    source/               copies of the imported files (the user's originals are never touched)
    pages/                page images
    figures/              per drawing: original crop, scene JSON, TikZ renderings, comparison results
    review/               crops of uncertain passages
    history/              earlier versions of the source (before every overwrite)
    recognition.json      what the readers saw: per page bands, confidences, flagged items, timings
    .build/               latexmk build directory
"""
from __future__ import annotations

import json
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path

from ..db import Database, jdumps, jloads, now_iso
from . import template as T

HISTORY_KEEP = 40


def safe_name(title: str) -> str:
    s = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("._-")
    return (s or "Notizen")[:60]


def doc_dir(paths, doc: dict) -> Path:
    return paths.root / doc["dir"]


def tex_path(paths, doc: dict) -> Path:
    return doc_dir(paths, doc) / f"{doc['name']}.tex"


def pdf_path(paths, doc: dict) -> Path:
    return doc_dir(paths, doc) / f"{doc['name']}.pdf"


def create(db: Database, paths, files: list[Path], *, title: str | None = None, subject: str | None = None,
           lang: str = "de") -> int:
    from . import pages as P
    files = [Path(f) for f in files]
    if not files:
        raise ValueError("Keine Dateien")
    title = (title or files[0].stem).strip()
    name = safe_name(title)
    ts = now_iso()
    did = db.exec("INSERT INTO hw_documents(title,name,subject,lang,doc_date,dir,source_files,status,created_at,updated_at) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (title, name, subject, lang, T.date_from_name(title) or T.date_from_name(files[0].name), "", jdumps([f.name for f in files]),
                   "imported", ts, ts))
    rel = f"handwritten/{did:04d}-{name}"
    d = paths.root / rel
    (d / "source").mkdir(parents=True, exist_ok=True)
    copies = []
    for f in files:
        dest = d / "source" / f.name
        shutil.copy2(f, dest)
        copies.append(dest)
    try:
        pgs = P.import_pages(copies, d / "pages")
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        db.exec("DELETE FROM hw_documents WHERE id=?", (did,))
        raise
    db.exec("UPDATE hw_documents SET dir=?, page_count=? WHERE id=?", (rel, len(pgs), did))
    return did


def get(db: Database, did: int) -> dict | None:
    d = db.one("SELECT * FROM hw_documents WHERE id=?", (did,))
    if not d:
        return None
    d["meta"] = jloads(d["meta"], {})
    d["source_files"] = jloads(d["source_files"], [])
    d["compile_errors"] = jloads(d["compile_errors"], []) if d["compile_errors"] else []
    return d


def list_docs(db: Database) -> list[dict]:
    rows = db.q("SELECT id,title,name,subject,lang,doc_date,page_count,status,stage,confidence,review_open,figure_count,"
                "figures_reconstructed,compile_ok,compiled_at,source_edited_at,created_at,updated_at FROM hw_documents "
                "ORDER BY created_at DESC, id DESC")
    return rows


def set_status(db: Database, did: int, **kw) -> None:
    if not kw:
        return
    if "meta" in kw and isinstance(kw["meta"], dict):
        kw["meta"] = jdumps(kw["meta"])
    if "compile_errors" in kw and not isinstance(kw["compile_errors"], (str, type(None))):
        kw["compile_errors"] = jdumps(kw["compile_errors"])
    cols = ", ".join(f"{k}=?" for k in kw)
    db.exec(f"UPDATE hw_documents SET {cols}, updated_at=? WHERE id=?", (*kw.values(), now_iso(), did))


def page_images(paths, doc: dict) -> list[Path]:
    return sorted((doc_dir(paths, doc) / "pages").glob("page-*.*"))


def read_source(paths, doc: dict) -> str:
    p = tex_path(paths, doc)
    return p.read_text() if p.exists() else ""


def write_source(paths, doc: dict, text: str, *, reason: str = "edit") -> Path:
    """Write the .tex, keeping the previous version in history/ (never lose a version)."""
    p = tex_path(paths, doc)
    hist = doc_dir(paths, doc) / "history"
    if p.exists():
        old = p.read_text()
        if old == text:
            return p
        hist.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        (hist / f"{stamp}-{reason}.tex").write_text(old)
        versions = sorted(hist.glob("*.tex"))
        for v in versions[:-HISTORY_KEEP]:
            v.unlink()
    tmp = p.with_suffix(".tex.tmp")
    tmp.write_text(text)
    tmp.replace(p)
    return p


def history(paths, doc: dict) -> list[dict]:
    hist = doc_dir(paths, doc) / "history"
    return [{"name": h.name, "size": h.stat().st_size} for h in sorted(hist.glob("*.tex"), reverse=True)] if hist.exists() else []


def save_recognition(paths, doc: dict, data: dict) -> None:
    (doc_dir(paths, doc) / "recognition.json").write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str))


def load_recognition(paths, doc: dict) -> dict:
    p = doc_dir(paths, doc) / "recognition.json"
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        return {}


def items(db: Database, did: int, status: str | None = None) -> list[dict]:
    sql = "SELECT * FROM hw_items WHERE doc_id=?" + (" AND status=?" if status else "") + " ORDER BY page, id"
    rows = db.q(sql, (did, status) if status else (did,))
    for r in rows:
        r["alternatives"] = jloads(r["alternatives"], [])
        r["meta"] = jloads(r["meta"], {})
        r["bbox"] = jloads(r["bbox"], None) if r["bbox"] else None
    return rows


def refresh_counts(db: Database, did: int) -> None:
    n = db.scalar("SELECT COUNT(*) FROM hw_items WHERE doc_id=? AND status='open'", (did,))
    db.exec("UPDATE hw_documents SET review_open=? WHERE id=?", (n, did))


def delete(db: Database, paths, did: int) -> None:
    doc = get(db, did)
    if not doc:
        return
    d = doc_dir(paths, doc)
    if doc["dir"] and d.exists() and d.is_relative_to(paths.handwritten):
        shutil.rmtree(d)
    db.exec("DELETE FROM hw_documents WHERE id=?", (did,))


def resolve_file(paths, doc: dict, rel: str) -> Path | None:
    """A file inside the document folder (crops, renderings); None for anything outside it."""
    base = doc_dir(paths, doc).resolve()
    p = (base / rel).resolve()
    return p if p.is_relative_to(base) and p.is_file() else None
