"""Question generation and examination.

Grounding
  * From notes: questions are generated from numbered excerpts of the learner's
    own notes (with page numbers). Each question must name the excerpt it is
    based on; questions that cannot be mapped to a real excerpt are discarded.
  * From a module/programme: questions are grounded in the module's stated
    objectives, concepts (with descriptions) and the learner's linked notes.
  * Revision: due concepts from spaced repetition.

Grading is multi-dimensional (accuracy, completeness, reasoning, understanding,
application). Every answer becomes evidence for its concept's mastery and an
FSRS review; self-reported confidence is recorded to measure calibration.
"""
from __future__ import annotations

import random
import re

from ..db import Database, jdumps, jloads, now_iso
from ..srs import scheduler
from ..srs.fsrs import rating_from_score
from ..textutil import LANG_NAME, clip, concept_key, detect_language
from . import concepts as C
from . import mastery as M

KINDS = {
    "quick": {"n": 5, "label": "Quick test", "difficulty": "mixed", "mix": ["mcq", "mcq", "definition", "explain", "apply"]},
    "chapter": {"n": 8, "label": "Chapter examination", "difficulty": "mixed",
                "mix": ["mcq", "mcq", "definition", "open", "math", "explain", "compare", "apply"]},
    "subject": {"n": 12, "label": "Subject examination", "difficulty": "mixed",
                "mix": ["mcq", "mcq", "mcq", "definition", "open", "open", "math", "math", "explain", "compare", "apply", "apply"]},
    "university": {"n": 8, "label": "University-level examination", "difficulty": "hard",
                   "mix": ["open", "math", "math", "explain", "compare", "apply", "apply", "open"]},
    "difficult": {"n": 8, "label": "Difficult examination", "difficulty": "hard",
                  "mix": ["math", "apply", "apply", "compare", "open", "explain", "math", "mcq"]},
    "revision": {"n": 8, "label": "Revision", "difficulty": "mixed", "mix": ["mcq", "explain", "definition", "apply"]},
    "placement": {"n": 8, "label": "Placement test", "difficulty": "mixed",
                  "mix": ["mcq", "mcq", "definition", "explain", "math", "apply", "compare", "open"]},
    "practice": {"n": 6, "label": "Targeted practice", "difficulty": "mixed", "mix": ["explain", "math", "apply", "mcq", "definition", "compare"]},
}

QTYPE_GUIDE = {
    "mcq": "multiple choice with exactly 4 options, one correct; distractors must be plausible misconceptions",
    "open": "an open question requiring a reasoned answer of a few sentences",
    "definition": "ask for a precise definition of a term",
    "math": "a mathematical exercise (calculation or short derivation) with a definite result; give numbers",
    "explain": "ask the learner to explain a concept in their own words, as to a beginner",
    "compare": "ask to compare or contrast two concepts (similarities, differences, when each applies)",
    "apply": "apply a concept to a new, concrete situation not described in the material",
}

QUESTION_SCHEMA = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": list(QTYPE_GUIDE)},
                    "prompt": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                    "correct_option": {"type": "integer"},
                    "answer": {"type": "string"},
                    "rubric": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
                    "concept": {"type": "string"},
                    "source": {"type": "integer"},
                    "difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]},
                },
                "required": ["type", "prompt", "options", "correct_option", "answer", "rubric", "concept", "source", "difficulty"],
            },
        }
    },
    "required": ["questions"],
}

GRADE_SCHEMA = {
    "type": "object",
    "properties": {
        "accuracy": {"type": "number"},
        "completeness": {"type": "number"},
        "reasoning": {"type": "number"},
        "understanding": {"type": "number"},
        "application": {"type": "number"},
        "overall": {"type": "number"},
        "covered": {"type": "array", "items": {"type": "string"}},
        "missing": {"type": "array", "items": {"type": "string"}},
        "misconceptions": {"type": "array", "items": {"type": "string"}},
        "feedback": {"type": "string"},
    },
    "required": ["accuracy", "completeness", "reasoning", "understanding", "application", "overall", "covered", "missing",
                 "misconceptions", "feedback"],
}

