"""Automatic, content-based organisation of the unified Notizbuch (V8).

For every document — typed note, Markdown, PDF, scan, handwritten document from the handwriting studio:
  1. content: the WHOLE document as page-tagged segments (content.py) — existing recognition results only;
  2. change detection: unchanged content is not analysed again; a small edit of an already classified document keeps
     its classification (re-indexed only);
  3. one local-model call on a digest that covers every page/section: subject (Fach), path (Gebiet › Thema, any depth up
     to 3), further topics with the sections/pages they cover, genre (explanation, exercises, worked solution, formula
     sheet, summary, theory, reminder, reference), secondary subjects, confidence, reason. The existing category tree and
     the user's own verified decisions for the most similar documents are part of the prompt (classification learning);
  4. confidence is measured, not just asserted: the embedding plausibility check and agreement with the nearest
     user-verified documents can lower (or, with two agreeing verified neighbours, raise) it; recognition still running
     or failed caps it — reported separately from the classification itself;
  5. categories are resolved without duplicates (taxonomy.py); policy — never destructive:
        hoch    → filed automatically (state 'auto')
        mittel  → suggested (state 'suggested'), the document stays under "Zu überprüfen" until accepted
        gering  → "Zu überprüfen"
     User assignments (state 'user') are never changed. Files are never moved, renamed or deleted;
  6. duplicates, programme link, knowledge-graph concepts with evidence, relationships with evidence (links.py).

Bulk reorganisation runs the analysis without applying it (`pending`), shows a preview, and applies after a snapshot.
"""
from __future__ import annotations

import hashlib
import re

import numpy as np

from ..db import Database, jdumps, jloads, now_iso
from ..textutil import concept_key
from . import content as C
from . import normalize as NZ
from . import taxonomy as T

VERSION = "v8.1.2-secondary"
CONF = ["hoch", "mittel", "gering"]
CONF_VALUE = {"hoch": 0.9, "mittel": 0.6, "gering": 0.3}
DOC_TYPES = {"handwritten": "Handschrift", "pdf": "PDF", "typed": "Notiz", "markdown": "Markdown", "research": "Recherchebericht",
             "document": "Dokument"}
GENRES = {"erklaerung": "explanation", "theorie": "theory", "uebungen": "exercises", "loesung": "solution",
          "formelsammlung": "formulas", "zusammenfassung": "summary", "persoenliche_erinnerung": "reminder",
          "referenz": "reference", "gemischt": "mixed"}
PERSONAL = "Persönliches"
MAX_TOPIC_WORDS = 4            # a category name is a chapter title, not a description of one document
MAX_TOPIC_CHARS = 40
GENRE_LABEL = {"explanation": "Erklärung", "theory": "Theorie", "exercises": "Übungen", "solution": "Lösung",
               "formulas": "Formelsammlung", "summary": "Zusammenfassung", "reminder": "Notiz", "reference": "Referenz",
               "mixed": "Gemischt"}
NEAR_DUPLICATE = 0.97
SAME_SOURCE = 0.85             # same original file name + this similar = the same document read twice
SMALL_CHANGE = 0.85            # estimated Jaccard of word 4-grams above which an edit keeps the classification
VERIFIED_NEAR = 0.80           # a user-verified document this similar is evidence for/against a classification


# ---------------------------------------------------------------------------- compatibility helpers (two-level API)
def subject_id(db: Database, name: str, parent_id: int | None = None, origin: str = "auto") -> int:
    return T.find(db, name, parent_id) or T.create(db, name, parent_id, origin)


def path_id(db: Database, fach: str, teilgebiet: str | None, origin: str = "auto") -> int:
    return resolve_sync(db, [fach] + ([teilgebiet] if teilgebiet and concept_key(teilgebiet) != concept_key(fach) else []), origin)


def resolve_sync(db: Database, path: list[str], origin: str = "auto") -> int:
    parent = None
    for name in [T.clean_name(p) for p in path if T.clean_name(p)][:T.MAX_DEPTH]:
        parent = T.find(db, name, parent) or T.create(db, name, parent, origin)
    return parent


def subject_label(db: Database, sid: int) -> str:
    return T.label(db, sid)


def tree(db: Database) -> list[dict]:
    return T.tree(db)


def _clean_path(fach: str, teil: str) -> tuple[str, str]:
    """"Philosophie" / "Philosophie › Ethik" → ("Philosophie", "Ethik"): the subtopic field never repeats the subject."""
    fach = (fach or "").split("›")[0].strip()
    parts = [p.strip() for p in re.split(r"›|>", teil or "") if p.strip()]
    while len(parts) > 1 and parts[0].lower() == fach.lower():
        parts = parts[1:]
    teil = parts[0] if parts else (teil or "").strip()
    if teil.lower() == fach.lower():
        teil = "Allgemein"
    return fach, teil


def _short_name(name: str) -> bool:
    return len(name) <= MAX_TOPIC_CHARS and len(name.split()) <= MAX_TOPIC_WORDS


def _clean_full_path(fach: str, gebiet: str, thema: str | None) -> list[str]:
    """Fach › Gebiet › Thema; a document-specific description instead of a topic name is not made a folder."""
    fach, gebiet = _clean_path(fach, gebiet)
    out = [fach, gebiet]
    t = T.clean_name(thema or "")
    if t and concept_key(t) not in {concept_key(fach), concept_key(gebiet), "allgemein", ""} and _short_name(t):
        out.append(t)
    return out


# ---------------------------------------------------------------------------- text, hash, vectors
def note_text(db: Database, note_id: int, limit: int = 6000) -> str:
    n = db.one("SELECT title FROM notes WHERE id=?", (note_id,))
    return ((n["title"] + "\n") if n else "") + C.full_text(C.segments(db, note_id))[:limit]


def content_only(db: Database, note_id: int) -> str:
    """The document's content without its title — a renamed copy is still a duplicate."""
    return C.full_text(C.segments(db, note_id))


def content_hash(text: str) -> str:
    return C.content_hash(text)


def shingles(text: str, k: int = 256) -> list[int]:
    """Bottom-k MinHash sketch of word 4-grams: estimates how much of a document changed without storing it."""
    w = re.findall(r"\w+", (text or "").lower())
    grams = {" ".join(w[i:i + 4]) for i in range(max(1, len(w) - 3))}
    hs = sorted(int(hashlib.md5(g.encode()).hexdigest()[:12], 16) for g in grams)
    return hs[:k]


def similarity_sketch(a: list[int], b: list[int]) -> float:
    if not a or not b:
        return 0.0
    k = min(len(a), len(b), 256)
    union = sorted(set(a) | set(b))[:k]
    sa, sb = set(a), set(b)
    return sum(1 for h in union if h in sa and h in sb) / len(union)


def note_vector(db: Database, note_id: int) -> np.ndarray | None:
    """The document's vector (normalised mean of its chunk embeddings), stored on the note after indexing."""
    from ..knowledge.retrieval import blob_to_vec
    r = db.one("SELECT vector FROM notes WHERE id=?", (note_id,))
    if r and r["vector"]:
        return blob_to_vec(r["vector"])
    return store_vector(db, note_id)


def store_vector(db: Database, note_id: int) -> np.ndarray | None:
    from ..knowledge.retrieval import blob_to_vec, vec_to_blob
    rows = db.q("SELECT embedding, embedding_model FROM chunks WHERE note_id=? AND embedding IS NOT NULL", (note_id,))
    if not rows:
        db.exec("UPDATE notes SET vector=NULL, vector_model=NULL WHERE id=?", (note_id,))
        return None
    v = np.mean([blob_to_vec(r["embedding"]) for r in rows], axis=0)
    n = np.linalg.norm(v)
    v = (v / n).astype(np.float32) if n else None
    db.exec("UPDATE notes SET vector=?, vector_model=? WHERE id=?", (vec_to_blob(v) if v is not None else None, rows[0]["embedding_model"], note_id))
    return v


