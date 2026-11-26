"""V8: one search across the whole Notizbuch — titles, typed text, PDF text, handwriting recognition results, formulas,
subject/topic names and concepts; hybrid full-text + local embeddings; results grouped per document with subject path,
the matching topic, a short excerpt and the page.

Query understanding is local and deterministic: question phrasing ("Wo habe ich über … geschrieben?", "Find my notes
about …") is removed, words naming a document kind ("Übungen", "Formel", "Zusammenfassung", "exercises", "explain")
become a genre preference, and words naming a category select its documents."""
from __future__ import annotations

import re

import numpy as np

from ..db import Database, jloads
from ..knowledge.retrieval import blob_to_vec, fts_query
from . import taxonomy as T

GENRE_WORDS = {
    "exercises": r"übung(en|saufgaben)?|aufgabe(n)?|exercise[s]?|problem[s]?|practice|übungsblatt",
    "solution": r"lösung(en)?|solution[s]?|lösungsweg|worked",
    "formulas": r"formel(n|sammlung)?|formula[s]?|equation[s]?",
    "summary": r"zusammenfassung(en)?|summary|summaries|überblick|overview",
    "explanation": r"erklär\w*|explain\w*|explanation[s]?|verstehen|understand",
}
FLUFF = re.compile(r"^(wo|where|welche|which|was|what|find|finde|zeig|zeige|show|search|suche)\b.*?\b("
                   r"über|about|zu|zum|zur|for|on|of|von|that|die|der|das)\b\s+", re.I)
STOP_TAIL = re.compile(r"\b(welche[nrs]?|which|wo|where|was|what|gibt es|is there|geschrieben|notiert|written|wrote|erklärt|explained|habe ich|did i|i wrote|meine notizen|my notes|notes|"
                       r"notizen|dokumente|documents|alle|all|mir|me|show|zeige?)\b", re.I)


def understand(q: str) -> dict:
    raw = q.strip().rstrip("?!. ")
    genres = [g for g, pat in GENRE_WORDS.items() if re.search(r"\b(" + pat + r")\b", raw, re.I)]
    core = FLUFF.sub("", raw)
    core = STOP_TAIL.sub(" ", core)
    for g in genres:
        if g != "explanation":
            core = re.sub(r"\b(" + GENRE_WORDS[g] + r")\b", " ", core, flags=re.I)
    core = re.sub(r"\b(about|über|zu|zum|zur|von|for|on|the|die|der|das|den|dem|ein|eine|einen|how|wie)\b", " ", core, flags=re.I)
    core = re.sub(r"\s+", " ", core).strip() or raw
    return {"query": raw, "core": core, "genres": genres}


def _fts_stems(text: str) -> str:
    stop = {"und", "oder", "the", "and", "der", "die", "das", "mit", "von", "for", "with"}
    out = []
    for w in re.findall(r"[\wäöüß]{3,}", text.lower()):
        if w in stop:
            continue
        st = w
        for suf in ("ungen", "en", "er", "es", "e", "n", "s"):
            if len(w) - len(suf) >= 5 and w.endswith(suf):
                st = w[: -len(suf)] if suf != "ungen" else w[:-2]
                break
        out.append(f'"{st}"*' if len(st) >= 4 else f'"{w}"')
    return " OR ".join(dict.fromkeys(out[:12]))


def _excerpt(text: str, terms: list[str], n: int = 220) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    low = t.lower()
    pos = min([low.find(w) for w in terms if w and low.find(w) >= 0] or [0])
    start = max(0, pos - 60)
    return ("…" if start else "") + t[start:start + n] + ("…" if start + n < len(t) else "")


