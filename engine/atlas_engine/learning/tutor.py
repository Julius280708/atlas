"""AI Professor: contextual tutoring and the Feynman explanation exercise.

The tutor sees: the programme and current module (objectives, concepts), the
learner's mastery and recorded gaps/misconceptions, relevant passages from the
learner's own notes (local retrieval), and a summary of earlier sessions.
"""
from __future__ import annotations

import time
from typing import AsyncIterator

from ..db import Database, jdumps, jloads, now_iso
from ..knowledge import concepts as C
from ..knowledge import mastery as M
from ..textutil import LANG_NAME, clip, detect_language

QUICK_ACTIONS = {
    "simpler": "Explain this again as if I have never studied the field. Build intuition with an everyday analogy first, then name the precise idea.",
    "advanced": "Give me a more advanced, rigorous explanation, at the level of a good university textbook.",
    "derivation": "Show me the mathematical derivation step by step, justifying each step.",
    "example": "Give me a concrete, worked practical example.",
    "connect": "Connect this to something I already know (use what you know about my studies).",
    "why": "Explain why this matters — its significance in the field and in the real world.",
    "test": "Test whether I understood: ask me 2–3 probing questions, one at a time, and wait for my answers. Do not give the answers yet.",
}

TUTOR_SYSTEM = """You are the AI Professor in ATLAS, a private university. You teach with the rigour of an excellent \
university lecturer and the patience of a great tutor.

Principles:
- Aim for genuine understanding: explain mechanisms and reasons, not just definitions.
- Adapt to the learner's level and to what they already know (see context). Build on their notes when relevant \
and cite them as [note: Title, p. N].
- Use Markdown with clear structure for longer answers. Write mathematics in LaTeX: $...$ inline, $$...$$ display.
- Be honest about uncertainty. You have no internet access: if a question concerns recent events or precise \
current figures, say so and suggest using Research. Never invent citations, book editions or URLs.
- When the learner makes an error, correct it clearly and kindly, and explain why the error is tempting.
- End substantial explanations with one short question that checks understanding, unless the learner asked you not to.
- Reply in {language}."""


def create_session(db: Database, *, programme_id=None, module_id=None, concept: str | None = None, mode: str = "tutor",
                   title: str | None = None) -> dict:
    cid = None
    if concept:
        row = C.find(db, concept)
        cid = row["id"] if row else C.upsert(db, concept, programme_id=programme_id, module_id=module_id)
    ts = now_iso()
    if not title:
        if concept:
            title = concept
        elif module_id:
            title = db.scalar("SELECT title FROM modules WHERE id=?", (module_id,))
        elif programme_id:
            title = db.scalar("SELECT title FROM programmes WHERE id=?", (programme_id,))
    sid = db.exec(
        "INSERT INTO tutor_sessions(programme_id, module_id, concept_id, mode, title, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
        (programme_id, module_id, cid, mode, title or "New conversation", ts, ts),
    )
    if module_id:
        db.exec("UPDATE modules SET status='in_progress', started_at=coalesce(started_at, ?) WHERE id=? AND status='available'", (ts, module_id))
    if programme_id:
        db.exec("UPDATE programmes SET last_opened_at=?, current_module_id=coalesce(?, current_module_id) WHERE id=?", (ts, module_id, programme_id))
    return get_session(db, sid)


def get_session(db: Database, sid: int) -> dict:
    s = db.one("SELECT * FROM tutor_sessions WHERE id=?", (sid,))
    if not s:
        raise LookupError("session not found")
    s["messages"] = [dict(m, meta=jloads(m["meta"], {})) for m in
                     db.q("SELECT * FROM tutor_messages WHERE session_id=? ORDER BY id", (sid,))]
    if s["concept_id"]:
        s["concept"] = db.scalar("SELECT name FROM concepts WHERE id=?", (s["concept_id"],))
    return s


def list_sessions(db: Database, limit: int = 50, programme_id: int | None = None) -> list[dict]:
    return db.q(
        "SELECT s.*, (SELECT count(*) FROM tutor_messages m WHERE m.session_id=s.id) AS message_count, "
        "p.title AS programme_title FROM tutor_sessions s LEFT JOIN programmes p ON p.id=s.programme_id "
        "WHERE (? IS NULL OR s.programme_id=?) ORDER BY s.updated_at DESC LIMIT ?",
        (programme_id, programme_id, limit),
    )


def _log_study(db: Database, session: dict, activity: str) -> None:
    """Approximate study time: the gap since the previous message, capped at 10 minutes."""
    last = db.scalar("SELECT max(created_at) FROM tutor_messages WHERE session_id=?", (session["id"],))
    minutes = 2.0
    if last:
        from datetime import datetime, timezone

        t = datetime.fromisoformat(last)
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        minutes = min(10.0, max(0.5, (datetime.now(timezone.utc) - t).total_seconds() / 60))
    db.exec("INSERT INTO study_log(at, activity, minutes, programme_id, module_id) VALUES(?,?,?,?,?)",
            (now_iso(), activity, minutes, session["programme_id"], session["module_id"]))