def doc_type(db: Database, note_id: int) -> str:
    n = db.one("SELECT origin, title, hw_doc_id, doc_type, source_format FROM notes WHERE id=?", (note_id,))
    if n["hw_doc_id"] or n["doc_type"] == "handwritten":
        return "handwritten"
    if n["origin"] == "typed":
        if (n["title"] or "").startswith("Recherche:"):
            return "research"
        return "markdown" if n["source_format"] == "markdown" else "typed"
    kinds = {r["kind"] for r in db.q("SELECT kind FROM note_pages WHERE note_id=?", (note_id,))}
    if "pdf_text" in kinds:
        return "pdf"
    if n["source_format"] in ("markdown", "text"):
        return "markdown"
    return "handwritten" if kinds else "document"


# ---------------------------------------------------------------------------- classification learning (separate from handwriting learning)
def verified_neighbours(db: Database, vec: np.ndarray | None, exclude: int, k: int = 4, min_sim: float = 0.55) -> list[dict]:
    """The user's own decisions (state 'user') for the most similar documents."""
    if vec is None:
        return []
    out = []
    for r in db.q("SELECT DISTINCT ns.note_id, n.title FROM note_subjects ns JOIN notes n ON n.id=ns.note_id "
                  "WHERE ns.state='user' AND ns.role='primary' AND ns.note_id != ?", (exclude,)):
        w = note_vector(db, r["note_id"])
        if w is None:
            continue
        s = float(vec @ w)
        if s >= min_sim:
            sid = db.scalar("SELECT subject_id FROM note_subjects WHERE note_id=? AND state='user' AND role='primary'", (r["note_id"],))
            out.append({"note_id": r["note_id"], "title": r["title"], "path": T.path_of(db, sid), "similarity": round(s, 3)})
    return sorted(out, key=lambda x: -x["similarity"])[:k]


# ---------------------------------------------------------------------------- analysis
CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "fach": {"type": "string", "minLength": 2},
        "teilgebiet": {"type": "string", "minLength": 2},
        "thema": {"type": "string"},
        "art": {"type": "string", "enum": list(GENRES)},
        "konfidenz": {"type": "string", "enum": CONF},
        "begruendung": {"type": "string"},
        "themen": {"type": "array", "maxItems": 5, "items": {"type": "object", "properties": {
            "teilgebiet": {"type": "string"}, "thema": {"type": "string"},
            "abschnitte": {"type": "array", "items": {"type": "integer"}}}, "required": ["teilgebiet", "thema", "abschnitte"]}},
        "nebenfaecher": {"type": "array", "maxItems": 3, "items": {"type": "object", "properties": {
            "fach": {"type": "string"}, "teilgebiet": {"type": "string"}}, "required": ["fach", "teilgebiet"]}},
        "schlagwoerter": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
    },
    "required": ["fach", "teilgebiet", "thema", "art", "konfidenz", "begruendung", "themen", "nebenfaecher", "schlagwoerter"],
}

SYSTEM = (
    "Du ordnest Lern- und Studiendokumente nach ihrem INHALT in eine Ordnerstruktur Fach › Teilgebiet › Thema ein, mit "
    "deutschen Bezeichnungen wie an Schulen und Universitäten (Fächer z. B. Mathematik, Physik, Informatik, Chemie, "
    "Biologie, Wirtschaft, Geschichte, Politik, Religion, Philosophie, Deutsch, Englisch, Rechtswissenschaft, "
    "Literaturwissenschaft, Psychologie – keine feste Liste). Entscheide nach dem Gegenstand, nicht nach den Werkzeugen: "
    "eine physikalische Herleitung mit Differentialgleichungen ist Physik (Mathematik als Nebenfach); Ökonometrie ist "
    "Wirtschaft; Maschinelles Lernen und Programmierung sind Informatik; Analysis, Lineare Algebra und Stochastik sind "
    "Mathematik. Nie nach Dateiname, Verlag, Autoren oder Lizenzhinweisen entscheiden.\n"
    "Das Dokument kommt als nummerierte Abschnitte [1], [2], … aus ALLEN Seiten (S. = Seite). Lies alle.\n"
    "teilgebiet: das Gebiet im Fach (z. B. Analysis, Lineare Algebra, Mechanik, Mikroökonomie, Ethik), nie leer, nie das "
    "Fach wiederholt. thema: das konkrete Hauptthema darin (z. B. Ableitungen, Integrale, Matrizen, Angebot und "
    "Nachfrage, Bedingte Wahrscheinlichkeit) oder leer, wenn das Dokument das Gebiet allgemein behandelt. Ordnernamen "
    "sind wie Kapitelüberschriften eines Lehrbuchs: 1–3 Wörter, allgemein, nie auf dieses eine Dokument zugeschnitten "
    "(„Bedingte Wahrscheinlichkeit“, nicht „Bedingte Wahrscheinlichkeiten und Urnenmodelle“; „Satz von Bayes“, nicht "
    "„Satz von Bayes und medizinische Tests“). Nutze vorhandene Ordner, wenn sie inhaltlich passen (gleiche Schreibweise), "
    "lege nur dann neue an, wenn keiner passt; keine Fast-Dubletten.\n"
    "themen: höchstens 3 WEITERE eigenständige Lehrbuch-Themen des Dokuments (nicht das Hauptthema), jeweils mit den "
    "Nummern der Abschnitte, in denen sie ausführlich behandelt werden; leer, wenn es im Kern ein Thema hat. Einzelne "
    "Aufgaben, Beispiele oder Anwendungen eines Themas sind KEINE eigenen Themen.\n"
    "art: erklaerung (erklärt ein Konzept), theorie (Definitionen/Sätze/Beweise), uebungen (Aufgabensammlung), loesung "
    "(durchgerechnete Lösungen), formelsammlung, zusammenfassung (Wiederholung/Überblick eines Stoffgebiets), "
    "persoenliche_erinnerung (Termine, Einkäufe, Organisatorisches ohne Lernstoff – dafür kein Schulfach erfinden), referenz (Nachschlagewerk, Artikel), "
    "gemischt.\n"
    "konfidenz: hoch = Fach und Teilgebiet eindeutig; mittel = plausibel, aber mehrdeutig; gering = unklar oder zu wenig "
    "Inhalt. Unsicher erkannte Handschrift kann Fehler enthalten – nicht an Einzelwörtern festmachen.\n"
    "begruendung: ein deutscher Satz mit dem inhaltlichen Grund. nebenfaecher: andere Fächer, die substanziell behandelt "
    "werden, mit Teilgebiet. schlagwoerter: 3–6 deutsche Schlagwörter.")


def current_hash(db: Database, note_id: int) -> str:
    return hashlib.sha1((C.content_hash(C.full_text(C.segments(db, note_id))) + VERSION).encode()).hexdigest()