async def search(db: Database, llm, q: str, *, limit: int = 30, genre: str | None = None, subject_id: int | None = None,
                 doc_type: str | None = None) -> dict:
    u = understand(q)
    core = u["core"]
    terms = [w.lower() for w in re.findall(r"[\wäöüß]{3,}", core)]
    scores: dict[int, float] = {}
    best: dict[int, dict] = {}
    whys: dict[int, set] = {}

    def add(nid: int, s: float, passage: dict | None = None, why: str | None = None):
        scores[nid] = scores.get(nid, 0) + s
        if passage and (nid not in best or s > best[nid]["_s"]):
            best[nid] = {**passage, "_s": s}
        if why:
            whys.setdefault(nid, set()).add(why)

    # 1. passages (chunks): full text (word forms: "Ableitungen" also finds "Ableitung") + embeddings, rank fusion
    fq = _fts_stems(core) or fts_query(core)
    if fq:
        for i, r in enumerate(db.q("SELECT c.id, c.note_id, c.page_no, c.section, c.text FROM chunks_fts f JOIN chunks c ON c.id=f.rowid "
                                   "WHERE chunks_fts MATCH ? AND c.note_id IS NOT NULL ORDER BY bm25(chunks_fts) LIMIT 60", (fq,))):
            add(r["note_id"], 1 / (20 + i), r, "Text")
    # formulas: LaTeX commands / symbols in the query match literally inside chunk text
    if re.search(r"[\\^_=]", q):
        needle = re.sub(r"\s+", "", q)
        for r in db.q("SELECT id, note_id, page_no, section, text FROM chunks WHERE note_id IS NOT NULL AND replace(text,' ','') LIKE ?",
                      (f"%{needle}%",)):
            add(r["note_id"], 0.08, r, "Formel")
    try:
        vecs, model = await llm.embed([core])
        qv = np.asarray(vecs[0], dtype=np.float32)
        qv /= np.linalg.norm(qv) + 1e-9
        rows = db.q("SELECT id, note_id, page_no, section, text, embedding FROM chunks WHERE embedding IS NOT NULL AND note_id IS NOT NULL "
                    "AND embedding_model=?", (model,))
        if rows:
            m = np.stack([blob_to_vec(r["embedding"]) for r in rows])
            sims = m @ qv / (np.linalg.norm(m, axis=1) + 1e-9)
            order = np.argsort(-sims)[:60]
            floor = max(0.35, float(sims[order[0]]) - 0.15) if len(order) else 1.0   # weak matches relative to the best
            for i, idx in enumerate(order):
                if sims[idx] < floor:
                    break
                if len((rows[int(idx)]["text"] or "").strip()) < 40:
                    continue                           # a one-word fragment ("Nenner") carries no meaning
                add(rows[int(idx)]["note_id"], 1 / (20 + i), rows[int(idx)], "Bedeutung")
    except Exception:  # noqa: BLE001 - no embedding model: full text only
        pass
    # 2. titles
    for r in db.q("SELECT rowid FROM notes_fts WHERE notes_fts MATCH ? LIMIT 50", (fq,)) if fq else []:
        add(r["rowid"], 0.02)
    for r in db.q("SELECT id, title FROM notes"):
        tl = (r["title"] or "").lower()
        if terms and all(t in tl for t in terms):
            add(r["id"], 0.08, None, "Titel")
    # 3. categories and concepts named in the query
    for s in db.q("SELECT id, name FROM subjects"):
        k = T.key(s["name"])
        if k and len(k) >= 4 and (k in T.key(core) or any(v in T.key(core).split() for v in T.variants(s["name"]) if len(v) >= 5)):
            ids = T.descendants(db, s["id"])
            marks = ",".join("?" * len(ids))
            for r in db.q(f"SELECT DISTINCT note_id FROM note_subjects WHERE subject_id IN ({marks}) AND state IN ('auto','user')", ids):
                add(r["note_id"], 0.06, None, f"Thema: {s['name']}")
    for c in db.q("SELECT c.id, c.name, nc.note_id, nc.evidence FROM concepts c JOIN note_concepts nc ON nc.concept_id=c.id"):
        ck = T.key(c["name"])
        if ck and len(ck) >= 4 and ck in T.key(core):
            add(c["note_id"], 0.05, {"text": c["evidence"] or c["name"], "page_no": None, "section": None} if c["evidence"] else None,
                f"Konzept: {c['name']}")
    if not scores:
        return {"understood": u, "results": []}
    # 4. filters and the genre preference
    meta = {r["id"]: r for r in db.q(
        f"SELECT id, title, doc_type, genre, status, source_format, hw_doc_id FROM notes WHERE id IN ({','.join('?' * len(scores))})",
        list(scores))}
    want = set(u["genres"]) | ({genre} if genre else set())
    allowed = None
    if subject_id:
        ids = T.descendants(db, subject_id)
        allowed = {r["note_id"] for r in db.q(f"SELECT note_id FROM note_subjects WHERE subject_id IN ({','.join('?' * len(ids))})", ids)}
    out = []
    for nid, s in scores.items():
        m = meta.get(nid)
        if not m or m["status"] == "merged" or (allowed is not None and nid not in allowed) or (doc_type and m["doc_type"] != doc_type):
            continue
        if want:
            if m["genre"] in want:
                s *= 2.0
            elif genre:
                continue
        p = best.get(nid, {})
        prim = db.one("SELECT subject_id FROM note_subjects WHERE note_id=? AND role='primary' AND state IN ('auto','user','suggested') "
                      "ORDER BY state='suggested'", (nid,))
        page = p.get("page_no")
        topic = None
        if page:
            t = db.q("SELECT subject_id, pages FROM note_subjects WHERE note_id=? AND role='topic'", (nid,))
            topic = next((T.label(db, x["subject_id"]) for x in t if page in (jloads(x["pages"], []) or [])), None)
        out.append({"note_id": nid, "title": m["title"], "doc_type": m["doc_type"], "genre": m["genre"],
                    "subject": T.label(db, prim["subject_id"]) if prim else None, "topic": topic,
                    "excerpt": _excerpt(p.get("text") or "", terms) if p.get("text") else None, "page": page,
                    "section": p.get("section"), "matched": sorted(whys.get(nid, set())), "score": round(s, 4)})
    # a document kind named in the query ("Übungen zu …") is a filter in spirit: matching documents first
    out.sort(key=lambda x: (-(x["genre"] in want) if want else 0, -x["score"]))
    return {"understood": u, "results": out[:limit]}
