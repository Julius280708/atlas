"""Index notes for retrieval: page-aware chunks, concept links, local embeddings."""
from __future__ import annotations

import re

from ..db import Database, jloads
from . import concepts as C
from .retrieval import vec_to_blob

CHUNK_CHARS = 900


def _block_text(b: dict) -> str:
    if b["type"] in ("equation", "align"):
        return "$$" + b.get("latex", "") + "$$"
    if b["type"] == "list":
        return "\n".join("- " + i.strip() for i in b.get("items", []))
    if b["type"] == "table":
        return " | ".join(b.get("header", [])) + "\n" + "\n".join(" | ".join(r) for r in b.get("rows", []))
    if b["type"] == "figure":
        return f"[Diagram: {b.get('caption', '')}]"
    prefix = f"{b['type'].capitalize()}{' (' + b['title'] + ')' if b.get('title') else ''}: " if b["type"] not in ("paragraph", "heading") else ""
    return prefix + b.get("text", "")


def chunk_blocks(blocks: list[dict]) -> list[dict]:
    """Group consecutive blocks into ~900-char chunks that never cross a page or section boundary.
    Definitions/theorems/equations get their own kind so questions can target them."""
    chunks: list[dict] = []
    section = None
    cur: dict | None = None

    def push():
        nonlocal cur
        if cur and cur["text"].strip():
            chunks.append(cur)
        cur = None

    for b in blocks:
        if b["type"] == "heading":
            push()
            section = b["text"]
            continue
        text = _block_text(b)
        kind = {"definition": "definition", "theorem": "theorem", "lemma": "theorem", "corollary": "theorem",
                "proposition": "theorem", "example": "example", "equation": "equation", "align": "equation"}.get(b["type"], "text")
        page = b.get("page")
        origin = b.get("origin", "original")
        standalone = kind in ("definition", "theorem", "example")
        if standalone or cur is None or cur["page"] != page or cur["origin"] != origin or len(cur["text"]) + len(text) > CHUNK_CHARS:
            push()
            cur = {"text": text, "page": page, "section": section, "kind": kind, "origin": origin}
            if standalone:
                push()
        else:
            cur["text"] += "\n\n" + text
            if kind == "equation" and cur["kind"] == "text":
                cur["kind"] = "text"
    push()
    return chunks


async def index_note(db: Database, llm, note_id: int, concept_names: list[str] | None = None) -> dict:
    note = db.one("SELECT * FROM notes WHERE id=?", (note_id,))
    doc = jloads(note["document"], {}) or {}
    blocks = doc.get("blocks", [])
    chunks = chunk_blocks(blocks)
    with db.tx() as c:
        c.execute("UPDATE notes SET vector=NULL WHERE id=?", (note_id,))      # the document vector is recomputed lazily
        c.execute("DELETE FROM chunks WHERE note_id=?", (note_id,))
        for i, ch in enumerate(chunks):
            c.execute("INSERT INTO chunks(note_id, page_no, section, position, text, kind) VALUES(?,?,?,?,?,?)",
                      (note_id, ch["page"], ch["section"], i, ch["text"], ch["kind"] if ch["origin"] == "original" else "ai"))
    embedded = 0
    model = None
    try:
        rows = db.q("SELECT id, text, section FROM chunks WHERE note_id=? ORDER BY position", (note_id,))
        if rows:
            vecs, model = await llm.embed([(r["section"] + ": " if r["section"] else "") + r["text"] for r in rows])
            with db.tx() as c:
                for r, v in zip(rows, vecs):
                    c.execute("UPDATE chunks SET embedding=?, embedding_model=? WHERE id=?", (vec_to_blob(v), model, r["id"]))
            embedded = len(rows)
    except Exception:  # noqa: BLE001 - FTS still works without embeddings
        pass
    # concept links (graph + question targeting)
    names = list(concept_names or doc.get("concepts") or [])
    names += [b["title"] for b in blocks if b["type"] in ("definition", "theorem") and b.get("title")]
    db.exec("DELETE FROM note_concepts WHERE note_id=?", (note_id,))
    linked = []
    from ..textutil import concept_key

    for n in dict.fromkeys(x.strip() for x in names if x and len(x.strip()) > 1):
        from ..notebook.structure import is_concept_name

        if len(concept_key(n)) < 2 or not is_concept_name(n):
            continue                      # formulas and symbols ("L_{10}", "f(a)") are not concepts
        cid = C.upsert(db, n, subject=note["subject"] or doc.get("subject"), programme_id=note["programme_id"])
        db.exec("INSERT OR IGNORE INTO note_concepts(note_id, concept_id) VALUES(?,?)", (note_id, cid))
        linked.append(cid)
    for a, b in zip(linked, linked[1:]):
        C.link(db, a, b, "related", 0.3)
    return {"chunks": len(chunks), "embedded": embedded, "embedding_model": model, "concepts": len(linked)}


def definitions(blocks: list[dict]) -> list[dict]:
    return [b for b in blocks if b["type"] == "definition"]


def equations(blocks: list[dict]) -> list[dict]:
    return [b for b in blocks if b["type"] in ("equation", "align")]


def strip_md(s: str) -> str:
    return re.sub(r"[*_`#>]", "", s)