async def analyse(db: Database, llm, note_id: int, *, force: bool = False) -> dict:
    """Classify the document (stored in notes.classification, not yet applied). Returns {"status": "unchanged"} when
    the content was already analysed, {"status": "small_change"} when an edit was too small to re-classify."""
    n = db.one("SELECT title, classification, analysed_hash, recognition_status FROM notes WHERE id=?", (note_id,))
    segs = C.segments(db, note_id)
    text = C.full_text(segs)
    h = hashlib.sha1((C.content_hash(text) + VERSION).encode()).hexdigest()
    prev = jloads(n["classification"], {}) or {}
    sketch = shingles(text)
    # a failed analysis (model unavailable, unusable answer) is never "already analysed": it is retried next time
    if not force and n["analysed_hash"] == h and prev.get("status") != "failed":
        return {"status": "unchanged", "previous": prev}
    if not force and prev.get("status") == "ok" and prev.get("version") == VERSION and prev.get("sketch") and \
            similarity_sketch(prev["sketch"], sketch) >= SMALL_CHANGE:          # an upgrade re-classifies
        prev["sketch"] = sketch
        db.exec("UPDATE notes SET analysed_hash=?, classification=? WHERE id=?", (h, jdumps(prev), note_id))
        _log(db, note_id, "skipped", {"reason": "kleine Änderung – Einordnung behalten"})
        return {"status": "small_change", "previous": prev}
    dtype = doc_type(db, note_id)
    result: dict = {"at": now_iso(), "version": VERSION, "doc_type": dtype, "sketch": sketch,
                    "pages": len({s["page"] for s in segs if s.get("page")}), "chars": len(text),
                    "recognition": n["recognition_status"] or "none"}
    if len(re.sub(r"\s+", "", text)) < 40:
        result.update(status="too_short", confidence="gering",
                      reason="Zu wenig Text für eine Zuordnung." if n["recognition_status"] not in ("processing", "failed")
                      else "Die Handschrift ist noch nicht (vollständig) erkannt – Einordnung folgt danach.")
        _store(db, note_id, result, text, h)
        return result
    digest, nsegs = C.digest(n["title"] or "", segs)
    vec = note_vector(db, note_id)
    examples = verified_neighbours(db, vec, note_id)
    existing = [T.label(db, r["id"]) for r in db.q("SELECT id FROM subjects ORDER BY id LIMIT 150")]
    rejected = db.get_setting("org.rejected_categories", []) or []
    learn = ""
    if examples:
        learn = "\n\nSo hat der Nutzer ähnliche Dokumente selbst eingeordnet (nur übernehmen, wenn es inhaltlich passt):\n" + \
                "\n".join(f"- „{e['title']}“ → {' › '.join(e['path'])}" for e in examples)
    try:
        r = await llm.chat_json("document", [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"Dokument ({DOC_TYPES.get(dtype, dtype)}):\n\"\"\"\n{digest}\n\"\"\"\n\n"
             "Vorhandene Ordner (nur verwenden, wenn sie inhaltlich passen): " + ("; ".join(existing) or "noch keine")
             + (("\nVom Nutzer gelöschte Ordner (nicht wieder anlegen): " + "; ".join(rejected[-20:])) if rejected else "")
             + learn},
        ], CLASSIFY_SCHEMA, options={"temperature": 0.1})
    except Exception as e:  # noqa: BLE001
        result.update(status="failed", confidence="gering",
                      reason=f"Das lokale Modell lieferte keine verwertbare Zuordnung ({type(e).__name__}).")
        _store(db, note_id, result, text, h)
        return result
    path = _clean_full_path(r["fach"], r["teilgebiet"], r.get("thema"))
    personal = GENRES.get(r.get("art") or "") == "reminder"
    if personal:
        # appointments, shopping lists, organisation: never invented as a school subject — one fixed place
        path = [PERSONAL]
        r["themen"], r["nebenfaecher"] = [], []
    secondary = [f"{x['fach']} › {x['teilgebiet']}" if x.get("teilgebiet") else x["fach"]
                 for x in (r.get("nebenfaecher") or []) if x.get("fach") and concept_key(x["fach"]) != concept_key(path[0])][:3]
    topics = []
    for t in r.get("themen") or []:
        if t.get("thema") and not _short_name(T.clean_name(t["thema"])):
            continue                                   # "Satz von Bayes und medizinische Tests" is a description
        if not _short_name(T.clean_name(t.get("teilgebiet") or path[1])):
            continue
        tp = _clean_full_path(path[0], t.get("teilgebiet") or path[1], t.get("thema"))
        if tp == path or tp in [x["path"] for x in topics] or len(topics) >= 3:
            continue
        idx = [i for i in (t.get("abschnitte") or []) if isinstance(i, int) and 1 <= i <= len(nsegs)]
        if not idx and len(nsegs) > 1:
            continue                                   # a topic without a section it is treated in is not evidence
        pages = sorted({nsegs[i - 1]["page"] for i in idx if nsegs[i - 1].get("page")})
        topics.append({"path": tp, "sections": idx, "pages": pages})
    tags = [t.strip() for t in r.get("schlagwoerter") or [] if t.strip()][:6]
    notes: list[str] = []
    # V8.1 — recognition (A), normalisation, classification evidence (B), decision (C): docs/notebook-v8.1.md
    from . import duplicates as DUP
    from . import reliability as R
    rec = R.recognition(db, note_id)
    path, topics, extra_tags, norm = _normalise(db, path, topics, text, rec, personal)
    secondary, sec_tags, sec_why = _evidenced_secondary(db, secondary, text, rec)
    extra_tags += sec_tags
    norm += sec_why
    tags = list(dict.fromkeys(tags + extra_tags))[:8]
    check = await _embedding_check(db, llm, text, path, secondary)
    near = [e for e in examples if e["similarity"] >= VERIFIED_NEAR]
    agree = [e for e in near if [concept_key(x) for x in e["path"][:2]] == [concept_key(x) for x in path[:2]]]
    disagree = [e for e in near if e not in agree]
    by_page: dict = {}
    for sg in segs:
        by_page.setdefault(sg.get("page"), []).append(sg.get("text") or "")
    fp = DUP.fingerprint(db, note_id)
    cls = R.classification(model_conf=r["konfidenz"], subject=path[0], text=text,
                           pages=["\n".join(v) for k, v in by_page.items() if k], title=n["title"] or "",
                           file_names=fp.get("file_names") or [], semantic=check,
                           learning={"agree": len(agree), "disagree": len(disagree)},
                           existing_subjects=[x["name"] for x in db.q("SELECT name FROM subjects WHERE parent_id IS NULL")])
    if personal:
        cls = {**cls, "level": "hoch" if r["konfidenz"] != "gering" else "gering"}
    title_supports = any(NZ.same_subject(path[0], s) for s in cls["signals"].get("title_subjects", []))
    decision = R.decide(rec, cls, title_supports=title_supports, version_of=DUP.version_of(db, note_id),
                        no_folder=NO_FOLDER in norm)
    conf = R.OUTCOME_CONF[decision["outcome"]]
    notes += [x["text"] for x in decision["reasons"] if x.get("kind") == "conflict"][:3]
    result.update(status="ok", path=path, fach=path[0], teilgebiet=path[1] if len(path) > 1 else "", thema=path[2] if len(path) > 2 else "",
                  topics=topics, genre=GENRES.get(r.get("art") or "", None), confidence=conf, model_confidence=r["konfidenz"],
                  reason=(r.get("begruendung") or "").strip(), secondary=secondary, tags=tags, check=check,
                  learning={"examples": examples, "agree": len(agree), "disagree": len(disagree)}, notes=notes,
                  segments=len(nsegs), recognition_level=rec.get("level"), recognition_detail=rec, classification_evidence=cls,
                  decision=decision, normalised=norm, model_path=_clean_full_path(r["fach"], r["teilgebiet"], r.get("thema")))
    _store(db, note_id, result, text, h)
    return result


def _normalise(db: Database, path: list[str], topics: list[dict], text: str, rec: dict, personal: bool):
    """Deterministic normalisation of the proposed folders (normalize.py): the subject of the user's own tree when it is
    the same school subject; spelling corrected where the vocabulary supports it; a topic folder only when the text backs
    it and the text is reliable — otherwise the topic stays a keyword. Returns (path, topics, tags, reasons)."""
    reasons: list[str] = []
    tags: list[str] = []
    if personal or not path:
        return path, topics, tags, reasons
    ref = {w for r in db.q("SELECT name FROM subjects") for w in re.findall(r"[a-zäöüß]+", NZ.fold(r["name"])) if len(w) >= 6}
    tops = [x["name"] for x in db.q("SELECT name FROM subjects WHERE parent_id IS NULL")]
    fam = NZ.subject_family(path[0])
    if fam:
        same = next((t for t in tops if NZ.subject_family(t) == fam), None)
        target = same or fam
        if NZ.fold(target) != NZ.fold(path[0]):
            reasons.append(f"Fach „{path[0]}“ → „{target}“" + (" (vorhandenes Fach)" if same else ""))
            path = [target] + path[1:]
    words = {NZ.fold(w) for w in re.findall(r"[A-Za-zÄÖÜäöüß]{4,}", text or "")}
    weak = rec.get("level") in ("schlecht",)

    def fix(name: str) -> str:
        nn, why = NZ.normalize_name(name, ref)
        reasons.extend(why)
        return nn
    path = [path[0]] + [fix(x) for x in path[1:]]
    if len(path) > 2:
        ok, share = NZ.supported(path[2], text, words)
        if weak or not ok:
            reasons.append(f"Thema „{path[2]}“ nicht als Ordner – " + ("Text zu unsicher" if weak else "im Text nicht belegt") + ", als Schlagwort")
            tags.append(path[2])
            path = path[:2]
    kept = []
    for t in topics:
        tp = [t["path"][0] if not fam else path[0]] + [fix(x) for x in t["path"][1:]]
        last = tp[-1]
        ok, _ = NZ.supported(last, text, words)
        if weak or not ok:
            reasons.append(f"weiteres Thema „{last}“ nur als Schlagwort – " + ("Text zu unsicher" if weak else "im Text nicht belegt"))
            tags.append(last)
            continue
        if tp == path or any(x["path"] == tp for x in kept):
            continue
        if len(tp) == len(path) and tp[:-1] == path[:-1] and NZ.sibling_match(last, [path[-1]])[0]:
            continue                                   # the same as the main folder in other words
        kept.append({**t, "path": tp})
    if rec.get("level") in UNCERTAIN_RECOGNITION:
        # uncertain text never creates a folder: only folders that already exist are proposed (cut back to the deepest
        # existing level); new names stay keywords until the recognition has been checked
        have = _existing_prefix(db, path)
        if have != path:
            cut = path[len(have):]
            reasons.append("Ordner „" + " › ".join(path) + "“ wird nicht angelegt – Erkennung unsicher; " +
                           ("vorgeschlagen: vorhandener Ordner „" + " › ".join(have) + "“" if have else "kein passender vorhandener Ordner"))
            tags += [x for x in cut if x not in tags]
            if have:
                path = have
            else:
                reasons.append(NO_FOLDER)             # the proposal stays visible as text; nothing is filed or created
        still = []
        for t in kept:
            if _existing_prefix(db, t["path"]) == t["path"]:
                still.append(t)
            else:
                reasons.append(f"weiteres Thema „{t['path'][-1]}“ nur als Schlagwort – Erkennung unsicher, Ordner existiert noch nicht")
                tags.append(t["path"][-1])
        kept = still
    return path, kept, tags, reasons


