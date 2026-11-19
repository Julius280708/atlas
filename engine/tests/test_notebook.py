import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from atlas_engine.knowledge.index import chunk_blocks
from atlas_engine.knowledge.retrieval import search
from atlas_engine.notebook import latex as L
from atlas_engine.notebook import notes as N
from atlas_engine.notebook import structure as S
from atlas_engine.notebook.recognize import assess, math_segments, tex_distance
from atlas_engine.server import create_app

GEN = Path(__file__).parent / "data" / "generated"
SAMPLE = r"""# Thermodynamik

## Entropie

Definition (Entropie): Die Entropie ist ein Maß für die Anzahl der Mikrozustände $\Omega$, $S = k_B \ln \Omega$.

Satz (Zweiter Hauptsatz): In einem abgeschlossenen System gilt $\Delta S \geq 0$.

$$
dS = \frac{\delta Q_{rev}}{T}
$$

\begin{align}
F &= U - TS \\
dF &= -S\,dT - p\,dV
\end{align}

- Prozesse mit $\Delta S > 0$ sind irreversibel
- 100% Wirkungsgrad ist unmöglich & das gilt immer

| Größe | Symbol |
|---|---|
| Temperatur | $T$ |

[Diagram: Carnot-Kreisprozess im p-V-Diagramm]
"""


def test_parse_blocks_and_roundtrip():
    blocks = S.parse(SAMPLE)
    types = [b["type"] for b in blocks]
    assert types == ["heading", "heading", "definition", "theorem", "equation", "align", "list", "table", "figure"]
    assert blocks[2]["title"] == "Entropie"
    again = S.parse(S.to_markdown(blocks))
    assert [b["type"] for b in again] == types
    assert S.coverage(SAMPLE, blocks) > 0.95


def test_provenance_blocks():
    md = "Original text.\n\n::: ai\nAn AI clarification with $x^2$.\n:::\n\n::: verified (Wikipedia: Entropy)\nA correction.\n:::"
    blocks = S.parse(md)
    assert [b["origin"] for b in blocks] == ["original", "ai", "verified"]
    assert blocks[2]["source"] == "(Wikipedia: Entropy)"
    out = S.to_markdown(blocks)
    assert "::: ai" in out and "::: verified" in out


def test_latex_escaping_and_unicode():
    assert L.inline("50% & $x_1$ → ok", "en") == r"50\% \& $x_1$ $\rightarrow$ ok"
    assert L.inline("**bold** and *it*", "en") == r"\textbf{bold} and \emph{it}"
    assert r"\uncertain{Wort}" in L.inline("ein [?Wort?] hier", "de")
    assert L.clean_math("ψ ∈ ℋ") .replace(" ", "") == r"\psi\in\mathcal{H}"
    assert "[?alt" not in L.inline("a [?alt: x^2?] b", "en")


@pytest.mark.skipif(not L.tex_available(), reason="no TeX distribution")
def test_latex_compiles_german_and_english():
    for lang in ("de", "en"):
        tex, spans = L.build({"blocks": S.parse(SAMPLE), "subject": "Physik"}, lang=lang)
        assert r"\begin{definition}[Entropie]" in tex
        assert r"\begin{align}" in tex and r"\begin{tabular}" in tex
        res = L.compile_tex(tex)
        assert res["ok"], res["errors"]
        assert res["pdf"][:4] == b"%PDF"


@pytest.mark.skipif(not L.tex_available(), reason="no TeX distribution")
async def test_validation_repairs_or_falls_back(fake_engine):
    blocks = S.parse("Good $a^2$ text.\n\n$$\n\\frac{1}{2\n$$\n\nAlso \\undefinedmacro in $\\badcmd{x}$ maths.")
    fake_engine.llm.responses["Compiler error"] = {"fixed": "\\frac{1}{2}"}
    res = await L.build_validated(fake_engine.llm, {"blocks": blocks}, lang="en")
    assert res["ok"] is True
    actions = {r["action"] for r in res["repairs"]}
    assert actions  # something was repaired or preserved verbatim
    assert res["pdf"][:4] == b"%PDF"


def test_chunking_respects_pages_and_kinds():
    blocks = S.parse("<!-- page 1 -->\n## A\n\nDefinition: X is Y.\n\nSome text.\n\n<!-- page 2 -->\nMore text $a$.")
    ch = chunk_blocks(blocks)
    assert [c["kind"] for c in ch] == ["definition", "text", "text"]
    assert [c["page"] for c in ch] == [1, 1, 2]
    assert ch[0]["section"] == "A"


