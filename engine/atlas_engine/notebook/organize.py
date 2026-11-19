"""Automatic, subject-based organisation of notes ("Fächer" → "Teilgebiete").

For every document (imported PDF, scanned handwriting, typed note, LaTeX conversion, saved research report):
  1. text is taken from the document itself (structured body, page transcriptions);
  2. the local model names the main subject (Fach), subtopic (Teilgebiet), secondary subjects, tags and a
     confidence (hoch / mittel / gering) — existing subjects are offered first so the tree stays consistent;
  3. the confidence is checked against a measurement: the embedding similarity between the note and the
     chosen subtopic must not be clearly worse than for the alternatives; otherwise it is lowered one level;
  4. policy — never destructive:
        hoch    → organised automatically (state 'auto')
        mittel  → only suggested (state 'suggested'), the note stays under "Noch nicht zugeordnet" until accepted
        gering  → "Noch nicht zugeordnet"
     Assignments made by the user (state 'user') are never changed. Nothing is moved, deleted or overwritten
     on disk; the original document and its files stay exactly where they are.
  5. duplicates: identical normalised text (hash) or near-identical content (embedding cosine ≥ 0.97);
  6. programme link: only if the note's subject or concepts clearly match an existing programme;
  7. knowledge graph: concepts named in the note are linked to it with the passage they occur in as evidence.
"""
from __future__ import annotations

import hashlib
import re

import numpy as np

from ..db import Database, jdumps, jloads, now_iso
from ..textutil import concept_key

CONF = ["hoch", "mittel", "gering"]
DOC_TYPES = {"handwritten": "Handschrift", "pdf": "PDF", "typed": "Notiz", "research": "Recherchebericht", "document": "Dokument"}
NEAR_DUPLICATE = 0.97


# ---------------------------------------------------------------------------- subjects tree
def subject_id(db: Database, name: str, parent_id: int | None = None, origin: str = "auto") -> int:
    name = re.sub(r"\s+", " ", name).strip()
    key = concept_key(name) or name.lower()
    row = db.one("SELECT id FROM subjects WHERE key=? AND parent_id IS ?", (key, parent_id))
    if row:
        return row["id"]
    return db.exec("INSERT INTO subjects(name, parent_id, key, origin, created_at) VALUES(?,?,?,?,?)",
                   (name, parent_id, key, origin, now_iso()))


def path_id(db: Database, fach: str, teilgebiet: str | None, origin: str = "auto") -> int:
    pid = subject_id(db, fach, None, origin)
    return subject_id(db, teilgebiet, pid, origin) if teilgebiet and concept_key(teilgebiet) != concept_key(fach) else pid


def subject_label(db: Database, sid: int) -> str:
    r = db.one("SELECT s.name, p.name AS parent FROM subjects s LEFT JOIN subjects p ON p.id=s.parent_id WHERE s.id=?", (sid,))
    return f"{r['parent']} › {r['name']}" if r and r["parent"] else (r["name"] if r else "")


def tree(db: Database) -> list[dict]:
    rows = db.q("SELECT s.id, s.name, s.parent_id, "
                "(SELECT count(*) FROM note_subjects ns WHERE ns.subject_id=s.id AND ns.state IN ('auto','user')) AS notes "
                "FROM subjects s ORDER BY s.name COLLATE NOCASE")
    by_parent: dict[int | None, list[dict]] = {}
    for r in rows:
        by_parent.setdefault(r["parent_id"], []).append({**r, "children": []})
    def build(pid):
        out = []
        for r in by_parent.get(pid, []):
            r["children"] = [c for c in build(r["id"]) if c["total"] > 0]     # subtopics left empty by a reassignment
            r["total"] = r["notes"] + sum(c["total"] for c in r["children"])
            out.append(r)
        return out
    return [t for t in build(None) if t["total"] > 0 or t["children"]]