def _evidenced_secondary(db: Database, secondary: list[str], text: str, rec: dict):
    """A further subject ("Nebenfach") never creates a subject from a side remark ("nicht ethisch (Kant)" → Philosophie):
    it is kept when that subject already exists in the tree, or when the text carries real terminology for it
    (weight ≥ 3) and the recognition is reliable; otherwise it stays a keyword."""
    keep, tags, why = [], [], []
    tops = [r["name"] for r in db.q("SELECT name FROM subjects WHERE parent_id IS NULL")]
    terms = NZ.terminology(text)
    for sec in secondary:
        subj = sec.split(" › ")[0].strip()
        fam = NZ.subject_family(subj) or subj
        exists = any(NZ.fold(t) == NZ.fold(subj) or (NZ.subject_family(t) and NZ.subject_family(t) == fam) for t in tops)
        weight = NZ.term_weight(text, terms.get(fam, []))
        if exists or (weight >= 3 and rec.get("level") not in UNCERTAIN_RECOGNITION):
            keep.append(sec)
        else:
            tags.append(subj)
            why.append(f"Nebenfach „{subj}“ nur als Schlagwort – " +
                       ("Erkennung unsicher" if weight >= 3 else f"im Text kaum Fachbegriffe ({weight})") + ", kein neues Fach")
    return keep, tags, why


UNCERTAIN_RECOGNITION = ("eingeschraenkt", "schlecht", "ausstehend")
NO_FOLDER = "kein vorhandener Ordner – Vorschlag nur als Text"


def _existing_prefix(db: Database, path: list[str]) -> list[str]:
    """The longest leading part of a folder path that already exists (same rules as filing: name, alias, subject
    family, deterministic sibling match), as the existing folders' own names."""
    out: list[str] = []
    parent = None
    for i, name in enumerate(path):
        sid = T.find(db, name, parent)
        if sid is None and i == 0:
            fam = NZ.subject_family(name)
            sid = next((r["id"] for r in T.children(db, None) if fam and NZ.subject_family(r["name"]) == fam), None)
        if sid is None and parent is not None:
            kids = T.children(db, parent)
            hit, _ = NZ.sibling_match(name, [k["name"] for k in kids])
            sid = next((k["id"] for k in kids if k["name"] == hit), None) if hit else None
        if sid is None:
            break
        out.append(db.scalar("SELECT name FROM subjects WHERE id=?", (sid,)))
        parent = sid
    return out


async def _embedding_check(db, llm, text, path, secondary) -> dict:
    """Measured plausibility: is the chosen subtopic at least as close to the note as the alternatives?"""
    try:
        alts = [": ".join(path[:2])] + [s.replace(" › ", ": ") for s in secondary]
        others = [T.label(db, x["id"]).replace(" › ", ": ") for x in db.q("SELECT id FROM subjects WHERE parent_id IS NOT NULL LIMIT 60")]
        cands = list(dict.fromkeys(alts + others))
        vecs, _ = await llm.embed([text[:2000]] + cands)
        q = np.array(vecs[0]); q /= np.linalg.norm(q) or 1
        sims = []
        for v in vecs[1:]:
            v = np.array(v); v /= np.linalg.norm(v) or 1
            sims.append(float(q @ v))
        chosen = sims[0]
        alt_keys = {concept_key(a) for a in alts}
        best_other = max([s for c, s in zip(cands[1:], sims[1:]) if concept_key(c) not in alt_keys
                          and not concept_key(c).startswith(concept_key(alts[0]))], default=0.0)
        return {"similarity": round(chosen, 3), "best_alternative": round(best_other, 3), "downgrade": best_other - chosen > 0.05}
    except Exception as e:  # noqa: BLE001 - embedding model missing: keep the model's confidence, say so
        return {"error": f"keine Embedding-Prüfung ({type(e).__name__})"}


def _store(db: Database, note_id: int, result: dict, text: str, analysed_hash: str) -> None:
    h = C.content_hash(text) if text.strip() else None
    db.exec("UPDATE notes SET classification=?, content_hash=?, doc_type=?, analysed_hash=?, analysed_at=? WHERE id=?",
            (jdumps(result), h, result.get("doc_type"), analysed_hash, now_iso(), note_id))
    _log(db, note_id, "analysed", {k: result.get(k) for k in ("status", "path", "confidence", "genre", "topics", "reason", "notes")})


def _log(db: Database, note_id: int | None, kind: str, data: dict) -> None:
    db.exec("INSERT INTO org_log(note_id, kind, data, created_at) VALUES(?,?,?,?)", (note_id, kind, jdumps(data), now_iso()))


# ---------------------------------------------------------------------------- applying (never destructive)
def _result_path(result: dict) -> list[str]:
    return result.get("path") or [result.get("fach")] + ([result.get("teilgebiet")] if result.get("teilgebiet") else [])


def _split(label: str) -> list[str]:
    return [x.strip() for x in re.split(r"›|>", label) if x.strip()]