def test_math_check_helpers():
    assert tex_distance(r"\Omega(R)=cP(R)", r"\Omega ( R ) = c P ( R )") == 0
    assert tex_distance("a+b", "x-y") > 0.5
    md = "Text\n\n$$ a=b $$\n\n$x$\n\nmore $y$ inline"
    assert [s[2] for s in math_segments(md)] == ["a=b", "x"]
    needs, reasons, conf = assess("ok [?word?] and [illegible]", {"mean_confidence": 0.9}, 0.9, "vlm")
    assert needs and len(reasons) == 2


async def test_import_typed_pdf_end_to_end(fake_engine):
    eng = fake_engine
    nid = N.create_import(eng.db, eng.paths, [GEN / "long_typed.pdf"], title="Thermo")
    pages = eng.db.q("SELECT kind FROM note_pages WHERE note_id=?", (nid,))
    assert len(pages) == 12 and all(p["kind"] == "pdf_text" for p in pages)
    res = await N.process(eng.db, eng.llm, nid, lambda *a, **k: None)
    note = N.get(eng.db, nid)
    assert note["status"] == "ready"
    assert note["latex_status"] in ("ok", "unavailable")
    assert eng.db.scalar("SELECT count(*) FROM chunks WHERE note_id=?", (nid,)) >= 12
    # page references preserved in chunks
    assert eng.db.scalar("SELECT max(page_no) FROM chunks WHERE note_id=?", (nid,)) == 12
    hits = await search(eng.db, eng.llm, "entropy isolated system", k=3)
    assert hits and hits[0]["note_id"] == nid and hits[0]["page_no"]
    data, name = N.export_zip(eng.db, nid)
    z = zipfile.ZipFile(io.BytesIO(data))
    assert any(n.endswith("main.tex") for n in z.namelist())


async def test_import_scanned_pdf_uses_recognition(fake_engine, monkeypatch):
    eng = fake_engine

    async def fake_recognize(llm, image, hint="", workdir=None):
        return {"transcription": "# Seite\n\nDefinition: Stetigkeit.\n\n$$ f(x)=x^2 $$\n\n[?Wort?]", "source": "vlm", "ocr": None,
                "stats": {}, "agreement": None, "needs_review": True, "reasons": ["1 uncertain reading"], "confidence": 0.6}

    monkeypatch.setattr(N.R, "recognize_image", fake_recognize)
    nid = N.create_import(eng.db, eng.paths, [GEN / "scan_de.pdf"], title="Scan")
    assert [p["kind"] for p in eng.db.q("SELECT kind FROM note_pages WHERE note_id=?", (nid,))] == ["pdf_scan", "pdf_scan"]
    await N.process(eng.db, eng.llm, nid, lambda *a, **k: None)
    note = N.get(eng.db, nid)
    assert note["status"] == "needs_review"
    pid = note["pages"][0]["id"]
    N.correct_page(eng.db, pid, "# Seite\n\nDefinition: Stetigkeit.\n\n$$ f(x)=x^2 $$")
    assert eng.db.scalar("SELECT needs_review FROM note_pages WHERE id=?", (pid,)) == 0


def test_notes_api_typed_note_and_search(fake_engine):
    app = create_app(fake_engine)
    with TestClient(app) as c:
        r = c.post("/notes", json={"title": "Entropie", "body": SAMPLE, "subject": "Physik", "tags": ["thermo"]})
        assert r.status_code == 200
        nid = r.json()["id"]
        import time
        for _ in range(100):
            if not fake_engine.jobs.active():
                break
            time.sleep(0.05)
        n = c.get(f"/notes/{nid}").json()
        assert "thermo" in n["tags"]
        assert c.get("/notes", params={"q": "Mikrozustände"}).json()[0]["id"] == nid
        assert c.get("/notes", params={"q": "mikrozustande"}).json()[0]["id"] == nid   # diacritics-insensitive
        tex = c.get(f"/notes/{nid}/export/tex")
        assert tex.status_code == 200 and b"\\documentclass" in tex.content
        html = c.get(f"/notes/{nid}/export/overleaf").text
        assert "https://www.overleaf.com/docs" in html and "documentclass" in html


def test_pdf_text_layer_keeps_title_and_undoes_hyphenation():
    from pathlib import Path
    import pymupdf as fitz
    from atlas_engine.notebook.notes import _body_size, _page_text, _pdf_text_to_md
    from atlas_engine.notebook import structure as S
    f = Path(__file__).parent / "data/generated/organize/qm_mathematik.pdf"
    if not f.exists():
        import pytest
        pytest.skip("generate with tests/data/make_organize_docs.py")
    with fitz.open(f) as d:
        md = _pdf_text_to_md(_page_text(d[0], _body_size(d)))
    blocks = S.parse(md)
    assert blocks[0]["type"] == "heading" and blocks[0]["text"] == "Mathematische Methoden der Quantenmechanik"
    assert "Hilbertraum" in md and "Hil- bertraum" not in md
    assert _pdf_text_to_md("Deutsch-\nFranzösischer Krieg") == "Deutsch-Französischer Krieg"