# ---------------------------------------------------------------------------- text, hash, vectors
def note_text(db: Database, note_id: int, limit: int = 6000) -> str:
    n = db.one("SELECT title, body FROM notes WHERE id=?", (note_id,))
    if not n:
        return ""
    parts = [n["title"] or "", n["body"] or ""]
    if len(n["body"] or "") < 200:
        parts += [p["corrected"] or p["transcription"] or "" for p in
                  db.q("SELECT corrected, transcription FROM note_pages WHERE note_id=? ORDER BY page_no", (note_id,))]
    return "\n".join(x for x in parts if x)[:limit]


def content_only(db: Database, note_id: int) -> str:
    """The document's content without its title — a renamed copy is still a duplicate."""
    n = db.one("SELECT body FROM notes WHERE id=?", (note_id,))
    pages = [p["corrected"] or p["transcription"] or "" for p in
             db.q("SELECT corrected, transcription FROM note_pages WHERE note_id=? ORDER BY page_no", (note_id,))]
    return "\n".join([n["body"] or ""] + pages) if n else ""


def content_hash(text: str) -> str:
    norm = re.sub(r"[\W_]+", " ", text.lower()).strip()
    return hashlib.sha1(norm.encode()).hexdigest()


def note_vector(db: Database, note_id: int) -> np.ndarray | None:
    from ..knowledge.retrieval import blob_to_vec
    rows = db.q("SELECT embedding FROM chunks WHERE note_id=? AND embedding IS NOT NULL", (note_id,))
    if not rows:
        return None
    v = np.mean([blob_to_vec(r["embedding"]) for r in rows], axis=0)
    n = np.linalg.norm(v)
    return v / n if n else None


def doc_type(db: Database, note_id: int) -> str:
    n = db.one("SELECT origin, title FROM notes WHERE id=?", (note_id,))
    if n["origin"] == "typed":
        return "research" if (n["title"] or "").startswith("Recherche:") else "typed"
    kinds = {r["kind"] for r in db.q("SELECT kind FROM note_pages WHERE note_id=?", (note_id,))}
    if "pdf_text" in kinds:
        return "pdf"
    return "handwritten" if kinds else "document"


# ---------------------------------------------------------------------------- classification
CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "fach": {"type": "string", "minLength": 2}, "teilgebiet": {"type": "string", "minLength": 2},
        "konfidenz": {"type": "string", "enum": CONF}, "begruendung": {"type": "string"},
        "nebenfaecher": {"type": "array", "maxItems": 3, "items": {"type": "object", "properties": {
            "fach": {"type": "string"}, "teilgebiet": {"type": "string"}}, "required": ["fach", "teilgebiet"]}},
        "schlagwoerter": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
    },
    "required": ["fach", "teilgebiet", "konfidenz", "begruendung", "nebenfaecher", "schlagwoerter"],
}


def _clean_path(fach: str, teil: str) -> tuple[str, str]:
    """"Philosophie" / "Philosophie › Ethik" → ("Philosophie", "Ethik"): the subtopic field never repeats the subject."""
    fach = (fach or "").split("›")[0].strip()
    parts = [p.strip() for p in re.split(r"›|>", teil or "") if p.strip()]
    while len(parts) > 1 and parts[0].lower() == fach.lower():
        parts = parts[1:]
    teil = parts[0] if parts else (teil or "").strip()        # the tree has two levels: Fach › Teilgebiet
    if teil.lower() == fach.lower():
        teil = "Allgemein"
    return fach, teil


