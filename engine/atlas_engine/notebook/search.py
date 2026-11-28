"""V8: one search across the whole Notizbuch — titles, typed text, PDF text, handwriting recognition results, formulas,
subject/topic names and concepts; hybrid full-text + local embeddings; results grouped per document with subject path,
the matching topic, a short excerpt and the page.

Query understanding is local and deterministic: question phrasing ("Wo habe ich über … geschrieben?", "Find my notes
about …") is removed, words naming a document kind ("Übungen", "Formel", "Zusammenfassung", "exercises", "explain")
become a genre preference, and words naming a category select its documents."""
from __future__ import annotations

import math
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


# ---------------------------------------------------------------------------- V8.1 hybrid ranking
# Fixed, documented weights (not fitted to the test set). A passage scores by exact phrase, keyword coverage, full-text
# rank, formula match and semantic similarity; semantic similarity counts relative to how similar ALL passages are to
# this query (z-score), so a query no document is about does not make unrelated passages look relevant. A document adds
# title, category and concept matches and the requested document kind. Nothing is cut off by a score threshold:
# weak results stay visible, ranked last and labelled "nur inhaltlich ähnlich".
W_PHRASE, W_KEYWORDS, W_FTS, W_FORMULA, W_SEMANTIC = 3.0, 2.0, 1.0, 2.0, 1.0
MAX_SIMILAR_ONLY = 3           # documents found ONLY by meaning: at most this many, last, labelled "nur inhaltlich ähnlich"
HUB_SAMPLE = 512               # passages used to estimate how "close to everything" a passage is
W_TITLE, W_CATEGORY_PRIMARY, W_CATEGORY_TOPIC, W_CONCEPT, W_GENRE = 1.5, 1.5, 1.0, 0.5, 1.0
ROLE_LABEL = {"explains": "erklärt das Thema", "exercises": "Übungen dazu", "solution": "Lösung dazu",
              "formulas": "Formeln dazu", "summary": "Zusammenfassung dazu", "mentions": "erwähnt es",
              "partial": "einzelne Wörter passen", "similar": "nur inhaltlich ähnlich"}


_HUB_CACHE: dict = {}


def _hubness(m: np.ndarray, note_ids: list[int]) -> np.ndarray:
    """Mean similarity of every passage to (a sample of) the passages of OTHER documents. Cached per passage set."""
    key = (m.shape, hash(tuple(note_ids)), float(m[:, :8].sum()))
    if key in _HUB_CACHE:
        return _HUB_CACHE[key]
    n = len(note_ids)
    rng = np.random.default_rng(0)
    idx = rng.choice(n, size=min(n, HUB_SAMPLE), replace=False)
    sims = m @ m[idx].T
    nid = np.asarray(note_ids)
    other = nid[:, None] != nid[idx][None, :]
    cnt = other.sum(axis=1)
    hub = np.where(cnt > 0, (sims * other).sum(axis=1) / np.maximum(cnt, 1), 0.0).astype(np.float32)
    if len(_HUB_CACHE) > 8:
        _HUB_CACHE.clear()
    _HUB_CACHE[key] = hub
    return hub


def _genre_from_title(title: str | None) -> str | None:
    for g in ("solution", "exercises", "formulas", "summary"):
        if re.search(r"\b(" + GENRE_WORDS[g] + r")\b", title or "", re.I):
            return g
    return None


def _stem(w: str) -> str:
    w = w.lower()
    for suf in ("ungen", "en", "er", "es", "e", "n", "s"):
        if len(w) - len(suf) >= 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _terms(core: str) -> list[str]:
    stop = {"und", "oder", "the", "and", "der", "die", "das", "mit", "von", "for", "with", "ein", "eine", "im", "in"}
    return list(dict.fromkeys(_stem(w) for w in re.findall(r"[\wäöüß]{3,}", core.lower()) if w not in stop))


def _coverage(text: str, terms: list[str]) -> float:
    if not terms:
        return 0.0
    low = (text or "").lower()
    return sum(1 for t in terms if t in low) / len(terms)


