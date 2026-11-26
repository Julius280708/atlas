"""ATLAS V8 live evaluation — the real engine, the real local models, a scratch data directory.

    ATLAS_DATA_DIR=<scratch> .venv/bin/python tests/live/notebook_v8_eval.py [--skip-a]

Three corpora, reported separately (never mixed):
  A  synthetic documents with expected labels (tests/data/generated/organize*, created for testing) — imported through
     the app's /notes/import endpoint: typed PDFs → notebook import; photos / image-only PDFs → handwriting pipeline (V7)
  B  REAL handwritten documents: the 16 PDFs in ~/Downloads/handwritting (read-only). Their text is the recognition
     output already stored from the V5d evaluation run (recognition is not run again). Titles are blanked to the date so
     the subject cannot be read from the file name. Labels: subject from the writer's file names (Mathe, Religion) and,
     marked separately, from the assistant's earlier content labelling (VK = Vorkurs Mathematik, Test.pdf = Chemie).
     They are imported as "existing notes" and organised with the bulk flow (analyse → preview → apply).
     B' (diagnostic): the same documents with the assistant's reference transcriptions instead of the recognition output.
  C  synthetic Markdown documents written for V8 with labels by construction: several topics per document, similar but
     different topics, synonyms, theory/exercise pairs, formula sheet, a continuation, a personal reminder — imported
     through /notes/import (continuous organisation).
"""
from __future__ import annotations

import asyncio
import glob
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE.parent))

OUT = HERE / "notebook_v8_results.json"
DATA = HERE.parent / "data"
HW = Path("~/Downloads/handwritting").expanduser()