async def classify(db: Database, llm, note_id: int) -> dict:
    text = note_text(db, note_id)
    dtype = doc_type(db, note_id)
    result: dict = {"at": now_iso(), "doc_type": dtype}
    if len(re.sub(r"\s+", "", text)) < 40:
        result.update(status="too_short", confidence="gering", reason="Zu wenig Text für eine Zuordnung.")
        _store(db, note_id, result, text)
        return result
    existing = [subject_label(db, r["id"]) for r in db.q("SELECT id FROM subjects ORDER BY id")]
    try:
        r = await llm.chat_json("document", [
            {"role": "system", "content": "Du ordnest akademische Dokumente einem Fach und Teilgebiet zu, mit deutschen "
             "Fachbezeichnungen wie an Universitäten (Fächer z. B. Mathematik, Physik, Informatik, Chemie, Biologie, "
             "Wirtschaft, Geschichte, Politik, Philosophie, Rechtswissenschaft, Literaturwissenschaft, Psychologie). "
             "Entscheide nach dem Gegenstand des Dokuments, nicht nach seinen Werkzeugen: eine physikalische Herleitung "
             "(Kräfte, Schwingungen, Felder, Energie) ist Physik, auch wenn sie Differentialgleichungen löst – dann mit "
             "Mathematik als Nebenfach; Ökonometrie und empirische Wirtschaftsforschung sind Wirtschaft (Teilgebiet "
             "Ökonometrie) mit Mathematik › Statistik als Nebenfach; Maschinelles Lernen, Künstliche Intelligenz, "
             "Algorithmen und Programmierung sind Informatik; Dramen-, Roman- und Gedichtanalysen sind "
             "Literaturwissenschaft; Analysis, Lineare Algebra, Algebra und Stochastik sind Mathematik. Entscheide nur nach "
             "dem fachlichen Inhalt (Definitionen, Sätze, Argumente) – nicht nach Verlag, Autoren oder Lizenzhinweisen. "
             "Englische Dokumente bekommen deutsche Fachbezeichnungen. konfidenz: hoch = Thema eindeutig; mittel = "
             "plausibel, aber mehrdeutig; gering = unklar oder zu wenig Inhalt. teilgebiet: NUR der Name des Teilgebiets "
             "(nie leer, nie das Fach wiederholt, kein '›'), z. B. Analysis, Mechanik, Ethik, Ökonometrie, Neuere "
             "Geschichte. begruendung: ein deutscher Satz mit dem inhaltlichen Grund. nebenfaecher: jedes weitere Fach, das "
             "das Dokument substanziell behandelt (eigene Abschnitte, Methoden oder Begriffe), mit Teilgebiet – z. B. "
             "Physik mit ausführlicher Mathematik, Wirtschaft mit Statistik, Geschichte mit Politik; leer nur, wenn das "
             "Dokument wirklich bei einem Fach bleibt. schlagwoerter: 3–6 deutsche Schlagwörter."},
            # the document first, the existing subjects after it: listed first they anchored the choice
            # (a handwritten oscillator derivation was filed under the existing "Mathematik")
            {"role": "user", "content": f"Dokument ({DOC_TYPES.get(dtype, dtype)}):\n\"\"\"\n{text[:4500]}\n\"\"\"\n\n"
             "Bereits vorhandene Fächer (nur verwenden, wenn sie inhaltlich passen): " + ("; ".join(existing) or "noch keine")},
        ], CLASSIFY_SCHEMA, options={"temperature": 0.1})
    except Exception as e:  # noqa: BLE001
        result.update(status="failed", confidence="gering", reason=f"Das lokale Modell lieferte keine verwertbare Zuordnung ({type(e).__name__}).")
        _store(db, note_id, result, text)
        return result
    secondary = [f"{x['fach']} › {x['teilgebiet']}" if x.get("teilgebiet") else x["fach"]
                 for x in (r.get("nebenfaecher") or []) if x.get("fach")][:3]
    tags = [t.strip() for t in r.get("schlagwoerter") or [] if t.strip()][:6]
    conf = r["konfidenz"]
    check = await _embedding_check(db, llm, note_id, text, *_clean_path(r["fach"], r["teilgebiet"]), secondary)
    if check.get("downgrade") and conf != "gering":
        conf = CONF[CONF.index(conf) + 1]
    fach, teil = _clean_path(r["fach"], r["teilgebiet"])
    result.update(status="ok", fach=fach, teilgebiet=teil, confidence=conf,
                  model_confidence=r["konfidenz"], reason=r["begruendung"].strip(), secondary=secondary, tags=tags,
                  check=check)
    _store(db, note_id, result, text)
    return result


