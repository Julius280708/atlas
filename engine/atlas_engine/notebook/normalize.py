"""V8.1: deterministic category normalisation — no model involved.

* Subject families: a fixed table decides which top-level names mean the same school subject ("Religion",
  "Theologie", "Religionslehre" …). Subjects are never merged by similarity or by the model; only by this table.
* Vocabulary: German school-subject terms (subjects, areas, chapter topics) used to correct obvious spelling errors in
  category names ("Funktionsscharren" → "Funktionsscharen") and as subject-specific terminology for the evidence check.
* Contrast guard: names that differ only in a contrasting modifier (elastisch/plastisch, Mikro/Makro, Angebot/Nachfrage)
  are different concepts — never proposed for merging, never resolved to each other.
* Sibling matching: a new name that only adds a qualifier to an existing sibling ("Elastische Verformung von Metallen" →
  "Elastische Verformung"), or shares its core phrase ("Metallische Bindung und Elektronengas" / "… und Eigenschaften"),
  reuses that sibling instead of creating a near-duplicate.
* Evidence: a topic category is only created when the document text supports its name.
"""
from __future__ import annotations

import re
import unicodedata

# ---------------------------------------------------------------------------- subjects
# canonical name → names that denote the same school subject (lower case). Order of the canonical names matters only
# for display; membership is what counts. A name belongs to at most one family.
SUBJECT_FAMILIES: dict[str, set[str]] = {
    "Mathematik": {"mathematik", "mathe", "math", "maths", "mathematics"},
    "Physik": {"physik", "physics"},
    "Chemie": {"chemie", "chemistry"},
    "Biologie": {"biologie", "bio", "biology"},
    "Informatik": {"informatik", "computer science", "computerwissenschaft", "info"},
    "Deutsch": {"deutsch", "germanistik", "deutsche sprache"},
    "Englisch": {"englisch", "english"},
    "Französisch": {"französisch", "franzoesisch", "french"},
    "Latein": {"latein", "latin"},
    "Spanisch": {"spanisch", "spanish"},
    "Geschichte": {"geschichte", "history"},
    "Geographie": {"geographie", "geografie", "erdkunde", "geography"},
    "Politik": {"politik", "sozialkunde", "politik und gesellschaft", "gemeinschaftskunde", "politikwissenschaft"},
    "Wirtschaft": {"wirtschaft", "ökonomie", "oekonomie", "wirtschaftswissenschaften", "volkswirtschaftslehre", "vwl",
                   "betriebswirtschaftslehre", "bwl", "economics", "wirtschaft und recht"},
    "Religion": {"religion", "theologie", "religionslehre", "religionswissenschaft", "evangelische religion",
                 "katholische religion", "religionsunterricht", "reli", "theology"},
    "Ethik": {"ethik", "ethics"},
    "Philosophie": {"philosophie", "philosophy"},
    "Kunst": {"kunst", "art"},
    "Musik": {"musik", "music"},
    "Sport": {"sport"},
}
_FAMILY_OF = {alias: canon for canon, names in SUBJECT_FAMILIES.items() for alias in names}

# file-name / title tokens that name a subject (short forms are only trusted as whole tokens of a file name or title)
TITLE_SUBJECT_TOKENS = {**{a: c for a, c in _FAMILY_OF.items() if " " not in a},
                        "ma": "Mathematik", "ph": "Physik", "ch": "Chemie", "inf": "Informatik", "geo": "Geographie",
                        "ge": "Geschichte", "rel": "Religion", "wr": "Wirtschaft", "eth": "Ethik", "philo": "Philosophie"}


def fold(s: str) -> str:
    """Lower case; umlauts and ß kept (they distinguish words)."""
    return unicodedata.normalize("NFC", (s or "").strip().lower())


def subject_family(name: str) -> str | None:
    """Canonical school subject of a top-level name, or None when the table does not know it."""
    return _FAMILY_OF.get(re.sub(r"\s+", " ", fold(name)))


def same_subject(a: str, b: str) -> bool:
    fa, fb = subject_family(a), subject_family(b)
    return fa is not None and fa == fb


