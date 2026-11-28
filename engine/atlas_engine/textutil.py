"""Small text helpers shared across modules."""
from __future__ import annotations

import re
import unicodedata

_DE_WORDS = {
    "der", "die", "das", "und", "ich", "ist", "nicht", "ein", "eine", "zu", "mit", "auf", "für", "von",
    "verstehen", "lernen", "möchte", "will", "wie", "was", "warum", "über", "bitte", "erkläre", "mir",
    "geschichte", "grundlagen", "funktioniert", "einführung", "mich", "sich", "den", "dem", "des", "im",
}
_EN_WORDS = {
    "the", "and", "i", "is", "not", "a", "an", "to", "with", "on", "for", "of", "understand", "learn",
    "want", "how", "what", "why", "about", "please", "explain", "me", "history", "works", "teach",
}


def content_language(db=None) -> str:
    """Language of everything ATLAS generates (programmes, reports, tutor, exams, discoveries): German by default.
    Searches still run in German *and* English; only the output language is fixed."""
    if db is not None:
        try:
            v = db.get_setting("content_language", "de")
            if v in ("de", "en"):
                return v
        except Exception:  # noqa: BLE001
            pass
    return "de"


def detect_language(text: str) -> str:
    words = re.findall(r"[a-zäöüß]+", text.lower())
    if not words:
        return "en"
    de = sum(w in _DE_WORDS for w in words) + 2 * sum(any(c in w for c in "äöüß") for w in words)
    en = sum(w in _EN_WORDS for w in words)
    return "de" if de > en else "en"


LANG_NAME = {"de": "German", "en": "English"}


def concept_key(name: str) -> str:
    s = unicodedata.normalize("NFKD", name.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    # light singularisation for English plurals ("eigenvalues" == "eigenvalue")
    words = [w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w for w in s.split()]
    return " ".join(words)


def topic_key(name: str) -> str:
    return concept_key(name)


def clip(text: str | None, n: int) -> str:
    if not text:
        return ""
    text = text.strip()
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0] + "…"


def slugify(text: str, maxlen: int = 60) -> str:
    s = concept_key(text).replace(" ", "-")
    return (s[:maxlen].strip("-")) or "untitled"


_BRACKET_PLURAL = re.compile(r"\b(\d+)(\s+(?:[\wäöüÄÖÜß-]+\s+)?)([A-ZÄÖÜ][\wäöüß]*)\((n|en|e|s|er)\)")


def de_count(text: str) -> str:
    """German counts without "(n)" plurals: "1 offene Stelle(n)" → "1 offene Stelle", "3 Formel(n)" → "3 Formeln".
    Also repairs such texts already stored in recognition records (V8.1.3)."""
    return _BRACKET_PLURAL.sub(lambda m: m.group(1) + m.group(2) + m.group(3) + ("" if m.group(1) == "1" else m.group(4)), text or "")