DIM_RELEVANCE = {  # which dimensions a question type actually measures
    "mcq": ["accuracy", "understanding"],
    "definition": ["accuracy", "completeness"],
    "open": ["accuracy", "completeness", "reasoning", "understanding"],
    "math": ["accuracy", "reasoning", "application"],
    "explain": ["accuracy", "completeness", "understanding"],
    "compare": ["accuracy", "understanding", "reasoning"],
    "apply": ["accuracy", "application", "reasoning"],
}


# ---------------------------------------------------------------------------
# Source material

def _note_sources(db: Database, note_id: int, limit: int = 24) -> list[dict]:
    rows = db.q("SELECT c.id, c.page_no, c.section, c.text, c.kind, n.title FROM chunks c JOIN notes n ON n.id=c.note_id "
                "WHERE c.note_id=? AND c.kind != 'ai' ORDER BY c.position", (note_id,))
    if not rows:
        note = db.one("SELECT title, body FROM notes WHERE id=?", (note_id,))
        if not note or not (note["body"] or "").strip():
            return []
        return [{"ref": {"note_id": note_id, "note_title": note["title"]}, "text": clip(note["body"], 6000), "label": note["title"]}]
    # prefer definitions/theorems/equations, then the rest, spread across the document
    pri = [r for r in rows if r["kind"] in ("definition", "theorem", "equation", "example")]
    rest = [r for r in rows if r not in pri]
    picked = pri[:limit] + rest[: max(0, limit - len(pri))]
    picked.sort(key=lambda r: r["id"])
    return [{"ref": {"note_id": note_id, "note_title": r["title"], "page_no": r["page_no"], "chunk_id": r["id"],
                     "section": r["section"], "excerpt": clip(r["text"], 300)},
             "text": r["text"], "label": f"{r['title']}" + (f", p. {r['page_no']}" if r["page_no"] else "") + (f", {r['section']}" if r["section"] else "")}
            for r in picked]


def _module_sources(db: Database, module_id: int) -> list[dict]:
    m = db.one("SELECT * FROM modules WHERE id=?", (module_id,))
    if not m:
        return []
    out = []
    for c in jloads(m["concepts"], []):
        out.append({"ref": {"module_id": module_id, "module_title": m["title"], "concept": c["name"]},
                    "text": f"Concept: {c['name']} — {c.get('description', '')}", "label": f"Module “{m['title']}”: {c['name']}",
                    "concept": c["name"]})
    objectives = jloads(m["objectives"], [])
    if objectives:
        out.append({"ref": {"module_id": module_id, "module_title": m["title"], "objectives": True},
                    "text": "Learning objectives: " + "; ".join(objectives), "label": f"Module “{m['title']}”: objectives"})
    for ex in jloads(m["exercises"], [])[:3]:
        out.append({"ref": {"module_id": module_id, "module_title": m["title"], "exercise": True},
                    "text": "Exercise from the module: " + ex["prompt"], "label": f"Module “{m['title']}”: exercises"})
    # the learner's notes linked to this module/programme
    for n in db.q("SELECT id FROM notes WHERE module_id=? OR (programme_id=? AND module_id IS NULL) LIMIT 3", (module_id, m["programme_id"])):
        out += _note_sources(db, n["id"], limit=6)
    return out


def _programme_sources(db: Database, programme_id: int) -> list[dict]:
    out = []
    for m in db.q("SELECT id FROM modules WHERE programme_id=? AND status != 'pending' ORDER BY position", (programme_id,)):
        out += [s for s in _module_sources(db, m["id"]) if "concept" in s["ref"]][:4]
    return out