def subjects_in_title(title: str) -> set[str]:
    """Subjects named in a title or file name ("13-10-2026 Religion H", "Mathe_VL3.pdf")."""
    toks = re.findall(r"[a-zäöüß]+", fold(title))
    return {TITLE_SUBJECT_TOKENS[t] for t in toks if t in TITLE_SUBJECT_TOKENS}


# ---------------------------------------------------------------------------- vocabulary
# Terminology per subject: word stems (lower case). Used (a) as evidence which subject a text is about and (b) as the
# reference spelling for category names. General school/university vocabulary, not tuned to any notebook.
TERMS: dict[str, list[str]] = {
    "Mathematik": [
        "funktion", "funktionsschar", "funktionsscharen", "ableitung", "ableitungsregel", "differential", "differenzierbar",
        "integral", "stammfunktion", "nullstelle", "extrempunkt", "extremwert", "hochpunkt", "tiefpunkt", "wendepunkt",
        "kurvendiskussion", "monotonie", "krümmung", "asymptote", "grenzwert", "folge", "reihe", "stetig", "gleichung",
        "ungleichung", "polynom", "parabel", "exponentialfunktion", "logarithmus", "trigonometrie", "sinus", "kosinus",
        "vektor", "matrix", "matrizen", "determinante", "eigenwert", "gauß", "lineare algebra", "geometrie", "ebene",
        "gerade", "skalarprodukt", "kreuzprodukt", "komplexe zahl", "komplexen zahlen", "zahlenebene", "imaginär",
        "konjugiert", "betrag", "polarform", "wahrscheinlichkeit", "stochastik", "zufallsvariable", "erwartungswert",
        "varianz", "binomial", "normalverteilung", "kombinatorik", "beweis", "satz", "lemma", "induktion", "menge",
        "teilmenge", "abbildung", "parameter", "analysis", "produktregel", "kettenregel", "quotientenregel",
    ],
    "Physik": [
        "kraft", "energie", "impuls", "geschwindigkeit", "beschleunigung", "masse", "mechanik", "kinematik", "dynamik",
        "newton", "gravitation", "schwingung", "welle", "frequenz", "amplitude", "elektrisch", "spannung", "stromstärke",
        "widerstand", "ladung", "feld", "magnet", "induktion", "optik", "linse", "brechung", "interferenz", "thermodynamik",
        "wärme", "temperatur", "entropie", "druck", "quanten", "photon", "relativität", "festkörper", "kristallgitter",
        "elastisch", "plastisch", "verformung", "spannungs-dehnungs", "federkonstante", "hooke", "leitfähigkeit",
        "elektronengas", "halbleiter", "hamilton", "schrödinger", "observable", "hilbertraum",
    ],
    "Chemie": [
        "atom", "molekül", "ion", "kation", "anion", "bindung", "elektronenpaar", "atombindung", "ionenbindung",
        "metallbindung", "metallische bindung", "valenzelektron", "atomrumpf", "atomrümpfe", "elektronegativität",
        "oxidation", "reduktion", "redox", "säure", "base", "ph-wert", "salz", "reaktion", "reaktionsgleichung",
        "stoffmenge", "mol", "konzentration", "gleichgewicht", "katalysator", "organisch", "alkan", "alken", "alkohol",
        "ester", "periodensystem", "orbital", "edelgas", "duktil", "legierung", "kristall", "gitter", "elektrolyse",
    ],
    "Biologie": [
        "zelle", "zellkern", "membran", "mitochondrien", "enzym", "protein", "dna", "rna", "gen", "genetik", "mutation",
        "evolution", "selektion", "ökologie", "ökosystem", "fotosynthese", "photosynthese", "atmung", "stoffwechsel",
        "nerven", "neuron", "synapse", "hormon", "immun", "organismus", "art", "population",
    ],
    "Informatik": [
        "algorithmus", "programm", "variable", "schleife", "rekursion", "datenstruktur", "liste", "baum", "graph",
        "sortier", "laufzeit", "komplexität", "klasse", "objekt", "vererbung", "datenbank", "sql", "netzwerk", "protokoll",
        "binär", "bit", "byte", "compiler", "automat", "turing", "python", "java", "funktionale programmierung",
    ],
    "Deutsch": [
        "gedicht", "lyrik", "drama", "epik", "roman", "novelle", "erzähler", "metapher", "stilmittel", "analyse",
        "interpretation", "erörterung", "argument", "epoche", "romantik", "aufklärung", "sturm und drang", "expressionismus",
        "grammatik", "satzglied", "rhetorik", "figur", "szene", "akt",
    ],
    "Englisch": ["essay", "summary", "tense", "grammar", "vocabulary", "short story", "novel", "poem", "speech"],
    "Geschichte": [
        "krieg", "revolution", "reich", "kaiser", "monarchie", "republik", "weimarer", "nationalsozialismus", "diktatur",
        "kalter krieg", "mittelalter", "antike", "industrialisierung", "reformation", "quelle", "epoche", "jahrhundert",
    ],
    "Geographie": ["klima", "relief", "plattentektonik", "vulkan", "stadtentwicklung", "landwirtschaft", "bevölkerung", "karte"],
    "Politik": ["demokratie", "grundgesetz", "bundestag", "wahl", "partei", "verfassung", "gewaltenteilung", "staat", "europäische union"],
    "Wirtschaft": [
        "angebot", "nachfrage", "markt", "marktgleichgewicht", "preis", "elastizität", "konsument", "produzent", "kosten",
        "grenzkosten", "nutzen", "grenznutzen", "gewinn", "umsatz", "unternehmen", "wettbewerb", "monopol", "oligopol",
        "inflation", "deflation", "bruttoinlandsprodukt", "bip", "konjunktur", "arbeitslosigkeit", "geldpolitik",
        "fiskalpolitik", "zins", "mikroökonomie", "makroökonomie", "volkswirtschaft", "betriebswirtschaft", "bilanz",
        "buchführung", "rechnungswesen", "investition", "handel",
    ],
    "Religion": [
        "gott", "glaube", "frömmigkeit", "kirche", "bibel", "evangelium", "jesus", "christus", "theologie", "dogma",
        "offenbarung", "schöpfung", "sünde", "gnade", "abhängigkeit", "religion", "erfahrungstheologie", "schleiermacher",
        "luther", "reformation", "gebet", "prophet", "religiös", "transzendenz", "unendliche",
    ],
    "Ethik": ["moral", "ethisch", "gerechtigkeit", "pflicht", "tugend", "utilitarismus", "kategorischer imperativ", "verantwortung"],
    "Philosophie": [
        "erkenntnis", "erkenntnistheorie", "metaphysik", "ontologie", "logik", "wahrheit", "vernunft", "freiheit",
        "kant", "platon", "aristoteles", "descartes", "hume", "nietzsche", "sein", "bewusstsein", "existenz",
    ],
}