C_DOCS = {
    "mikro_vl3.md": ("# Mikro VL 3 – Angebot und Nachfrage\n\n## Nachfrage\nDie Nachfragekurve fällt: steigt der Preis, sinkt die "
                     "nachgefragte Menge. Verschiebungen entstehen durch Einkommen, Präferenzen und Preise anderer Güter.\n\n"
                     "## Angebot\nDie Angebotskurve steigt, weil höhere Preise die Produktion lohnender machen.\n\n## Marktgleichgewicht\n"
                     "Im Schnittpunkt von Angebot und Nachfrage liegt der Gleichgewichtspreis $p^*$ mit $q_D(p^*) = q_S(p^*)$. "
                     "Ein Höchstpreis unter $p^*$ führt zu einem Nachfrageüberhang.\n",
                     {"fach": ["Wirtschaft", "Volkswirtschaft"], "gebiet": ["Mikro"], "topics": [["Angebot", "Nachfrage", "Gleichgewicht", "Markt"]],
                      "genre": ["explanation", "theory", "summary"]}),
    "mikro_vl4.md": ("# Mikro VL 4 – Elastizitäten und Marktformen\n\n## Preiselastizität\nDie Preiselastizität der Nachfrage "
                     "$\\varepsilon = \\frac{\\Delta q / q}{\\Delta p / p}$ misst, wie stark die Menge auf Preisänderungen reagiert. "
                     "Bei $|\\varepsilon| > 1$ ist die Nachfrage elastisch.\n\n## Marktformen\nVollkommene Konkurrenz, Monopol und "
                     "Oligopol unterscheiden sich in der Zahl der Anbieter; der Monopolist setzt Grenzerlös gleich Grenzkosten.\n",
                     {"fach": ["Wirtschaft", "Volkswirtschaft"], "gebiet": ["Mikro"], "topics": [["Elastizit"], ["Marktform", "Monopol", "Konkurrenz"]],
                      "genre": ["explanation", "theory", "summary"]}),
    "makro_geldpolitik.md": ("# Geldpolitik und Inflation\n\nDas Bruttoinlandsprodukt misst die gesamtwirtschaftliche Produktion. "
                             "Die Inflationsrate ist die Veränderung des Preisniveaus. Die Zentralbank steuert über den Leitzins die "
                             "Geldmenge; nach der Quantitätsgleichung $M \\cdot V = P \\cdot Y$ treibt eine zu schnell wachsende Geldmenge "
                             "das Preisniveau. Arbeitslosigkeit und Inflation hängen kurzfristig über die Phillips-Kurve zusammen.\n",
                             {"fach": ["Wirtschaft", "Volkswirtschaft"], "gebiet": ["Makro"], "topics": [["Inflation", "Geld"]],
                              "genre": ["explanation", "theory", "summary"]}),
    "analysis_drei_themen.md": ("# Analysis – Wiederholung\n\n## Ableitungen\nDie Ableitung $f'(x)=\\lim_{h\\to0}\\frac{f(x+h)-f(x)}{h}$ ist "
                                "die Steigung der Tangente. Produktregel $(uv)'=u'v+uv'$, Kettenregel $(f(g(x)))'=f'(g(x))\\,g'(x)$.\n\n"
                                "## Kurvendiskussion\nNullstellen, Extrempunkte ($f'(x)=0$ und $f''(x)\\neq0$), Wendepunkte ($f''(x)=0$), "
                                "Monotonie und Krümmung ergeben zusammen das Bild des Graphen.\n\n## Exponentialfunktionen\n"
                                "$f(x)=e^{x}$ ist ihre eigene Ableitung; allgemein $(a^x)' = a^x \\ln a$. Exponentielles Wachstum "
                                "$N(t)=N_0 e^{kt}$ beschreibt Bakterienkulturen und Zinseszins.\n",
                                {"fach": ["Mathematik"], "gebiet": ["Analysis", "Differential"],
                                 "topics": [["Ableitung", "Differential"], ["Kurvendiskussion", "Funktionsuntersuchung", "Extrem"], ["Exponential"]],
                                 "genre": ["explanation", "theory", "summary", "mixed"]}),
    "bedingte_wk_theorie.md": ("# Bedingte Wahrscheinlichkeit\n\nDie bedingte Wahrscheinlichkeit $P(A\\mid B)=\\frac{P(A\\cap B)}{P(B)}$ "
                               "beschreibt die Wahrscheinlichkeit von $A$, wenn $B$ bereits eingetreten ist. Zwei Ereignisse sind "
                               "unabhängig, wenn $P(A\\cap B)=P(A)P(B)$. Der Satz von Bayes kehrt die Bedingung um: "
                               "$P(A\\mid B)=\\frac{P(B\\mid A)P(A)}{P(B)}$. Mit dem Satz der totalen Wahrscheinlichkeit wird $P(B)$ "
                               "aus einer Zerlegung berechnet.\n",
                               {"fach": ["Mathematik"], "gebiet": ["Stochastik", "Wahrscheinlichkeit"], "topics": [["Bedingt", "Bayes"]],
                                "genre": ["explanation", "theory"]}),
    "stochastik_uebungsblatt.md": ("# Übungsblatt 5\n\n**Aufgabe 1.** Eine Urne enthält 3 rote und 5 blaue Kugeln. Es wird zweimal ohne "
                                   "Zurücklegen gezogen. Berechne die Wahrscheinlichkeit, dass die zweite Kugel rot ist, wenn die erste "
                                   "blau war.\n\n**Aufgabe 2.** Ein Test erkennt eine Krankheit mit 99 % Sicherheit, 2 % der Gesunden "
                                   "werden fälschlich positiv getestet, 1 % der Bevölkerung ist krank. Wie groß ist $P(\\text{krank}\\mid "
                                   "\\text{positiv})$? (Satz von Bayes)\n\n**Aufgabe 3.** Sind die Ereignisse „gerade Augenzahl“ und "
                                   "„Augenzahl größer 3“ beim Würfelwurf unabhängig?\n",
                                   {"fach": ["Mathematik"], "gebiet": ["Stochastik", "Wahrscheinlichkeit"], "topics": [["Bedingt", "Bayes"]],
                                    "genre": ["exercises"]}),
    "formelsammlung_mechanik.md": ("# Formelsammlung Mechanik\n\n- Geschwindigkeit: $v = \\frac{\\Delta s}{\\Delta t}$\n"
                                   "- Gleichmäßig beschleunigt: $s = \\frac12 a t^2 + v_0 t$\n- Kraft: $F = m a$\n"
                                   "- Kinetische Energie: $E_{kin} = \\frac{1}{2} m v^2$\n- Potentielle Energie: $E_{pot} = m g h$\n"
                                   "- Arbeit: $W = F \\cdot s$\n- Impuls: $p = m v$\n",
                                   {"fach": ["Physik"], "gebiet": ["Mechanik", "Kinematik", "Dynamik"], "topics": [],
                                    "genre": ["formulas"]}),
    "energie_erklaerung.md": ("# Was ist kinetische Energie?\n\nEin bewegter Körper kann Arbeit verrichten. Beschleunigt eine Kraft $F$ "
                              "einen Körper der Masse $m$ aus der Ruhe über die Strecke $s$, ist die Arbeit $W = F \\cdot s = m a s$. "
                              "Mit $v^2 = 2 a s$ folgt $E_{kin} = \\frac{1}{2} m v^2$. Beim freien Fall wird potentielle Energie in "
                              "kinetische umgewandelt; die Summe bleibt erhalten (Energieerhaltung).\n",
                              {"fach": ["Physik"], "gebiet": ["Mechanik", "Energie", "Dynamik"], "topics": [["Energie"]],
                               "genre": ["explanation", "theory"]}),
    "matrizen_multiplikation.md": ("# Matrixmultiplikation\n\nDas Produkt $C = AB$ einer $m\\times n$-Matrix $A$ mit einer "
                                   "$n\\times p$-Matrix $B$ hat die Einträge $c_{ij} = \\sum_{k=1}^n a_{ik} b_{kj}$: Zeile mal Spalte. "
                                   "Die Multiplikation ist assoziativ, aber nicht kommutativ. Die Einheitsmatrix $E$ erfüllt $AE = A$. "
                                   "Eine Matrix ist invertierbar, wenn ihre Determinante ungleich null ist.\n",
                                   {"fach": ["Mathematik"], "gebiet": ["Lineare Algebra"], "topics": [["Matri"]],
                                    "genre": ["explanation", "theory"]}),
    "gauss_loesung.md": ("# Lösung: Lineares Gleichungssystem\n\nGegeben: $x + 2y + z = 4$, $2x - y + 3z = 9$, $x + y - z = 0$.\n\n"
                         "Schritt 1: II − 2·I ergibt $-5y + z = 1$. Schritt 2: III − I ergibt $-y - 2z = -4$. Schritt 3: aus "
                         "der zweiten Gleichung $y = 4 - 2z$, eingesetzt $-5(4-2z) + z = 1$, also $11z = 21$ … Ergebnis nach "
                         "Rückwärtseinsetzen: $z = \\frac{21}{11}$, $y = \\frac{2}{11}$, $x = \\frac{1}{11}$. Probe in allen drei Gleichungen.\n",
                         {"fach": ["Mathematik"], "gebiet": ["Lineare Algebra"], "topics": [["Gleichungssystem", "Gauß", "Gauss", "LGS"]],
                          "genre": ["solution", "exercises"]}),
    "schwingung_dgl.md": ("# Harmonischer Oszillator\n\nEine Masse $m$ an einer Feder mit Federkonstante $k$ erfährt die Rückstellkraft "
                          "$F = -kx$. Newton liefert die Differentialgleichung $m\\ddot x + kx = 0$. Ansatz $x(t) = A\\cos(\\omega t + "
                          "\\varphi)$ mit $\\omega = \\sqrt{k/m}$. Die charakteristische Gleichung $\\lambda^2 + \\omega^2 = 0$ hat die "
                          "Lösungen $\\lambda = \\pm i\\omega$. Mit Dämpfung $m\\ddot x + b\\dot x + kx = 0$ klingt die Amplitude "
                          "exponentiell ab.\n",
                          {"fach": ["Physik"], "gebiet": ["Mechanik", "Schwingung"], "topics": [["Schwing", "Oszillator"]],
                           "secondary": "Mathematik", "genre": ["explanation", "theory"]}),
    "erinnerung.md": ("Nicht vergessen: Mittwoch Zahnarzt 14 Uhr, Bücher zurückgeben, Mama anrufen.\n",
                      {"fach": None, "genre": ["reminder"]}),
}
C_LINKS = {("bedingte_wk_theorie.md", "stochastik_uebungsblatt.md"): "theory_exercises",
           ("formelsammlung_mechanik.md", "energie_erklaerung.md"): "shared_formula",
           ("mikro_vl3.md", "mikro_vl4.md"): "continuation"}