async def _embedding_check(db, llm, note_id, text, fach, teil, secondary) -> dict:
    """Measured plausibility: is the chosen subtopic at least as close to the note as the alternatives?"""
    try:
        alts = [f"{fach}: {teil}"] + [s.replace("›", ":") for s in secondary]
        others = [subject_label(db, x["id"]).replace("›", ":") for x in db.q("SELECT id FROM subjects WHERE parent_id IS NOT NULL LIMIT 40")]
        cands = list(dict.fromkeys(alts + others))
        vecs, _ = await llm.embed([text[:2000]] + cands)
        q = np.array(vecs[0]); q /= np.linalg.norm(q) or 1
        sims = []
        for v in vecs[1:]:
            v = np.array(v); v /= np.linalg.norm(v) or 1
            sims.append(float(q @ v))
        chosen = sims[0]
        best_other = max([s for c, s in zip(cands[1:], sims[1:]) if c not in alts], default=0.0)
        return {"similarity": round(chosen, 3), "best_alternative": round(best_other, 3),
                "downgrade": best_other - chosen > 0.05}
    except Exception as e:  # noqa: BLE001 - embedding model missing: keep the model's confidence, say so
        return {"error": f"keine Embedding-Prüfung ({type(e).__name__})"}


def _store(db: Database, note_id: int, result: dict, text: str) -> None:
    body = content_only(db, note_id)
    h = content_hash(body) if body.strip() else None
    db.exec("UPDATE notes SET classification=?, content_hash=?, doc_type=? WHERE id=?",
            (jdumps(result), h, result.get("doc_type"), note_id))


def apply(db: Database, note_id: int, result: dict) -> dict:
    """Apply a classification according to the confidence policy. User assignments are never touched."""
    if db.scalar("SELECT count(*) FROM note_subjects WHERE note_id=? AND state='user'", (note_id,)):
        return {"applied": False, "reason": "vom Nutzer zugeordnet"}
    db.exec("DELETE FROM note_subjects WHERE note_id=? AND state IN ('auto','suggested')", (note_id,))
    if result.get("status") != "ok":
        return {"applied": False, "reason": result.get("reason")}
    conf = result["confidence"]
    if conf == "gering":
        return {"applied": False, "reason": "geringe Konfidenz – Noch nicht zugeordnet"}
    state = "auto" if conf == "hoch" else "suggested"
    sid = path_id(db, result["fach"], result["teilgebiet"])
    db.exec("INSERT OR REPLACE INTO note_subjects(note_id, subject_id, role, confidence, state, reason, created_at) VALUES(?,?,?,?,?,?,?)",
            (note_id, sid, "primary", {"hoch": 0.9, "mittel": 0.6}[conf], state, result.get("reason"), now_iso()))
    for s in result.get("secondary") or []:
        parts = [x.strip() for x in s.split("›")] if "›" in s else [x.strip() for x in s.split(">")]
        if not parts or not parts[0]:
            continue
        ssid = path_id(db, parts[0], parts[1] if len(parts) > 1 else None)
        if ssid != sid:
            db.exec("INSERT OR IGNORE INTO note_subjects(note_id, subject_id, role, confidence, state, reason, created_at) VALUES(?,?,?,?,?,?,?)",
                    (note_id, ssid, "secondary", None, state, "Nebenfach laut Inhaltsanalyse", now_iso()))
    if state == "auto":
        # keep the legacy free-text subject field in step (used by older views and the knowledge graph)
        db.exec("UPDATE notes SET subject=coalesce(nullif(subject, ''), ?) WHERE id=?", (result["fach"], note_id))
        _tags(db, note_id, result.get("tags") or [])
    return {"applied": True, "state": state, "subject_id": sid}


