"""V8.1: two separate measurements and one explicit decision.

A. Recognition (how reliable is the text ATLAS read?) — from what the recognisers stored, never re-run:
   handwriting studio: open uncertain words / formulas / regions (hw_items), regions read vs. unread (completeness);
   notebook import: pages flagged for review, formulas that need correction, pages corrected by the user.
   Levels: nicht nötig (typed text) · verifiziert (corrected by you) · gut · eingeschränkt · schlecht · ausstehend.

B. Classification (does the content support the proposed subject?) — independent of A:
   the model's own judgement, subject-specific terminology, agreement between pages, title / file name,
   semantic comparison with the alternatives, agreement with documents you filed yourself.
   Levels: hoch · mittel · gering, each with the signals that led there.

C. Decision — a fixed table, not a product of scores (A and B measure different things):

   recognition \\ classification   hoch                 mittel             gering
   nicht nötig / verifiziert / gut   automatisch          Vorschlag          Zu überprüfen
   eingeschränkt                    Vorschlag            Vorschlag          Zu überprüfen
   schlecht                         Vorschlag nur wenn   Zu überprüfen      Zu überprüfen
                                    Titel/Dateiname es
                                    bestätigen, sonst
                                    Zu überprüfen
   ausstehend                       — no decision before recognition has finished —

   Every outcome carries its reasons, each marked as caused by recognition ("Erkennung") or classification ("Einordnung").
   The thresholds below are design rules stated in advance, not fitted to a data set (too few verified documents exist
   to calibrate them statistically); docs/notebook-v8.1.md reports how they behave on the real notebook.
"""
from __future__ import annotations

import re

from ..db import Database, jloads
from . import normalize as NZ
from ..textutil import de_count

# recognition thresholds (share of uncertain words, share of regions read)
REC_GOOD_UNCERTAIN = 0.03
REC_POOR_UNCERTAIN = 0.15
REC_GOOD_COVERAGE = 0.95
REC_POOR_COVERAGE = 0.80
TERMS_MIN = 3                      # fewer subject terms than this: terminology is no evidence either way

LEVEL_LABEL = {"nicht_noetig": "getippt – keine Erkennung nötig", "verifiziert": "von dir korrigiert", "gut": "gut",
               "eingeschraenkt": "eingeschränkt", "schlecht": "schlecht", "ausstehend": "läuft noch"}
OUTCOME_LABEL = {"auto": "automatisch einordnen", "suggest": "als Vorschlag", "review": "zu überprüfen",
                 "version": "Version eines anderen Dokuments", "wait": "wartet auf die Erkennung"}
OUTCOME_CONF = {"auto": "hoch", "suggest": "mittel", "review": "gering", "wait": "gering", "version": "gering"}


def _words(text: str) -> int:
    t = re.sub(r"\$\$.*?\$\$|\$[^$]*\$|\\[a-zA-Z]+|<!--.*?-->|\[Diagram:.*?\]", " ", text or "", flags=re.S)
    return len(re.findall(r"[A-Za-zÄÖÜäöüß]{2,}", t))