def _concept_sources(db: Database, concept_ids: list[int]) -> list[dict]:
    out = []
    for cid in concept_ids:
        c = db.one("SELECT c.*, m.title AS module_title FROM concepts c LEFT JOIN modules m ON m.id=c.module_id WHERE c.id=?", (cid,))
        if not c:
            continue
        passages = db.q("SELECT c2.id, c2.page_no, c2.text, n.title, n.id AS note_id FROM note_concepts nc JOIN chunks c2 ON c2.note_id=nc.note_id "
                        "JOIN notes n ON n.id=nc.note_id WHERE nc.concept_id=? AND (c2.text LIKE ? ) LIMIT 1", (cid, f"%{c['name'][:20]}%"))
        text = f"Concept: {c['name']} — {c['description'] or ''}"
        ref = {"concept_id": cid, "concept": c["name"], "module_title": c["module_title"]}
        if passages:
            p = passages[0]
            text += f"\nFrom the learner's notes: {clip(p['text'], 600)}"
            ref.update({"note_id": p["note_id"], "note_title": p["title"], "page_no": p["page_no"], "chunk_id": p["id"], "excerpt": clip(p["text"], 300)})
        out.append({"ref": ref, "text": text, "label": c["name"], "concept": c["name"]})
    return out


# ---------------------------------------------------------------------------
# Generation

def create(db: Database, kind: str, *, programme_id=None, module_id=None, note_id=None, concept_ids=None, title=None) -> int:
    if kind not in KINDS:
        raise ValueError(f"unknown exam kind {kind}")
    if not title:
        what = None
        if note_id:
            what = db.scalar("SELECT title FROM notes WHERE id=?", (note_id,))
        elif module_id:
            what = db.scalar("SELECT title FROM modules WHERE id=?", (module_id,))
        elif programme_id:
            what = db.scalar("SELECT title FROM programmes WHERE id=?", (programme_id,))
        title = f"{KINDS[kind]['label']}" + (f": {what}" if what else "")
    if module_id and not programme_id:
        programme_id = db.scalar("SELECT programme_id FROM modules WHERE id=?", (module_id,))
    return db.exec("INSERT INTO exams(kind, title, programme_id, module_id, note_id, status, result, created_at) VALUES(?,?,?,?,?,?,?,?)",
                   (kind, title, programme_id, module_id, note_id, "generating", jdumps({"concept_ids": concept_ids or []}), now_iso()))