async def search(db: Database, llm, q: str, *, limit: int = 30, genre: str | None = None, subject_id: int | None = None,
                 doc_type: str | None = None) -> dict:
    u = understand(q)
    core = u["core"]
    terms = _terms(core)
    phrase = core.lower().strip() if len(core.split()) >= 2 else None
    cand: dict[int, dict] = {}                         # chunk id → passage with features

    def passage(r) -> dict:
        p = cand.get(r["id"])
        if p is None:
            p = cand[r["id"]] = {"id": r["id"], "note_id": r["note_id"], "page_no": r["page_no"], "section": r["section"],
                                 "text": r["text"], "fts": 0.0, "z": 0.0, "sim": None, "formula": False}
        return p
    fq = _fts_stems(core) or fts_query(core)
    if fq:
        for i, r in enumerate(db.q("SELECT c.id, c.note_id, c.page_no, c.section, c.text FROM chunks_fts f JOIN chunks c ON c.id=f.rowid "
                                   "WHERE chunks_fts MATCH ? AND c.note_id IS NOT NULL ORDER BY bm25(chunks_fts) LIMIT 60", (fq,))):
            passage(r)["fts"] = 1 / (1 + i)
    if re.search(r"[\\^_=]", q):                    # formulas: LaTeX commands / symbols match literally
        needle = re.sub(r"\s+", "", q)
        for r in db.q("SELECT id, note_id, page_no, section, text FROM chunks WHERE note_id IS NOT NULL AND replace(text,' ','') LIKE ?",
                      (f"%{needle}%",)):
            passage(r)["formula"] = True
    semantic_ok = False
    try:
        vecs, model = await llm.embed([core])
        qv = np.asarray(vecs[0], dtype=np.float32)
        qv /= np.linalg.norm(qv) + 1e-9
        rows = db.q("SELECT id, note_id, page_no, section, text, embedding FROM chunks WHERE embedding IS NOT NULL AND note_id IS NOT NULL "
                    "AND embedding_model=? AND length(text) >= 40", (model,))     # a one-word fragment carries no meaning
        if rows:
            m = np.stack([blob_to_vec(r["embedding"]) for r in rows])
            m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
            sims = m @ qv
            # hub correction (as in CSLS): some passages are close to almost everything ("Gott = Woher des Gefühls …"
            # was the best match for "Angebot und Nachfrage" and "Photosynthese"); subtract each passage's mean
            # similarity to other documents' passages
            adj = sims - _hubness(m, [r["note_id"] for r in rows])
            semantic_ok = True
            top = float(adj.max()) or 1e-6
            for idx in np.argsort(-adj)[:60]:
                r = rows[int(idx)]
                p = passage(r)
                p["sim"] = round(float(sims[idx]), 3)
                p["z"] = round(float(adj[idx]), 3)                         # hub-corrected similarity
                p["sem"] = max(0.0, float(adj[idx])) / top if top > 0 else 0.0
    except Exception:  # noqa: BLE001 - no embedding model: lexical ranking only
        pass
    # passage scores
    for p in cand.values():
        low = (p["text"] or "").lower()
        p["phrase"] = bool(phrase) and phrase in low
        p["kw"] = _coverage(low, terms)
        p["score"] = (W_PHRASE * p["phrase"] + W_KEYWORDS * p["kw"] + W_FTS * p["fts"] + W_FORMULA * p["formula"]
                      + W_SEMANTIC * p.get("sem", 0.0))
    best: dict[int, dict] = {}
    for p in cand.values():
        if p["note_id"] not in best or p["score"] > best[p["note_id"]]["score"]:
            best[p["note_id"]] = p
    # document level: title, categories, concepts
    doc: dict[int, dict] = {nid: {"passage": p, "why": set()} for nid, p in best.items()}
    for nid, d in doc.items():
        p = d["passage"]
        if p["phrase"]:
            d["why"].add("Wortlaut")
        if p["kw"] > 0 or p["fts"] > 0:
            d["why"].add("Text")
        if p["formula"]:
            d["why"].add("Formel")
        if p.get("sem", 0) > 0:
            d["why"].add("Bedeutung")

    def doc_entry(nid):
        if nid not in doc:
            doc[nid] = {"passage": None, "why": set()}
        return doc[nid]
    for r in db.q("SELECT id, title FROM notes"):
        cov = _coverage(r["title"] or "", terms)
        if cov:
            e = doc_entry(r["id"])
            e["title"] = cov
            e["why"].add("Titel")
    cat: dict[int, tuple[float, str]] = {}
    for s in db.q("SELECT id, name FROM subjects"):
        k = T.key(s["name"])
        if k and len(k) >= 4 and (k in T.key(core) or any(v in T.key(core).split() for v in T.variants(s["name"]) if len(v) >= 5)
                                  or (len(terms) >= 1 and _coverage(s["name"], terms) >= 0.99)):
            ids = T.descendants(db, s["id"])
            for r in db.q(f"SELECT note_id, role FROM note_subjects WHERE subject_id IN ({','.join('?' * len(ids))}) "
                          f"AND state IN ('auto','user','suggested')", ids):
                w = W_CATEGORY_PRIMARY if r["role"] == "primary" else W_CATEGORY_TOPIC
                if w > cat.get(r["note_id"], (0, ""))[0]:
                    cat[r["note_id"]] = (w, s["name"])
    for nid, (w, name) in cat.items():
        e = doc_entry(nid)
        e["category"] = w
        e["why"].add(f"Thema: {name}")
    for c in db.q("SELECT c.name, nc.note_id, nc.evidence FROM concepts c JOIN note_concepts nc ON nc.concept_id=c.id"):
        ck = T.key(c["name"])
        if ck and len(ck) >= 4 and ck in T.key(core):
            e = doc_entry(c["note_id"])
            e["concept"] = 1
            e["why"].add(f"Konzept: {c['name']}")
            if e["passage"] is None and c["evidence"]:
                e["passage"] = {"text": c["evidence"], "page_no": None, "section": None, "score": 0, "kw": 1, "phrase": False,
                                "z": 0, "sim": None, "formula": False, "fts": 0}
    if not doc:
        return {"understood": u, "results": [], "semantic": semantic_ok}
    meta = {r["id"]: r for r in db.q(
        f"SELECT id, title, doc_type, genre, status FROM notes WHERE id IN ({','.join('?' * len(doc))})", list(doc))}
    want = set(u["genres"]) | ({genre} if genre else set())
    allowed = None
    if subject_id:
        ids = T.descendants(db, subject_id)
        allowed = {r["note_id"] for r in db.q(f"SELECT note_id FROM note_subjects WHERE subject_id IN ({','.join('?' * len(ids))})", ids)}
    from . import duplicates as DUP
    reading = DUP.readings(db, list(doc))
    out = []
    for nid, d in doc.items():
        m = meta.get(nid)
        if not m or m["status"] in ("merged", "version") or (allowed is not None and nid not in allowed) or \
                (doc_type and m["doc_type"] != doc_type):
            continue
        g_doc = m["genre"] or _genre_from_title(m["title"])     # unclassified documents: "Übungsblatt 5", "Lösung …"
        if genre and g_doc != genre:
            continue
        p = d["passage"] or {}
        score = (p.get("score") or 0) + W_TITLE * d.get("title", 0) + d.get("category", 0) + W_CONCEPT * d.get("concept", 0)
        if want and g_doc in want:
            score += W_GENRE
        # text evidence = the passage contains the query's words. With several words, ONE shared word is not enough
        # (V8.1.3: "komplexe Zahlen" listed the metallic-bonding notes as "erwähnt es" for "Zahl der Elektronen")
        need = 1.0 if len(terms) <= 2 else 2 / 3
        text_hit = bool(p.get("phrase") or (p.get("kw") or 0) >= need - 1e-9 or (len(terms) <= 1 and p.get("fts")))
        partial = not text_hit and bool((p.get("kw") or 0) > 0 or p.get("fts"))
        lexical = bool(text_hit or p.get("formula") or d.get("title") or d.get("category") or d.get("concept"))
        treats = bool(d.get("category") or (d.get("title", 0) >= 0.99) or p.get("phrase"))
        if not lexical and partial:
            role = "partial"          # shares some of the query's words — shown, but not claimed to mention the topic
        elif not lexical:
            if not p.get("sem"):
                continue
            role = "similar"
        elif treats:
            role = {"exercises": "exercises", "solution": "solution", "formulas": "formulas", "summary": "summary"}.get(g_doc, "explains")
        else:
            role = "mentions"
        prim = db.one("SELECT subject_id FROM note_subjects WHERE note_id=? AND role='primary' AND state IN ('auto','user','suggested') "
                      "ORDER BY state='suggested'", (nid,))
        page = p.get("page_no")
        topic = None
        if page:
            t = db.q("SELECT subject_id, pages FROM note_subjects WHERE note_id=? AND role='topic'", (nid,))
            topic = next((T.label(db, x["subject_id"]) for x in t if page in (jloads(x["pages"], []) or [])), None)
        out.append({"note_id": nid, "title": m["title"], "doc_type": m["doc_type"], "genre": g_doc,
                    "subject": T.label(db, prim["subject_id"]) if prim else None, "topic": topic,
                    "excerpt": _excerpt(p.get("text") or "", terms) if p.get("text") else None, "page": page,
                    "section": p.get("section"),
                    "matched": sorted(d["why"] if text_hit or "Text" not in d["why"] else (d["why"] - {"Text"}) | {"einzelne Wörter"}), "score": round(score, 3),
                    "role": role, "role_label": ROLE_LABEL[role], "reading": reading.get(nid),
                    "signals": {"phrase": bool(p.get("phrase")), "keywords": round(p.get("kw") or 0, 2),
                                "semantic_z": p.get("z"), "similarity": p.get("sim"), "title": d.get("title", 0),
                                "category": d.get("category", 0)}})
    # documents that treat the topic before those that mention it before merely similar ones; score within each band
    band = {"explains": 0, "exercises": 0, "solution": 0, "formulas": 0, "summary": 0, "mentions": 1, "partial": 2, "similar": 3}
    out.sort(key=lambda x: (band[x["role"]], -(x["genre"] in want) if want else 0, -x["score"]))
    similar = [x for x in out if x["role"] == "similar"]
    out = [x for x in out if x["role"] != "similar"]
    if not any(band[x["role"]] == 0 for x in out):
        out += similar[:MAX_SIMILAR_ONLY]     # only when no document treats the topic (e.g. a query in another language)
    return {"understood": u, "results": out[:limit], "semantic": semantic_ok}