C_NOT_LINKED = [("mikro_vl3.md", "makro_geldpolitik.md"), ("matrizen_multiplikation.md", "bedingte_wk_theorie.md")]
SEARCH = [
    ("Wo habe ich über partielle Integration geschrieben?", ["hw_mathe_integrale.jpg", "Kopie von hw_mathe_integrale (2).jpg"]),
    ("Finde meine Notizen über Angebot und Nachfrage", ["mikro_vl3.md"]),
    ("Zeige mir alle Übungen zu bedingter Wahrscheinlichkeit", ["stochastik_uebungsblatt.md"]),
    ("Welche Dokumente erklären Matrixmultiplikation?", ["matrizen_multiplikation.md"]),
    ("Finde die Formel für kinetische Energie", ["formelsammlung_mechanik.md", "energie_erklaerung.md"]),
    ("Where did I write about the chain rule?", ["analysis_drei_themen.md"]),
    ("Satz von Bayes", ["bedingte_wk_theorie.md", "stochastik_uebungsblatt.md"]),
    ("E_{kin} = \\frac{1}{2} m v^2", ["formelsammlung_mechanik.md", "energie_erklaerung.md"]),
]


def label_b(fname: str) -> tuple[str, str]:
    if " Mathe " in fname:
        return "Mathematik", "writer (file name)"
    if " Religion " in fname:
        return "Religion", "writer (file name)"
    if " VK " in fname:
        return "Mathematik", "assistant (content; VK = Vorkurs)"
    return "Chemie", "assistant (content)"