async def apply_result(db: Database, llm, note_id: int, result: dict, *, dry: bool = False, plan: dict | None = None) -> dict:
    """File the document according to the confidence policy. dry=True only reports what would happen (preview)."""
    user = db.scalar("SELECT count(*) FROM note_subjects WHERE note_id=? AND state='user'", (note_id,))
    if user:
        return {"applied": False, "reason": "von dir zugeordnet"}
    from . import duplicates as DUP
    if (canon := DUP.version_of(db, note_id)):
        # another reading of the same original: never filed on its own (it would appear twice); it follows its group
        return {"applied": False, "reason": f"Version von Dokument #{canon}", "version_of": canon, "dry": dry}
    if result.get("status") != "ok" or result.get("confidence") == "gering":
        if not dry:
            db.exec("DELETE FROM note_subjects WHERE note_id=? AND state IN ('auto','suggested')", (note_id,))
            db.exec("UPDATE notes SET class_confidence=? WHERE id=?", (CONF_VALUE["gering"] if result.get("status") == "ok" else None, note_id))
            _mark_applied(db, note_id, result)
        return {"applied": False, "reason": result.get("reason") if result.get("status") != "ok" else "geringe Konfidenz – Zu überprüfen"}
    state = "auto" if result["confidence"] == "hoch" else "suggested"
    if not dry:
        # V8.2: decide BEFORE writing anything whether this would need new folders. A suggestion never creates a
        # folder (invariant C), and outside an explicit approval nothing does (B) — the proposal then stays pending.
        need = await _new_folders(db, llm, result)
        if need and (state == "suggested" or not T.creation_approved()):
            return {"applied": False, "needs_folders": need, "state": state,
                    "reason": ("Vorschlag – " if state == "suggested" else "") + "neuer Ordner nötig ("
                              + "; ".join(need) + ") – nur nach deiner Bestätigung"}
    if not dry and result.get("genre"):
        if not db.scalar("SELECT count(*) FROM org_feedback WHERE note_id=? AND action='genre'", (note_id,)):
            db.exec("UPDATE notes SET genre=? WHERE id=?", (result["genre"], note_id))
    sid, new = await T.resolve_path(db, llm, _result_path(result), dry=dry, plan=plan)
    resolved_topics = []
    for t in result.get("topics") or []:
        tsid, tnew = await T.resolve_path(db, llm, t["path"], dry=dry, plan=plan)
        new += tnew
        resolved_topics.append((tsid, t))
    resolved_sec = []
    for s in result.get("secondary") or []:
        parts = _split(s)
        if parts:
            ssid, snew = await T.resolve_path(db, llm, parts, dry=dry, plan=plan)
            new += snew
            resolved_sec.append(ssid)
    if dry:
        return {"applied": False, "dry": True, "state": state, "new_categories": new}
    with db.tx() as c:
        c.execute("DELETE FROM note_subjects WHERE note_id=? AND state IN ('auto','suggested')", (note_id,))
        allpages = sorted({p for t in result.get("topics") or [] for p in t.get("pages") or []})
        c.execute("INSERT OR REPLACE INTO note_subjects(note_id, subject_id, role, confidence, state, reason, created_at, pages, evidence) "
                  "VALUES(?,?,?,?,?,?,?,?,?)", (note_id, sid, "primary", CONF_VALUE[result["confidence"]], state, result.get("reason"),
                                                now_iso(), None, jdumps({"notes": result.get("notes") or []})))
        for tsid, t in resolved_topics:
            if tsid and tsid != sid:
                c.execute("INSERT OR IGNORE INTO note_subjects(note_id, subject_id, role, confidence, state, reason, created_at, pages, evidence) "
                          "VALUES(?,?,?,?,?,?,?,?,?)", (note_id, tsid, "topic", CONF_VALUE[result["confidence"]], state,
                                                        "weiteres Thema im Dokument", now_iso(), jdumps(t.get("pages") or []),
                                                        jdumps({"sections": t.get("sections")})))
        for ssid in resolved_sec:
            if ssid and ssid != sid:
                c.execute("INSERT OR IGNORE INTO note_subjects(note_id, subject_id, role, confidence, state, reason, created_at) "
                          "VALUES(?,?,?,?,?,?,?)", (note_id, ssid, "secondary", None, state, "Nebenfach laut Inhaltsanalyse", now_iso()))
        del allpages
    db.exec("UPDATE notes SET class_confidence=? WHERE id=?", (CONF_VALUE[result["confidence"]], note_id))
    if state == "auto":
        # keep the legacy free-text subject field in step (used by older views and the knowledge graph)
        db.exec("UPDATE notes SET subject=coalesce(nullif(subject, ''), ?) WHERE id=?", (result["fach"], note_id))
        _tags(db, note_id, result.get("tags") or [])
    _mark_applied(db, note_id, result)
    _log(db, note_id, "applied", {"state": state, "path": T.label(db, sid), "new_categories": new})
    return {"applied": True, "state": state, "subject_id": sid, "new_categories": new}


async def _new_folders(db: Database, llm, result: dict) -> list[str]:
    """The folders applying this result would create (resolved exactly like an apply, nothing written)."""
    plan: dict = {"new": {}}
    new: list[str] = []
    _, n = await T.resolve_path(db, llm, _result_path(result), dry=True, plan=plan)
    new += n
    for t in result.get("topics") or []:
        new += (await T.resolve_path(db, llm, t["path"], dry=True, plan=plan))[1]
    for sec in result.get("secondary") or []:
        if (parts := _split(sec)):
            new += (await T.resolve_path(db, llm, parts, dry=True, plan=plan))[1]
    return list(dict.fromkeys(new))


# ---------------------------------------------------------------------------- V8.2: who may change the organisation
AUTO_FILE_SETTING = "org.auto_file_new"   # "Neue Dokumente automatisch einordnen" — default OFF


def auto_file_enabled(db: Database) -> bool:
    return bool(db.get_setting(AUTO_FILE_SETTING, False))


def set_auto_file(db: Database, on: bool) -> bool:
    db.set_setting(AUTO_FILE_SETTING, bool(on))
    _log(db, None, "setting", {"auto_file_new": bool(on)})
    return bool(on)


def current_filing(db: Database, note_id: int) -> dict:
    """The document's assignments as they are now (primary first)."""
    rows = db.q("SELECT subject_id, role, state FROM note_subjects WHERE note_id=? ORDER BY role='primary' DESC, role, subject_id",
                (note_id,))
    items = [{"subject_id": r["subject_id"], "label": T.label(db, r["subject_id"]), "role": r["role"], "state": r["state"]}
             for r in rows]
    return {"filed": bool(items), "user": any(i["state"] == "user" for i in items), "items": items}


def outcome_of(result: dict) -> str:
    dec = result.get("decision") or {}
    if result.get("status") != "ok":
        return "review"
    return dec.get("outcome") or {"hoch": "auto", "mittel": "suggest"}.get(result.get("confidence"), "review")


async def proposal_folders(db: Database, llm, note_id: int) -> list[str]:
    """V8.2: the folders approving this document's pending proposal would create (nothing written) — so the header's
    "Übernehmen" can say "Ordner anlegen" exactly like the organiser."""
    from . import duplicates as DUP
    c = jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (note_id,)), {}) or {}
    if not c.get("pending") or DUP.version_of(db, note_id) or outcome_of(c) not in ("auto", "suggest"):
        return []
    return await _new_folders(db, llm, c)


async def proposal_confirms(db: Database, llm, note_id: int) -> bool:
    """V8.2: the pending analysis agrees exactly with the existing filing — nothing to approve or reject."""
    c = jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (note_id,)), {}) or {}
    cur = current_filing(db, note_id)
    return bool(c.get("pending") and cur["filed"] and not cur["user"] and _same(cur, await proposed_filing(db, llm, c)))


async def proposed_filing(db: Database, llm, result: dict) -> list[dict]:
    """What applying the result would file (labels; new folders marked), in the shape of current_filing()['items']."""
    if outcome_of(result) not in ("auto", "suggest"):
        return []
    state = "auto" if result.get("confidence") == "hoch" else "suggested"
    out = []

    async def one(path, role):
        sid, new = await T.resolve_path(db, llm, path, dry=True)
        label = T.label(db, sid) if sid else (new[-1] if new else " › ".join(path))
        if not any(o["label"] == label for o in out):
            out.append({"label": label, "role": role, "state": state, "new": bool(new), "new_folders": new})
    await one(_result_path(result), "primary")
    for t in result.get("topics") or []:
        await one(t["path"], "topic")
    for sec in result.get("secondary") or []:
        if (parts := _split(sec)):
            await one(parts, "secondary")
    return out


def _same(current: dict, proposed: list[dict]) -> bool:
    key = lambda items: sorted((i["label"], i["role"], i["state"]) for i in items)     # noqa: E731
    return bool(proposed) and key(current["items"]) == key(proposed)


def _pending(db: Database, note_id: int, result: dict, kind: str, reason: str) -> dict:
    """Keep the organisation as it is; store the analysis as a proposal for "Notizbuch ordnen"."""
    result["pending"] = True
    result["proposal"] = {"kind": kind, "reason": reason, "at": now_iso()}
    result.pop("rejected", None)
    db.exec("UPDATE notes SET classification=? WHERE id=?", (jdumps(result), note_id))
    if result.get("genre") and not db.scalar("SELECT genre FROM notes WHERE id=?", (note_id,)):
        db.exec("UPDATE notes SET genre=? WHERE id=?", (result["genre"], note_id))      # only fills an empty field
    _log(db, note_id, "pending", {"kind": kind, "reason": reason, "path": " › ".join(_result_path(result) or [])})
    return {"applied": False, "pending": True, "proposal": kind, "reason": reason}


