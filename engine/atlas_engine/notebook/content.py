"""V8: the content of any notebook document — typed, Markdown, PDF, scanned or handwritten — as page-tagged segments.

Existing recognition results are always used (corrected page text first, then the transcription, the PDF text layer,
the handwriting studio's LaTeX source); recognition is never re-run here. The whole document is represented: the
digest used for classification samples every page/section, not just the beginning."""
from __future__ import annotations

import hashlib
import re

from ..db import Database

PAGE_MARK = re.compile(r"^% ===== Originalseite (\d+) =====\s*$", re.M)


def hw_pages_text(tex: str) -> list[tuple[int | None, str]]:
    """The handwriting studio's LaTeX split at its page markers → [(page, plain text)] (maths kept as LaTeX)."""
    from ..handwriting.pipeline import detex
    m = re.search(r"\\begin\{document\}(.*)\\end\{document\}", tex, re.S)
    body = m.group(1) if m else tex
    marks = list(PAGE_MARK.finditer(body))
    if not marks:
        return [(None, detex(tex))]
    out = []
    pre = body[:marks[0].start()]
    if detex(pre).strip():
        out.append((None, detex(pre)))
    for k, mk in enumerate(marks):
        part = body[mk.end(): marks[k + 1].start() if k + 1 < len(marks) else len(body)]
        out.append((int(mk.group(1)), detex(part)))
    return out


def hw_body(tex: str) -> str:
    """Markdown body of a handwritten document's note: page markers the structure parser understands."""
    return "\n\n".join((f"<!-- page {p} -->\n" if p else "") + t for p, t in hw_pages_text(tex) if t.strip())


_HEADING = re.compile(r"^(#{1,6})\s+(.+)$")


def segments(db: Database, note_id: int) -> list[dict]:
    """[{page, section, text}] in reading order — the complete document."""
    n = db.one("SELECT title, body, document, origin FROM notes WHERE id=?", (note_id,))
    if not n:
        return []
    pages = db.q("SELECT page_no, corrected, transcription, text_layer FROM note_pages WHERE note_id=? ORDER BY page_no", (note_id,))
    out: list[dict] = []
    if pages and n["origin"] == "import":
        for p in pages:
            t = p["corrected"] or p["transcription"] or p["text_layer"] or ""
            out += _split_sections(t, p["page_no"])
        if out:
            return out
    body = n["body"] or ""
    page = None
    buf: list[str] = []
    for chunk in re.split(r"(<!-- page \d+ -->)", body):
        m = re.match(r"<!-- page (\d+) -->", chunk)
        if m:
            if buf:
                out += _split_sections("\n".join(buf), page)
                buf = []
            page = int(m.group(1))
        else:
            buf.append(chunk)
    if buf:
        out += _split_sections("\n".join(buf), page)
    return out


def _split_sections(text: str, page: int | None) -> list[dict]:
    out, section, cur = [], None, []
    for ln in (text or "").split("\n"):
        h = _HEADING.match(ln.strip())
        if h:
            if "".join(cur).strip():
                out.append({"page": page, "section": section, "text": "\n".join(cur).strip()})
            section, cur = h.group(2).strip(" #*"), []
        else:
            cur.append(ln)
    if "".join(cur).strip() or section:
        out.append({"page": page, "section": section, "text": "\n".join(cur).strip()})
    return out


def full_text(segs: list[dict]) -> str:
    return "\n\n".join(((s["section"] + "\n") if s.get("section") else "") + s["text"] for s in segs)


def content_hash(text: str) -> str:
    norm = re.sub(r"[\W_]+", " ", (text or "").lower()).strip()
    return hashlib.sha1(norm.encode()).hexdigest()


_FORMULA = re.compile(r"\$\$(.+?)\$\$|\$([^$\n]+?)\$", re.S)


def formulas(text: str) -> list[str]:
    """Every $…$ / $$…$$ in order (one-letter formulas like $F$ are consumed too, so pairs never shift), ≥ 3 chars."""
    return [(a or b).strip() for a, b in _FORMULA.findall(text or "") if len((a or b).strip()) >= 3]


def digest(title: str, segs: list[dict], budget: int = 7000) -> tuple[str, list[dict]]:
    """A representation of the WHOLE document within `budget` characters: the outline (every heading), then every
    segment numbered with its page, its opening text and its formulas; long documents get a shorter excerpt per segment
    instead of being cut off after the first pages. Returns (text, the numbered segments)."""
    segs = [s for s in segs if s["text"].strip() or s.get("section")]
    if not segs:
        return title or "", []
    # merge very small segments into their predecessor on the same page (one heading per line otherwise)
    merged: list[dict] = []
    for s in segs:
        if merged and len(s["text"]) < 80 and not s.get("section") and merged[-1]["page"] == s["page"]:
            merged[-1] = {**merged[-1], "text": merged[-1]["text"] + "\n" + s["text"]}
        else:
            merged.append(dict(s))
    segs = merged
    # at most 60 segments: neighbours on the same page are combined first
    while len(segs) > 60:
        nxt = []
        for k in range(0, len(segs), 2):
            pair = segs[k:k + 2]
            if len(pair) == 2:
                nxt.append({"page": pair[0]["page"], "section": pair[0].get("section") or pair[1].get("section"),
                            "text": pair[0]["text"] + "\n" + ((pair[1]["section"] + ": ") if pair[1].get("section") else "") + pair[1]["text"]})
            else:
                nxt.append(pair[0])
        segs = nxt
    heads = [s["section"] for s in segs if s.get("section")]
    outline = ("Gliederung: " + " | ".join(dict.fromkeys(heads)))[:900] if heads else ""
    prefixes = [f"[{i}] ({('S. ' + str(s['page'])) if s.get('page') else '—'}"
                f"{', ' + s['section'][:60] if s.get('section') else ''}) " for i, s in enumerate(segs, 1)]
    fixed = len(outline) + len(title or "") + 20 + sum(len(p) + 2 for p in prefixes)
    per = max(80, (budget - fixed) // len(segs))
    lines = [f"Titel: {title}" if title else "", outline]
    for i, s in enumerate(segs):
        t = re.sub(r"\s+", " ", s["text"]).strip()
        body = t[:per] + ("…" if len(t) > per else "")
        room = per - len(body)
        fs = [f for f in formulas(s["text"]) if f not in body][:3]
        extra = ""
        for f in fs:                                   # formulas beyond the excerpt, only within the segment's share
            add = ("; " if extra else " Formeln: ") + "$" + f[:80] + "$"
            if len(extra) + len(add) > room:
                break
            extra += add
        lines.append(prefixes[i] + body + extra)
    return "\n".join(x for x in lines if x), segs