def _tags(db: Database, note_id: int, tags: list[str]) -> None:
    for t in tags:
        name = t.strip()[:40]
        if not name:
            continue
        tid = db.scalar("SELECT id FROM tags WHERE name=?", (name,)) or db.exec("INSERT INTO tags(name) VALUES(?)", (name,))
        db.exec("INSERT OR IGNORE INTO note_tags(note_id, tag_id) VALUES(?,?)", (note_id, tid))


def assign_manual(db: Database, note_id: int, primary: dict, secondary: list[dict] | None = None) -> None:
    """User decision: replaces automatic/suggested assignments; stays until the user changes it again."""
    db.exec("DELETE FROM note_subjects WHERE note_id=?", (note_id,))
    if not primary or not primary.get("fach"):
        return
    sid = path_id(db, primary["fach"], primary.get("teilgebiet"), origin="user")
    db.exec("INSERT INTO note_subjects(note_id, subject_id, role, confidence, state, reason, created_at) VALUES(?,?,?,?,?,?,?)",
            (note_id, sid, "primary", 1.0, "user", "von dir zugeordnet", now_iso()))
    for s in secondary or []:
        if s.get("fach"):
            ssid = path_id(db, s["fach"], s.get("teilgebiet"), origin="user")
            if ssid != sid:
                db.exec("INSERT OR IGNORE INTO note_subjects(note_id, subject_id, role, confidence, state, reason, created_at) VALUES(?,?,?,?,?,?,?)",
                        (note_id, ssid, "secondary", 1.0, "user", "von dir zugeordnet", now_iso()))
    db.exec("UPDATE notes SET subject=? WHERE id=?", (primary["fach"], note_id))


def accept_suggestion(db: Database, note_id: int) -> int:
    return db.exec("UPDATE note_subjects SET state='user', reason=coalesce(reason, '') || ' (von dir bestätigt)' "
                   "WHERE note_id=? AND state='suggested'", (note_id,))


# ---------------------------------------------------------------------------- duplicates, programmes, related
def duplicates(db: Database, note_id: int) -> list[dict]:
    me = db.one("SELECT content_hash FROM notes WHERE id=?", (note_id,))
    out = []
    if me and me["content_hash"]:
        for r in db.q("SELECT id, title FROM notes WHERE content_hash=? AND id != ?", (me["content_hash"], note_id)):
            out.append({"note_id": r["id"], "title": r["title"], "kind": "identisch", "similarity": 1.0})
    v = note_vector(db, note_id)
    if v is not None:
        for r in db.q("SELECT id, title FROM notes WHERE id != ?", (note_id,)):
            if any(o["note_id"] == r["id"] for o in out):
                continue
            w = note_vector(db, r["id"])
            if w is not None and float(v @ w) >= NEAR_DUPLICATE:
                out.append({"note_id": r["id"], "title": r["title"], "kind": "nahezu identisch", "similarity": round(float(v @ w), 3)})
    first = min([note_id] + [o["note_id"] for o in out])
    db.exec("UPDATE notes SET duplicate_of=? WHERE id=?", (first if first != note_id else None, note_id))
    return out