async def _still_rejected(db: Database, llm, result: dict, rejected: dict | None) -> bool:
    """V8.2: the user rejected the previous proposal, the content has not changed, and the new analysis proposes the
    same filing again (e.g. a forced "Neu analysieren") — then the rejection stands."""
    if not rejected or not rejected.get("rejected") or outcome_of(rejected) != outcome_of(result):
        return False
    key = lambda items: sorted((i["label"], i["role"]) for i in items)     # noqa: E731
    return key(await proposed_filing(db, llm, rejected)) == key(await proposed_filing(db, llm, result))


def _keep_rejected(db: Database, note_id: int, result: dict, rejected: dict) -> dict:
    result["pending"] = False
    result["rejected"] = True
    result["proposal"] = rejected.get("proposal")
    db.exec("UPDATE notes SET classification=? WHERE id=?", (jdumps(result), note_id))
    reason = "abgelehnter Vorschlag – die neue Analyse kommt zum selben Ergebnis, er bleibt abgelehnt"
    _log(db, note_id, "skipped", {"reason": reason})
    return {"applied": False, "rejected": True, "reason": reason}


async def auto_policy(db: Database, llm, note_id: int, result: dict, rejected: dict | None = None) -> dict:
    """V8.2 — the ONLY automatic path from an analysis to the organisation (import, edit, studio change, finished or
    repeated recognition, re-analysis, resumed work). Rules:
      * your own assignments are never touched; another reading of the same original is never filed;
      * D: a document that is already filed keeps its filing — a different new analysis becomes a pending proposal;
      * A: with "Neue Dokumente automatisch einordnen" off (default) nothing is filed — proposals only;
      * C: a suggestion ("Vorschlag") is never applied automatically and never creates a folder;
      * B: when on, only a confident result ("automatisch") is filed, and only into folders that already exist.
    Everything else waits in the organiser preview for "Ordnung übernehmen" / per-document approval.
    `rejected`: the previous analysis, when the user rejected it and the content is unchanged — an identical new
    proposal is then not raised again."""
    from . import duplicates as DUP

    async def pend(kind: str, reason: str) -> dict:
        if await _still_rejected(db, llm, result, rejected):
            return _keep_rejected(db, note_id, result, rejected)
        return _pending(db, note_id, result, kind, reason)
    cur = current_filing(db, note_id)
    if cur["user"]:
        return {"applied": False, "reason": "von dir zugeordnet"}
    if (canon := DUP.version_of(db, note_id)):
        return {"applied": False, "reason": f"Version von Dokument #{canon}", "version_of": canon}
    outcome = outcome_of(result)
    if cur["filed"]:
        proposed = await proposed_filing(db, llm, result)
        if _same(cur, proposed):
            _mark_applied(db, note_id, result)
            return {"applied": False, "kept": True, "reason": "neue Analyse bestätigt die bestehende Einordnung"}
        return await pend("change",
                        "Die bestehende Einordnung bleibt erhalten – die neue Analyse weicht ab und wartet auf deine Bestätigung")
    if outcome in ("review", "wait"):
        _mark_applied(db, note_id, result)               # nothing to file, nothing filed: "Zu überprüfen"
        db.exec("UPDATE notes SET class_confidence=? WHERE id=?",
                (CONF_VALUE["gering"] if result.get("status") == "ok" else None, note_id))
        return {"applied": False, "reason": result.get("reason") if result.get("status") != "ok" else "geringe Konfidenz – Zu überprüfen"}
    if not auto_file_enabled(db):
        return await pend("new", "Automatisches Einordnen ist aus – Vorschlag unter „Notizbuch ordnen“")
    if outcome != "auto":
        return await pend("new", "Vorschlag – wird erst nach deiner Bestätigung eingeordnet")
    need = await _new_folders(db, llm, result)
    if need:
        return await pend("new_folder",
                        "Neuer Ordner nötig (" + "; ".join(need) + ") – wird nur nach deiner Bestätigung angelegt")
    try:
        out = await apply_result(db, llm, note_id, result)       # no approval context: creating a folder would raise
    except T.FolderNotApproved as e:
        return await pend("new_folder", str(e))
    if not out.get("applied") and out.get("needs_folders"):
        return await pend("new_folder", out["reason"])
    return out


def _check_pending(db: Database, note_id: int) -> dict:
    c = jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (note_id,)), {}) or {}
    if not c.get("pending"):
        raise ValueError("Für dieses Dokument wartet kein Vorschlag.")
    if c.get("version") != VERSION:
        raise ValueError("Mit einer älteren ATLAS-Version analysiert – bitte zuerst neu analysieren.")
    return c


async def approve(db: Database, llm, note_id: int) -> dict:
    """Your explicit confirmation of ONE document's proposal (organiser preview or document header). Applied as your
    decision (state 'user', like the assignment sheet): its folders may be created; an existing filing is replaced
    — or removed when the proposal is "Zu überprüfen". A restore point is taken first."""
    from . import duplicates as DUP
    from . import links as LK
    c = _check_pending(db, note_id)
    if (canon := DUP.version_of(db, note_id)):
        # a further reading of the same original is never filed on its own (it follows its group)
        raise ValueError(f"Weitere Lesung desselben Originals wie Dokument #{canon} – wird nicht getrennt eingeordnet.")
    title = db.scalar("SELECT title FROM notes WHERE id=?", (note_id,)) or ""
    before = current_filing(db, note_id)
    snap = T.snapshot(db, f"vor Bestätigung: „{title[:40]}“")
    outcome = outcome_of(c)
    if outcome in ("auto", "suggest"):
        with T.approved_creation():
            sid, new = await T.resolve_path(db, llm, _result_path(c), origin="user")
            extra = []
            for role, paths in (("topic", [t["path"] for t in c.get("topics") or []]),
                                ("secondary", [p for p in (_split(x) for x in c.get("secondary") or []) if p])):
                for p in paths:
                    xsid, xnew = await T.resolve_path(db, llm, p, origin="user")
                    new += xnew
                    if xsid and xsid != sid:
                        extra.append((xsid, role))
        with db.tx() as cx:
            cx.execute("DELETE FROM note_subjects WHERE note_id=?", (note_id,))
            cx.execute("INSERT INTO note_subjects(note_id, subject_id, role, confidence, state, reason, created_at) VALUES(?,?,?,?,?,?,?)",
                       (note_id, sid, "primary", 1.0, "user", "Vorschlag von dir bestätigt", now_iso()))
            for xsid, role in extra:
                cx.execute("INSERT OR IGNORE INTO note_subjects(note_id, subject_id, role, confidence, state, reason, created_at) "
                           "VALUES(?,?,?,?,?,?,?)", (note_id, xsid, role, 1.0, "user", "Vorschlag von dir bestätigt", now_iso()))
        db.exec("UPDATE notes SET subject=?, class_confidence=1.0 WHERE id=?", (T.path_of(db, sid)[0], note_id))
        if c.get("genre") and not db.scalar("SELECT count(*) FROM org_feedback WHERE note_id=? AND action='genre'", (note_id,)):
            db.exec("UPDATE notes SET genre=? WHERE id=?", (c["genre"], note_id))
        _tags(db, note_id, c.get("tags") or [])
        result = {"applied": True, "state": "user", "subject_id": sid, "new_categories": new}
    else:
        # "Zu überprüfen" / subject open: confirming means the automatic filing is taken away (yours stays untouched —
        # a document you assigned yourself never has a pending proposal)
        db.exec("DELETE FROM note_subjects WHERE note_id=? AND state IN ('auto','suggested')", (note_id,))
        db.exec("UPDATE notes SET class_confidence=? WHERE id=?", (CONF_VALUE["gering"], note_id))
        result = {"applied": True, "state": "review", "new_categories": []}
    c["proposal"] = {**(c.get("proposal") or {}), "approved_at": now_iso()}
    _mark_applied(db, note_id, c)
    after = current_filing(db, note_id)
    db.exec("INSERT INTO org_feedback(note_id, action, before, after, created_at) VALUES(?,?,?,?,?)",
            (note_id, "accept", jdumps({"subjects": [{"path": i["label"], "role": i["role"], "state": i["state"]} for i in before["items"]]}),
             jdumps({"subjects": [{"path": i["label"], "role": i["role"], "state": i["state"]} for i in after["items"]]}), now_iso()))
    link_programme(db, note_id, c)
    LK.compute(db, note_id)
    _log(db, note_id, "approved", {"before": [i["label"] for i in before["items"]], "after": [i["label"] for i in after["items"]],
                                   "new_categories": result["new_categories"], "snapshot": snap})
    return {**result, "snapshot": snap, "before": before["items"], "after": after["items"]}


