"""Handwritten notes → LaTeX studio: sanitising, uncertainty, profile, template, compiler, TikZ, pipeline, API.

The pipeline test uses a fake vision model (deterministic replies) but the real pdflatex/latexmk."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from atlas_engine.handwriting import compiler as C
from atlas_engine.handwriting import latexfix as LF
from atlas_engine.handwriting import personal as PS
from atlas_engine.handwriting import pipeline as PL
from atlas_engine.handwriting import reader as R
from atlas_engine.handwriting import store as S
from atlas_engine.handwriting import template as T
from atlas_engine.handwriting import tikz as TZ

needs_tex = pytest.mark.skipif(C.tex_available() is None, reason="no LaTeX installation")


# ---- sanitising ------------------------------------------------------------------------------------------------------

def test_sanitize_text_and_maths():
    src = ("\\documentclass{article}\\usepackage{x}\\begin{document}\n"
           "\\section{1.1 Zahlbereichserweiterungen}\n"
           "50% der Fälle & mehr_x, Preis #1 → Ergebnis ≙ Sinn ↯\n"
           "$$ a_1 = ∑ x² $$\n"
           "\\begin{definition}[Definition 3:] Wenn $a,b ∈ ℝ$ \\end{definition}\n"
           "\\begin{weirdenv}Inhalt\\end{weirdenv}\n"
           "\\begin{align*} a &= b \\\\ c &= d \\end{align*}\n"
           "Offene Klammer {ohne Ende\n\\end{document}")
    out = LF.sanitize(src)
    assert "\\documentclass" not in out and "\\usepackage" not in out and "\\begin{document}" not in out
    assert "\\nsection{1.1}{Zahlbereichserweiterungen}" in out
    assert "50\\% der Fälle \\& mehr\\_x" in out and "\\#1" in out
    assert "$\\rightarrow$" in out and "$\\entspricht$" in out and "$\\lightning$" in out
    assert "\\[" in out and "\\sum" in out and "^{2}" in out and "$$" not in out
    assert "\\begin{definition}[3]" in out and "\\mathbb{R}" in out
    assert "weirdenv" not in out and "Inhalt" in out
    assert "a &= b \\\\ c &= d" in out                       # & and \\ kept inside align
    assert out.count("{") == out.count("}")


def test_sanitize_orphan_items_and_linebreaks():
    out = LF.sanitize("\\item erster Punkt \\\\\n\\item zweiter Punkt\nNormaler Satz \\\\\nNoch einer")
    assert out.startswith("\\begin{itemize}") and "\\end{itemize}" in out
    assert "\\\\" not in out


def test_apply_marks_word_inline_display():
    raw = (LF.S_OPEN + "0" + LF.S_SEP + "kontroll" + LF.S_CLOSE + " und $" + LF.S_OPEN + "1" + LF.S_SEP + LF.S_CLOSE +
           "x^2$ sowie \\[" + LF.S_OPEN + "2" + LF.S_SEP + LF.S_CLOSE + " a=b \\]")
    marks = [{"kind": "word", "alts": ["konkret"]}, {"kind": "math", "alts": ["x^3"]}, {"kind": "math", "alts": []}]
    tex, flagged = LF.apply_marks(LF.sanitize(raw), marks)
    assert "\\unsicher[konkret]{kontroll}" in tex
    assert "\\unsicher{$x^2$}" in tex
    assert "\\pruefen{Formel unsicher gelesen}\\[ a=b \\]" in tex
    assert [f["kind"] for f in flagged] == ["inline_math", "display_math", "word"] or len(flagged) == 3
    assert all(f["marker"] in tex for f in flagged)
    assert not any(c in tex for c in LF.SENTINELS)


# ---- uncertainty from token probabilities ----------------------------------------------------------------------------

def _tok(t, p=0.99, alts=()):
    return (t, p, list(alts))


def test_mark_uncertain_words_and_maths():
    tokens = [_tok("Gott"), _tok(" ist"), _tok(" nicht"), _tok(" kontroll", 0.27, [(" konkret", 0.67), (" kontroll", 0.27)]),
              _tok(" erfassbar"), _tok(",", 0.3, [(".", 0.6)]), _tok("\n"), _tok("\\"), _tok("item", 0.2, [("begin", 0.7)]),
              _tok(" Wert"), _tok(" $"), _tok("x", 0.3, [("v", 0.5)]), _tok("^"), _tok("2"), _tok("$")]
    text, marks, actions = R.mark_uncertain(tokens)
    words = [m for m in marks if m["kind"] == "word"]
    assert [m["reading"] for m in words] == ["kontroll"] and words[0]["alts"] == ["konkret"]
    assert any(m["kind"] == "math" and "v^2" in m["alts"] for m in marks)
    tex, flagged = LF.apply_marks(LF.sanitize(text), marks)
    assert "\\unsicher[konkret]{kontroll}" in tex and "\\unsicher{$x^2$}" in tex
    assert "\\unsicher[begin]" not in tex                      # a LaTeX command is never an "uncertain word"


def test_profile_resolves_uncertain_words(paths):
    from atlas_engine.db import Database
    db = Database(paths)
    img = Image.new("RGB", (60, 20), "white")
    PS.add_sample(db, paths.hw_profile, kind="word", image=img, machine="kontroll", text="konkret", status="confirmed", origin="correction")
    PS.add_sample(db, paths.hw_profile, kind="line", image=img, machine="Ya zum Leben", text="Ja zum Leben", status="confirmed", origin="correction")
    PS.add_sample(db, paths.hw_profile, kind="line", image=img, machine="Unsinn", text=None, status="pending", origin="training_review")
    prof = PS.load(db, paths.hw_profile, mode="legacy")
    assert prof.confirmed == 2                                  # pending samples never count
    assert prof.misreadings["kontroll"][0] == "konkret" and prof.misreadings["Ya"][0] == "Ja"
    assert "Unsinn" not in prof.vocabulary
    tokens = [_tok("ihn"), _tok(" nicht"), _tok(" kontroll", 0.27, [(" konkret", 0.6)]), _tok(" erfassen")]
    text, marks, actions = R.mark_uncertain(tokens, prof)
    assert "konkret erfassen" in text and not marks and actions[0]["action"] == "misreading"
    assert "kontroll" in prof.prompt_block() and len(prof.example_messages(lambda p: "b64")) == 4


def test_profile_examples_match_line_kind(paths):
    """A prose line gets prose examples, a formula line formula examples (maths examples on a German text page raised
    CER 0.08 → 0.31 in the held-out measurement)."""
    from atlas_engine.db import Database
    db = Database(paths)
    img = Image.new("RGB", (60, 20), "white")
    for t in ("Gott geht uns unbedingt an, trotzdem", "Metalle sind duktil und leitfähig"):
        PS.add_sample(db, paths.hw_profile, kind="line", image=img, machine=t, text=t, status="confirmed", origin="training_review")
    for t in ("f_a(0) = 0^3 - 3 \\cdot 0 = 0", "a = 0"):
        PS.add_sample(db, paths.hw_profile, kind="equation", image=img, machine=t, text=t, status="confirmed", origin="training_review")
    PS.add_sample(db, paths.hw_profile, kind="line", image=img, machine="Wirklichkeit", text="Wirklichkeit", status="confirmed",
                  origin="training_review")
    prof = PS.load(db, paths.hw_profile, mode="legacy")
    assert {e["cls"] for e in prof.examples} == {"math", "text"}
    assert all(e["text"] != "Wirklichkeit" for e in prof.examples)        # confirmed fragment: not an example
    text_turns = [m["content"] for m in prof.example_messages(lambda p: "b64", "text") if m["role"] == "assistant"]
    math_turns = [m["content"] for m in prof.example_messages(lambda p: "b64", "math") if m["role"] == "assistant"]
    assert text_turns and all("=" not in t for t in text_turns)
    assert math_turns and all("=" in t for t in math_turns)
    assert PS.example_class("Die Zahl $i$ mit der Eigenschaft $i^2 = -1$ heißt imaginäre") == "text"
    assert PS.example_class("$\\sqrt{-1} \\cdot \\sqrt{-1} = 1$") == "math"


# ---- template and compiler -------------------------------------------------------------------------------------------

BODY = r"""\originalseite{1}
\nsection{1.}{Komplexe Zahlen}
\nsubsection{1.1}{Zahlbereichserweiterungen}
Funktionen mit Parameter heißen \term{Schar}. Unsicher: \unsicher[konkret]{kontroll}, \unleserlich.
\begin{definition}[2]
Die Zahl $i$ mit $i^2=-1$ heißt \term{imaginäre Einheit}.
\end{definition}
\pruefen{Formel unsicher gelesen}\begin{equation}\label{eq:a}\sqrt{-1}\cdot\sqrt{-1}=1 \lightning\end{equation}
Nach \cref{eq:a} gilt ein Widerspruch. Umlaute äöüß ÄÖÜ, \enquote{Elektronengas}, \SI{9.81}{\metre\per\second\squared}, \ce{H2O}.
\begin{theorem}[Satz von Pythagoras] $a^2+b^2=c^2$ \end{theorem}
\begin{example}[] $f_k(x)=2x+k$ \end{example}
\begin{tabular}{lr}\toprule A & B\\\midrule 1 & 2\\\bottomrule\end{tabular}
"""


@needs_tex
def test_template_compiles_with_review_list(tmp_path):
    tex = T.document(title="Mathe VK – Komplexe Zahlen", subtitle="Mathematik", body=BODY, doc_date="30.09.2026")
    p = tmp_path / "doc.tex"
    p.write_text(tex)
    r = C.compile_document(p)
    assert r["ok"], r["errors"]
    import pymupdf
    text = "".join(pg.get_text() for pg in pymupdf.open(r["pdf"]))
    assert "Zu prüfende Stellen" in text and "kontroll" in text and "Definition 2." in text
    assert "1.1" in text and "Zahlbereichserweiterungen" in text
    clean = T.document(title="x", body=BODY, review=False)
    p.write_text(clean)
    r2 = C.compile_document(p)
    text2 = "".join(pg.get_text() for pg in pymupdf.open(r2["pdf"]))
    assert r2["ok"] and "Zu prüfende Stellen" not in text2


@needs_tex
def test_failed_compile_keeps_last_pdf_and_reports_line(tmp_path):
    p = tmp_path / "doc.tex"
    p.write_text(T.document(title="T", body="Hallo Welt."))
    assert C.compile_document(p)["ok"]
    before = (tmp_path / "doc.pdf").read_bytes()
    good = p.read_text()
    broken = good.replace("Hallo Welt.", "Hallo \\foobarbaz{Welt}.")
    p.write_text(broken)
    r = C.compile_document(p)
    assert not r["ok"]
    line = broken.split("\n").index(next(l for l in broken.split("\n") if "foobarbaz" in l)) + 1
    assert r["errors"][0]["line"] == line and "Undefined control sequence" in r["errors"][0]["message"]
    assert r["errors"][0]["hint"]
    assert (tmp_path / "doc.pdf").read_bytes() == before        # the last good PDF is untouched


def test_write_source_keeps_history(paths):
    doc = {"dir": "handwritten/0001-x", "name": "x"}
    (paths.root / doc["dir"]).mkdir(parents=True)
    S.write_source(paths, doc, "v1")
    S.write_source(paths, doc, "v2")
    S.write_source(paths, doc, "v2")
    S.write_source(paths, doc, "v3")
    assert S.read_source(paths, doc) == "v3"
    hist = S.history(paths, doc)
    assert len(hist) == 2
    assert sorted((paths.root / doc["dir"] / "history" / h["name"]).read_text() for h in hist) == ["v1", "v2"]


# ---- TikZ --------------------------------------------------------------------------------------------------------------

def test_clean_expr():
    assert TZ.clean_expr("f(x) = 2x+1") == "2*x+1"
    assert TZ.clean_expr("sin(x)") == "sin(deg(x))"
    assert TZ.clean_expr("e^{-x}") == "exp(-x)"
    assert TZ.clean_expr("\\frac{1}{x}") == "((1)/(x))"
    assert TZ.clean_expr("x^2 - 3x") == "x^2 - 3*x"
    assert TZ.clean_expr("__import__('os')") is None
    assert TZ.clean_expr("hello world") is None


FORCE = {"kind": "force_diagram", "caption": "Kräfte am Block", "readable": True, "axes": None, "functions": [], "elements": [
    {"type": "rectangle", "points": [[400, 400], [600, 600]], "text": "$m$"},
    {"type": "arrow", "points": [[500, 600], [500, 900]], "text": "$F_G$", "anchor": "right"},
    {"type": "arrow", "points": [[500, 400], [500, 120]], "text": "$F_N$", "anchor": "right"},
    {"type": "ground", "points": [[200, 600], [800, 600]]},
    {"type": "spring", "points": [[100, 500], [400, 500]]},
    {"type": "angle", "points": [[800, 600], [200, 600], [500, 400]], "text": "$\\alpha$"}]}
GRAPH = {"kind": "function_graph", "caption": "Schar", "readable": True,
         "axes": {"x_label": "$x$", "y_label": "$y$", "x_min": -3, "x_max": 3.5, "y_min": -2.5, "y_max": 3,
                  "x_ticks": [-1, 1, 2, 3], "y_ticks": [-2, -1, 1, 2]},
         "functions": [{"expr": "2x+1", "domain": [-1.5, 1], "label": "$f_1$", "color": "orange"},
                       {"expr": "2*x-1", "domain": [-0.5, 1.7], "color": "blue", "style": "dashed"}],
         "elements": [{"type": "point", "points": [[0, 1]]}, {"type": "line", "points": [[0, 1], [1, 1]], "style": "dashed"}]}


def test_tikz_generation_preserves_labels_and_arrow_direction():
    t = TZ.generate(FORCE, (800, 800), width_cm=8)
    for lab in ("$F_G$", "$F_N$", "$m$", "$\\alpha$"):
        assert lab in t
    m = re.search(r"\\draw\[->[^\]]*\] \(([\d.]+),([\d.]+)\) -- \(([\d.]+),([\d.]+)\) node\[right,inner sep=2pt\] \{\$F_G\$\}", t)
    assert m and float(m.group(4)) < float(m.group(2))          # F_G points down (image y grows downwards)
    g = TZ.generate(GRAPH, (800, 600))
    assert "\\begin{axis}" in g and "{2*x+1}" in g and "xtick={-1,1,2,3}" in g and "$f_1$" in g


@needs_tex
def test_tikz_scenes_compile(tmp_path):
    sets = {"kind": "set_diagram", "caption": "Zahlbereiche", "readable": True, "axes": None, "functions": [], "elements": [
        {"type": "ellipse", "points": [[500, 500]], "rx": 450, "ry": 300}, {"type": "ellipse", "points": [[450, 500]], "rx": 300, "ry": 200},
        {"type": "label", "points": [[850, 300]], "text": "$\\mathbb{C}$"}, {"type": "label", "points": [[700, 450]], "text": "$\\sqrt{2}$"}]}
    for i, sc in enumerate((FORCE, GRAPH, sets)):
        r, img = TZ._render(TZ.generate(sc, (800, 600)), tmp_path, f"s{i}")
        assert r["ok"] and img is not None, r["errors"]


# ---- pipeline with a fake vision model ------------------------------------------------------------------------------

class FakeVision:
    """Replies like the vision model would; probabilities make one word uncertain."""
    def __init__(self, db):
        from fakes import FakeLLM
        self.base = FakeLLM(db)
        self.calls = []

    def role_config(self, role):
        return self.base.role_config(role)

    async def chat(self, role, messages, *, schema=None, images=None, options=None, timeout=600, priority="normal"):
        prompt = messages[-1]["content"]
        self.calls.append(prompt[:40])
        if prompt.startswith("Find every hand-drawn figure"):
            return json.dumps([{"bbox_2d": [550, 600, 950, 950], "kind": "force_diagram", "description": "Kräfte"}])
        if prompt.startswith("In this handwritten strip, find"):
            n = len(re.findall(r"^\d+\. ", prompt, re.M))
            return json.dumps([{"n": i + 1, "bbox_2d": [100, 200, 400, 500]} for i in range(n)])
        if prompt.startswith("This LaTeX fragment"):
            return "Repariert."
        return "ok"

    async def chat_json(self, role, messages, schema, *, images=None, retries=2, options=None, priority="normal"):
        prompt = messages[-1]["content"]
        if "element by element" in prompt:
            return {"elements": [{"element": "block m", "in_reconstruction": "yes"}, {"element": "arrow F_G down", "in_reconstruction": "yes"},
                                 {"element": "arrow F_N up", "in_reconstruction": "yes"}], "extra": []}
        return FORCE

    async def chat_detailed(self, role, messages, *, options=None, timeout=900, top_logprobs=4):
        self.bands = getattr(self, "bands", 0) + 1
        if self.bands > 1:
            return {"text": "Weiterer Text.", "tokens": [("Weiterer", 0.98, []), (" Text", 0.98, []), (".", 0.99, [])]}
        body = ["\\section{1.1 Kräfte}\n", "Die", " Kraft", " ist", " kontroll", " gerichtet", ".\n", "\\[", " F", " =", " m", "a", " \\]\n",
                "\\ABBILDUNG{1}\n"]
        toks = [(t, 0.97, []) for t in body]
        toks[4] = (" kontroll", 0.25, [(" konkret", 0.6), (" kontroll", 0.25)])
        return {"text": "".join(body), "tokens": toks}


def _page(path: Path) -> Path:
    img = Image.new("RGB", (1200, 1600), "white")
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype("/System/Library/Fonts/Noteworthy.ttc", 48)
    except OSError:
        f = ImageFont.load_default()
    for i, line in enumerate(["1.1 Kräfte", "Die Kraft ist konkret gerichtet.", "F = m a"]):
        d.text((100, 120 + i * 140), line, fill=(20, 30, 120), font=f)
    d.rectangle((760, 1050, 960, 1200), outline=(20, 30, 120), width=6)
    d.line((860, 1200, 860, 1450), fill=(20, 30, 120), width=6)
    img.save(path)
    return path


@needs_tex
def test_pipeline_end_to_end_with_fake_model(paths, tmp_path, monkeypatch):
    from atlas_engine.db import Database
    db = Database(paths)
    monkeypatch.setattr(R, "check_equations", None, raising=False)
    db.set_setting("hw.texteller_check", False)
    db.set_setting("hw.reading", "strips")                 # V1 path (kept selectable); V2 has its own test below
    llm = FakeVision(db)
    did = S.create(db, paths, [_page(tmp_path / "Kraefte 01-10-2026.png")], title="Kräfte 01-10-2026", subject="Physik")
    steps = []
    out = asyncio.run(PL.process(db, llm, paths, did, lambda p, m, s=None, n=None: steps.append((m, s, n))))
    doc = S.get(db, did)
    tex = S.read_source(paths, doc)
    assert out["compile_ok"] and doc["status"] == "ready" and S.pdf_path(paths, doc).exists()
    assert doc["doc_date"] == "01.10.2026"
    assert "\\nsection{1.1}{Kräfte}" in tex and "\\unsicher[konkret]{kontroll}" in tex
    assert "\\begin{tikzpicture}" in tex and "$F_G$" in tex and "\\caption[Kräfte am Block]{Kräfte am Block}" in tex
    assert "\\ABBILDUNG" not in tex and "\\originalseite{1}" in tex
    items = S.items(db, did, "open")
    word = next(i for i in items if i["kind"] == "word")
    assert word["reading"] == "kontroll" and word["crop"] and S.resolve_file(paths, doc, word["crop"])
    rec = S.load_recognition(paths, doc)
    assert rec["figures"][0]["status"] in ("ok", "doubtful") and rec["figures"][0]["score"] == 10 and rec["model"]
    # correction → source patched, recompiled, confirmed sample for the profile
    r = PL.resolve_item(db, paths, word["id"], "correct", "konkret")
    assert r["source_changed"] and r["compile"]["ok"] and r["sample_id"]
    tex2 = S.read_source(paths, doc)
    assert "konkret gerichtet" in tex2 and "\\unsicher[konkret]{kontroll}" not in tex2
    prof = PS.load(db, paths.hw_profile)
    assert prof.misreadings["kontroll"][0] == "konkret"
    assert S.history(paths, doc)                                # the version before the correction is kept
    # a broken edit keeps the last good PDF
    pdf_before = S.pdf_path(paths, doc).read_bytes()
    res = PL.save_and_compile(db, paths, did, tex2.replace("\\end{document}", "\\undefinedcommandxyz\n\\end{document}"))
    assert not res["ok"] and res["errors"][0]["line"] and S.pdf_path(paths, doc).read_bytes() == pdf_before
    assert S.get(db, did)["compile_ok"] == 0
    # notebook index entry with plain text (search / organisation / knowledge graph)
    note = db.one("SELECT * FROM notes WHERE id=?", (S.get(db, did)["note_id"],))
    assert note and note["doc_type"] == "handwritten"


def test_detex_plain_text():
    t = T.document(title="x", body=BODY)
    plain = PL.detex(t)
    assert "Zahlbereichserweiterungen" in plain and "kontroll" in plain and "\\unsicher" not in plain
    assert "Definition 2:" in plain and "$i^2=-1$" in plain


# ---- API -------------------------------------------------------------------------------------------------------------

@needs_tex
def test_api_import_edit_compile(fake_engine, tmp_path):
    from fastapi.testclient import TestClient
    from atlas_engine.server import create_app
    app = create_app(fake_engine)
    with TestClient(app) as c:
        page = _page(tmp_path / "seite.png")
        r = c.post("/hw/documents", files=[("files", ("seite.png", page.read_bytes(), "image/png"))],
                   data={"title": "Testnotiz", "process": "false"})
        assert r.status_code == 200
        did = r.json()["doc_id"]
        assert c.get("/hw/documents").json()[0]["id"] == did
        src = T.document(title="Testnotiz", body="Hallo $x^2$.")
        assert c.put(f"/hw/documents/{did}/source", json={"text": src}).json()["ok"]
        assert c.get(f"/hw/documents/{did}/source").text == src
        res = c.post(f"/hw/documents/{did}/compile", json={}).json()
        assert res["ok"]
        pdf = c.get(f"/hw/documents/{did}/pdf")
        assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
        bad = c.post(f"/hw/documents/{did}/compile", json={"text": src.replace("Hallo", "\\nope Hallo")}).json()
        assert not bad["ok"] and bad["errors"]
        assert c.get(f"/hw/documents/{did}/pdf").content == pdf.content
        assert c.get(f"/hw/documents/{did}/file", params={"rel": "../../atlas.db"}).status_code == 404
        d = c.get(f"/hw/documents/{did}").json()
        assert d["pages"] == ["page-001.png"] and d["compile_ok"] == 0
        prof = c.get("/hw/profile").json()
        assert prof["confirmed"] == 0


# ---- robustness ---------------------------------------------------------------------------------------------------------

def test_unwrap_undefined_command():
    err = {"message": "Undefined control sequence.", "context": "l.42 \\nexample{Bsp.: $f(x)$}{Parameter}"}
    assert PL._undefined_command(err) == "\\nexample"
    assert PL._unwrap_command("A \\nexample{Bsp.: $f(x)$}{Parameter} B \\nexamples", "\\nexample") == \
        "A Bsp.: $f(x)$ Parameter B \\nexamples"


def test_refine_box_does_not_swallow_neighbouring_text():
    import numpy as np
    from atlas_engine.handwriting import pages as P
    m = np.zeros((400, 400), dtype=bool)
    m[100:300, 200] = True                      # drawing: vertical axis
    m[200, 120:330] = True                      # horizontal axis (leaves the detected box slightly)
    m[205:215, 20:110] = True                   # handwriting just left of the drawing
    box = P.refine_box(m, 1.0, (130, 90, 320, 310))
    assert box[0] > 100                          # the text at x < 110 stays outside


def test_figure_decision_rules():
    empty = {"kind": "function_graph", "axes": {"x_min": -1, "x_max": 1, "y_min": -1, "y_max": 1}, "functions": [], "elements": []}
    assert TZ._decide({"score": 10, "problems": []}, empty) == "flagged"          # an empty coordinate system is never ok
    assert TZ._decide({"score": 9, "problems": []}, FORCE, similarity=0.2) == "doubtful"
    assert TZ._decide({"score": 9, "problems": []}, FORCE, similarity=0.6) == "ok"
    assert TZ._decide({"score": 4, "problems": []}, FORCE, similarity=0.6) == "flagged"
    assert TZ._decide(None, FORCE) == "flagged"


@needs_tex
def test_long_document_tables_figures_references(tmp_path):
    parts = []
    for s in range(1, 7):
        parts.append(f"\\originalseite{{{s}}}\n\\nsection{{{s}.}}{{Abschnitt {s}: Größen, Maße und Übungen}}")
        parts.append("Text mit Umlauten äöüÄÖÜß, Sonderzeichen 50\\,\\% \\& \\#3 \\_x, Anführungen \\enquote{Spannung}. " * 6)
        parts.append("\\begin{align}\n" + " \\\\\n".join(
            f"\\sigma_{{{k}}} &= \\frac{{F_{{{k}}}}}{{A_{{{k}}}}} = \\int_0^{{l}} \\frac{{\\partial u(x,t)}}{{\\partial x}}\\,\\mathrm{{d}}x + \\sum_{{i=1}}^{{n}} \\lambda_i^{{{k}}} \\label{{eq:s{s}k{k}}}"
            for k in range(1, 9)) + "\n\\end{align}")
        parts.append(f"Nach \\cref{{eq:s{s}k3}} und \\cref{{fig:s{s}}} folgt die Behauptung.")
        parts.append("\\begin{figure}[htbp]\\centering\n" + TZ.generate(FORCE if s % 2 else GRAPH, (800, 600), 7) +
                     f"\n\\caption{{Skizze {s}}}\\label{{fig:s{s}}}\\end{{figure}}")
        parts.append("\\begin{matrix}a\\end{matrix}" if False else "$\\begin{pmatrix} 1 & 2 & 3 \\\\ 4 & 5 & 6 \\end{pmatrix}$")
        if s == 3:
            rows = " \\\\\n".join(f"{i} & {i * 0.25:.2f} & Werkstoff {i} äö & $\\varepsilon_{{{i}}}$" for i in range(60))
            parts.append("\\begin{longtable}{rrll}\\toprule Nr & Wert & Bezeichnung & Dehnung \\\\ \\midrule\\endhead\n" + rows +
                         " \\\\ \\bottomrule\\end{longtable}")
        parts.append("\\clearpage" if s == 4 else "")
    body = "\n\n".join(parts)
    p = tmp_path / "lang.tex"
    p.write_text(T.document(title="Technische Mechanik – Zusammenfassung", subtitle="Mechanik", body=body))
    r = C.compile_document(p, timeout=400)
    assert r["ok"], r["errors"][:3]
    import pymupdf
    d = pymupdf.open(r["pdf"])
    text = "".join(pg.get_text() for pg in d)
    assert d.page_count >= 8
    assert "Inhaltsverzeichnis" in text                       # ≥3 sections → table of contents
    assert "??" not in text                                   # every reference resolved
    assert "Werkstoff 59" in text and "äö" in text
    assert not [w for w in r["warnings"] if "nicht definiert" in w]


def test_locate_accepts_label_replies():
    class L:
        async def chat(self, *a, **k):
            return ('```json\n[{"bbox_2d": [64, 508, 97, 541], "label": "Funktion mit Parameter"},'
                    '{"bbox_2d": [300, 140, 480, 208], "label": "f_k(x) = 2x + k"}]\n```')
    boxes = asyncio.run(R.locate(L(), Image.new("RGB", (100, 50)), ["Funktion mit Parameter", "f_k(x) = 2x + k", "f'_k(x) = 2"]))
    assert boxes == {0: (0.064, 0.508, 0.097, 0.541), 1: (0.3, 0.14, 0.48, 0.208)}


def test_repeated_lines_and_text_in_maths():
    earlier = ["\\item Gott geht uns unbedingt an - trotzdem können wir uns ihm nicht annähern"]
    new = "Neue Zeile hier\n\\begin{itemize}\n\\item Gott geht uns unbedingt an - trotzdem können wir uns ihm nicht annähern\n\\end{itemize}"
    assert PL._drop_repeats(new, earlier) == "Neue Zeile hier"
    assert LF.sanitize("\\[ \\text{können für uns} \\]") == "können für uns"
    assert "\\text{für }" in LF.sanitize("$f(x) = 2 \\quad \\text{für } x$")


def test_display_maths_with_spaced_linebreak_and_heading_emphasis():
    t = "\\[ \\left.\\begin{aligned} a&=1\\\\[0.5em] b&=2 \\end{aligned}\\right\\} \\]\nund \\[ c=d \\]"
    eqs = R.display_equations(t)
    assert len(eqs) == 2 and eqs[1][2] == "c=d" and "b&=2" in eqs[0][2]
    assert LF.sanitize("\\section{\\term{1.2} Definition komplexer Zahlen}") == "\\nsection{1.2}{Definition komplexer Zahlen}"
    assert LF.sanitize("\\section{Definition 2: Die Zahl $i$}").startswith("\\begin{definition}[2]")
    assert LF.sanitize("\\section{Folgerung}") == "\\par\\noindent\\textbf{Folgerung:}"


def test_tags_titles_multiline_and_repair_guard():
    out = LF.sanitize("\\[ a = 1 \\\\ b = 2 \\]\n\\tag{$1=-1$}")
    assert out == "\\begin{gather*} a = 1 \\\\ b = 2  \\tag{1=-1} \\end{gather*}"
    assert LF.sanitize("\\[ \\begin{cases} x \\\\ y \\end{cases} \\]").startswith("\\[")
    assert "\\begin{align*}" in LF.sanitize("\\[ a &= 1 \\\\ b &= 2 \\]")
    out = LF.sanitize("\\begin{definition}[Definition 3: Wenn a und b reelle Zahlen sind, dann ist]\n$a+ib$\n\\end{definition}")
    assert out.startswith("\\begin{definition}[3] Wenn a und b reelle Zahlen sind, dann ist")
    assert "(Gleichung 1)" in LF.sanitize("Text \\tag{Gleichung 1}")
    good = "Die Zahl $i$ heißt \\[ i^2=-1 \\]"
    assert PL._same_content(good, "Die Zahl $i$ heißt \\[ i^2=-1 \\]  ")
    assert not PL._same_content(good, "Die Zahl i heit \\[ i^2=-1 ]")      # a repair that drops $ / ß / \\] is rejected


# ---- V2: regions, two readers, consensus, completeness ---------------------------------------------------------------

class FakeV2(FakeVision):
    """Primary reader 'fake-hw' and second reader (vision role) with scripted, partly disagreeing readings."""
    PRIMARY = ["\\section{1.1 Kräfte}", "Die Kraft ist kontroll gerichtet.", "\\[ F = m a \\]", "%LEER"]
    SECOND = ["1.1 Kräfte", "Die Kraft ist konkret gerichtet.", "\\[ F = m \\cdot b \\]", "Zusatz am Rand"]

    def __init__(self, db):
        super().__init__(db)
        self.n = {"p": 0, "s": 0}
        self.unloaded = []

    def handwriting_model(self):
        return "fake-hw"

    async def unload(self, model):
        self.unloaded.append(model)

    async def chat_detailed(self, role, messages, *, options=None, timeout=900, top_logprobs=4, model=None):
        if model == "fake-hw":
            t = self.PRIMARY[min(self.n["p"], 3)]
            self.n["p"] += 1
            toks = [(w, 0.97, []) for w in re.findall(r"\S+\s*", t)]
        else:
            t = self.SECOND[min(self.n["s"], 3)]
            self.n["s"] += 1
            toks = [(t, 0.97, [])]
        return {"text": t, "tokens": toks}


def _page4(path: Path) -> Path:
    img = Image.new("RGB", (1200, 1600), "white")
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype("/System/Library/Fonts/Noteworthy.ttc", 48)
    except OSError:
        f = ImageFont.load_default()
    for i, line in enumerate(["1.1 Kräfte", "Die Kraft ist konkret gerichtet.", "F = m a", "Zusatz am Rand"]):
        d.text((140, 120 + i * 160), line, fill=(20, 30, 120), font=f)
    d.rectangle((760, 1050, 960, 1200), outline=(20, 30, 120), width=6)
    d.line((860, 1200, 860, 1450), fill=(20, 30, 120), width=6)
    img.save(path)
    return path


def test_layout_regions_one_per_line(tmp_path):
    from atlas_engine.handwriting import layout as LY
    from atlas_engine.handwriting import pages as P
    img = P.load(_page4(tmp_path / "p.png"))
    mask, sc = P.ink_mask(img)
    regs = LY.text_regions(mask, sc, 1, [(700, 1000, 1000, 1500)])
    assert [r.rid for r in regs] == ["p1-r01", "p1-r02", "p1-r03", "p1-r04"]
    assert all(r.box[1] < r2.box[1] for r, r2 in zip(regs, regs[1:]))
    assert all(r.box[3] < 1000 for r in regs)                 # the drawing is excluded


def test_consensus_marks_disagreement_and_missing_formula():
    from atlas_engine.handwriting import lines as LN
    tex, items, st = LN.consensus("Die Kraft ist kontroll gerichtet. $F = m a$", "Die Kraft ist konkret gerichtet. $F = m b$ und $x^2 + 1 = 0$", None)
    assert "\\unsicher[konkret]{kontroll}" in tex
    assert st["word_disagree"] == 1 and st["math_disagree"] == 1
    assert "„a“ oder „b“" in next(i for i in items if i["kind"] == "inline_math")["why"]
    assert "Formel nur vom zweiten Leser gefunden" in tex and "x^2 + 1 = 0" in tex   # no formula disappears
    # agreement → unmarked; arithmetic that does not hold → marked even when both agree
    tex2, items2, _ = LN.consensus("\\[ 2 + 2 = 4 \\]", "\\[ 2+2=4 \\]", None)
    assert items2 == [] and "\\pruefen" not in tex2
    tex3, items3, st3 = LN.consensus("\\[ 0^3 - 3 \\cdot 1 = 0 \\]", "\\[ 0^3 - 3 \\cdot 1 = 0 \\]", None)
    assert st3["math_inconsistent"] == 1 and "Rechnung geht nicht auf" in tex3


def test_known_confusion_marks_even_when_readers_agree():
    from atlas_engine.handwriting import lines as LN
    from atlas_engine.handwriting.personal import Profile
    prof = Profile(confirmed=3, symbol_notes=[("+", "t", 2)])
    tex, items, st = LN.consensus("$f_+(x) = + \\cdot x^2$", "$f_+(x) = + \\cdot x^2$", prof)
    assert st["known_confusion"] == 1 and "Bekannte Verwechslung" in items[0]["why"]
    assert Profile(confirmed=1, symbol_notes=[("+", "t", 1)]).confusions == {}      # one correction is not "repeatedly"


@needs_tex
def test_pipeline_v2_regions_two_readers(paths, tmp_path):
    from atlas_engine.db import Database
    db = Database(paths)
    db.set_setting("hw.texteller_check", False)
    llm = FakeV2(db)
    did = S.create(db, paths, [_page4(tmp_path / "Kraefte 02-10-2026.png")], title="Kräfte V2", subject="Physik")
    out = asyncio.run(PL.process(db, llm, paths, did, lambda *a, **k: None))
    doc = S.get(db, did)
    tex = S.read_source(paths, doc)
    rec = S.load_recognition(paths, doc)
    assert out["compile_ok"], doc.get("compile_errors")
    assert rec["reading"] == "regions" and rec["readers"]["primary"] == "fake-hw"
    assert "\\unsicher[konkret]{kontroll}" in tex                          # word disagreement
    assert "Leser uneinig" in tex                                            # formula disagreement
    assert "Nur vom zweiten Leser gelesen" in tex and "Zusatz am Rand" in tex  # region the primary returned empty
    c = rec["completeness"]
    assert c["regions"] == 4 and c["read"] == 3 and c["second_only"] == 1 and c["unread"] == 0
    assert llm.unloaded                                                      # models are run one after the other
    regs = rec["pages"][0]["regions"]
    assert [r["rid"] for r in regs] == ["p1-r01", "p1-r02", "p1-r03", "p1-r04"] and all(r["box"] for r in regs)
    items = S.items(db, did, "open")
    kinds = sorted(i["kind"] for i in items if i["kind"] != "figure")
    assert "word" in kinds and "region" in kinds
    assert all(i["crop"] and S.resolve_file(paths, doc, i["crop"]) for i in items if i["kind"] != "figure")
    # confirming the second-only region keeps the text and removes the marker
    reg = next(i for i in items if i["kind"] == "region")
    PL.resolve_item(db, paths, reg["id"], "confirm")
    assert "Nur vom zweiten Leser gelesen" not in S.read_source(paths, doc) and "Zusatz am Rand" in S.read_source(paths, doc)


@needs_tex
def test_v2_reprocess_uses_reading_cache(paths, tmp_path):
    from atlas_engine.db import Database
    db = Database(paths)
    db.set_setting("hw.texteller_check", False)
    llm = FakeV2(db)
    did = S.create(db, paths, [_page4(tmp_path / "Kraefte 03-10-2026.png")], title="Cache", subject="Physik")
    asyncio.run(PL.process(db, llm, paths, did, lambda *a, **k: None))
    calls = dict(llm.n)
    asyncio.run(PL.process(db, llm, paths, did, lambda *a, **k: None))      # unchanged input → no model reading
    rec = S.load_recognition(paths, S.get(db, did))
    assert llm.n == calls and rec["completeness"]["cache_hits"] >= 7


@needs_tex
def test_compile_repair_puts_bare_maths_into_math_mode(paths, tmp_path):
    from atlas_engine.db import Database
    db = Database(paths)
    did = S.create(db, paths, [_page(tmp_path / "x.png")], title="Reparatur", subject="Mathematik")
    doc = S.get(db, did)
    pages_out = [{"page": 1, "figures": [], "bands": [{"band": 0, "tex": "y-Koordinaten:\n\\Rightarrow HOP (-\\sqrt{a} / 2a\\sqrt{a})"}]}]
    header = {"title": "Reparatur", "subtitle": "", "lang": "de", "doc_date": None}
    res, tex = asyncio.run(PL.compile_with_repair(None, paths, doc, header, pages_out, {}))
    assert res["ok"] and "$\\Rightarrow HOP (-\\sqrt{a} / 2a\\sqrt{a})$" in tex and "nicht übersetzen" not in tex


def test_sanitize_lone_trailing_dollar_is_dropped_not_doubled():
    assert LF.sanitize("ist linksgekrümmt $\\Rightarrow$ TIP$") == "ist linksgekrümmt $\\Rightarrow$ TIP"
    assert LF.sanitize("a $x+1") == "a $x+1$"


def test_consensus_keeps_words_only_the_second_reader_saw():
    from atlas_engine.handwriting import lines as LN
    tex, items, st = LN.consensus("Religion = Sinn fürs Unendliche\n\nGlaube = Gefühl der Abhängigkeit",
                                  "Religion = Sinn fürs Unendliche (nicht dogmatisch (Kirche), nicht ethisch (Kant)) Glaube = "
                                  "Gefühl der Abhängigkeit", None)
    assert st["text_second_only"] == 1 and "(nicht dogmatisch (Kirche), nicht ethisch (Kant))" in tex
    assert any(i["source"] == "second_only" and i["kind"] == "region" for i in items)


def test_reading_that_copies_a_personal_example_is_discarded():
    from atlas_engine.handwriting import lines as LN
    from atlas_engine.handwriting.personal import Profile
    prof = Profile(confirmed=2, examples=[{"image": None, "text": "y - Koordinate:", "kind": "line", "id": 1}])
    assert LN._echoes_example("y-Koordinate:", prof) and not LN._echoes_example("Stammfunktion:", prof)


def test_profile_modes_keep_images_away_from_text(paths):
    """Default: no image examples at all. text_math_img: formula examples only for formula lines. text: no maths notes."""
    from atlas_engine.db import Database
    db = Database(paths)
    img = Image.new("RGB", (60, 20), "white")
    PS.add_sample(db, paths.hw_profile, kind="line", image=img, machine="Gott geht uns unbedingt an", text="Gott geht uns unbedingt an",
                  status="confirmed", origin="training_review")
    for d in (1, 2):                                    # corrected in two documents
        PS.add_sample(db, paths.hw_profile, kind="equation", image=img, machine="a + b = c", text="a - b = c", status="confirmed",
                      origin="correction", source=f"Dokument {d}")
    b64 = lambda p: "b64"  # noqa: E731
    d = PS.load(db, paths.hw_profile)
    assert d.mode == PS.DEFAULT_MODE == "text_math"
    assert all(not d.example_messages(b64, c) for c in ("text", "math", None))
    assert d.confusions == {"+": "-"} and "Maths symbols" in d.prompt_block()
    t = PS.load(db, paths.hw_profile, mode="text")
    assert not t.confusions and "Maths symbols" not in t.prompt_block() and "Gott" in t.prompt_block()
    m = PS.load(db, paths.hw_profile, mode="text_math_img")
    assert not m.example_messages(b64, "text") and not m.example_messages(b64, None)
    shown = [x["content"] for x in m.example_messages(b64, "math") if x["role"] == "assistant"]
    assert shown and all("=" in x for x in shown)
    db.set_setting("hw.profile_mode", "legacy")
    assert PS.load(db, paths.hw_profile).mode == "legacy"                  # previous behaviour can be restored


def test_leak_check_finds_copied_and_neighbour_text():
    from atlas_engine.handwriting import lines as LN
    r = LN.leak_check("Da a und b gibt es keine Extrempunkte.", "Da a und b nicht definiert", ["gibt es keine Extrempunkte."], [])
    assert r["example"] == ["gibt es keine extrempunkte"]
    r = LN.leak_check("Glaube/Frömmigkeit = Gefühl des vollkommenen Abhängigkeits", "(nicht dogmatisch (Kirche), nicht ethisch (Kant))",
                      [], ["Glaube/Frömmigkeit = Gefühl des vollkommenen Abhängigkeits von"])
    assert r["neighbour"] and r["unlocated"] and not r["example"]
    r = LN.leak_check("Gott = Quelle des Gefühls", "Gott = Quelle des Gefühls", ["Gott ist Quelle des Gefühls"], [])
    assert r == {"example": [], "neighbour": [], "unlocated": False}      # also in the crop's own second reading: fine
    assert not LN.leak_check("f(0) = 0 0 0 3", "", ["0 0 0 3 x"], [])["example"]   # number runs are not phrases


class FakeLeak(FakeV2):
    """The main reader reads the line below (neighbour contamination) for region 2."""
    PRIMARY = ["\\section{1.1 Kräfte}", "Zusatz am Rand steht hier unten.", "\\[ F = m a \\]", "%LEER"]
    SECOND = ["1.1 Kräfte", "Die Kraft ist konkret gerichtet.", "\\[ F = m a \\]", "Zusatz am Rand steht hier unten."]


@needs_tex
def test_pipeline_replaces_reading_of_neighbouring_line(paths, tmp_path):
    from atlas_engine.db import Database
    db = Database(paths)
    db.set_setting("hw.texteller_check", False)
    did = S.create(db, paths, [_page4(tmp_path / "Kraefte 04-10-2026.png")], title="Leak", subject="Physik")
    out = asyncio.run(PL.process(db, FakeLeak(db), paths, did, lambda *a, **k: None))
    doc = S.get(db, did)
    tex = S.read_source(paths, doc)
    c = S.load_recognition(paths, doc)["completeness"]
    assert out["compile_ok"]
    assert "Die Kraft ist konkret gerichtet." in tex and "zweite Lesung verwendet" in tex
    assert c["leak_neighbour"] >= 1 and c["leak_replaced"] == 1
    it = next(i for i in S.items(db, did, "open") if i["kind"] == "region" and "Kraft" in (i.get("reading") or ""))
    assert any("Zusatz am Rand" in a for a in it["alternatives"])          # the main reading stays reviewable