async def generate(db: Database, llm, exam_id: int, progress) -> dict:
    e = db.one("SELECT * FROM exams WHERE id=?", (exam_id,))
    spec = KINDS[e["kind"]]
    concept_ids = jloads(e["result"], {}).get("concept_ids") or []
    if e["kind"] == "revision" and not concept_ids:
        concept_ids = [c["concept_id"] for c in scheduler.due(db, spec["n"], horizon_days=0.5)]
    if e["kind"] == "practice" and not concept_ids:
        concept_ids = [g["concept_id"] for g in M.gaps(db, e["programme_id"], spec["n"])]
    if e["note_id"]:
        sources = _note_sources(db, e["note_id"])
    elif concept_ids:
        sources = _concept_sources(db, concept_ids)
    elif e["module_id"]:
        sources = _module_sources(db, e["module_id"])
    elif e["programme_id"]:
        sources = _programme_sources(db, e["programme_id"])
    else:
        sources = []
    if not sources:
        db.exec("UPDATE exams SET status='failed' WHERE id=?", (exam_id,))
        raise RuntimeError("Es gibt noch kein Material für Fragen (leere Notiz, ungeschriebenes Modul oder keine fälligen Konzepte).")
    from ..textutil import content_language
    lang = content_language(db)               # questions in German by default, also for English notes
    if e["programme_id"]:
        lang = db.scalar("SELECT language FROM programmes WHERE id=?", (e["programme_id"],)) or lang
    level = db.scalar("SELECT depth FROM programmes WHERE id=?", (e["programme_id"],)) if e["programme_id"] else "foundation"
    mix = list(spec["mix"])[: spec["n"]]
    progress(0.1, f"{len(mix)} Fragen werden geschrieben")
    excerpts = "\n\n".join(f"[{i}] ({s['label']})\n{clip(s['text'], 900)}" for i, s in enumerate(sources))
    weak = M.gaps(db, e["programme_id"], 5)
    weak_line = ("The learner is weak in: " + ", ".join(g["name"] for g in weak) + ". Include questions on these where the material allows.\n") if weak else ""
    mis = [x for r in db.q("SELECT misconceptions FROM answers WHERE misconceptions != '[]' ORDER BY id DESC LIMIT 10") for x in jloads(r["misconceptions"], [])][:5]
    out = await llm.chat_json("evaluator", [
        {"role": "system", "content": "You are a university examiner. Write questions that test genuine understanding, grounded "
         "STRICTLY in the numbered source excerpts: every question must be answerable from its source excerpt (plus general "
         "knowledge a student at this level is expected to have), and 'source' must be the excerpt number it is based on. "
         "Never ask about content that is not in the excerpts. Use LaTeX ($...$) for mathematics. For mcq: 4 options, "
         "correct_option is the 0-based index; for other types options=[] and correct_option=-1. 'answer' is a model answer; "
         "'rubric' lists the key points a full answer must contain. 'concept' names the concept tested (as named in the excerpt). "
         "Never mention excerpt numbers or 'the source' in the question text — the learner does not see them."},
        {"role": "user", "content": f"Examination: {spec['label']} (level: {level}; difficulty: {spec['difficulty']}).\n"
         f"Write exactly {len(mix)} questions with these types in this order: {', '.join(mix)}.\n"
         + "\n".join(f"- {t}: {QTYPE_GUIDE[t]}" for t in dict.fromkeys(mix)) + "\n"
         + weak_line + (f"Known misconceptions to probe: {'; '.join(mis)}\n" if mis else "")
         + f"Spread the questions over different excerpts. Write in {LANG_NAME.get(lang, 'German')}.\n\nSource excerpts:\n{excerpts}"},
    ], QUESTION_SCHEMA, options={"num_ctx": 16384})
    progress(0.85, "Fragen werden mit ihren Quellen abgeglichen")
    kept = []
    for q in out.get("questions", []):
        src = q.get("source")
        if not isinstance(src, int) or not 0 <= src < len(sources):
            continue                                    # unmapped → not grounded → discard
        if q["type"] == "mcq":
            opts = [o for o in q.get("options", []) if str(o).strip()]
            if len(opts) < 3 or not 0 <= q.get("correct_option", -1) < len(opts):
                continue
            q["options"] = opts
        q["prompt"] = strip_source_mentions(q["prompt"])
        if not q["prompt"].strip():
            continue
        kept.append((q, sources[src]))
    if not kept:
        db.exec("UPDATE exams SET status='failed' WHERE id=?", (exam_id,))
        raise RuntimeError("Das Modell konnte aus diesem Material keine belegbaren Fragen erzeugen.")
    with db.tx() as c:
        for pos, (q, s) in enumerate(kept):
            cname = q.get("concept") or s.get("concept") or ""
            crow = C.find(db, cname) if cname else None
            if crow is None and s["ref"].get("concept_id"):
                crow = {"id": s["ref"]["concept_id"]}
            if crow is None and cname and len(concept_key(cname)) >= 2:
                cid = c.execute("INSERT OR IGNORE INTO concepts(name, key, programme_id, module_id, created_at) VALUES(?,?,?,?,?)",
                                (cname, concept_key(cname), e["programme_id"], e["module_id"], now_iso())).lastrowid
                crow = {"id": cid or c.execute("SELECT id FROM concepts WHERE key=?", (concept_key(cname),)).fetchone()[0]}
            if crow and s["ref"].get("note_id"):
                # concepts tested from a note belong to that note (and its programme) in the graph
                c.execute("INSERT OR IGNORE INTO note_concepts(note_id, concept_id) VALUES(?,?)", (s["ref"]["note_id"], crow["id"]))
                c.execute("UPDATE concepts SET programme_id=coalesce(programme_id, (SELECT programme_id FROM notes WHERE id=?)) WHERE id=?",
                          (s["ref"]["note_id"], crow["id"]))
            options = q["options"] if q["type"] == "mcq" else []
            answer_key = str(q.get("correct_option")) if q["type"] == "mcq" else q.get("answer", "")
            c.execute("INSERT INTO questions(exam_id, position, qtype, prompt, options, answer_key, rubric, concept_id, concept_name, difficulty, source_ref) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (exam_id, pos, q["type"], q["prompt"], jdumps(options), answer_key,
                       jdumps({"points": q.get("rubric", []), "model_answer": q.get("answer", "")}),
                       crow["id"] if crow else None, cname, q.get("difficulty"), jdumps(s["ref"])))
        c.execute("UPDATE exams SET status='open' WHERE id=?", (exam_id,))
    return {"exam_id": exam_id, "questions": len(kept), "discarded": len(out.get("questions", [])) - len(kept)}