def reject(db: Database, note_id: int) -> dict:
    """Rejecting a proposal changes nothing in the organisation: assignments, folders, links stay exactly as they are.
    The analysis is kept (marked rejected) and is proposed again only after the content changes substantially."""
    c = _check_pending(db, note_id)
    c["pending"] = False
    c["rejected"] = True
    c["proposal"] = {**(c.get("proposal") or {}), "rejected_at": now_iso()}
    db.exec("UPDATE notes SET classification=? WHERE id=?", (jdumps(c), note_id))
    _log(db, note_id, "rejected", {"path": " › ".join(_result_path(c) or []), "kept": [i["label"] for i in current_filing(db, note_id)["items"]]})
    return {"rejected": True, "kept": current_filing(db, note_id)["items"]}


def _mark_applied(db: Database, note_id: int, result: dict) -> None:
    result["pending"] = False
    db.exec("UPDATE notes SET classification=? WHERE id=?", (jdumps(result), note_id))


def apply(db: Database, note_id: int, result: dict) -> dict:
    """Synchronous variant without the model (exact/alias/variant category matching only)."""
    import asyncio
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(apply_result(db, None, note_id, result))
    raise RuntimeError("use apply_result inside an event loop")


def _tags(db: Database, note_id: int, tags: list[str]) -> None:
    for t in tags:
        name = t.strip()[:40]
        if not name:
            continue
        tid = db.scalar("SELECT id FROM tags WHERE name=?", (name,)) or db.exec("INSERT INTO tags(name) VALUES(?)", (name,))
        db.exec("INSERT OR IGNORE INTO note_tags(note_id, tag_id) VALUES(?,?)", (note_id, tid))


# ---------------------------------------------------------------------------- user decisions = classification feedback
def _current(db: Database, note_id: int) -> dict:
    return {"subjects": [{"path": T.label(db, r["subject_id"]), "role": r["role"], "state": r["state"]}
                         for r in db.q("SELECT subject_id, role, state FROM note_subjects WHERE note_id=?", (note_id,))],
            "genre": db.scalar("SELECT genre FROM notes WHERE id=?", (note_id,))}


def assign_manual(db: Database, note_id: int, primary: dict, secondary: list[dict] | None = None,
                  topics: list[dict] | None = None, genre: str | None = None) -> None:
    """User decision: replaces automatic/suggested assignments; stays until the user changes it again. Recorded as
    verified classification feedback (used for similar documents later)."""
    before = _current(db, note_id)
    db.exec("DELETE FROM note_subjects WHERE note_id=?", (note_id,))
    if genre is not None:
        db.exec("UPDATE notes SET genre=? WHERE id=?", (genre or None, note_id))
        db.exec("INSERT INTO org_feedback(note_id, action, before, after, created_at) VALUES(?,?,?,?,?)",
                (note_id, "genre", jdumps(before.get("genre")), jdumps(genre), now_iso()))
    if primary and (primary.get("path") or primary.get("fach")):
        path = primary.get("path") or [primary["fach"]] + ([primary["teilgebiet"]] if primary.get("teilgebiet") else []) + \
            ([primary["thema"]] if primary.get("thema") else [])
        sid = primary.get("subject_id") or resolve_sync(db, path, origin="user")
        db.exec("INSERT INTO note_subjects(note_id, subject_id, role, confidence, state, reason, created_at) VALUES(?,?,?,?,?,?,?)",
                (note_id, sid, "primary", 1.0, "user", "von dir zugeordnet", now_iso()))
        for role, items in (("topic", topics or []), ("secondary", secondary or [])):
            for s in items:
                p = s.get("path") or ([s["fach"]] + ([s["teilgebiet"]] if s.get("teilgebiet") else []) if s.get("fach") else [])
                ssid = s.get("subject_id") or (resolve_sync(db, p, origin="user") if p else None)
                if ssid and ssid != sid:
                    db.exec("INSERT OR IGNORE INTO note_subjects(note_id, subject_id, role, confidence, state, reason, created_at) "
                            "VALUES(?,?,?,?,?,?,?)", (note_id, ssid, role, 1.0, "user", "von dir zugeordnet", now_iso()))
        db.exec("UPDATE notes SET subject=?, class_confidence=1.0 WHERE id=?", (T.path_of(db, sid)[0], note_id))
    db.exec("INSERT INTO org_feedback(note_id, action, before, after, created_at) VALUES(?,?,?,?,?)",
            (note_id, "assign", jdumps(before), jdumps(_current(db, note_id)), now_iso()))
    _log(db, note_id, "user", {"after": _current(db, note_id)})


def accept_suggestion(db: Database, note_id: int) -> int:
    before = _current(db, note_id)
    n = db.exec("UPDATE note_subjects SET state='user', reason=coalesce(reason, '') || ' (von dir bestätigt)' "
                "WHERE note_id=? AND state='suggested'", (note_id,))
    db.exec("INSERT INTO org_feedback(note_id, action, before, after, created_at) VALUES(?,?,?,?,?)",
            (note_id, "accept", jdumps(before), jdumps(_current(db, note_id)), now_iso()))
    return n


def reject_suggestion(db: Database, note_id: int) -> int:
    before = _current(db, note_id)
    n = db.exec("DELETE FROM note_subjects WHERE note_id=? AND state='suggested'", (note_id,))
    db.exec("INSERT INTO org_feedback(note_id, action, before, after, created_at) VALUES(?,?,?,?,?)",
            (note_id, "reject", jdumps(before), jdumps(_current(db, note_id)), now_iso()))
    return n


def learning_report(db: Database) -> dict:
    """Classification learning, kept apart from handwriting learning: what the user decided and how often the automatic
    classification already agreed with it (measured on the stored analysis made before the decision)."""
    fb = db.q("SELECT note_id, action, before, after, created_at FROM org_feedback ORDER BY id")
    agree = total = 0
    for f in fb:
        if f["action"] not in ("assign", "accept"):
            continue
        b, a = jloads(f["before"], {}) or {}, jloads(f["after"], {}) or {}
        bp = next((s["path"] for s in b.get("subjects", []) if s["role"] == "primary"), None)
        ap = next((s["path"] for s in a.get("subjects", []) if s["role"] == "primary"), None)
        if ap and bp:
            total += 1
            agree += 1 if _split(bp)[:2] == _split(ap)[:2] else 0
    counts: dict[str, int] = {}
    for f in fb:
        counts[f["action"]] = counts.get(f["action"], 0) + 1
    return {"decisions": counts, "compared": total, "automatic_agreed": agree,
            "aliases": db.scalar("SELECT count(*) FROM subject_aliases"),
            "verified_documents": db.scalar("SELECT count(DISTINCT note_id) FROM note_subjects WHERE state='user'")}


# ---------------------------------------------------------------------------- duplicates, programmes, related
def _source_names(source_path: str | None) -> set[str]:
    from pathlib import PurePath
    return {PurePath(f).name.lower() for f in (jloads(source_path, []) or []) if isinstance(f, str) and f.strip()}


def duplicates(db: Database, note_id: int) -> list[dict]:
    me = db.one("SELECT content_hash FROM notes WHERE id=?", (note_id,))
    out = []
    if me and me["content_hash"]:
        for r in db.q("SELECT id, title FROM notes WHERE content_hash=? AND id != ? AND coalesce(status,'') NOT IN ('merged','version')", (me["content_hash"], note_id)):
            out.append({"note_id": r["id"], "title": r["title"], "kind": "identisch", "similarity": 1.0})
    v = note_vector(db, note_id)
    src = _source_names(db.scalar("SELECT source_path FROM notes WHERE id=?", (note_id,)))
    if v is not None:
        for r in db.q("SELECT id, title, source_path FROM notes WHERE id != ? AND coalesce(status,'') NOT IN ('merged','version')", (note_id,)):
            if any(o["note_id"] == r["id"] for o in out):
                continue
            w = note_vector(db, r["id"])
            if w is None:
                continue
            s = float(v @ w)
            if s >= NEAR_DUPLICATE:
                out.append({"note_id": r["id"], "title": r["title"], "kind": "nahezu identisch", "similarity": round(s, 3)})
            elif s >= SAME_SOURCE and src & _source_names(r["source_path"]):
                # the same scan recognised twice (two studio runs, or notebook import + studio): the texts differ by the
                # recognition, so they stay below NEAR_DUPLICATE — the same original file name is the second signal
                out.append({"note_id": r["id"], "title": r["title"], "kind": "gleiche Quelldatei", "similarity": round(s, 3)})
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




