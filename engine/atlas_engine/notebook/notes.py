"""Notebook: notes, imports, page processing, structuring, LaTeX and exports."""
from __future__ import annotations

import io
import json
import re
import shutil
import zipfile
from datetime import date
from pathlib import Path

from ..db import Database, jdumps, jloads, now_iso
from ..knowledge.index import index_note
from ..textutil import LANG_NAME, detect_language, slugify
from . import latex as L
from . import recognize as R
from . import structure as S

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
HEIC_EXT = {".heic", ".heif"}


def note_dir(paths, note_id: int) -> Path:
    d = paths.notebook_files / str(note_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# CRUD

def create_typed(db: Database, *, title: str, body: str = "", subject: str | None = None, programme_id: int | None = None,
                 module_id: int | None = None, chapter: str | None = None, tags: list[str] | None = None) -> int:
    ts = now_iso()
    blocks = S.parse(body)
    if not (title or "").strip() or title == "Ohne Titel":
        # no title given: the note's own first line (as written), else a German placeholder
        first = next((ln.strip(" #\t") for ln in (body or "").splitlines() if ln.strip(" #\t")), "")
        title = (first[:70] + "…") if len(first) > 70 else (first or "Ohne Titel")
    nid = db.exec("INSERT INTO notes(title, subject, chapter, programme_id, module_id, origin, status, body, document, language, created_at, updated_at) "
                  "VALUES(?,?,?,?,?,'typed','ready',?,?,?,?,?)",
                  (title, subject, chapter, programme_id, module_id, body,
                   jdumps({"title": title, "subject": subject, "blocks": blocks}), detect_language(body or title), ts, ts))
    db.exec("UPDATE notes SET source_format='typed', recognition_status='none' WHERE id=?", (nid,))
    if tags:
        set_tags(db, nid, tags)
    return nid


def update(db: Database, note_id: int, fields: dict) -> None:
    allowed = {"title", "subject", "chapter", "programme_id", "module_id"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if "body" in fields:
        blocks = S.parse(fields["body"])
        doc = jloads(db.scalar("SELECT document FROM notes WHERE id=?", (note_id,)), {}) or {}
        doc["blocks"] = blocks
        sets["body"] = fields["body"]
        sets["document"] = jdumps(doc)
        sets["latex_status"] = None
    if not sets:
        return
    sets["updated_at"] = now_iso()
    db.exec(f"UPDATE notes SET {', '.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), note_id))
    if "tags" in fields:
        set_tags(db, note_id, fields["tags"])


def set_tags(db: Database, note_id: int, names: list[str]) -> None:
    with db.tx() as c:
        c.execute("DELETE FROM note_tags WHERE note_id=?", (note_id,))
        for n in {x.strip() for x in names if x.strip()}:
            c.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (n,))
            tid = c.execute("SELECT id FROM tags WHERE name=?", (n,)).fetchone()[0]
            c.execute("INSERT OR IGNORE INTO note_tags(note_id, tag_id) VALUES(?,?)", (note_id, tid))


def get(db: Database, note_id: int) -> dict:
    n = db.one("SELECT n.*, p.title AS programme_title, m.title AS module_title FROM notes n "
               "LEFT JOIN programmes p ON p.id=n.programme_id LEFT JOIN modules m ON m.id=n.module_id WHERE n.id=?", (note_id,))
    if not n:
        raise LookupError("note not found")
    n.pop("vector", None)                         # binary; internal to duplicate/relationship checks
    n["document"] = jloads(n["document"], {}) or {}
    n["tags"] = [r["name"] for r in db.q("SELECT t.name FROM note_tags nt JOIN tags t ON t.id=nt.tag_id WHERE nt.note_id=?", (note_id,))]
    n["pages"] = [_page_view(p) for p in db.q("SELECT * FROM note_pages WHERE note_id=? ORDER BY page_no", (note_id,))]
    n["concepts"] = db.q("SELECT c.id, c.name FROM note_concepts nc JOIN concepts c ON c.id=nc.concept_id WHERE nc.note_id=?", (note_id,))
    n["latex_log"] = None if n["latex_status"] == "ok" else n["latex_log"]
    n["validation"] = db.get_setting(f"note.{note_id}.validation")
    return n


def _page_view(p: dict) -> dict:
    p = dict(p)
    p["review_reasons"] = jloads(p["review_reasons"], [])
    p["math_checks"] = jloads(p.get("math_checks"), [])
    ocr = jloads(p.pop("ocr_lines"), None)
    p["ocr_line_count"] = len(ocr.get("lines", [])) if ocr else 0
    return p


def list_notes(db: Database, *, q: str | None = None, subject: str | None = None, programme_id: int | None = None,
               tag: str | None = None, subject_id: int | None = None, unassigned: bool = False, doc_type: str | None = None,
               since: str | None = None, modified_since: str | None = None, favorites: bool = False, genre: str | None = None,
               source_format: str | None = None, order: str = "updated") -> list[dict]:
    where, params = ["coalesce(n.status,'') NOT IN ('merged','version')"], []
    if subject_id:
        # a category includes all its subcategories (any depth), and documents that have it as a further topic
        where.append("n.id IN (SELECT ns.note_id FROM note_subjects ns WHERE ns.state IN ('auto','user') AND ns.subject_id IN "
                     "(WITH RECURSIVE d(id) AS (SELECT ? UNION SELECT s.id FROM subjects s JOIN d ON s.parent_id=d.id) SELECT id FROM d))")
        params += [subject_id]
    if unassigned:
        where.append("NOT EXISTS (SELECT 1 FROM note_subjects ns WHERE ns.note_id=n.id AND ns.state IN ('auto','user'))")
    if doc_type:
        where.append("n.doc_type=?"); params.append(doc_type)
    if genre:
        where.append("n.genre=?"); params.append(genre)
    if source_format:
        where.append("n.source_format=?"); params.append(source_format)
    if favorites:
        where.append("n.favorite=1")
    if since:
        where.append("n.created_at >= ?"); params.append(since)
    if modified_since:
        where.append("n.updated_at >= ?"); params.append(modified_since)
    if q:
        hits = db.q("SELECT rowid FROM notes_fts WHERE notes_fts MATCH ? ORDER BY rank LIMIT 200", (_fts(q),))
        chunk_hits = db.q("SELECT DISTINCT c.note_id AS rowid FROM chunks_fts f JOIN chunks c ON c.id=f.rowid WHERE chunks_fts MATCH ? LIMIT 200", (_fts(q),))
        ids = list(dict.fromkeys([h["rowid"] for h in hits] + [h["rowid"] for h in chunk_hits]))
        if not ids:
            return []
        where.append(f"n.id IN ({','.join('?' * len(ids))})")
        params += ids
    if subject:
        where.append("n.subject=?"); params.append(subject)
    if programme_id:
        where.append("n.programme_id=?"); params.append(programme_id)
    if tag:
        where.append("n.id IN (SELECT nt.note_id FROM note_tags nt JOIN tags t ON t.id=nt.tag_id WHERE t.name=?)"); params.append(tag)
    order_sql = {"created": "n.created_at DESC", "title": "n.title COLLATE NOCASE"}.get(order, "n.updated_at DESC")
    rows = db.q(f"SELECT n.id, n.title, n.subject, n.chapter, n.programme_id, n.module_id, n.origin, n.status, n.language, "
                f"n.latex_status, n.created_at, n.updated_at, substr(replace(n.body, '<!-- page ', ''), 1, 240) AS preview, p.title AS programme_title, n.doc_type, n.duplicate_of, "
                f"n.favorite, n.genre, n.source_format, n.hw_doc_id, n.recognition_status, n.class_confidence, "
                f"(SELECT ns.subject_id FROM note_subjects ns WHERE ns.note_id=n.id AND ns.role='primary' "
                f"AND ns.state IN ('auto','user','suggested') ORDER BY ns.state='suggested' LIMIT 1) AS primary_subject_id, "
                f"(SELECT count(*) FROM note_subjects ns WHERE ns.note_id=n.id AND ns.role='topic' AND ns.state IN ('auto','user')) AS topic_count, "
                f"(SELECT s.name FROM note_subjects ns JOIN subjects s ON s.id=ns.subject_id WHERE ns.note_id=n.id AND ns.role='primary' "
                f"AND ns.state IN ('auto','user')) AS subject_path, "
                f"(SELECT ns.state FROM note_subjects ns WHERE ns.note_id=n.id AND ns.role='primary') AS subject_state, "
                f"(SELECT count(*) FROM note_pages np WHERE np.note_id=n.id) AS page_count, "
                f"(SELECT count(*) FROM note_pages np WHERE np.note_id=n.id AND np.needs_review=1) AS review_count "
                f"FROM notes n LEFT JOIN programmes p ON p.id=n.programme_id WHERE {' AND '.join(where)} ORDER BY {order_sql}", params)
    tags: dict[int, list[str]] = {}
    for t in db.q("SELECT nt.note_id, t.name FROM note_tags nt JOIN tags t ON t.id=nt.tag_id"):
        tags.setdefault(t["note_id"], []).append(t["name"])
    from . import taxonomy as TX
    from . import duplicates as DUP
    reading = DUP.readings(db)
    in_scope = set(TX.descendants(db, subject_id)) if subject_id else set()
    labels: dict[int, list[str]] = {}
    for r in rows:
        if subject_id and r["primary_subject_id"] not in in_scope:
            # V8.1.3: listed here only through a further subject/topic — say which, instead of showing the document
            # under its primary heading ("Physik › Festkörperphysik" inside "Mathematik › Mechanik") without a reason
            a = db.one("SELECT subject_id, role FROM note_subjects WHERE note_id=? AND state IN ('auto','user') AND role != 'primary' "
                       f"AND subject_id IN ({','.join('?' * len(in_scope))}) ORDER BY role", (r["id"], *in_scope))
            r["in_scope_as"] = {"path": TX.path_of(db, a["subject_id"]), "role": a["role"]} if a else None
        r["tags"] = tags.get(r["id"], [])
        r["reading"] = reading.get(r["id"])          # V8.1.3: tells "Test" from "Test" (source, date, number)
        sid = r["primary_subject_id"]
        if sid:
            if sid not in labels:
                labels[sid] = TX.path_of(db, sid)
            r["subject_path_full"] = labels[sid]
        else:
            r["subject_path_full"] = []
        r["preview"] = re.sub(r"^\d+ -->\s*", "", (r["preview"] or "")).replace(" -->", "")
        r["preview"] = plain_preview(r["preview"] or "")
    return rows


def plain_preview(md: str) -> str:
    """Readable one-line preview: no Markdown markers, environment fences or display maths."""
    t = re.sub(r"^:::.*$", " ", md, flags=re.M)
    t = re.sub(r"\$\$.*?\$\$", " … ", t, flags=re.S)
    t = re.sub(r"^#+\s*", "", t, flags=re.M)
    # handwriting output writes German quotes the LaTeX way (,,Elektronengas`` / ,,…'') — before ` is stripped
    t = t.replace(",,", "„").replace("``", "“").replace("''", "“")
    t = re.sub(r"[*_`>]|<!--.*?-->", "", t)
    t = re.sub(r"\[\?alt:.*?\?\]", "", t, flags=re.S)
    return re.sub(r"\s+", " ", t).strip()[:200]


def _fts(q: str) -> str:
    words = re.findall(r"[\wäöüß]{2,}", q.lower())
    return " ".join(f'"{w}"*' for w in words) or '""'


def search_passages(db: Database, q: str, limit: int = 20) -> list[dict]:
    rows = db.q("SELECT c.id, c.note_id, c.page_no, c.section, snippet(chunks_fts, 0, '«', '»', '…', 18) AS snippet, n.title "
                "FROM chunks_fts f JOIN chunks c ON c.id=f.rowid JOIN notes n ON n.id=c.note_id WHERE chunks_fts MATCH ? "
                "ORDER BY bm25(chunks_fts) LIMIT ?", (_fts(q), limit))
    return rows


# ---------------------------------------------------------------------------
# Imports

def create_import(db: Database, paths, files: list[Path], *, title: str | None = None, subject: str | None = None,
                  programme_id: int | None = None, module_id: int | None = None) -> int:
    ts = now_iso()
    nid = db.exec("INSERT INTO notes(title, subject, programme_id, module_id, origin, status, created_at, updated_at) "
                  "VALUES(?,?,?,?,'import','processing',?,?)",
                  (title or files[0].stem, subject, programme_id, module_id, ts, ts))
    try:
        return _import_pages(db, paths, nid, files)
    except Exception as e:
        # a broken or unsupported file leaves nothing behind (no note stuck in "processing")
        db.exec("DELETE FROM notes WHERE id=?", (nid,))
        shutil.rmtree(paths.notebook_files / str(nid), ignore_errors=True)
        if isinstance(e, ValueError):
            raise
        raise ValueError(f"Die Datei ließ sich nicht lesen (beschädigt oder kein gültiges PDF/Bild): {type(e).__name__}") from e


def _import_pages(db: Database, paths, nid: int, files: list[Path]) -> int:
    d = note_dir(paths, nid)
    (d / "originals").mkdir(exist_ok=True)
    (d / "pages").mkdir(exist_ok=True)
    page_no = 0
    import pymupdf as fitz

    for f in files:
        ext = f.suffix.lower()
        orig = d / "originals" / f.name
        shutil.copy2(f, orig)
        if ext == ".pdf":
            with fitz.open(orig) as doc:
                body = _body_size(doc)
                for i, pg in enumerate(doc):
                    page_no += 1
                    text = _page_text(pg, body)
                    img = d / "pages" / f"page-{page_no:03d}.png"
                    kind = "pdf_text" if len(text) > 200 and not _mostly_images(pg) else "pdf_scan"
                    # scans need resolution for recognition; text pages only need a readable preview
                    pix = pg.get_pixmap(dpi=200 if kind == "pdf_scan" else 96)
                    pix.save(img)
                    db.exec("INSERT INTO note_pages(note_id, page_no, source_file, image_path, kind, text_layer) VALUES(?,?,?,?,?,?)",
                            (nid, page_no, f.name, str(img), kind, text if kind == "pdf_text" else None))
        elif ext in IMAGE_EXT or ext in HEIC_EXT:
            page_no += 1
            img = d / "pages" / f"page-{page_no:03d}.png"
            src = orig
            if ext in HEIC_EXT:
                src = R.convert_heic(orig, d / "pages" / f"conv-{page_no:03d}.png")
            R.preprocess(src, img)
            db.exec("INSERT INTO note_pages(note_id, page_no, source_file, image_path, kind) VALUES(?,?,?,?,?)",
                    (nid, page_no, f.name, str(img), "image"))
        elif ext in (".md", ".markdown", ".txt", ".text"):
            raise ValueError("Markdown- und Textdateien werden mit import_text übernommen")
        else:
            raise ValueError(f"Nicht unterstützter Dateityp: {f.name}")
    if page_no == 0:
        raise ValueError("In den importierten Dateien wurden keine Seiten gefunden.")
    exts = {f.suffix.lower() for f in files}
    db.exec("UPDATE notes SET source_format=?, source_path=?, recognition_status='processing' WHERE id=?",
            ("pdf" if ".pdf" in exts else "image", json.dumps([f.name for f in files]), nid))
    return nid


def import_text(db: Database, paths, f: Path, *, subject: str | None = None, programme_id: int | None = None) -> int:
    """A Markdown or text file becomes a typed note with its original Markdown kept unchanged (body) and a copy of the
    file in the note's folder. The file itself is not modified."""
    raw = f.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    first = next((ln.strip("# \t") for ln in text.splitlines() if ln.strip("# \t")), "")
    title = first[:80] if text.lstrip().startswith("#") and first else f.stem
    nid = create_typed(db, title=title, body=text, subject=subject, programme_id=programme_id)
    d = note_dir(paths, nid) / "originals"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy2(f, d / f.name)
    db.exec("UPDATE notes SET source_format=?, source_path=?, recognition_status='none', doc_type='markdown' WHERE id=?",
            ("markdown" if f.suffix.lower() in (".md", ".markdown") else "text", json.dumps([f.name]), nid))
    return nid


def _mostly_images(page) -> bool:
    try:
        imgs = page.get_images()
        return bool(imgs) and len(page.get_text().strip()) < 400
    except Exception:  # noqa: BLE001
        return False


async def process(db: Database, llm, note_id: int, progress) -> dict:
    """Recognise every page, structure the document, index it, and build validated LaTeX."""
    note = db.one("SELECT * FROM notes WHERE id=?", (note_id,))
    pages = db.q("SELECT * FROM note_pages WHERE note_id=? ORDER BY page_no", (note_id,))
    lang_hint = ""
    for i, p in enumerate(pages):
        progress(0.05 + 0.65 * i / len(pages), f"Seite {p['page_no']} von {len(pages)} wird gelesen", step=i, steps=len(pages))
        if p["corrected"]:
            continue
        if p["kind"] == "pdf_text":
            text = _pdf_text_to_md(p["text_layer"])
            db.exec("UPDATE note_pages SET transcription=?, transcription_source='pdf_text', ocr_confidence=0.98, needs_review=0, review_reasons='[]' WHERE id=?",
                    (text, p["id"]))
            continue
        res = await R.recognize_image(llm, Path(p["image_path"]), lang_hint)
        if not lang_hint and res["transcription"]:
            lang_hint = LANG_NAME.get(detect_language(res["transcription"]), "")
        db.exec("UPDATE note_pages SET transcription=?, transcription_source=?, ocr_lines=?, ocr_confidence=?, needs_review=?, "
                "review_reasons=?, math_checks=? WHERE id=?",
                (res["transcription"], res["source"], jdumps(res["ocr"]) if res["ocr"] else None, res["confidence"],
                 1 if res["needs_review"] else 0, jdumps(res["reasons"]), jdumps(res.get("math_checks") or []), p["id"]))
    progress(0.72, "Das Dokument wird strukturiert")
    result = await restructure(db, llm, note_id)
    progress(0.82, "Wird für Suche und Fragen indiziert")
    await index_note(db, llm, note_id, result.get("concepts"))
    progress(0.88, "LaTeX wird erzeugt und kompiliert")
    await build_latex(db, llm, note_id)
    review = db.scalar("SELECT count(*) FROM note_pages WHERE note_id=? AND needs_review=1", (note_id,))
    db.exec("UPDATE notes SET status=?, updated_at=?, recognition_status=? WHERE id=?",
            ("needs_review" if review else "ready", now_iso(), "partial" if review else "complete", note_id))
    return {"note_id": note_id, "pages": len(pages), "needs_review": review}


def _body_size(doc) -> float | None:
    """Median font size of the document's text, weighted by length (the body text size)."""
    try:
        sz = sorted(sp["size"] for pg in list(doc)[:12] for b in pg.get_text("dict").get("blocks", [])
                    for ln in b.get("lines", []) for sp in ln.get("spans", []) if sp.get("text", "").strip()
                    for _ in range(max(1, len(sp["text"]) // 20)))
        return sz[len(sz) // 2] if sz else None
    except Exception:  # noqa: BLE001
        return None


def _page_text(pg, body: float | None = None) -> str:
    """Text layer of a PDF page; lines set clearly larger or bolder than the body text are marked as headings
    ("# …") so the document keeps its own title and sections (plain get_text() lost them: a typed PDF became one
    paragraph titled after its file name)."""
    try:
        d = pg.get_text("dict")
        lines = []
        for b in d.get("blocks", []):
            for ln in b.get("lines", []):
                spans = [sp for sp in ln.get("spans", []) if sp.get("text", "").strip()]
                if spans and abs(ln.get("dir", (1, 0))[0]) < 0.9:
                    continue                          # rotated margin text (e.g. the arXiv identifier)
                if spans:
                    lines.append(("".join(sp["text"] for sp in ln["spans"]).strip(),
                                  max(sp["size"] for sp in spans), all(sp.get("flags", 0) & 16 for sp in spans), b.get("number")))
        if not lines:
            return pg.get_text().strip()
        if not body:
            sizes = sorted(sz for t, sz, _, _ in lines for _ in range(max(1, len(t) // 20)))
            body = sizes[len(sizes) // 2]
        out, prev_block = [], None
        for t, sz, bold, blk in lines:
            if prev_block is not None and blk != prev_block:
                out.append("")                       # block boundary = paragraph boundary
            # larger AND bold, or much larger: a 12-pt licence notice above a 10-pt paper is not a heading
            heading = (sz >= body * 1.4 or (sz >= body * 1.15 and bold)) and len(t) <= 120 and not t.endswith((".", ",", ";"))
            prev_h = out[-2] if len(out) > 1 and out[-1] == "" else (out[-1] if out else "")
            if heading and prev_h.startswith("# ") and blk == prev_block and not re.fullmatch(r"# (\d+(\.\d+)*\.?|[IVX]+\.)", prev_h):
                # a heading set over two lines ("… Das lineare Regres-" / "sionsmodell") is one heading
                if out[-1] == "":
                    out.pop()
                joined = out[-1][:-1] + t if out[-1].endswith("-") and t[:1].islower() else out[-1] + " " + t
                out[-1] = joined
                out.append("")
                prev_block = blk
                continue
            if heading and out and re.fullmatch(r"# (\d+(\.\d+)*\.?|[IVX]+\.)", prev_h):
                # "1" and "Introduction" are separate lines in the PDF: one heading "1 Introduction"
                if out[-1] == "":
                    out.pop()
                out[-1] = out[-1] + " " + t
            else:
                out.append(("# " if heading else "") + t)
            if heading:
                out.append("")
            prev_block = blk
        return "\n".join(out).strip()
    except Exception:  # noqa: BLE001 — fall back to the plain text layer
        return pg.get_text().strip()


def _pdf_text_to_md(text: str) -> str:
    # undo hyphenation at line ends ("Hil-\nbertraum" → "Hilbertraum"; "Deutsch-\nFranzösisch" keeps its hyphen)
    text = re.sub(r"(\w)-\n(?=[a-zäöüß])", r"\1", text)
    text = re.sub(r"(\w)-\n(?=[A-ZÄÖÜ])", r"\1-", text)
    # keep paragraphs and headings; join hard-wrapped lines
    paras = re.split(r"\n\s*\n", text)
    out = []
    for p in paras:
        p = p.strip()
        if not p:
            continue
        lines = p.split("\n")
        heads = [ln for ln in lines if ln.startswith("# ")]
        rest = "\n".join(ln for ln in lines if not ln.startswith("# "))
        out += heads
        if rest.strip():
            out.append(re.sub(r"(?<![.:;!?])\n(?=\S)", " ", rest.strip()))
    return "\n\n".join(out)


def combined_markdown(db: Database, note_id: int) -> str:
    pages = db.q("SELECT page_no, coalesce(corrected, transcription, '') AS t FROM note_pages WHERE note_id=? ORDER BY page_no", (note_id,))
    return "\n\n".join(f"<!-- page {p['page_no']} -->\n{p['t']}" for p in pages)


async def restructure(db: Database, llm, note_id: int) -> dict:
    note = db.one("SELECT * FROM notes WHERE id=?", (note_id,))
    source = combined_markdown(db, note_id) if note["origin"] == "import" else note["body"]
    blocks = S.parse(source)
    # keep blocks previously added as AI clarifications / verified corrections
    old = jloads(note["document"], {}) or {}
    extra = [b for b in old.get("blocks", []) if b.get("origin") in ("ai", "verified")]
    meta = {"title": note["title"], "subject": note["subject"], "concepts": []}
    try:
        meta = await S.classify(llm, blocks, note["title"] if note["origin"] == "typed" else "")
    except Exception as e:  # noqa: BLE001 - classification is a refinement only
        import logging
        logging.getLogger("atlas").warning("note %s classification failed: %s", note_id, e)
    first_heading = next((b["text"] for b in blocks if b["type"] == "heading"), None)
    if note["origin"] == "import" and first_heading:
        # the document's own first heading is its title (verbatim, in its own language — the model once turned
        # "Analysis I – Vorlesung 5: Folgen und Grenzwerte" into an English title)
        meta["title"] = first_heading
    cov = S.coverage(source, blocks)
    blocks = _merge_extras(blocks, extra)
    doc = {"title": meta.get("title") or note["title"], "subject": note["subject"] or meta.get("subject"),
           "language": meta.get("language") if meta.get("language") in ("de", "en") else detect_language(source),
           "concepts": meta.get("concepts", []), "blocks": blocks, "coverage": round(cov, 3)}
    title = note["title"]
    first_file = db.scalar("SELECT source_file FROM note_pages WHERE note_id=? ORDER BY page_no LIMIT 1", (note_id,))
    auto_title = first_file and title == Path(first_file).stem
    if note["origin"] == "import" and doc.get("title") and (not title or auto_title or re.match(r"^(IMG|Scan|scan|image|Foto|photo|page)[-_ ]?\d*", title)):
        title = doc["title"]
    db.exec("UPDATE notes SET body=?, document=?, title=?, subject=coalesce(subject, ?), language=?, updated_at=? WHERE id=?",
            (S.to_markdown(blocks), jdumps(doc), title or doc["title"], doc["subject"], doc["language"], now_iso(), note_id))
    return doc


def _merge_extras(blocks: list[dict], extra: list[dict]) -> list[dict]:
    """Re-insert AI/verified blocks after the original block they were attached to."""
    if not extra:
        return blocks
    out = list(blocks)
    for e in extra:
        anchor = e.get("after_text")
        pos = next((i + 1 for i, b in enumerate(out) if anchor and (b.get("text") or b.get("latex") or "")[:80] == anchor), len(out))
        out.insert(pos, e)
    return out


_build_locks: dict[int, "asyncio.Lock"] = {}


async def build_latex(db: Database, llm, note_id: int, author: str = "") -> dict:
    """One build per note at a time (two rebuilds must not interleave their writes)."""
    import asyncio

    lock = _build_locks.setdefault(note_id, asyncio.Lock())
    async with lock:
        return await _build_latex(db, llm, note_id, author)


async def _build_latex(db: Database, llm, note_id: int, author: str = "") -> dict:
    note = db.one("SELECT * FROM notes WHERE id=?", (note_id,))
    doc = jloads(note["document"], {}) or {"blocks": S.parse(note["body"] or "")}
    lang = doc.get("language") or note["language"] or "en"
    figures, assets = _figures(db, note_id, doc)
    bib = _bibliography(doc)
    res = await L.build_validated(llm, {**doc, "title": note["title"]}, lang=lang if lang in ("de", "en") else "en",
                                  author=author, figures=figures, assets=assets, bibliography=bib)
    status = "ok" if res["ok"] else ("unavailable" if res["ok"] is None else "error")
    db.exec("UPDATE notes SET latex=?, latex_status=?, latex_log=? WHERE id=?", (res["tex"], status, res["log"][-4000:], note_id))
    if res.get("pdf"):
        # atomic replace: an interrupted export never leaves a truncated PDF behind
        target = note_dir(db.paths, note_id) / "document.pdf"
        tmp = target.with_suffix(".pdf.tmp")
        tmp.write_bytes(res["pdf"])
        tmp.replace(target)
    db.set_setting(f"note.{note_id}.validation", {"ok": res["ok"], "repairs": res["repairs"], "warnings": res.get("warnings", 0),
                                                  "compiler": "latexmk/pdflatex", "at": now_iso()})
    if res["repairs"]:
        # keep repaired maths in the document so the notebook view matches the LaTeX
        doc["blocks"] = res["doc"]["blocks"]
        db.exec("UPDATE notes SET document=? WHERE id=?", (jdumps(doc), note_id))
    return {"ok": res["ok"], "status": status, "repairs": res["repairs"]}


def _figures(db: Database, note_id: int, doc: dict) -> tuple[dict[int, str], dict[str, Path]]:
    """Diagrams in handwritten notes are included as the original page image."""
    pages_with_fig = {b.get("page") for b in doc.get("blocks", []) if b["type"] == "figure" and b.get("page")}
    figures, assets = {}, {}
    for p in db.q("SELECT page_no, image_path FROM note_pages WHERE note_id=?", (note_id,)):
        if p["page_no"] in pages_with_fig and p["image_path"] and Path(p["image_path"]).exists():
            rel = f"figures/page-{p['page_no']}.png"
            figures[p["page_no"]] = rel
            assets[rel] = Path(p["image_path"])
    return figures, assets


def _bibliography(doc: dict) -> list[dict]:
    refs, seen = [], {}
    for b in doc.get("blocks", []):
        src = b.get("source_ref")
        if b.get("origin") == "verified" and src and src.get("url"):
            key = seen.get(src["url"])
            if not key:
                key = f"ref{len(seen) + 1}"
                seen[src["url"]] = key
                refs.append({"key": key, "title": src.get("title", ""), "url": src["url"], "accessed": (src.get("accessed") or now_iso())[:10]})
            b["cite"] = key
    return refs


def correct_page(db: Database, page_id: int, text: str) -> None:
    db.exec("UPDATE note_pages SET corrected=?, transcription_source='user', needs_review=0, review_reasons='[]' WHERE id=?", (text, page_id))


REVIEW_STATES = ("uncertain", "needs_correction")


def confirm_equation(db: Database, page_id: int, idx: int, latex: str) -> dict:
    """The learner confirms (or corrects) one handwritten equation after comparing it with the original crop.
    This is the only way an equation becomes 'confirmed' — machine agreement never does."""
    from .recognize import math_segments, tex_distance

    p = db.one("SELECT * FROM note_pages WHERE id=?", (page_id,))
    if not p:
        raise LookupError("page not found")
    checks = jloads(p.get("math_checks"), [])
    if not (0 <= idx < len(checks)):
        raise LookupError("equation not found")
    latex = latex.strip().strip("$").strip()
    if not latex:
        raise ValueError("empty LaTeX")
    c = checks[idx]
    text = p["corrected"] or p["transcription"] or ""
    cands = [x for x in (c.get("user_latex"), c.get("chosen"), c.get("page_reading")) if x]
    segs = math_segments(text)
    best, bd = None, 9.0
    for a, b, tex in segs:
        d = min(tex_distance(tex, x) for x in cands) if cands else 9.0
        if d < bd:
            best, bd = (a, b), d
    if best is not None and bd <= 0.6:
        a, b = best
        rest = re.sub(r"^(\s*\n\[\?alt: .*?\?\])+", "", text[b:], flags=re.S)
        text = text[:a] + f"$$ {latex} $$" + rest
    else:
        text = text.rstrip() + f"\n\n$$ {latex} $$\n"          # equation not found in the text: append, never drop it
    c.update(user_latex=latex, status="confirmed", confirmed_at=now_iso(),
             machine_status=c.get("machine_status") or c.get("status"))
    remaining = [x for x in checks if x.get("status") in REVIEW_STATES]
    reasons = ([f"{len(remaining)} of {len(checks)} equations still need your check."] if remaining else [])
    db.exec("UPDATE note_pages SET corrected=?, transcription_source='user', math_checks=?, needs_review=?, review_reasons=? "
            "WHERE id=?", (text, jdumps(checks), 1 if remaining else 0, jdumps(reasons), page_id))
    return {"remaining": len(remaining), "text": text}


# ---------------------------------------------------------------------------
# AI clarifications and verified corrections (opt-in, always labelled)

CLARIFY_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "maxItems": 6, "items": {"type": "object", "properties": {
        "after": {"type": "integer"}, "text": {"type": "string"}}, "required": ["after", "text"]}}},
    "required": ["items"],
}


async def add_clarifications(db: Database, llm, note_id: int) -> dict:
    note = db.one("SELECT * FROM notes WHERE id=?", (note_id,))
    doc = jloads(note["document"], {}) or {}
    blocks = doc.get("blocks", [])
    originals = [(i, b) for i, b in enumerate(blocks) if b.get("origin", "original") == "original"]
    listing = "\n".join(f"{i}. [{b['type']}] {S._block_md(b)[:400]}" for i, b in originals[:50])
    lang = LANG_NAME.get(doc.get("language") or "en", "English")
    out = await llm.chat_json("document", [
        {"role": "system", "content": "You add short clarifications to a student's notes where a step is skipped, a term is "
         "used without definition, or an equation needs one line of explanation. Never repeat what is already written; "
         "never contradict the notes silently (if something looks wrong, say so explicitly). Use Markdown with $LaTeX$. "
         f"Write in {lang}. Each clarification: 1–3 sentences, attached after block number 'after'."},
        {"role": "user", "content": listing},
    ], CLARIFY_SCHEMA)
    added = 0
    for it in sorted(out.get("items", []), key=lambda x: -x["after"]):
        if 0 <= it["after"] < len(blocks) and it["text"].strip():
            anchor = blocks[it["after"]]
            blocks.insert(it["after"] + 1, {"type": "paragraph", "text": it["text"].strip(), "origin": "ai",
                                            "page": anchor.get("page"), "after_text": (anchor.get("text") or anchor.get("latex") or "")[:80]})
            added += 1
    doc["blocks"] = blocks
    db.exec("UPDATE notes SET document=?, body=?, latex_status=NULL, updated_at=? WHERE id=?",
            (jdumps(doc), S.to_markdown(blocks), now_iso(), note_id))
    await build_latex(db, llm, note_id)
    return {"added": added}


VERIFY_SCHEMA = {
    "type": "object",
    "properties": {"issues": {"type": "array", "maxItems": 8, "items": {"type": "object", "properties": {
        "block": {"type": "integer"}, "problem": {"type": "string"}, "correction": {"type": "string"},
        "source": {"type": "integer"}}, "required": ["block", "problem", "correction", "source"]}}},
    "required": ["issues"],
}


async def verify_against_sources(db: Database, llm, note_id: int) -> dict:
    """Check the notes' definitions and statements against Wikipedia and add cited corrections (never overwriting)."""
    from ..research import wikipedia

    note = db.one("SELECT * FROM notes WHERE id=?", (note_id,))
    doc = jloads(note["document"], {}) or {}
    blocks = doc.get("blocks", [])
    lang = doc.get("language") or "en"
    terms = [b.get("title") for b in blocks if b["type"] in ("definition", "theorem") and b.get("title")]
    terms += doc.get("concepts", [])
    refs = []
    for t in list(dict.fromkeys(terms))[:6]:
        page = await wikipedia.resolve(t, lang, fallback_query=t) or (await wikipedia.resolve(t, "en", fallback_query=t) if lang != "en" else None)
        if page and page.get("extract") and page["url"] not in {r["url"] for r in refs}:
            refs.append(page)
    if not refs:
        return {"checked": 0, "issues": 0, "note": "No reference articles found (offline or unknown terms)."}
    listing = "\n".join(f"{i}. [{b['type']}] {S._block_md(b)[:400]}" for i, b in enumerate(blocks) if b.get("origin", "original") == "original")
    ref_text = "\n\n".join(f"[{i}] {r['title']}: {r['extract'][:1200]}" for i, r in enumerate(refs))
    out = await llm.chat_json("evaluator", [
        {"role": "system", "content": "Compare a student's notes with reference extracts. Report only clear factual errors "
         "in the notes that the references contradict (not omissions, not style). 'source' is the reference index that "
         f"supports the correction. Write in {LANG_NAME.get(lang, 'English')}, using $LaTeX$ for maths."},
        {"role": "user", "content": f"Notes:\n{listing}\n\nReferences:\n{ref_text}"},
    ], VERIFY_SCHEMA)
    added = 0
    for it in sorted(out.get("issues", []), key=lambda x: -x["block"]):
        if not (0 <= it["block"] < len(blocks)) or not (0 <= it["source"] < len(refs)):
            continue
        ref = refs[it["source"]]
        anchor = blocks[it["block"]]
        blocks.insert(it["block"] + 1, {
            "type": "paragraph", "text": f"{it['problem']} — {it['correction']}", "origin": "verified", "page": anchor.get("page"),
            "source": f"({ref['title']})", "source_ref": {"title": f"Wikipedia: {ref['title']}", "url": ref["url"], "accessed": ref.get("accessed_at")},
            "after_text": (anchor.get("text") or anchor.get("latex") or "")[:80]})
        added += 1
    doc["blocks"] = blocks
    doc["verified_at"] = now_iso()
    doc["verification_sources"] = [{"title": r["title"], "url": r["url"]} for r in refs]
    db.exec("UPDATE notes SET document=?, body=?, latex_status=NULL, updated_at=? WHERE id=?",
            (jdumps(doc), S.to_markdown(blocks), now_iso(), note_id))
    await build_latex(db, llm, note_id)
    return {"checked": len(refs), "issues": added}


# ---------------------------------------------------------------------------
# Exports

def export_zip(db: Database, note_id: int) -> tuple[bytes, str]:
    note = db.one("SELECT * FROM notes WHERE id=?", (note_id,))
    doc = jloads(note["document"], {}) or {}
    _, assets = _figures(db, note_id, doc)
    slug = slugify(note["title"])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{slug}/main.tex", note["latex"] or "")
        for rel, src in assets.items():
            z.write(src, f"{slug}/{rel}")
        z.writestr(f"{slug}/README.txt",
                   f"{note['title']}\nGenerated by ATLAS on {date.today().isoformat()}.\n\nCompile with: latexmk -pdf main.tex\n"
                   "Overleaf: New Project → Upload Project → choose this ZIP file.\n")
    return buf.getvalue(), f"{slug}.zip"


def overleaf_html(db: Database, note_id: int) -> str:
    """A local page that posts the LaTeX to Overleaf's documented 'open in Overleaf' endpoint when the user opens it."""
    import html as htmllib

    note = db.one("SELECT title, latex FROM notes WHERE id=?", (note_id,))
    tex = htmllib.escape(note["latex"] or "", quote=True)
    title = htmllib.escape(note["title"] or "ATLAS notes")
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Open in Overleaf</title></head>
<body style="font:14px -apple-system,sans-serif;padding:40px;color:#333">
<p>Sending <b>{title}</b> to Overleaf… If nothing happens, press the button.</p>
<form id="f" action="https://www.overleaf.com/docs" method="post" target="_self">
<input type="hidden" name="snip_name" value="{title}">
<input type="hidden" name="engine" value="pdflatex">
<textarea name="snip" style="display:none">{tex}</textarea>
<button type="submit">Open in Overleaf</button></form>
<script>document.getElementById('f').submit();</script></body></html>"""