def strip_source_mentions(text: str) -> str:
    t = re.sub(r"\s*\((?:see |from |per )?(?:source|excerpt|quelle|auszug)\s*\[?\d+\]?\)", "", text, flags=re.I)
    t = re.sub(r"^(?:based on|according to|laut|gemäß)\s+(?:source|excerpt|quelle|auszug)\s*\[?\d+\]?,?\s*", "", t, flags=re.I)
    t = re.sub(r"\b(?:in|from)\s+(?:source|excerpt)\s*\[\d+\]", "in your notes", t, flags=re.I)
    t = re.sub(r"(?:source|excerpt|quelle)\s*\[\d+\]", "your notes", t, flags=re.I)
    return t[:1].upper() + t[1:] if t else t


# ---------------------------------------------------------------------------
# Taking and grading

def view(db: Database, exam_id: int, reveal: bool | None = None) -> dict:
    e = db.one("SELECT * FROM exams WHERE id=?", (exam_id,))
    if not e:
        raise LookupError("exam not found")
    e["result"] = jloads(e["result"], {})
    graded = e["status"] == "graded"
    reveal = graded if reveal is None else reveal
    qs = db.q("SELECT * FROM questions WHERE exam_id=? ORDER BY position", (exam_id,))
    answers = {a["question_id"]: a for a in db.q("SELECT a.* FROM answers a JOIN questions q ON q.id=a.question_id WHERE q.exam_id=?", (exam_id,))}
    for q in qs:
        q["prompt"] = strip_source_mentions(q["prompt"])
        q["options"] = jloads(q["options"], [])
        q["source_ref"] = jloads(q["source_ref"], {})
        rub = jloads(q["rubric"], {})
        if reveal:
            q["rubric"] = rub
            q["correct_option"] = int(q["answer_key"]) if q["qtype"] == "mcq" and str(q["answer_key"]).lstrip("-").isdigit() else None
        else:
            q["rubric"] = None
            q["answer_key"] = None
            q["correct_option"] = None
        a = answers.get(q["id"])
        if a:
            a["scores"] = jloads(a["scores"], {})
            a["misconceptions"] = jloads(a["misconceptions"], [])
            if not reveal:
                a = {"response": a["response"], "confidence": a["confidence"]}
        q["answer"] = a
    e["questions"] = qs
    return e


def save_answer(db: Database, exam_id: int, question_id: int, response: str, confidence: int | None) -> None:
    if db.scalar("SELECT status FROM exams WHERE id=?", (exam_id,)) not in ("open", "submitted"):
        raise ValueError("Diese Prüfung ist abgeschlossen.")
    db.exec("INSERT INTO answers(question_id, response, confidence) VALUES(?,?,?) "
            "ON CONFLICT(question_id) DO UPDATE SET response=excluded.response, confidence=excluded.confidence",
            (question_id, response, confidence))