def link_programme(db: Database, note_id: int, result: dict) -> int | None:
    """Link to a programme only on clear evidence (subject name match or ≥3 shared concepts); never re-link."""
    n = db.one("SELECT programme_id FROM notes WHERE id=?", (note_id,))
    if not n or n["programme_id"] or result.get("confidence") != "hoch":
        return None
    keys = {concept_key(result.get("fach") or ""), concept_key(result.get("teilgebiet") or "")} - {""}
    for p in db.q("SELECT id, subject, title FROM programmes WHERE status != 'archived'"):
        if {concept_key(p["subject"]), concept_key(p["title"])} & keys:
            db.exec("UPDATE notes SET programme_id=? WHERE id=?", (p["id"], note_id))
            return p["id"]
    best = db.one("SELECT c.programme_id AS pid, count(*) AS n FROM note_concepts nc JOIN concepts c ON c.id=nc.concept_id "
                  "WHERE nc.note_id=? AND c.programme_id IS NOT NULL GROUP BY c.programme_id ORDER BY n DESC LIMIT 1", (note_id,))
    if best and best["n"] >= 3:
        db.exec("UPDATE notes SET programme_id=? WHERE id=?", (best["pid"], note_id))
        return best["pid"]
    return None


def related(db: Database, note_id: int, limit: int = 6) -> list[dict]:
    """Related documents with the reason they are related (shared subject, shared concepts, similar content)."""
    out: dict[int, dict] = {}
    for r in db.q("SELECT n.id, n.title, s.name FROM note_subjects a JOIN note_subjects b ON b.subject_id=a.subject_id AND b.note_id != a.note_id "
                  "JOIN notes n ON n.id=b.note_id JOIN subjects s ON s.id=a.subject_id WHERE a.note_id=? AND b.state IN ('auto','user')", (note_id,)):
        out.setdefault(r["id"], {"note_id": r["id"], "title": r["title"], "reasons": []})["reasons"].append(f"gleiches Teilgebiet: {r['name']}")
    for r in db.q("SELECT n.id, n.title, group_concat(c.name, ', ') AS names, count(*) AS k FROM note_concepts a "
                  "JOIN note_concepts b ON b.concept_id=a.concept_id AND b.note_id != a.note_id JOIN notes n ON n.id=b.note_id "
                  "JOIN concepts c ON c.id=a.concept_id WHERE a.note_id=? GROUP BY n.id ORDER BY k DESC LIMIT 10", (note_id,)):
        out.setdefault(r["id"], {"note_id": r["id"], "title": r["title"], "reasons": []})["reasons"].append(f"gemeinsame Konzepte: {r['names']}")
    v = note_vector(db, note_id)
    if v is not None:
        sims = []
        for r in db.q("SELECT id, title FROM notes WHERE id != ?", (note_id,)):
            w = note_vector(db, r["id"])
            if w is not None:
                sims.append((float(v @ w), r))
        for s, r in sorted(sims, key=lambda x: -x[0])[:limit]:
            if s >= 0.6:
                out.setdefault(r["id"], {"note_id": r["id"], "title": r["title"], "reasons": []})["reasons"].append(
                    f"ähnlicher Inhalt ({s:.2f})".replace(".", ","))
    return sorted(out.values(), key=lambda x: -len(x["reasons"]))[:limit]


# ---------------------------------------------------------------------------- knowledge graph
CONCEPT_FIELDS = ["begriff", "textstelle"]
# JSON fallback when the compact rows cannot be read (the model sometimes drops the separator)
CONCEPT_SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "maxItems": 8, "items": {
    "type": "object", "properties": {"begriff": {"type": "string"}, "textstelle": {"type": "string"}},
    "required": ["begriff", "textstelle"]}}}, "required": ["items"]}