# chapter-level topic names that are correct spellings for category names (in addition to TERMS)
TOPICS_EXTRA = [
    "Funktionsscharen", "Kurvendiskussion", "Extremwertaufgaben", "Extrempunkte", "Nullstellen", "Wendepunkte",
    "Ableitungsregeln", "Differentialrechnung", "Integralrechnung", "Komplexe Zahlen", "Gaußsche Zahlenebene",
    "Polarform", "Lineare Algebra", "Analytische Geometrie", "Elastizität", "Plastizität", "Festkörperphysik",
    "Elektronengas", "Metallische Bindung", "Marktgleichgewicht", "Preiselastizität", "Erfahrungstheologie",
]


def _vocab() -> set[str]:
    words: set[str] = set()
    for lst in TERMS.values():
        for t in lst:
            words.update(w for w in re.findall(r"[a-zäöüß]+", t) if len(w) >= 6)
    for t in TOPICS_EXTRA:
        words.update(w for w in re.findall(r"[a-zäöüß]+", fold(t)) if len(w) >= 6)
    return words


VOCAB = _vocab()


def _lev(a: str, b: str, cap: int = 3) -> int:
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > cap:
            return cap + 1
        prev = cur
    return prev[-1]


_INFLECTION = {"e", "en", "n", "s", "es", "er", "ern", "em", "ung", "ungen", "on", "oren", "ien"}
_TRANSLIT = [(re.compile(r"itaet(en)?\b"), r"ität\1"), (re.compile(r"aet\b"), "ät")]