async def grade_answer(llm, q: dict, response: str, lang: str) -> dict:
    if q["qtype"] == "mcq":
        try:
            chosen = int(response)
        except (TypeError, ValueError):
            chosen = -1
        correct = int(q["answer_key"])
        ok = chosen == correct
        opts = jloads(q["options"], [])
        return {"accuracy": 1.0 if ok else 0.0, "understanding": 1.0 if ok else 0.0, "overall": 1.0 if ok else 0.0,
                "covered": [], "missing": [], "misconceptions": [] if ok or not (0 <= chosen < len(opts)) else [f"Chose: {opts[chosen]}"],
                "feedback": ("Correct." if ok else f"The correct answer is: {opts[correct] if 0 <= correct < len(opts) else '?'}") +
                            ((" " + jloads(q["rubric"], {}).get("model_answer", "")) if jloads(q["rubric"], {}).get("model_answer") else "")}
    if not response.strip():
        return {"accuracy": 0, "completeness": 0, "reasoning": 0, "understanding": 0, "application": 0, "overall": 0,
                "covered": [], "missing": jloads(q["rubric"], {}).get("points", []), "misconceptions": [], "feedback": "No answer given."}
    rub = jloads(q["rubric"], {})
    ref = jloads(q["source_ref"], {})
    dims = DIM_RELEVANCE.get(q["qtype"], list(DIM_RELEVANCE["open"]))
    out = await llm.chat_json("evaluator", [
        {"role": "system", "content": "You grade a student's answer strictly and fairly against the rubric and model answer. "
         "Score each dimension 0.0–1.0: accuracy (no false statements), completeness (rubric points covered), reasoning "
         "(valid steps/justification), understanding (mechanism and meaning, not memorised wording), application (using the "
         f"idea correctly in the situation). Only these dimensions matter for this question type: {', '.join(dims)}; score the "
         "others 0.0 — they are ignored. Do NOT reward vocabulary that is not explained; a correct plain-language answer "
         "beats an impressive-sounding vague one. For calculations, check the final result and the method; a right method "
         "with an arithmetic slip still earns reasoning credit. overall: your holistic 0–1 judgement. misconceptions: specific "
         f"wrong beliefs revealed by the answer (empty if none). feedback: 2–4 sentences addressed to the student, in {LANG_NAME.get(lang, 'German')}, "
         "with the correct reasoning where they went wrong. Use $LaTeX$ for maths."},
        {"role": "user", "content": f"Question ({q['qtype']}): {q['prompt']}\nRubric points: {rub.get('points')}\n"
         f"Model answer: {rub.get('model_answer')}\n"
         + (f"Source excerpt the question is based on: {ref.get('excerpt')}\n" if ref.get("excerpt") else "")
         + f"\nStudent's answer:\n\"\"\"\n{response}\n\"\"\""},
    ], GRADE_SCHEMA)
    for k in ("accuracy", "completeness", "reasoning", "understanding", "application", "overall"):
        out[k] = max(0.0, min(1.0, float(out.get(k, 0))))
    relevant = [out[d] for d in dims]
    combined = 0.5 * (sum(relevant) / len(relevant)) + 0.5 * out["overall"]
    if out.get("misconceptions"):
        combined = min(combined, 0.7)
    out["overall"] = round(combined, 3)
    out["dimensions_used"] = dims
    return out