def norm(s: str | None) -> str:
    return (s or "").lower()


def matches(value: str | None, options: list[str]) -> bool:
    v = norm(value)
    return any(norm(o) in v or v in norm(o) for o in options if o) if v else False


async def wait_jobs(c, ids, timeout=7200):
    t0 = time.time()
    pending = [i for i in ids if i]
    while pending and time.time() - t0 < timeout:
        await asyncio.sleep(3)
        pending = [i for i in pending if c.get(f"/jobs/{i}").json()["status"] in ("queued", "running")]
    return not pending


async def wait_idle(c, timeout=7200):
    t0 = time.time()
    while time.time() - t0 < timeout:
        act = c.get("/jobs").json()
        if not act:
            return True
        await asyncio.sleep(4)
    return False


def main():
    from fastapi.testclient import TestClient

    from atlas_engine.engine import Engine
    from atlas_engine.notebook import content as CT
    from atlas_engine.notebook import notes as N
    from atlas_engine.notebook import organize as ORG
    from atlas_engine.notebook import reorganise as RO
    from atlas_engine.notebook import taxonomy as T
    from atlas_engine.server import create_app

    skip_a = "--skip-a" in sys.argv
    eng = Engine()
    db = eng.db
    res: dict = {"started": time.strftime("%Y-%m-%d %H:%M"), "data_dir": str(eng.paths.root)}
    work = eng.paths.root / "_eval_inputs"
    work.mkdir(exist_ok=True)
    with TestClient(create_app(eng)) as c:
        loop = asyncio.new_event_loop()
        run = loop.run_until_complete
        # ---------------------------------------------------------------- B: real handwriting as pre-existing notes
        stored: dict[tuple[str, int], str] = {}
        for f in sorted(glob.glob(str(HERE / "hw_eval_results_v5d_*.json"))):
            for p in json.load(open(f))["pages"]:
                tex = next(iter(glob.glob(os.path.join(p["dir"], "*.tex"))), None)
                if tex:
                    stored[(p["file"], p["page"])] = Path(tex).read_text()
        refs: dict[tuple[str, int], str] = {}
        for f in sorted((DATA / "handwriting").glob("reference*.json")):
            for p in json.load(open(f))["pages"]:
                refs[(p["file"], p["page"])] = "\n".join(p["text"])
        b_ids, bp_ids = {}, {}
        for fname in sorted({k[0] for k in stored}):
            pages = sorted(k[1] for k in stored if k[0] == fname)
            body = "\n\n".join(f"<!-- page {pg} -->\n" + "\n".join(t for _, t in CT.hw_pages_text(stored[(fname, pg)])) for pg in pages)
            date = re.match(r"[\d-]+", fname)
            title = ("Notizen " + date.group(0)) if date else "Notizen"
            nid = N.create_typed(db, title=title, body=body)
            db.exec("UPDATE notes SET doc_type='handwritten', source_format='pdf', recognition_status='complete', source_path=? WHERE id=?",
                    (json.dumps([fname]), nid))
            b_ids[fname] = nid
            ref_body = "\n\n".join(f"<!-- page {pg} -->\n" + refs.get((fname, pg), "") for pg in pages)
            bp_ids[fname] = ref_body
        t0 = time.time()
        analysed = run(RO.analyse_all(db, eng.llm))
        preview = run(RO.preview(db, eng.llm))
        applied = run(RO.apply_all(db, eng.llm))
        res["B_bulk"] = {"analyse": analysed, "seconds": round(time.time() - t0),
                         "preview_stats": preview["stats"], "preview_new_categories": preview["new_categories"],
                         "preview_merge_candidates": preview["merge_candidates"], "apply": {k: v for k, v in applied.items() if k != "new_categories"},
                         "categories_created": applied["new_categories"]}
        rows = []
        for fname, nid in b_ids.items():
            exp, src = label_b(fname)
            v = ORG.view(db, nid)
            cl = v["classification"]
            prim = next((s for s in v["subjects"] if s["role"] == "primary"), None)
            rows.append({"file": fname, "expected": exp, "label_source": src, "predicted_path": cl.get("path"),
                         "confidence": cl.get("confidence"), "state": prim["state"] if prim else None, "genre": cl.get("genre"),
                         "topics": [" › ".join(t["path"]) for t in cl.get("topics") or []], "reason": cl.get("reason"),
                         "notes": cl.get("notes"), "pages": cl.get("pages"),
                         "filed_path": prim["path"] if prim else None,
                         "subject_correct": bool(prim) and norm(prim["path"][0]) == norm(exp),
                         "proposed_subject_correct": bool(cl.get("path")) and norm(cl["path"][0]) == norm(exp),
                         "filed_correct": bool(prim) and prim["state"] != "suggested" and norm(prim["path"][0]) == norm(exp)})
        res["B_documents"] = rows
        # B': reference transcriptions, same pipeline, in a separate pass (diagnostic, not filed)
        bprime = []
        for fname, body in bp_ids.items():
            nid = N.create_typed(db, title="Ref " + fname[:10], body=body)
            db.exec("UPDATE notes SET doc_type='handwritten' WHERE id=?", (nid,))
            out = run(ORG.analyse(db, eng.llm, nid))
            exp, src = label_b(fname)
            bprime.append({"file": fname, "expected": exp, "predicted_path": out.get("path"), "confidence": out.get("confidence"),
                           "subject_correct": bool(out.get("path")) and norm(out["path"][0]) == norm(exp)})
            db.exec("DELETE FROM notes WHERE id=?", (nid,))
        res["B_prime_reference_text"] = bprime
        OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1))
        # ---------------------------------------------------------------- C: synthetic Markdown through /notes/import
        c_ids = {}
        times = {}
        for name, (text, _) in C_DOCS.items():
            p = work / name
            p.write_text(text)
            t1 = time.time()
            with open(p, "rb") as fh:
                r = c.post("/notes/import", files=[("files", (name, fh, "text/markdown"))]).json()
            c_ids[name] = r["note_id"]
            run(wait_jobs(c, [r["job_id"]]))
            run(wait_idle(c))
            times[name] = round(time.time() - t1, 1)
        rows = []
        for name, (_, exp) in C_DOCS.items():
            nid = c_ids[name]
            v = ORG.view(db, nid)
            cl = v["classification"]
            path = cl.get("path") or []
            found_topics = [" › ".join(t["path"]) for t in cl.get("topics") or []] + ([path[2]] if len(path) > 2 else [])
            exp_topics = exp.get("topics") or []
            hit = [any(matches(ft, opts) or any(norm(o) in norm(ft) for o in opts) for ft in found_topics + [" › ".join(path)]) for opts in exp_topics]
            prim = next((s for s in v["subjects"] if s["role"] == "primary"), None)
            row = {"doc": name, "path": path, "topics": found_topics, "confidence": cl.get("confidence"), "genre": cl.get("genre"),
                   "state": prim["state"] if prim else None, "seconds": times[name], "secondary": cl.get("secondary"),
                   "filed_path": prim["path"] if prim else None}
            if prim:
                path = prim["path"]                    # judge where the document was actually filed
            if exp["fach"] is None:
                row["expected"] = "personal note: under Persönliches or not filed — never a school subject"
                row["subject_correct"] = (not prim or prim["state"] == "suggested") or path[:1] == ["Persönliches"]
            else:
                row["expected"] = {"fach": exp["fach"], "gebiet": exp.get("gebiet")}
                row["subject_correct"] = bool(path) and any(norm(path[0]) == norm(f) for f in exp["fach"])
                row["subtopic_correct"] = len(path) > 1 and any(norm(g) in norm(path[1]) or norm(g) in norm(" ".join(path[1:])) for g in exp["gebiet"])
                row["topics_expected"] = len(exp_topics)
                row["topics_found"] = sum(hit)
                if exp.get("secondary"):
                    row["secondary_correct"] = any(norm(exp["secondary"]) in norm(s) for s in cl.get("secondary") or [])
            row["genre_correct"] = cl.get("genre") in exp["genre"]
            rows.append(row)
        res["C_documents"] = rows
        # relationships
        from atlas_engine.notebook import links as LK
        found_links = []
        for name, nid in c_ids.items():
            for r in LK.for_note(db, nid):
                other = next((k for k, v in c_ids.items() if v == r["note_id"]), str(r["note_id"]))
                for l in r["links"]:
                    found_links.append((name, other, l["kind"], r["reasons"]))
        pairs = {(a, b, k) for a, b, k, _ in found_links}
        res["C_links"] = {
            "expected": {f"{a} ~ {b}": {"kind": k, "found": (a, b, k) in pairs or (b, a, k) in pairs} for (a, b), k in C_LINKS.items()},
            "must_not_link": {f"{a} ~ {b}": [k for x, y, k in pairs if {x, y} == {a, b}] for a, b in C_NOT_LINKED},
            "all": sorted({tuple(sorted([a, b])) + (k,) for a, b, k, _ in found_links}),
        }
        OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1))
        # ---------------------------------------------------------------- A: synthetic documents incl. scans via import
        a_ids, a_times = {}, {}
        if not skip_a:
            sys.path.insert(0, str(DATA))
            from make_organize_hard import EXPECTED as EXP_HARD
            exp_a = dict(EXP_HARD)
            exp_a.update({"analysis_folgen.pdf": {"fach": "Mathematik", "sub": ["Analysis"]},
                          "physik_mechanik.jpg": {"fach": "Physik", "sub": ["Mechanik"]},
                          "reichsgruendung.pdf": {"fach": "Geschichte", "sub": []},
                          "attention_paper.pdf": {"fach": "Informatik", "sub": ["KI", "Künstliche", "Maschinelles", "Machine", "Deep", "Neuron"]},
                          "qm_mathematik.pdf": {"fach": "Physik", "sub": ["Quanten"], "sec": "Mathematik"},
                          "analysis_folgen_kopie.pdf": {"duplicate_of": "analysis_folgen.pdf"}})
            files = sorted(glob.glob(str(DATA / "generated" / "organize" / "*"))) + sorted(glob.glob(str(DATA / "generated" / "organize_hard" / "*")))
            for f in files:
                name = Path(f).name
                t1 = time.time()
                mime = "text/plain" if name.endswith(".txt") else ("application/pdf" if name.endswith(".pdf") else "image/jpeg")
                with open(f, "rb") as fh:
                    r = c.post("/notes/import", files=[("files", (name, fh, mime))])
                if r.status_code != 200:
                    a_ids[name] = None
                    continue
                r = r.json()
                a_ids[name] = r["note_id"]
                run(wait_jobs(c, [d["job_id"] for d in r.get("documents") or [r]]))
                run(wait_idle(c))
                a_times[name] = {"seconds": round(time.time() - t1, 1), "route": (r.get("documents") or [{}])[0].get("route")}
            rows = []
            for name, nid in a_ids.items():
                e = exp_a.get(name, {})
                if not nid:
                    rows.append({"doc": name, "error": "import failed"})
                    continue
                v = ORG.view(db, nid)
                cl = v["classification"]
                path = cl.get("path") or []
                prim = next((s for s in v["subjects"] if s["role"] == "primary"), None)
                if prim:
                    path = prim["path"]                # judge where the document was actually filed
                row = {"doc": name, "route": a_times.get(name, {}).get("route"), "seconds": a_times.get(name, {}).get("seconds"),
                       "path": path, "confidence": cl.get("confidence"), "state": prim["state"] if prim else None,
                       "genre": cl.get("genre"), "topics": [" › ".join(t["path"]) for t in cl.get("topics") or []],
                       "secondary": cl.get("secondary"), "duplicate_of": v.get("duplicate_title"),
                       "recognition": db.scalar("SELECT recognition_status FROM notes WHERE id=?", (nid,))}
                if "duplicate_of" in e:
                    row["expected"] = {"duplicate_of": e["duplicate_of"]}
                    row["duplicate_correct"] = bool(v.get("duplicate_title"))
                elif e.get("fach") is None and "fach" in e:
                    row["expected"] = "not filed automatically"
                    row["subject_correct"] = not prim or prim["state"] == "suggested"
                elif e:
                    row["expected"] = {"fach": e["fach"], "alt": e.get("alt"), "sub": e.get("sub")}
                    row["subject_correct"] = bool(path) and (norm(path[0]) == norm(e["fach"]) or any(norm(path[0]) == norm(a) for a in e.get("alt") or [])
                                                             or norm(e["fach"]) in norm(path[0]))
                    row["subtopic_correct"] = (not e.get("sub")) or any(norm(s) in norm(" ".join(path[1:])) for s in e["sub"])
                    if e.get("sec") and e["sec"] != "any":
                        row["secondary_correct"] = any(norm(e["sec"]) in norm(s) for s in cl.get("secondary") or [])
                rows.append(row)
            res["A_documents"] = rows
        # ---------------------------------------------------------------- search
        name_of = {**{v: k for k, v in c_ids.items()}, **{v: k for k, v in a_ids.items() if v}, **{v: k for k, v in b_ids.items()}}
        sres = []
        for q, expect in SEARCH:
            r = c.get("/notebook/search", params={"q": q}).json()
            got = [name_of.get(x["note_id"], str(x["note_id"])) for x in r["results"]]
            avail = [e for e in expect if e in name_of.values()]
            if not avail:
                continue
            sres.append({"query": q, "understood": r["understood"], "expected": avail, "top3": got[:3],
                         "hit_at_1": bool(got) and got[0] in avail, "hit_at_3": any(g in avail for g in got[:3]),
                         "first": r["results"][0] if r["results"] else None})
        res["search"] = sres
        # ---------------------------------------------------------------- categories: duplicates
        cats = db.q("SELECT id, name, parent_id FROM subjects")
        res["categories"] = {"total": len(cats), "tree": T.tree(db), "merge_candidates": T.merge_candidates(db),
                             "labels": sorted(T.label(db, x["id"]) for x in cats)}
        res["finished"] = time.strftime("%Y-%m-%d %H:%M")
        OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1))
        loop.close()
    print(json.dumps(summary(res), ensure_ascii=False, indent=1))