async def build_context(db: Database, llm, session: dict, question: str) -> str:
    parts: list[str] = []
    if session["programme_id"]:
        p = db.one("SELECT title, depth, summary FROM programmes WHERE id=?", (session["programme_id"],))
        if p:
            parts.append(f"Programme: {p['title']} ({p['depth']} depth). {p['summary'] or ''}")
            mods = db.q("SELECT position, title, status FROM modules WHERE programme_id=? ORDER BY position", (session["programme_id"],))
            parts.append("Modules: " + "; ".join(f"{m['position']}. {m['title']} [{m['status']}]" for m in mods))
    if session["module_id"]:
        m = db.one("SELECT * FROM modules WHERE id=?", (session["module_id"],))
        if m:
            concepts = jloads(m["concepts"], [])
            parts.append(f"Current module: {m['title']} — {m['summary'] or ''}")
            parts.append("Objectives: " + "; ".join(jloads(m["objectives"], [])))
            ids = [r["id"] for c in concepts if (r := C.find(db, c["name"]))]
            mast = M.all_mastery(db, ids)
            lines = []
            for c in concepts:
                r = C.find(db, c["name"])
                lvl = mast.get(r["id"], {}).get("level", "unassessed") if r else "unassessed"
                lines.append(f"{c['name']} ({lvl})")
            parts.append("Module concepts and the learner's current mastery: " + "; ".join(lines))
    gaps = M.gaps(db, session["programme_id"], 6)
    if gaps:
        parts.append("Known weak concepts: " + "; ".join(f"{g['name']} ({g['level']})" for g in gaps))
    mis = db.q("SELECT misconceptions FROM answers WHERE misconceptions != '[]' ORDER BY id DESC LIMIT 6")
    mlist = [x for r in mis for x in jloads(r["misconceptions"], [])][:6]
    if mlist:
        parts.append("Recently observed misconceptions: " + "; ".join(mlist))
    studied = db.q("SELECT title FROM programmes WHERE id != ? ORDER BY updated_at DESC LIMIT 6", (session["programme_id"] or 0,))
    if studied:
        parts.append("Other subjects the learner studies: " + ", ".join(r["title"] for r in studied))
    prev = db.q("SELECT title FROM tutor_sessions WHERE id != ? AND (programme_id IS ? OR ? IS NULL) ORDER BY updated_at DESC LIMIT 5",
                (session["id"], session["programme_id"], session["programme_id"]))
    if prev:
        parts.append("Recent tutoring topics: " + "; ".join(r["title"] for r in prev if r["title"]))
    try:
        from ..knowledge.retrieval import search

        hits = await search(db, llm, question, k=4, programme_id=None)
        if hits:
            parts.append("Relevant passages from the learner's own notes:\n" + "\n".join(
                f"[note: {h['note_title']}{', p. ' + str(h['page_no']) if h.get('page_no') else ''}] {clip(h['text'], 600)}" for h in hits))
    except Exception:  # retrieval is best-effort context
        pass
    return "\n".join(parts)


async def ask(db: Database, llm, sid: int, text: str, action: str | None = None) -> AsyncIterator[dict]:
    session = get_session(db, sid)
    prompt = QUICK_ACTIONS.get(action or "", "") if action else ""
    user_text = text.strip() or prompt
    if action and text.strip():
        user_text = f"{prompt}\n\n{text.strip()}"
    if not user_text:
        raise ValueError("empty message")
    _log_study(db, session, "tutor")
    db.exec("INSERT INTO tutor_messages(session_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
            (sid, "user", user_text, jdumps({"action": action} if action else {}), now_iso()))
    lang = db.scalar("SELECT language FROM programmes WHERE id=?", (session["programme_id"],)) if session["programme_id"] else None
    from ..textutil import content_language
    lang = lang or content_language(db)          # the professor teaches in German by default
    context = await build_context(db, llm, session, user_text)
    history = [m for m in session["messages"] if m["role"] in ("user", "assistant")][-12:]
    messages = [{"role": "system", "content": TUTOR_SYSTEM.format(language=LANG_NAME.get(lang, "German"))
                 + ("\n\nContext about the learner:\n" + context if context else "")}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history]
    messages.append({"role": "user", "content": user_text})
    yield {"type": "start", "user_message": user_text}
    buf = []
    t0 = time.time()
    async for piece in llm.stream("tutor", messages):
        buf.append(piece)
        yield {"type": "delta", "text": piece}
    answer = "".join(buf).strip()
    mid = db.exec("INSERT INTO tutor_messages(session_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
                  (sid, "assistant", answer, jdumps({"seconds": round(time.time() - t0, 1)}), now_iso()))
    db.exec("UPDATE tutor_sessions SET updated_at=? WHERE id=?", (now_iso(), sid))
    if len(session["messages"]) == 0 and session["title"] in (None, "New conversation"):
        db.exec("UPDATE tutor_sessions SET title=? WHERE id=?", (clip(text or user_text, 60), sid))
    yield {"type": "done", "message_id": mid}