# ---------------------------------------------------------------------------- A. recognition
def recognition(db: Database, note_id: int) -> dict:
    n = db.one("SELECT id, title, body, doc_type, origin, hw_doc_id, recognition_status, source_format FROM notes WHERE id=?",
               (note_id,))
    if not n:
        return {"level": "ausstehend", "reasons": []}
    words = _words(n["body"] or "")
    out: dict = {"words": words, "uncertain_words": 0, "uncertain_math": 0, "math_total": 0, "open_regions": 0,
                 "unread_regions": 0, "coverage": None, "pages": 0, "pages_to_check": 0, "pages_corrected": 0,
                 "source": None, "reasons": []}
    rs = n["recognition_status"]
    if rs == "processing":
        out.update(level="ausstehend", reasons=["Erkennung läuft noch"])
        return out
    if n["hw_doc_id"]:
        _from_studio(db, n["hw_doc_id"], out)
    elif db.scalar("SELECT count(*) FROM note_pages WHERE note_id=?", (note_id,)) and n["source_format"] not in ("markdown", "text"):
        _from_import(db, note_id, out)
    else:
        out.update(level="nicht_noetig", source="text", reasons=["getippter Text – keine Erkennung nötig"])
        return out
    if out["source"] == "import" and out.get("text_layer"):
        out.update(level="nicht_noetig", reasons=["PDF mit Textebene – keine Handschrift-Erkennung nötig"])
        return out
    if rs == "failed" and not words:
        out.update(level="schlecht", reasons=["Erkennung fehlgeschlagen"])
        return out
    share = out["uncertain_words"] / words if words else 0.0
    out["uncertain_share"] = round(share, 3)
    cov = out["coverage"]
    reasons = out["reasons"]
    if out["source"] == "import" and out["pages"] and out["pages_corrected"] == out["pages"]:
        out["level"] = "verifiziert"
        reasons.insert(0, "alle Seiten von dir korrigiert")
        return out
    if out["source"] == "studio" and out.get("user_decisions") and not (out["uncertain_words"] or out["uncertain_math"] or out["open_regions"]):
        out["level"] = "verifiziert"
        reasons.insert(0, "alle unsicheren Stellen von dir geklärt")
        return out
    poor = (cov is not None and cov < REC_POOR_COVERAGE) or share > REC_POOR_UNCERTAIN or (words < 15 and out["pages"])
    good = (share <= REC_GOOD_UNCERTAIN and out["uncertain_math"] == 0 and out["open_regions"] == 0
            and (cov is None or cov >= REC_GOOD_COVERAGE) and out["pages_to_check"] == 0)
    out["level"] = "schlecht" if poor else ("gut" if good else "eingeschraenkt")
    if out["level"] == "gut" and not reasons:
        reasons.append("keine offenen Stellen")
    return out


def _from_studio(db: Database, did: int, out: dict) -> None:
    from ..handwriting import store as S
    out["source"] = "studio"
    doc = S.get(db, did) or {}
    items = db.q("SELECT kind, status, count(*) AS n FROM hw_items WHERE doc_id=? GROUP BY kind, status", (did,))
    cnt = {(r["kind"], r["status"]): r["n"] for r in items}
    out["uncertain_words"] = cnt.get(("word", "open"), 0)
    out["uncertain_math"] = cnt.get(("inline_math", "open"), 0) + cnt.get(("display_math", "open"), 0)
    out["math_total"] = sum(v for (k, _), v in cnt.items() if k in ("inline_math", "display_math"))
    out["open_regions"] = cnt.get(("region", "open"), 0)
    out["user_decisions"] = sum(v for (_, st), v in cnt.items() if st in ("confirmed", "corrected", "dismissed"))
    out["pages"] = doc.get("page_count") or 0
    rec = {}
    try:
        import json
        rec = json.loads((S.doc_dir(db.paths, doc) / "recognition.json").read_text())
    except Exception:  # noqa: BLE001 - older documents: item counts only
        pass
    comp = rec.get("completeness") or {}
    real = (comp.get("regions") or 0) - (comp.get("noise") or 0) - (comp.get("empty") or 0) - (comp.get("figure_like") or 0)
    if real > 0:
        out["coverage"] = round(min(1.0, (comp.get("read") or 0) / real), 3)
        out["unread_regions"] = comp.get("unread") or 0
    r = out["reasons"]
    if out["uncertain_words"]:
        r.append(f"{out['uncertain_words']} unsichere Wörter offen")
    if out["uncertain_math"]:
        r.append(f"{out['uncertain_math']} von {out['math_total']} Formeln unsicher")
    if out["open_regions"]:
        r.append(f"{out['open_regions']} Bereiche ungeprüft")
    if out["coverage"] is not None and out["coverage"] < REC_GOOD_COVERAGE:
        r.append(f"{round(out['coverage'] * 100)} % der Textbereiche sicher gelesen")