async def grade(db: Database, llm, exam_id: int, progress) -> dict:
    e = db.one("SELECT * FROM exams WHERE id=?", (exam_id,))
    db.exec("UPDATE exams SET status='submitted', submitted_at=? WHERE id=?", (now_iso(), exam_id))
    lang = (db.scalar("SELECT language FROM programmes WHERE id=?", (e["programme_id"],)) if e["programme_id"] else None) or \
           __import__("atlas_engine.textutil", fromlist=["content_language"]).content_language(db)
    qs = db.q("SELECT * FROM questions WHERE exam_id=? ORDER BY position", (exam_id,))
    per_concept: dict[int, list[float]] = {}
    dims_total: dict[str, list[float]] = {}
    scores = []
    for i, q in enumerate(qs):
        progress(0.05 + 0.85 * i / len(qs), f"Antwort {i + 1} von {len(qs)} wird bewertet", step=i, steps=len(qs))
        a = db.one("SELECT * FROM answers WHERE question_id=?", (q["id"],))
        response = a["response"] if a else ""
        conf = a["confidence"] if a else None
        g = await grade_answer(llm, q, response, lang)
        dims = {d: g[d] for d in g.get("dimensions_used", DIM_RELEVANCE.get(q["qtype"], [])) if d in g}
        db.exec("INSERT INTO answers(question_id, response, confidence, scores, score, feedback, misconceptions, evaluated_at) "
                "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(question_id) DO UPDATE SET scores=excluded.scores, score=excluded.score, "
                "feedback=excluded.feedback, misconceptions=excluded.misconceptions, evaluated_at=excluded.evaluated_at",
                (q["id"], response, conf, jdumps({**dims, "covered": g.get("covered", []), "missing": g.get("missing", [])}),
                 g["overall"], g["feedback"], jdumps(g.get("misconceptions", [])), now_iso()))
        scores.append(g["overall"])
        for d, v in dims.items():
            dims_total.setdefault(d, []).append(v)
        if q["concept_id"]:
            per_concept.setdefault(q["concept_id"], []).append(g["overall"])
            source = "placement" if e["kind"] == "placement" else ("review" if e["kind"] == "revision" else "exam")
            M.record_evidence(db, q["concept_id"], source, g["overall"], source_id=q["id"], dimensions=dims, confidence=conf)
    progress(0.92, "Beherrschung und Wiederholungsplan werden aktualisiert")
    concept_rows = []
    for cid, vals in per_concept.items():
        avg = sum(vals) / len(vals)
        conf_vals = [r["confidence"] for r in db.q("SELECT a.confidence FROM answers a JOIN questions q ON q.id=a.question_id WHERE q.exam_id=? AND q.concept_id=? AND a.confidence IS NOT NULL", (exam_id, cid))]
        conf = round(sum(conf_vals) / len(conf_vals)) if conf_vals else None
        scheduler.review(db, cid, rating_from_score(avg, conf), source=e["kind"])
        name = db.scalar("SELECT name FROM concepts WHERE id=?", (cid,))
        concept_rows.append({"concept_id": cid, "name": name, "score": round(avg, 3), "mastery": M.concept_mastery(db, cid)})
    overall = round(sum(scores) / len(scores), 3) if scores else 0.0
    answered = db.scalar("SELECT count(*) FROM answers a JOIN questions q ON q.id=a.question_id WHERE q.exam_id=? AND trim(a.response) != ''", (exam_id,))
    calib = [(a["confidence"] - 1) / 3 - a["score"] for a in db.q(
        "SELECT a.confidence, a.score FROM answers a JOIN questions q ON q.id=a.question_id WHERE q.exam_id=? AND a.confidence IS NOT NULL", (exam_id,))]
    result = {
        "overall": overall,
        "answered": answered, "total": len(qs),
        "dimensions": {d: round(sum(v) / len(v), 3) for d, v in dims_total.items()},
        "concepts": sorted(concept_rows, key=lambda r: r["score"]),
        "calibration": round(sum(calib) / len(calib), 3) if calib else None,
        "strengths": [r["name"] for r in concept_rows if r["score"] >= 0.8],
        "weaknesses": [r["name"] for r in concept_rows if r["score"] < 0.6],
        "concept_ids": jloads(e["result"], {}).get("concept_ids", []),
    }
    # adaptive curriculum consequences
    if e["kind"] == "placement" and e["module_id"]:
        if overall >= 0.8:
            from ..learning.curriculum import set_module_status
            set_module_status(db, e["module_id"], "skipped")
            result["placement"] = "passed — module marked as skipped; its concepts enter spaced repetition"
        else:
            result["placement"] = "not passed — work through the module (your weak concepts are highlighted)"
        db.exec("UPDATE modules SET placement_score=? WHERE id=?", (overall, e["module_id"]))
    elif e["kind"] == "chapter" and e["module_id"] and overall < 0.5:
        result["struggling"] = True
    duration = max(5.0, 2.5 * len(qs))
    db.exec("INSERT INTO study_log(at, activity, minutes, programme_id, module_id) VALUES(?,?,?,?,?)",
            (now_iso(), "exam", duration, e["programme_id"], e["module_id"]))
    db.exec("UPDATE exams SET status='graded', graded_at=?, result=? WHERE id=?", (now_iso(), jdumps(result), exam_id))
    return result


def list_exams(db: Database, limit: int = 100) -> list[dict]:
    rows = db.q("SELECT e.id, e.kind, e.title, e.status, e.created_at, e.graded_at, e.programme_id, e.module_id, e.note_id, e.result, "
                "(SELECT count(*) FROM questions q WHERE q.exam_id=e.id) AS question_count FROM exams e ORDER BY e.id DESC LIMIT ?", (limit,))
    for r in rows:
        res = jloads(r.pop("result"), {})
        r["overall"] = res.get("overall")
    return rows