def summary(res: dict) -> dict:
    out = {}
    for key in ("A_documents", "B_documents", "C_documents"):
        rows = [r for r in res.get(key, []) if "subject_correct" in r]
        if not rows:
            continue
        s = {"documents": len(rows), "subject_accuracy": f"{sum(r['subject_correct'] for r in rows)}/{len(rows)}"}
        sub = [r for r in rows if "subtopic_correct" in r]
        if sub:
            s["subtopic_accuracy"] = f"{sum(r['subtopic_correct'] for r in sub)}/{len(sub)}"
        tp = [r for r in rows if r.get("topics_expected")]
        if tp:
            s["topics_found"] = f"{sum(r['topics_found'] for r in tp)}/{sum(r['topics_expected'] for r in tp)}"
        g = [r for r in rows if "genre_correct" in r]
        if g:
            s["genre_accuracy"] = f"{sum(r['genre_correct'] for r in g)}/{len(g)}"
        rev = [r for r in res.get(key, []) if r.get("state") in (None, "suggested")]
        s["review_share"] = f"{len(rev)}/{len(res.get(key, []))}"
        secs = [r["seconds"] for r in res.get(key, []) if r.get("seconds")]
        if secs:
            s["seconds_per_document_median"] = sorted(secs)[len(secs) // 2]
        out[key] = s
    if res.get("B_documents"):
        w = [r for r in res["B_documents"] if r["label_source"].startswith("writer")]
        out["B_writer_labelled"] = f"{sum(r['subject_correct'] for r in w)}/{len(w)}"
    if res.get("B_prime_reference_text"):
        bp = res["B_prime_reference_text"]
        out["B_prime_subject_accuracy"] = f"{sum(r['subject_correct'] for r in bp)}/{len(bp)}"
    if res.get("search"):
        out["search_hit_at_1"] = f"{sum(r['hit_at_1'] for r in res['search'])}/{len(res['search'])}"
        out["search_hit_at_3"] = f"{sum(r['hit_at_3'] for r in res['search'])}/{len(res['search'])}"
    if res.get("C_links"):
        out["links_expected_found"] = sum(1 for v in res["C_links"]["expected"].values() if v["found"])
        out["links_forbidden_present"] = sum(1 for v in res["C_links"]["must_not_link"].values() if v)
    if res.get("categories"):
        out["categories"] = res["categories"]["total"]
        out["duplicate_category_candidates"] = len(res["categories"]["merge_candidates"])
    return out


if __name__ == "__main__":
    main()