def _from_import(db: Database, note_id: int, out: dict) -> None:
    out["source"] = "import"
    pages = db.q("SELECT page_no, kind, text_layer, needs_review, transcription_source, corrected, math_checks FROM note_pages "
                 "WHERE note_id=? ORDER BY page_no", (note_id,))
    out["pages"] = len(pages)
    out["text_layer"] = bool(pages) and all((p["text_layer"] or "").strip() and len((p["text_layer"] or "").strip()) > 200 for p in pages)
    for p in pages:
        user = p["transcription_source"] == "user" or bool(p["corrected"])
        out["pages_corrected"] += 1 if user else 0
        if p["needs_review"] and not user:
            out["pages_to_check"] += 1
        for m in jloads(p["math_checks"], []) or []:
            out["math_total"] += 1
            if not user and m.get("status") == "needs_correction":
                out["uncertain_math"] += 1
    r = out["reasons"]
    if out["pages_to_check"]:
        r.append(f"{out['pages_to_check']} von {out['pages']} Seiten zu prüfen")
    if out["uncertain_math"]:
        r.append(f"{out['uncertain_math']} von {out['math_total']} Formeln brauchen eine Korrektur")
    if out["pages_corrected"] and out["pages_corrected"] < out["pages"]:
        r.append(de_count(f"{out['pages_corrected']} Seite(n) von dir korrigiert"))
    # notebook imports have no per-word uncertainty: a page flagged for review counts as uncertain throughout
    if out["pages"]:
        out["coverage"] = round(1 - out["pages_to_check"] / out["pages"], 3) if out["pages_to_check"] < out["pages"] else None


# ---------------------------------------------------------------------------- B. classification evidence
def classification(*, model_conf: str, subject: str, text: str, pages: list[str], title: str, file_names: list[str],
                   semantic: dict | None, learning: dict | None, existing_subjects: list[str]) -> dict:
    """Evidence for the proposed subject, independent of recognition quality."""
    fam = NZ.subject_family(subject) or subject
    support: list[str] = []
    conflict: list[str] = []
    weak: list[str] = []              # rules out "hoch", but alone does not make the evidence "gering"
    signals: dict = {"model": model_conf}
    # terminology of the whole document
    terms = NZ.terminology(text)
    weight = {k: NZ.term_weight(text, v) for k, v in terms.items()}
    total = sum(weight.values())
    mine = weight.get(fam, 0)
    signals["terms"] = {k: {"terms": v[:8], "weight": weight[k]} for k, v in terms.items()}
    if total >= TERMS_MIN:
        share = mine / total
        top = max(weight, key=weight.get)
        runner = max((k for k in weight if k != fam), key=weight.get, default=None)
        if share >= 0.5 and runner and weight[runner] >= 0.75 * mine:
            weak.append(f"Grenzfall: Fachbegriffe aus {fam} ({mine}) und {runner} ({weight[runner]}) fast gleich stark")
            signals["subject_open"] = [fam, runner]
        elif share >= 0.5:
            support.append(f"Fachbegriffe: {round(share * 100)} % aus {fam} ({', '.join(terms[fam][:4])})")
        elif top != fam and weight[top] < 2 * max(1, mine):
            weak.append(f"Grenzfall: Fachbegriffe aus {top} ({weight[top]}) und {fam} ({mine}) fast gleich stark")
            signals["subject_open"] = [fam, top]
        elif top != fam and weight[top] >= 2 * max(1, mine):
            conflict.append(f"Fachbegriffe sprechen eher für {top} ({', '.join(terms[top][:4])})")
    elif fam in NZ.TERMS:
        signals["terms_note"] = "zu wenige Fachbegriffe für eine Aussage"
    # agreement between pages
    page_votes = []
    for p in pages:
        t = NZ.terminology(p)
        if sum(len(v) for v in t.values()) >= 2:
            page_votes.append(max(t, key=lambda k: len(t[k])))
    if len(page_votes) >= 2:
        agree = sum(1 for v in page_votes if v == fam)
        signals["pages"] = {"agree": agree, "of": len(page_votes)}
        if agree == len(page_votes):
            support.append(f"alle {agree} Seiten passen zum selben Fach")
        elif agree == len(page_votes) / 2:
            weak.append(f"nur {agree} von {len(page_votes)} Seiten passen eindeutig zu {fam}")
        elif agree < len(page_votes) / 2:
            conflict.append(f"nur {agree} von {len(page_votes)} Seiten passen zu {fam}")
    # title and file names (typed by the user: reliable even when the handwriting is not)
    named = set()
    for s in [title] + list(file_names):
        named |= NZ.subjects_in_title(s or "")
    signals["title_subjects"] = sorted(named)
    if named:
        if fam in named:
            support.append(f"Titel/Dateiname nennt {fam}")
        else:
            conflict.append(f"Titel/Dateiname nennt {', '.join(sorted(named))}")
    # semantic comparison (embedding check of the model's choice against the alternatives)
    if semantic and "similarity" in semantic:
        signals["semantic"] = semantic
        if semantic.get("downgrade"):
            conflict.append("inhaltlicher Vergleich spricht eher für ein anderes Teilgebiet")
    # the user's own decisions on similar documents
    if learning:
        if learning.get("disagree"):
            conflict.append("du hast ein sehr ähnliches Dokument anders eingeordnet")
        elif learning.get("agree"):
            support.append("passt zu deinen eigenen Einordnungen")
    if existing_subjects and any(NZ.same_subject(fam, s) for s in existing_subjects):
        signals["existing_subject"] = True
    if model_conf == "hoch" and support and not conflict and not weak:
        level = "hoch"
    elif model_conf == "gering" or (len(conflict) >= 2) or (conflict and not support):
        level = "gering"
    else:
        level = "mittel"
    conflict = conflict + weak
    if model_conf != "hoch":
        conflict.append(f"das Modell selbst ist nur {'mäßig' if model_conf == 'mittel' else 'wenig'} sicher")
    if level == "mittel" and model_conf == "hoch" and not support and not conflict and not weak:
        conflict.append("keine unabhängige Bestätigung (Fachbegriffe, Titel, Seiten oder deine Einordnungen)")
    return {"level": level, "support": support, "conflict": conflict, "signals": signals}