# ---------------------------------------------------------------------------- the whole step for one document
async def organise(db: Database, llm, note_id: int, progress=None, *, force: bool = False, apply_now: bool = True) -> dict:
    """Incremental: unchanged documents are skipped; small edits keep their classification. apply_now=False (bulk
    reorganisation) stores the analysis as pending for the preview."""
    from . import links as LK
    from ..knowledge.index import index_note
    pr = progress or (lambda *a, **k: None)
    if not db.one("SELECT id FROM notes WHERE id=?", (note_id,)):
        return {"status": "missing"}
    pr(0.05, "Inhalt wird gelesen", step=0, steps=4)
    # index first when the content changed (chunks + embeddings with page numbers): the learning neighbours and the
    # plausibility check need the current vectors
    same_content = db.scalar("SELECT analysed_hash FROM notes WHERE id=?", (note_id,)) == current_hash(db, note_id)
    changed = force or not same_content
    # also when no chunk has an embedding: an indexing run while the model was unavailable replaced the chunks
    # without embeddings, and the document would otherwise stay without a vector (no duplicates, no semantic search)
    if changed or not db.scalar("SELECT count(*) FROM chunks WHERE note_id=? AND embedding IS NOT NULL", (note_id,)):
        pr(0.15, "Wird für die Suche indiziert", step=0, steps=4)
        kept = db.q("SELECT concept_id, evidence FROM note_concepts WHERE note_id=? AND evidence IS NOT NULL", (note_id,))
        try:
            await index_note(db, llm, note_id)
        except Exception:  # noqa: BLE001 - search falls back to full text
            pass
        store_vector(db, note_id)
        # concept links with a quoted passage survive re-indexing as long as the passage is still in the document
        from ..research.report import quote_supported
        text_now = note_text(db, note_id, 200000)
        for k in kept:
            if quote_supported(k["evidence"], text_now)[0]:
                db.exec("INSERT OR IGNORE INTO note_concepts(note_id, concept_id) VALUES(?,?)", (note_id, k["concept_id"]))
                db.exec("UPDATE note_concepts SET evidence=? WHERE note_id=? AND concept_id=?", (k["evidence"], note_id, k["concept_id"]))
    if apply_now:                     # single document (import, edit): is it another reading of an existing document?
        try:
            from . import duplicates as DUP
            DUP.scan(db, [note_id])
        except Exception as e:  # noqa: BLE001 - duplicate detection never blocks organising
            _log(db, note_id, "skipped", {"duplicates": f"{type(e).__name__}: {e}"})
    before = jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (note_id,)), {}) or {}
    result = await analyse(db, llm, note_id, force=force)
    if result["status"] not in ("unchanged", "small_change") and before.get("status"):
        # V8.2: what the previous analysis said — the preview explains a differing proposal with it
        result["previous"] = {"path": before.get("path"), "outcome": (before.get("decision") or {}).get("outcome"),
                              "recognition_level": before.get("recognition_level"), "at": before.get("at"),
                              "classification_level": (before.get("classification_evidence") or {}).get("level"),
                              "version": before.get("version")}
        db.exec("UPDATE notes SET classification=? WHERE id=?", (jdumps(result), note_id))
    if result["status"] in ("unchanged", "small_change"):
        if result["status"] == "unchanged":
            _log(db, note_id, "skipped", {"reason": "Inhalt unverändert"})
        prev = result.get("previous") or {}
        return {**prev, "skipped": result["status"], "applied": {"applied": False, "reason": result["status"]}}
    pr(0.45, "Inhalt wird analysiert und eingeordnet", step=1, steps=4)
    if apply_now:
        # V8.2: never applies past the user's approval; a rejection stands while the content is unchanged
        applied = await auto_policy(db, llm, note_id, result,
                                    rejected=before if same_content and before.get("rejected") else None)
    else:
        result["pending"] = True
        db.exec("UPDATE notes SET classification=? WHERE id=?", (jdumps(result), note_id))
        applied = {"applied": False, "reason": "Vorschau – noch nicht übernommen"}
    pr(0.6, "Fachbegriffe werden mit dem Wissensgraph verknüpft", step=2, steps=4)
    concepts = []
    if result.get("status") == "ok" and result.get("confidence") != "gering":
        try:
            concepts = await link_concepts(db, llm, note_id)
        except Exception:  # noqa: BLE001 - graph links are an enrichment
            concepts = []
    pr(0.8, "Dubletten und Zusammenhänge werden geprüft", step=3, steps=4)
    dups = duplicates(db, note_id)
    # relationships and the programme link are organisation too: changed only together with an applied filing, or
    # computed for the first time for a document that has none yet (nothing existing is replaced)
    did_apply = bool(applied.get("applied"))
    has_links = bool(db.scalar("SELECT count(*) FROM note_links WHERE origin='auto' AND (a=? OR b=?)", (note_id, note_id)))
    prog = link_programme(db, note_id, result) if apply_now and did_apply else None
    links = LK.compute(db, note_id) if apply_now and (did_apply or not has_links) else []
    summary = {**result, "applied": applied, "duplicates": dups, "programme_linked": prog, "concepts": concepts,
               "links": len(links)}
    db.exec("UPDATE notes SET classification=? WHERE id=?", (jdumps(summary), note_id))
    return summary


def related(db: Database, note_id: int, limit: int = 8) -> list[dict]:
    from . import links as LK
    return LK.for_note(db, note_id)[:limit]


def view(db: Database, note_id: int) -> dict:
    c = jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (note_id,)), {}) or {}
    c.pop("sketch", None)
    subs = db.q("SELECT ns.subject_id, ns.role, ns.state, ns.confidence, ns.reason, ns.pages FROM note_subjects ns WHERE ns.note_id=? "
                "ORDER BY ns.role='primary' DESC, ns.role='topic' DESC", (note_id,))
    for s in subs:
        s["label"] = T.label(db, s["subject_id"])
        s["path"] = T.path_of(db, s["subject_id"])
        s["pages"] = jloads(s["pages"], []) or []
    n = db.one("SELECT duplicate_of, genre, class_confidence, recognition_status, doc_type, source_format, source_path, "
               "analysed_at FROM notes WHERE id=?", (note_id,))
    dup_of = n["duplicate_of"] if n else None
    from . import duplicates as DUP
    return {"classification": c, "subjects": subs, "duplicate_of": dup_of, "version_of": DUP.version_of(db, note_id),
            "duplicate_title": db.scalar("SELECT title FROM notes WHERE id=?", (dup_of,)) if dup_of else None,
            "related": related(db, note_id), "genre": n["genre"] if n else None,
            "genre_label": GENRE_LABEL.get(n["genre"]) if n and n["genre"] else None,
            "confidence": n["class_confidence"] if n else None, "recognition_status": n["recognition_status"] if n else None,
            "doc_type": n["doc_type"] if n else None, "source_format": n["source_format"] if n else None,
            "source_path": jloads(n["source_path"], None) if n and n["source_path"] and n["source_path"].startswith("[") else (n["source_path"] if n else None),
            "analysed_at": n["analysed_at"] if n else None,
            "concepts": db.q("SELECT c.id, c.name, nc.evidence FROM note_concepts nc JOIN concepts c ON c.id=nc.concept_id "
                             "WHERE nc.note_id=? ORDER BY nc.evidence IS NULL, c.name", (note_id,))}

__all__ = ["analyse", "apply_result", "apply", "assign_manual", "accept_suggestion", "reject_suggestion", "tree", "view"]