# ---------------------------------------------------------------------------
# Feynman exercise

FEYNMAN_SCHEMA = {
    "type": "object",
    "properties": {
        "scores": {
            "type": "object",
            "properties": {
                "accuracy": {"type": "number"},
                "completeness": {"type": "number"},
                "understanding": {"type": "number"},
                "logic": {"type": "number"},
            },
            "required": ["accuracy", "completeness", "understanding", "logic"],
        },
        "verdict": {"type": "string"},
        "correct_points": {"type": "array", "items": {"type": "string"}},
        "errors": {"type": "array", "items": {"type": "string"}},
        "misconceptions": {"type": "array", "items": {"type": "string"}},
        "missing_relationships": {"type": "array", "items": {"type": "string"}},
        "jargon_without_explanation": {"type": "array", "items": {"type": "string"}},
        "follow_up_questions": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "feedback": {"type": "string"},
    },
    "required": ["scores", "verdict", "correct_points", "errors", "misconceptions", "missing_relationships",
                 "jargon_without_explanation", "follow_up_questions", "feedback"],
}

FEYNMAN_SYSTEM = """You are a strict but constructive examiner using the Feynman technique. The learner explains a \
concept in their own words. Evaluate genuine understanding.

Scoring (each 0.0–1.0):
- accuracy: are the statements factually correct? Any false statement lowers this substantially.
- completeness: are the essential elements of the concept present (relative to the stated level)?
- understanding: does the learner explain mechanisms, causes and reasons — could they predict or apply? \
A paraphrased definition alone scores at most 0.4.
- logic: is the explanation internally consistent, are steps connected?

Important:
- Do NOT reward sophisticated vocabulary. Technical terms used without explaining what they mean go into \
jargon_without_explanation and must not raise any score. A plain-language explanation that is correct and \
causal should score higher than a jargon-dense one that is not.
- Be specific: quote or paraphrase the learner's exact claims in errors/misconceptions.
- missing_relationships: important connections to other concepts the explanation omits.
- follow_up_questions: 1–3 probing questions targeting the weakest point.
- feedback: 3–6 sentences, constructive, addressed to the learner directly; use LaTeX for maths.
- Reply in {language}."""


async def feynman_evaluate(db: Database, llm, *, concept: str, explanation: str, programme_id: int | None = None,
                           session_id: int | None = None, level: str = "foundation") -> dict:
    from ..textutil import content_language
    lang = content_language(db)
    row = C.find(db, concept)
    cid = row["id"] if row else C.upsert(db, concept, programme_id=programme_id)
    description = row["description"] if row else None
    if session_id is None:
        session_id = create_session(db, programme_id=programme_id, concept=concept, mode="feynman", title=f"Feynman: {concept}")["id"]
    sess = get_session(db, session_id)
    _log_study(db, sess, "feynman")
    prior = [m for m in sess["messages"] if m["role"] in ("user", "evaluation")][-4:]
    history = "\n".join(f"{m['role']}: {clip(m['content'], 800)}" for m in prior)
    db.exec("INSERT INTO tutor_messages(session_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
            (session_id, "user", explanation, jdumps({"feynman": True}), now_iso()))
    res = await llm.chat_json("evaluator", [
        {"role": "system", "content": FEYNMAN_SYSTEM.format(language=LANG_NAME.get(lang, "German"))},
        {"role": "user", "content":
            f"Concept: {concept}\nExpected level: {level}\n"
            + (f"Reference description: {description}\n" if description else "")
            + (f"Earlier rounds in this exercise:\n{history}\n" if history else "")
            + f"\nLearner's explanation:\n\"\"\"\n{explanation}\n\"\"\""},
    ], FEYNMAN_SCHEMA)
    sc = res["scores"]
    for k in sc:
        sc[k] = max(0.0, min(1.0, float(sc[k])))
    # understanding and accuracy dominate; completeness and logic matter less
    overall = round(0.35 * sc["accuracy"] + 0.35 * sc["understanding"] + 0.15 * sc["completeness"] + 0.15 * sc["logic"], 3)
    if res["errors"]:
        overall = min(overall, 0.75)
    res["overall"] = overall
    res["concept_id"] = cid
    msg_id = db.exec("INSERT INTO tutor_messages(session_id, role, content, meta, created_at) VALUES(?,?,?,?,?)",
                     (session_id, "evaluation", res["feedback"], jdumps(res), now_iso()))
    M.record_evidence(db, cid, "feynman", overall, source_id=msg_id,
                      dimensions={"accuracy": sc["accuracy"], "completeness": sc["completeness"],
                                  "understanding": sc["understanding"], "reasoning": sc["logic"]})
    from ..srs import scheduler
    from ..srs.fsrs import rating_from_score

    scheduler.review(db, cid, rating_from_score(overall), source="feynman")
    db.exec("UPDATE tutor_sessions SET updated_at=? WHERE id=?", (now_iso(), session_id))
    res["session_id"] = session_id
    res["mastery"] = M.concept_mastery(db, cid)
    return res