# ---------------------------------------------------------------------------- C. decision
def decide(rec: dict, cls: dict, *, title_supports: bool, version_of: int | None = None, no_folder: bool = False) -> dict:
    reasons: list[dict] = []
    if version_of:
        return {"outcome": "version", "reasons": [{"cause": "Dublette", "text": f"weitere Erkennung desselben Originals wie Dokument #{version_of}"}]}
    rl, cl = rec.get("level"), cls.get("level")
    for t in cls.get("support", []):
        reasons.append({"cause": "Einordnung", "text": t, "kind": "support"})
    for t in cls.get("conflict", []):
        reasons.append({"cause": "Einordnung", "text": t, "kind": "conflict"})
    rec_reason = {"cause": "Erkennung", "text": "Erkennung " + LEVEL_LABEL.get(rl, rl or "?") +
                  (": " + "; ".join(rec.get("reasons", [])[:2]) if rec.get("reasons") and rl not in ("nicht_noetig",) else ""),
                  "kind": "conflict" if rl in ("eingeschraenkt", "schlecht", "ausstehend") else "support"}
    reasons.insert(0, rec_reason)
    if rl == "ausstehend":
        return {"outcome": "wait", "reasons": reasons}
    reliable = rl in ("nicht_noetig", "verifiziert", "gut")
    open_subject = (cls.get("signals") or {}).get("subject_open")
    if open_subject:
        # two subjects almost equally supported: the subject stays open until the user decides — no suggestion for
        # either (a suggestion would already put the document into one subject's folder)
        reasons.append({"cause": "Einordnung", "kind": "conflict",
                        "text": f"Fach offen: {' oder '.join(open_subject)} – bitte selbst entscheiden"})
        return {"outcome": "review", "reasons": reasons, "subject_open": open_subject}
    if no_folder:
        reasons.append({"cause": "Erkennung", "kind": "conflict",
                        "text": "kein vorhandener Ordner passt, und aus unsicherem Text wird kein neuer angelegt"})
        return {"outcome": "review", "reasons": reasons}
    if cl == "gering":
        outcome = "review"
    elif reliable:
        outcome = "auto" if cl == "hoch" else "suggest"
    elif rl == "eingeschraenkt":
        outcome = "suggest"
    else:                                   # schlecht
        outcome = "suggest" if (cl == "hoch" and title_supports) else "review"
        if outcome == "suggest":
            reasons.append({"cause": "Erkennung", "text": "Vorschlag stützt sich auf Titel/Dateiname – der Text selbst ist unsicher",
                            "kind": "conflict"})
    if not reliable and cl == "hoch":
        reasons.append({"cause": "Erkennung", "text": "Inhalt spricht klar für diese Einordnung, aber der gelesene Text ist "
                        "nicht verlässlich genug für ein automatisches Einordnen", "kind": "conflict"})
    return {"outcome": outcome, "reasons": reasons}