async def link_concepts(db: Database, llm, note_id: int) -> list[dict]:
    """Concepts the note actually discusses, each with the passage it occurs in (verified in the text)."""
    from ..knowledge import concepts as C
    from ..learning.discover import chat_rows

    # without the document's block markup (":::: definition … :::"): the model copied it instead of the row
    # format and no concept could be read (English Kant notes, econometrics lecture)
    text = re.sub(r"[ \t]*:{3,}[ \t]*[A-Za-zäöü]*", " ", note_text(db, note_id, 5000))
    text = re.sub(r"[ \t]{2,}", " ", text)
    if len(text) < 80:
        return []
    rows = await chat_rows(llm, "document", [
        {"role": "system", "content": "Nenne die zentralen Fachbegriffe, die in diesem Dokument tatsächlich behandelt werden "
         "(höchstens 8, deutsche Fachbegriffe wie 'Maxwell-Gleichungen', 'Magnetische Flussdichte'). textstelle: ein kurzes "
         "wörtliches Zitat (5–20 Wörter) aus dem Dokument, in dem der Begriff vorkommt oder erklärt wird – exakt kopiert "
         "in der Sprache des Dokuments, NICHT übersetzt (bei einem englischen Dokument also ein englisches Zitat)."},
        {"role": "user", "content": f"\"\"\"\n{text}\n\"\"\""},
    ], CONCEPT_FIELDS, {}, min_rows=1, schema=CONCEPT_SCHEMA)
    from ..research.report import quote_supported
    note = db.one("SELECT subject, programme_id FROM notes WHERE id=?", (note_id,))
    linked = []
    for r in rows[:8]:
        name, quote = r["begriff"].strip(" *"), r["textstelle"].strip(" „“\"")
        ok, _ = quote_supported(quote, text)
        if not ok or len(concept_key(name)) < 2:
            continue                      # only relationships that can be shown in the note itself
        cid = C.upsert(db, name, subject=note["subject"], programme_id=note["programme_id"])
        db.exec("INSERT OR IGNORE INTO note_concepts(note_id, concept_id) VALUES(?,?)", (note_id, cid))
        db.exec("UPDATE note_concepts SET evidence=? WHERE note_id=? AND concept_id=?", (quote[:300], note_id, cid))
        linked.append({"concept_id": cid, "name": name, "evidence": quote})
    return linked


async def organise(db: Database, llm, note_id: int, progress=None) -> dict:
    pr = progress or (lambda *a, **k: None)
    pr(0.1, "Inhalt wird analysiert und einem Fach zugeordnet", step=0, steps=4)
    result = await classify(db, llm, note_id)
    applied = apply(db, note_id, result)
    pr(0.5, "Fachbegriffe werden mit dem Wissensgraph verknüpft", step=1, steps=4)
    concepts = []
    # a note too short or too unclear to classify ("Morgen 10 Uhr, Raum B 006") gets no concepts either
    if result.get("status") == "ok" and result.get("confidence") != "gering":
        try:
            concepts = await link_concepts(db, llm, note_id)
        except Exception:  # noqa: BLE001 - graph links are an enrichment
            concepts = []
    pr(0.8, "Dubletten und Lernprogramme werden geprüft", step=2, steps=4)
    dups = duplicates(db, note_id)
    prog = link_programme(db, note_id, result)
    summary = {**result, "applied": applied, "duplicates": dups, "programme_linked": prog, "concepts": concepts}
    db.exec("UPDATE notes SET classification=? WHERE id=?", (jdumps(summary), note_id))
    return summary


def view(db: Database, note_id: int) -> dict:
    c = jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (note_id,)), {}) or {}
    subs = db.q("SELECT ns.subject_id, ns.role, ns.state, ns.confidence, ns.reason FROM note_subjects ns WHERE ns.note_id=? "
                "ORDER BY ns.role='primary' DESC", (note_id,))
    for s in subs:
        s["label"] = subject_label(db, s["subject_id"])
    dup_of = db.scalar("SELECT duplicate_of FROM notes WHERE id=?", (note_id,))
    return {"classification": c, "subjects": subs, "duplicate_of": dup_of,
            "duplicate_title": db.scalar("SELECT title FROM notes WHERE id=?", (dup_of,)) if dup_of else None,
            "related": related(db, note_id),
            "concepts": db.q("SELECT c.id, c.name, nc.evidence FROM note_concepts nc JOIN concepts c ON c.id=nc.concept_id "
                             "WHERE nc.note_id=? ORDER BY nc.evidence IS NULL, c.name", (note_id,))}