def correct_word(word: str, reference: set[str] | None = None) -> str | None:
    """The corrected spelling of one word of a category name, or None. Only long words (compounds, where a typo is
    unambiguous), only against the school vocabulary and existing category names, at most one edit (two for ≥ 12 letters),
    same first letter; a word that is itself in the vocabulary is never changed."""
    w = fold(word)
    for rx, rep in _TRANSLIT:                    # "Elastizitaet" → "Elastizität" (ASCII transliteration)
        w2 = rx.sub(rep, w)
        if w2 != w:
            return _case_like(word, w2)
    if len(w) < 8 or not w.isalpha():
        return None
    ref = VOCAB | (reference or set())
    if w in ref:
        return None
    # an inflected form of a known word is not a typo ("Integrale", "Ableitungen", "Vektoren")
    if any(w.startswith(r) and w[len(r):] in _INFLECTION for r in ref if len(r) >= 5) or \
            any(r.startswith(w) and r[len(w):] in _INFLECTION for r in ref):
        return None
    best, bd = None, 9
    wst = _infl_stem(w)
    for r in ref:
        if r[0] != w[0] or abs(len(r) - len(w)) > 2:
            continue
        if _infl_stem(r) == wst:
            return None                          # another inflection of a known word ("komplexer" / "komplexen")
        d = _lev(w, r, 2)
        if d < bd:
            best, bd = r, d
    limit = 2 if len(w) >= 12 else 1
    if best and bd <= limit:
        return _case_like(word, best)
    return None


def _infl_stem(w: str) -> str:
    for suf in sorted(_INFLECTION, key=len, reverse=True):
        if len(w) - len(suf) >= 5 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _case_like(orig: str, new: str) -> str:
    return new[:1].upper() + new[1:] if orig[:1].isupper() else new


def normalize_name(name: str, reference: set[str] | None = None) -> tuple[str, list[str]]:
    """Category name with obvious spelling errors corrected. Returns (name, reasons)."""
    out, reasons = [], []
    for tok in re.split(r"(\s+|-)", name or ""):
        if tok and re.match(r"^[A-Za-zÄÖÜäöüß]+$", tok):
            c = correct_word(tok, reference)
            if c and c != tok:
                reasons.append(f"Schreibweise „{tok}“ → „{c}“")
                tok = c
        out.append(tok)
    return "".join(out), reasons


# ---------------------------------------------------------------------------- sibling relations
_STOP = {"und", "von", "der", "die", "das", "des", "den", "dem", "im", "in", "mit", "zur", "zum", "bei", "für", "an",
         "am", "auf", "aus", "einer", "eines", "eine", "ein", "of", "and", "the", "–", "-"}
# contrasting prefixes and modifier pairs: names differing only here are different concepts
_CONTRAST_PREFIX = [("mikro", "makro"), ("homo", "hetero"), ("intra", "inter"), ("prä", "post"), ("an", "kat"),
                    ("hyper", "hypo"), ("endo", "exo"), ("ex", "im"), ("in", "de"), ("auf", "ab")]
_CONTRAST_WORDS = [("elastisch", "plastisch"), ("angebot", "nachfrage"), ("anion", "kation"), ("oxidation", "reduktion"),
                   ("säure", "base"), ("addition", "subtraktion"), ("multiplikation", "division"), ("ableitung", "integral"),
                   ("hochpunkt", "tiefpunkt"), ("maximum", "minimum"), ("theorie", "übung"), ("inflation", "deflation"),
                   ("export", "import"), ("lyrik", "epik"), ("lyrik", "drama"), ("epik", "drama"), ("altes", "neues"),
                   ("positiv", "negativ"), ("ungerade", "gerade"), ("diskret", "stetig"), ("links", "rechts")]


def _stem(w: str) -> str:
    w = fold(w)
    for suf in ("ischen", "ische", "ischer", "isches", "isch", "ungen", "ung", "en", "er", "es", "e", "n", "s"):
        if len(w) - len(suf) >= 4 and w.endswith(suf):
            return w[: -len(suf)] + ("isch" if suf.startswith("isch") else ("ung" if suf.startswith("ung") else ""))
    return w


