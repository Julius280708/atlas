"""Personal handwriting profile.

What this is — and what it is not:
  * NOT model fine-tuning. The vision model's weights are never changed here. (Fine-tuning a 9B vision model is
    not feasible on a 16 GB Mac; the equation reader could be fine-tuned once enough confirmed equations exist,
    see training.py.)
  * It IS personalisation from confirmed examples, applied at recognition time:
      1. vocabulary     words from confirmed transcriptions; an uncertain reading is replaced by one of the
                        model's own alternatives only when that alternative is a confirmed word of this writer
      2. misreadings    pairs (machine reading → confirmed text) from corrections; shown to the model as known
                        misreadings and applied to uncertain readings that match exactly
      3. examples       confirmed crops with their transcription are put in front of the page as earlier
                        conversation turns, so the model sees this writer's letter shapes (in-context learning)
      4. symbol notes   confirmed maths corrections → recurring symbol confusions (e.g. v read as ν)
Only samples with status 'confirmed' (explicitly confirmed or corrected by the learner) are ever used. Machine
readings are never treated as verified.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ..db import Database, jdumps, jloads, now_iso

WORD = re.compile(r"[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß\-]{1,}")
MAX_EXAMPLES = 3                 # few-shot examples per reading
# What of the profile reaches the reader (setting hw.profile_mode):
#   text           confirmed vocabulary, abbreviations, word corrections — no maths notes, no images
#   text_math      + confirmed symbol corrections (prompt) and known confusions (consensus check) — no images
#   text_math_img  + confirmed formula crops as image examples, ONLY for isolated formula lines
#   legacy         every line gets image examples (behaviour up to tag pre-profile-noimg; measured: copies text from
#                  the examples into unrelated pages)
PROFILE_MODES = ("text", "text_math", "text_math_img", "legacy")
DEFAULT_MODE = "text_math"
POOL_PER_CLASS = 3               # examples kept per class (maths / text) so each line gets examples of its own kind
MATH_SEG = re.compile(r"\$[^$]*\$|\\\[.*?\\\]|\\\(.*?\\\)", re.S)


def example_class(text: str, kind: str = "line") -> str:
    """'math' for formula lines, 'text' for written sentences. Measured reason: on a German prose page (Religion) the
    maths-only few-shot examples raised CER from 0.08 to 0.31, so a prose line must be shown prose examples."""
    t = (text or "").strip()
    if not t:
        return "text"
    if kind in ("equation", "symbol"):
        return "math"
    inside = sum(m.end() - m.start() for m in MATH_SEG.finditer(t))
    words = len(re.findall(r"[A-Za-zÄÖÜäöüß]{4,}", MATH_SEG.sub(" ", t)))
    if inside >= 0.5 * len(t) and words <= 3:
        return "math"
    signal = len(re.findall(r"[=<>+^_]|\\(frac|sqrt|sum|int|cdot|Rightarrow)", t))
    return "math" if signal >= 3 and words <= 2 else "text"


@dataclass
class Profile:
    vocabulary: Counter = field(default_factory=Counter)
    misreadings: dict[str, tuple[str, int]] = field(default_factory=dict)    # wrong → (right, count)
    symbol_notes: list[tuple[str, str, int]] = field(default_factory=list)   # (machine, confirmed, count)
    examples: list[dict] = field(default_factory=list)                       # {"image": Path, "text", "kind"}
    confirmed: int = 0
    mode: str = DEFAULT_MODE

    @property
    def empty(self) -> bool:
        return self.confirmed == 0

    @property
    def confusions(self) -> dict[str, str]:
        """Symbols this writer's handwriting is repeatedly misread as (machine symbol → what was really written),
        from at least two confirmed corrections. A formula containing such a symbol is marked for checking even when
        both readers agree (both make the same mistake on this handwriting)."""
        out: dict[str, str] = {}
        if self.mode == "text":
            return out
        for m, c, n in self.symbol_notes:
            m1, c1 = m.strip(), c.strip()
            if n >= 2 and m1 and c1 and m1 != c1 and len(m1) <= 8:
                out.setdefault(m1, c1)
        return out

    def prompt_block(self, lang: str = "de") -> str:
        """Text for the reader prompt. Empty when nothing has been confirmed yet."""
        if self.empty:
            return ""
        parts = ["Known facts about THIS writer's handwriting (confirmed by the writer):"]
        if self.misreadings:
            pairs = sorted(self.misreadings.items(), key=lambda kv: -kv[1][1])[:14]
            parts.append("- Earlier misreadings and the correct words: " +
                         "; ".join(f"read \"{w}\" → actually \"{r}\"" for w, (r, _) in pairs))
        if self.symbol_notes and self.mode != "text":
            parts.append("- Maths symbols: " + "; ".join(f"what looked like `{m}` was `{c}`" for m, c, _ in self.symbol_notes[:10]))
        words = [w for w, _ in self.vocabulary.most_common(60) if len(w) >= 4]
        if words:
            parts.append("- Words this writer often uses: " + ", ".join(words[:60]))
        parts.append("Use these facts only to decide between readings of what is actually written; never insert words "
                     "that are not on the page.")
        return "\n".join(parts)

    def pick_examples(self, cls: str | None = None) -> list[dict]:
        """Image examples allowed for a line of class cls ('math'/'text'/None = unknown) under the profile mode:
        text/text_math → none; text_math_img → formula examples for formula lines only; legacy → as before (cls
        'math'/'text' → that class, None → the first of the pool)."""
        if self.mode in ("text", "text_math"):
            return []
        if self.mode == "text_math_img":
            if cls != "math":
                return []
            return [e for e in self.examples if e.get("cls") == "math"][:MAX_EXAMPLES]
        if cls is None:
            return self.examples[:MAX_EXAMPLES]
        return [e for e in self.examples if e.get("cls", example_class(e.get("text", ""), e.get("kind", "line"))) == cls][:MAX_EXAMPLES]

    def example_messages(self, b64, cls: str | None = None) -> list[dict]:
        """Few-shot turns: [user: image + 'transcribe', assistant: confirmed text] for up to MAX_EXAMPLES samples."""
        msgs: list[dict] = []
        for ex in self.pick_examples(cls):
            try:
                img = b64(ex["image"])
            except OSError:
                continue
            msgs.append({"role": "user", "content": "Example of this writer's handwriting. Transcribe it.", "images": [img]})
            msgs.append({"role": "assistant", "content": ex["text"]})
        return msgs

    def resolve(self, word: str, alternatives: list[str], p: float) -> tuple[str, str | None]:
        """Decide an uncertain word with the profile. Returns (word, action) where action is
        'misreading' / 'vocabulary' when the profile changed or confirmed the reading, else None."""
        key = word.strip()
        if key in self.misreadings:
            right, n = self.misreadings[key]
            if n >= 1 and (right in alternatives or n >= 2 or right.lower().startswith(key[:1].lower())):
                return right, "misreading"
        if self.vocabulary.get(key, 0) >= 1 and p >= 0.15:
            return key, "vocabulary"
        for a in alternatives:
            if self.vocabulary.get(a, 0) >= 1 and key not in self.vocabulary:
                return a, "vocabulary"
        return word, None


def _word_pairs(machine: str, text: str) -> list[tuple[str, str]]:
    a, b = WORD.findall(machine or ""), WORD.findall(text or "")
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "replace" and i2 - i1 == j2 - j1:
            out += list(zip(a[i1:i2], b[j1:j2]))
    return [(w, r) for w, r in out if w != r and difflib.SequenceMatcher(None, w.lower(), r.lower()).ratio() >= 0.4]


def _tex_tokens(s: str) -> list[str]:
    return re.findall(r"\\[A-Za-z]+|[^\s{}]", s or "")


def _symbol_pairs(machine: str, text: str) -> list[tuple[str, str]]:
    a, b = _tex_tokens(machine), _tex_tokens(text)
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return [(" ".join(a[i1:i2]), " ".join(b[j1:j2])) for op, i1, i2, j1, j2 in sm.get_opcodes()
            if op == "replace" and i2 - i1 <= 2 and j2 - j1 <= 2]


def profile_mode(db: Database) -> str:
    try:
        m = db.get_setting("hw.profile_mode")
    except Exception:  # noqa: BLE001 - settings table missing in a bare test database
        m = None
    return m if m in PROFILE_MODES else DEFAULT_MODE


def load(db: Database, profile_dir: Path, *, exclude_docs: set[int] | None = None, limit_ids: set[int] | None = None,
         mode: str | None = None) -> Profile:
    rows = db.q("SELECT * FROM hw_samples WHERE status='confirmed' ORDER BY confirmed_at DESC, id DESC")
    if exclude_docs:
        rows = [r for r in rows if r["doc_id"] not in exclude_docs]
    if limit_ids is not None:
        rows = [r for r in rows if r["id"] in limit_ids]
    prof = Profile(confirmed=len(rows), mode=mode if mode in PROFILE_MODES else profile_mode(db))
    sym = Counter()
    for r in rows:
        text = r["text"] or ""
        if r["kind"] in ("line", "word"):
            prof.vocabulary.update(WORD.findall(text))
            for w, right in _word_pairs(r["machine"] or "", text):
                old = prof.misreadings.get(w)
                prof.misreadings[w] = (right, (old[1] + 1) if old and old[0] == right else 1)
        elif r["kind"] in ("equation", "symbol"):
            for m, c in _symbol_pairs(r["machine"] or "", text):
                sym[(m, c)] += 1
            prof.vocabulary.update(w for w in WORD.findall(re.sub(r"\\[A-Za-z]+", " ", text)) if len(w) > 3)
    prof.symbol_notes = [(m, c, n) for (m, c), n in sym.most_common(12)]
    # examples: corrections first (the model got those wrong), then confirmations; prefer short crops
    ranked = sorted(rows, key=lambda r: (r["origin"] != "correction", len(r["text"] or "") > 120, -(r["id"])))
    seen_cls = Counter()
    seen_text = set()
    for r in ranked:
        img = profile_dir / r["image"]
        text = (r["text"] or "").strip()
        if not img.exists() or not text or text in seen_text:
            continue
        cls = example_class(text, r["kind"])
        if cls == "text" and len(text) < 15 and r["origin"] != "correction":
            continue                                    # a confirmed two-word fragment shows little of the handwriting
        if seen_cls[cls] >= POOL_PER_CLASS:
            continue
        seen_cls[cls] += 1
        seen_text.add(text)
        prof.examples.append({"image": img, "text": text, "kind": r["kind"], "id": r["id"], "cls": cls})
        if len(prof.examples) >= 2 * POOL_PER_CLASS:
            break
    return prof


def add_sample(db: Database, profile_dir: Path, *, kind: str, image, machine: str | None, text: str | None,
               status: str, origin: str, source: str | None = None, doc_id: int | None = None,
               confidence: float | None = None, meta: dict | None = None) -> int:
    """Store a crop as a sample. image: PIL image or path. status 'confirmed' only for learner-confirmed text."""
    from PIL import Image
    profile_dir.mkdir(parents=True, exist_ok=True)
    ts = now_iso()
    sid = db.exec("INSERT INTO hw_samples(kind,image,machine,text,status,origin,source,doc_id,confidence,meta,created_at,confirmed_at) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                  (kind, "", machine, text, status, origin, source, doc_id, confidence, jdumps(meta or {}), ts,
                   ts if status == "confirmed" else None))
    name = f"sample-{sid:06d}.png"
    if isinstance(image, (str, Path)):
        Image.open(image).convert("RGB").save(profile_dir / name)
    else:
        image.convert("RGB").save(profile_dir / name)
    db.exec("UPDATE hw_samples SET image=? WHERE id=?", (name, sid))
    return sid


def confirm_sample(db: Database, sid: int, text: str) -> None:
    text = (text or "").strip()
    if not text:
        raise ValueError("Leere Transkription")
    db.exec("UPDATE hw_samples SET text=?, status='confirmed', confirmed_at=? WHERE id=?", (text, now_iso(), sid))


def stats(db: Database, profile_dir: Path) -> dict:
    by = db.q("SELECT status, kind, origin, COUNT(*) n FROM hw_samples GROUP BY status, kind, origin")
    prof = load(db, profile_dir)
    return {"by": by,
            "confirmed": sum(r["n"] for r in by if r["status"] == "confirmed"),
            "pending": sum(r["n"] for r in by if r["status"] == "pending"),
            "rejected": sum(r["n"] for r in by if r["status"] == "rejected"),
            "vocabulary": len(prof.vocabulary), "misreadings": [{"machine": w, "confirmed": r, "count": n}
                                                               for w, (r, n) in sorted(prof.misreadings.items(), key=lambda kv: -kv[1][1])[:40]],
            "symbol_notes": [{"machine": m, "confirmed": c, "count": n} for m, c, n in prof.symbol_notes],
            "confusions": [{"machine": m, "confirmed": c} for m, c in prof.confusions.items()],
            "examples": [e["id"] for e in prof.examples],
            "corrections": history(db, limit=60)}


def history(db: Database, limit: int = 60) -> list[dict]:
    """Confirmed and corrected readings, newest first: original crop (sample image), machine reading, confirmed text,
    context line and why the passage had been flagged."""
    rows = db.q("SELECT id, kind, machine, text, origin, source, doc_id, meta, confirmed_at FROM hw_samples "
                "WHERE status='confirmed' AND origin IN ('correction','confirmation') ORDER BY confirmed_at DESC, id DESC LIMIT ?",
                (limit,))
    out = []
    for r in rows:
        m = jloads(r["meta"], {}) if isinstance(r["meta"], str) else (r["meta"] or {})
        out.append({"id": r["id"], "kind": r["kind"], "machine": r["machine"], "text": r["text"], "origin": r["origin"],
                    "source": r["source"], "doc_id": r["doc_id"], "context": m.get("context"), "why": m.get("why"),
                    "flag_source": m.get("flag_source"), "at": r["confirmed_at"]})
    return out


def custom_words(db: Database, profile_dir: Path, limit: int = 400) -> list[str]:
    """Confirmed vocabulary for Apple Vision (VNRecognizeTextRequest.customWords)."""
    return [w for w, _ in load(db, profile_dir).vocabulary.most_common(limit)]