def content_words(name: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[A-Za-zÄÖÜäöüß]+", name or "") if fold(w) not in _STOP]


def contrast(a: str, b: str) -> bool:
    """Different concepts by construction: same words except one contrasting modifier/prefix."""
    wa, wb = content_words(a), content_words(b)
    if not wa or not wb:
        return False
    sa, sb = set(wa), set(wb)
    da, db_ = sa - sb, sb - sa
    if len(da) != 1 or len(db_) != 1:
        return False
    x, y = next(iter(da)), next(iter(db_))
    for p, q in _CONTRAST_WORDS:
        if {_stem(p), _stem(q)} == {x, y} or (x.startswith(_stem(p)) and y.startswith(_stem(q))) or \
                (x.startswith(_stem(q)) and y.startswith(_stem(p))):
            return True
    for p, q in _CONTRAST_PREFIX:
        for u, v in ((x, y), (y, x)):
            if u.startswith(p) and v.startswith(q) and u[len(p):] == v[len(q):] and len(u) - len(p) >= 4:
                return True
    return False


def core(name: str) -> list[str]:
    """The core phrase: content words before a conjunction/qualifier ("Metallische Bindung und Elektronengas" →
    [metallisch, bindung]; "Elastische Verformung von Metallen" → [elastisch, verformung])."""
    head = re.split(r"\s+(?:und|von|im|in|bei|mit|für|zur|zum|der|des|–|-)\s+|,|:|\(", name or "", maxsplit=1)[0]
    return content_words(head)


def sibling_match(name: str, siblings: list[str]) -> tuple[str | None, str | None]:
    """An existing (or already planned) sibling that is the same category in other words, decided deterministically:
    (sibling, reason) or (None, None). Contrasting names never match."""
    cw = content_words(name)
    if not cw:
        return None, None
    for s in siblings:
        if contrast(name, s):
            continue
        sw = content_words(s)
        if not sw:
            continue
        if sw == cw:
            return s, "gleiche Begriffe"
        # the sibling is the general form and the new name only qualifies it: reuse the general one
        if len(sw) >= 2 and sw == cw[: len(sw)] and core(name) == sw:
            return s, f"„{s}“ ist der allgemeinere Ordner"
    mc = core(name)
    if len(mc) >= 2:
        for s in siblings:
            if not contrast(name, s) and core(s) == mc:
                return s, f"gleicher Kernbegriff „{' '.join(re.findall(r'[A-Za-zÄÖÜäöüß]+', s)[:len(mc)])}“"
    return None, None


# ---------------------------------------------------------------------------- evidence in the text
def _text_words(text: str) -> set[str]:
    return {fold(w) for w in re.findall(r"[A-Za-zÄÖÜäöüß]{4,}", text or "")}


def supported(name: str, text: str, words: set[str] | None = None) -> tuple[bool, float]:
    """Is a topic name backed by the document text? Share of its content words (stems, compound-aware) that occur."""
    words = words if words is not None else _text_words(text)
    cw = [w for w in content_words(name) if len(w) >= 4]
    if not cw:
        return False, 0.0
    hit = 0
    for w in cw:
        st = w[: max(5, len(w) - 2)]
        if any(st in tw for tw in words):            # compound-aware: "extrempunkt" in "extrempunktberechnung"
            hit += 1
            continue
        if len(w) >= 10 and any(len(p) >= 5 and p in w for p in (tw[: max(5, len(tw) - 2)] for tw in words if len(tw) >= 6)):
            hit += 1                                  # the name is a compound of words in the text
    share = hit / len(cw)
    return share >= 0.5, round(share, 2)


def term_weight(text: str, terms: list[str]) -> int:
    """Evidence strength of found terms: occurrences, at most 3 per term (one repeated word is not a whole subject)."""
    low = fold(text)
    return sum(min(3, max(1, len(re.findall(r"\b" + re.escape(t), low)))) for t in terms)


def terminology(text: str) -> dict[str, list[str]]:
    """Subject-specific terms found in a text: {subject: [terms]} (each term once)."""
    low = fold(text)
    words = _text_words(text)
    out: dict[str, list[str]] = {}
    for subj, terms in TERMS.items():
        found = []
        for t in terms:
            if " " in t or "-" in t:
                if t in low:
                    found.append(t)
            elif len(t) <= 4:
                if t in words:
                    found.append(t)
            elif any(w.startswith(t) for w in words):
                found.append(t)
        if found:
            out[subj] = found
    return out
