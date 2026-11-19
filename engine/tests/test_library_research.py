"""Library → Research: only LMU + BSB, honest access states, independent institutions, failures kept and retryable."""
import pytest

from atlas_engine.research import institutions as I
from atlas_engine.research import report

PAGE_TEXT = ("Die Einkommensteuer wurde in Preußen 1891 durch die Miquelsche Steuerreform eingeführt und galt als "
             "Vorbild für das Reich. Die Reform verband eine progressive Einkommensteuer mit kommunaler Entlastung.")


class ScriptLLM:
    """Answers by schema; can be told to fail at a stage."""
    def __init__(self, fail_on=None, bad_quote=False, treatment="lehrt", historical=True):
        self.fail_on, self.bad_quote, self.calls = fail_on, bad_quote, []
        self.treatment, self.historical = treatment, historical

    async def chat_json(self, role, messages, schema, **k):
        self.calls.append(schema)
        if schema is report.PLAN_SCHEMA:
            return {"sub_questions": ["Wann wurde die Einkommensteuer eingeführt?", "Wie wirkte die Reform?"],
                    "keywords_de": ["Einkommensteuer", "Steuerreform"], "keywords_en": ["income tax"],
                    "subjects_de": ["Einkommensteuer"] + (["Geschichte"] if self.historical else []), "historical": self.historical,
                    "broader_de": ["Finanzwissenschaft"], "broader_en": ["public finance"]}
        if self.fail_on == "extract":
            from atlas_engine.llm import OllamaUnavailable
            raise OllamaUnavailable("Ollama is not running.")
        quote = "frei erfundenes Zitat das nirgends steht und auch nicht vorkommt" if self.bad_quote else \
            "Die Einkommensteuer wurde in Preußen 1891 durch die Miquelsche Steuerreform eingeführt"
        return {"relevant": True, "treatment": self.treatment, "findings": [{"claim": "Preußen führte 1891 die Einkommensteuer ein.", "quote": quote,
                                                "sub_question": 1}], "position": "Reform als Vorbild.", "limitations": ""}

    async def chat(self, role, messages, **k):
        if self.fail_on == "write":
            from atlas_engine.llm import OllamaUnavailable
            raise OllamaUnavailable("Ollama läuft nicht.")
        return ("## Zusammenfassung des Themas\nPreußen führte 1891 eine Einkommensteuer ein [1, Scan 12]. Unbelegt [7]. "
                "Vorlesung [R2], erfunden [R99].\n## Vergleich der gefundenen Ressourcen\nVergleich [R2].\n"
                "## Empfohlene Lernreihenfolge\n1. [R2]\n## Begründung der Auswahl\nWeil [R2].\n"
                "## Wenn ich dieses Thema wirklich verstehen möchte\nZuerst [R2].")


def rec(title, bv, insts, **kw):
    return I.Record(title=title, bv=bv, institutions=set(insts), found_via={"test"}, subjects=["Einkommensteuer"], **kw)


@pytest.fixture
def libraries(monkeypatch):
    state = {"lmu": "ok", "bsb": "ok", "mdz": "ok", "forbidden": []}

    async def lmu(queries, n=40):
        if state["lmu"] != "ok":
            raise I.InstitutionUnavailable("lmu", "catalogue unavailable", "B3Kat SRU: network error")
        return [rec("Geschichte der Einkommensteuer", "BV001", {"lmu", "bsb"}),
                rec("Die Einkommensteuer im Kaiserreich", "BV002", {"lmu"},
                    links=[{"url": "https://example.org/licensed.pdf", "free": False, "kind": "fulltext", "note": ""}])]

    async def bsb(queries, n=20, open_access=False):
        if state["bsb"] != "ok":
            raise I.InstitutionUnavailable("bsb", "catalogue unavailable", "OPACplus: network error")
        if open_access:
            return []
        if False:
            raise I.InstitutionUnavailable("bsb", "catalogue unavailable", "OPACplus: network error")
        return [rec("Geschichte der Einkommensteuer", "BV001", {"bsb"}), rec("Steuerreform Preußen", "BV003", {"bsb"})]

    async def mdz(q, n=10):
        if state["mdz"] != "ok":
            raise I.InstitutionUnavailable("bsb", "digital collections unavailable", "network error")
        return [I.Record(title="Die Miquelsche Steuerreform Einkommensteuer", institutions={"bsb"}, found_via={"MDZ"},
                         medium="digitised", mdz_id="bsb10000001", mdz_pages=[12], subjects=["Einkommensteuer"])]

    async def page(mid, p):
        return PAGE_TEXT if p == 12 else "Inhaltsverzeichnis Seite " + str(p) + " " * 100

    async def nothing(*a, **k):
        return None

    async def forbidden(*a, **k):
        state["forbidden"].append(a)
        raise AssertionError("a non-institutional source was used")

    monkeypatch.setattr(I, "lmu_search", lmu)
    monkeypatch.setattr(I, "bsb_search", bsb)
    monkeypatch.setattr(I, "mdz_search", mdz)
    monkeypatch.setattr(I, "mdz_page", page)
    monkeypatch.setattr(I, "bsb_marc", nothing)
    monkeypatch.setattr(I, "mdz_details", nothing)
    from atlas_engine.research import learning_resources as LR

    async def gather(db, llm, topic, terms_de, terms_en, progress, **kw):
        if state.get("resources") == "none":
            return {"lectures": [], "online_courses": [], "videos": [], "extras": [], "_status": {}}
        mk = lambda cat, kind, title, access: {"category": cat, "kind": kind, "title": title, "url": f"https://x.org/{len(title)}",
                                               "institution": "TUM", "access": access, "description": "Einkommensteuer"}
        return {"lectures": [mk("lectures", "course", "Öffentliche Finanzen (Vorlesung)", "enrolment")],
                "online_courses": [], "videos": [mk("videos", "playlist", "Steuern erklärt – Reihe", "free_online")],
                "extras": [mk("extras", "book", "Open textbook on taxation", "open")], "_status": {"Test": "3 Treffer"}}

    async def evaluate(llm, items, topic, chat_rows, **kw):
        for r in items:
            r["evaluation"] = {"relevance": "hoch", "quality": "hoch", "depth": "solide", "teaching": "hoch",
                               "difficulty": "foundation", "completeness": "vollstaendig", "practical": "hoch"}
            r["rationale"] = "Erklärt die Einkommensteuer."
    monkeypatch.setattr(LR, "gather", gather)
    monkeypatch.setattr(LR, "evaluate", evaluate)

    async def no_pages(*a, **k):
        return []
    monkeypatch.setattr(I, "mdz_hit_pages", no_pages)
    from atlas_engine.research import papers, search, wikipedia
    for mod, name in ((papers, "openalex"), (papers, "crossref"), (papers, "arxiv"), (search, "web_search"),
                      (wikipedia, "search"), (wikipedia, "summary")):
        monkeypatch.setattr(mod, name, forbidden)
    return state


async def _run(db, llm, query="Geschichte der Einkommensteuer in Deutschland"):
    rid = report.create(db, query)
    try:
        await report.run(db, llm, rid, lambda *a, **k: None)
    except RuntimeError:
        pass
    return rid, report.get(db, rid)


async def test_completed_report_only_institutions_dedup_and_access(fake_engine, libraries):
    rid, r = await _run(fake_engine.db, ScriptLLM())
    assert r["status"] == "completed", r.get("error")
    assert libraries["forbidden"] == []                                   # no OpenAlex/Crossref/arXiv/web/Wikipedia
    m = r["meta"]
    assert m["institutions"]["lmu"]["status"] == "ok" and m["institutions"]["bsb"]["status"] == "ok"
    # BV001 is held by both and appears once, with both institutions
    cat = {e["bv"]: e for e in m["catalogue"]}
    assert cat["BV001"]["institutions"] == ["bsb", "lmu"]
    assert cat["BV002"]["access"] == "restricted" and cat["BV003"]["access"] == "catalogue_only"
    # the only document read is the MDZ scan; its quote is located on scan 12
    assert len(r["sources"]) == 1 and r["sources"][0]["access"] == "read"
    f = r["sources"][0]["findings"][0]
    assert f["page"] == 12 and f["page_kind"] == "scan"
    assert "[7]" not in r["report"] and "[R99]" not in r["report"]     # citations to non-existent sources removed
    for section in ("## 1. Zusammenfassung des Themas", "## 2. Die besten wissenschaftlichen Bücher",
                    "## 3. Die besten universitären Vorlesungen", "## 4. Die besten vollständigen Online-Kurse",
                    "## 5. Die besten Lehrvideos und Videoreihen", "## 6. Ergänzende Lernmaterialien",
                    "## 7. Vergleich der gefundenen Ressourcen", "## 8. Empfohlene Lernreihenfolge",
                    "## 9. Begründung der Auswahl", "## 10. Quellenverzeichnis",
                    "## Wenn ich dieses Thema wirklich verstehen möchte", "Volltext gelesen: ja"):
        assert section in r["report"], section
    assert "In dieser Kategorie wurde keine geeignete Ressource gefunden." in r["report"]     # no online course: said so
    rec = r["meta"]["recommendation"]
    assert rec["lecture"] and rec["video"] and rec["primary"]
    assert r["meta"]["resources"]["lectures"][0]["access_label"] == "Nur für eingeschriebene Studierende"


async def test_one_institution_down_other_still_works(fake_engine, libraries):
    libraries["lmu"] = "down"
    rid, r = await _run(fake_engine.db, ScriptLLM())
    assert r["status"] == "completed"
    assert r["meta"]["institutions"]["lmu"]["status"] == "unavailable"
    assert r["meta"]["institutions"]["bsb"]["status"] == "ok"


async def test_both_down_fails_visibly_and_keeps_diagnosis(fake_engine, libraries):
    libraries.update(lmu="down", bsb="down", mdz="down", resources="none")
    rid, r = await _run(fake_engine.db, ScriptLLM())
    assert r["status"] == "failed"
    assert r["meta"]["failure"]["code"] in ("both_unavailable", "offline") and r["meta"]["failure"]["stage"] == "searching"
    assert "LMU" in r["error"] or "Internet" in r["error"]


async def test_libraries_down_report_still_built_from_learning_resources(fake_engine, libraries):
    libraries.update(lmu="down", bsb="down", mdz="down")
    rid, r = await _run(fake_engine.db, ScriptLLM())
    assert r["status"] == "completed"
    assert r["meta"]["literature"]["status"] in ("offline", "both_unavailable")
    assert r["meta"]["resources"]["lectures"] and r["sources"] == []


async def test_model_down_during_reading_keeps_catalogue_and_retry_works(fake_engine, libraries):
    db = fake_engine.db
    rid, r = await _run(db, ScriptLLM(fail_on="extract"))
    assert r["status"] == "failed" and r["meta"]["failure"]["code"] == "model_unavailable"
    assert r["meta"]["catalogue"]                                          # results preserved for inspection
    report.reset_for_retry(db, rid)
    await report.run(db, ScriptLLM(), rid, lambda *a, **k: None)
    r2 = report.get(db, rid)
    assert r2["status"] == "completed" and len(r2["meta"]["attempts"]) == 1


async def test_unverifiable_quotes_are_never_cited(fake_engine, libraries):
    rid, r = await _run(fake_engine.db, ScriptLLM(bad_quote=True))
    assert r["status"] == "completed" and r["meta"]["literature"]["status"] == "no_findings"
    assert r["sources"] == [] and "Volltext gelesen: ja" not in r["report"]
    assert any(e["access"] == "read_no_findings" for e in r["meta"]["catalogue"])


def test_marc_parsing_holdings_links_and_markers():
    xml = ('<record><controlfield tag="001">BV012345678</controlfield>'
           '<datafield ind1="1" ind2="0" tag="245"><subfield code="a">˜Dieœ Steuer</subfield><subfield code="b">eine Geschichte</subfield></datafield>'
           '<datafield tag="100" ind1="1" ind2=" "><subfield code="a">Muster, Max</subfield></datafield>'
           '<datafield tag="264" ind1=" " ind2="1"><subfield code="c">1999</subfield></datafield>'
           '<datafield tag="049" ind1=" " ind2=" "><subfield code="a">DE-19</subfield><subfield code="a">DE-12</subfield><subfield code="a">DE-1952</subfield></datafield>'
           '<datafield tag="856" ind1="4" ind2=" "><subfield code="u">https://x.org/a.pdf</subfield><subfield code="z">kostenfrei</subfield><subfield code="3">Volltext</subfield></datafield>'
           '<datafield tag="856" ind1="4" ind2=" "><subfield code="u">https://y.org/toc</subfield><subfield code="3">Inhaltsverzeichnis</subfield></datafield>'
           '</record>')
    r = I.parse_marc(xml)
    assert r.title == "Die Steuer : eine Geschichte" and r.bv == "BV012345678" and r.year == "1999"
    assert r.institutions == {"lmu", "bsb"}
    assert [l["kind"] for l in r.links] == ["fulltext", "toc"] and r.links[0]["free"] and not r.links[1]["free"]
    assert I.parse_marc(xml.replace("DE-19<", "DE-1952<").replace("DE-12<", "DE-120<")).institutions == set()


def test_recovery_marks_interrupted_research(fake_engine):
    from atlas_engine import recovery
    db = fake_engine.db
    rid = report.create(db, "taxes")
    db.exec("UPDATE research_reports SET status='reading' WHERE id=?", (rid,))
    recovery.resume_all(fake_engine)
    r = report.get(db, rid)
    assert r["status"] == "failed" and r["meta"]["failure"]["code"] == "interrupted" and r["meta"]["failure"]["stage"] == "reading"


async def test_open_access_title_located_via_bsb_resolver_and_read(fake_engine, libraries, monkeypatch):
    libraries["mdz"] = "down"                     # only the open-access e-book can be read

    async def bsb(queries, n=20, open_access=False):
        if open_access:
            return [I.Record(title="Einkommensteuer und Steuerreform", institutions={"bsb"}, found_via={"BSB OPACplus (open-access filter)"},
                             primo_id="alma99", open_access=True, rank=0, subjects=["Einkommensteuer"])]
        return []

    async def oa_link(rec):
        return {"url": "https://library.example.org/handle/1", "free": True, "kind": "fulltext", "note": "open access via BSB link resolver (OAPEN)"}

    async def open_doc(url, terms, max_pages=8, limit=9000, open_hint=False, _depth=0):
        assert open_hint
        return {"ok": True, "pages": [(14, PAGE_TEXT)], "total_pages": 120, "url": "https://library.example.org/bitstream/1.pdf", "kind": "pdf"}

    monkeypatch.setattr(I, "bsb_search", bsb)
    monkeypatch.setattr(I, "bsb_open_access_link", oa_link)
    monkeypatch.setattr(I, "open_document", open_doc)
    rid, r = await _run(fake_engine.db, ScriptLLM())
    assert r["status"] == "completed", r.get("error")
    s = r["sources"][0]
    assert s["document_url"].endswith("1.pdf") and s["findings"][0]["page"] == 14 and s["findings"][0]["page_kind"] == "page"
    assert "library.example.org" in s["location"]


async def test_two_scans_of_same_volume_are_one_entry(fake_engine, libraries, monkeypatch):
    async def mdz(q, n=10):
        mk = lambda mid, pages: I.Record(title="Französische Wirtschaftsgeschichte. 1", institutions={"bsb"}, found_via={"MDZ"},
                                         medium="digitised", mdz_id=mid, mdz_pages=pages, subjects=["Einkommensteuer"])
        return [mk("bsb11022867", [12]), mk("bsb11023090", [12, 13])]

    async def details(rec):
        rec.bv = "BV003742159"
    monkeypatch.setattr(I, "mdz_search", mdz)
    monkeypatch.setattr(I, "mdz_details", details)
    rid, r = await _run(fake_engine.db, ScriptLLM())
    bvs = [s.get("bv") for s in r["sources"]] + [e.get("bv") for e in r["meta"]["catalogue"]]
    assert bvs.count("BV003742159") == 1


def test_relevance_is_best_single_concept():
    r = I.Record(title="Steuerrecht im Wandel", subjects=["Steuer"])
    assert I.relevance(r, [["Steuern"], ["Finanzwissenschaft"], ["Public Finance"]]) == 1.0
    assert I.relevance(I.Record(title="Gartenbau"), [["Steuern"], ["Finanzwissenschaft"]]) == 0.0


def test_required_sections_normalised_and_never_silently_missing():
    body = "## Zusammenfassung des Themas\nx\n## vergleich der gefundenen ressourcen\n- a\n### ### Theme\nt"
    out = report.normalize_sections(body)
    for name in report.REQUIRED:
        assert f"## {name}\n" in out + "\n"
    assert "### Theme" in out and "### ###" not in out
    assert "nicht geschrieben" in out


async def test_resource_evaluation_reasks_missing_rows_with_multiline_descriptions():
    from atlas_engine.research import learning_resources as LR
    from atlas_engine.learning.discover import chat_rows

    class L:
        calls = 0

        async def chat(self, role, messages, **k):
            L.calls += 1
            if L.calls == 1:
                return "0 | gut | hoch | hoch | solide | hoch | foundation | vollständig | hoch"     # item 1 missing
            return "1 | auch gut | mittel | hoch | solide | hoch | intermediate | teilweise | mittel"
    items = [{"category": "lectures", "kind": "course", "title": "A", "description": "Zeile 1\nZeile 2 (Bilanzgleichungen)"},
             {"category": "videos", "kind": "video", "title": "B", "description": "x\ny"}]
    await LR.evaluate(L(), items, "Thema", chat_rows)
    assert items[0]["evaluation"]["completeness"] == "vollstaendig" and items[1]["evaluation"]["relevance"] == "mittel"


def test_primary_recommendation_follows_ranking_and_skips_old_books_for_modern_subjects():
    hi = {"relevance": "hoch", "quality": "hoch", "teaching": "hoch", "completeness": "vollstaendig"}
    old = {"title": "Die Lehre vom Galvanismus (1838)", "evaluation": hi, "access": "open", "metadata": {"year": "1838"}, "category": "books"}
    new = {"title": "Physik 1 – Elektromagnetismus", "evaluation": hi, "access": "library", "metadata": {"year": "2015"}, "category": "books"}
    rec = report.recommend({"books": [old, new]}, historical=False)
    assert rec["primary"]["title"].startswith("Physik 1")
    assert report.recommend({"books": [old, new]}, historical=True)["primary"]["title"].startswith("Die Lehre")


def test_volumes_merged_and_proceedings_never_primary():
    from atlas_engine.research import learning_resources as LR
    hi = {"relevance": "hoch", "quality": "hoch", "teaching": "mittel", "completeness": "vollstaendig"}
    vols = [{"title": f"Computer Vision - ECCV 2026 : 19th European Conference, proceedings, part {p}", "evaluation": hi,
             "access": "library", "url": f"u{p}"} for p in ("I", "II", "XXXIV")]
    text = {"title": "Künstliche Intelligenz : ein moderner Ansatz", "evaluation": {**hi, "teaching": "hoch"}, "access": "library", "url": "t"}
    ranked = LR.rank({"books": vols + [text]})
    assert len(ranked["books"]) == 2
    assert report.recommend(ranked)["primary"]["title"].startswith("Künstliche Intelligenz")



async def test_document_that_only_mentions_the_subject_is_not_used(fake_engine, libraries):
    rid, r = await _run(fake_engine.db, ScriptLLM(treatment="erwaehnt", historical=False), "Einkommensteuer in Deutschland")
    m = r["meta"]
    assert m["counts"]["used"] == 0 and m["literature"]["status"] == "no_findings"
    assert any(e["access"] == "read_mentions_only" for e in m["catalogue"])
    # for a historical question the same source is material, not noise
    rid, r = await _run(fake_engine.db, ScriptLLM(treatment="erwaehnt", historical=True))
    assert r["meta"]["counts"]["used"] == 1


def test_evaluation_rules_evidence_coverage_series_and_textbook():
    from atlas_engine.research import learning_resources as LR
    ev = lambda **k: {"relevance": "hoch", "quality": "hoch", "teaching": "hoch", "completeness": "einzeln", **k}
    # 'hoch' without any mention of the topic in the resource's own text is lowered; 'randlich' is dropped
    a = {"title": "Principles of Macroeconomics", "description": "Covers monetary policy and central banks.", "category": "lectures",
         "evaluation": ev(coverage="umfasst"), "access": "open"}
    b = {"title": "Introduction to Economics", "description": "Supply and demand.", "category": "lectures",
         "evaluation": ev(coverage="direkt"), "access": "open"}
    c = {"title": "Geldpolitik am Rande", "description": "Geldpolitik wird erwähnt.", "category": "lectures",
         "evaluation": ev(coverage="randlich"), "access": "open"}
    for r in (a, b, c):
        r["topic_evidence"] = LR.topic_evidence(r, ["monetary policy", "Geldpolitik"])
    assert a["topic_evidence"] and not b["topic_evidence"]
    ranked = LR.rank({"lectures": [b, a, c]})["lectures"]
    assert [r["title"] for r in ranked] == ["Principles of Macroeconomics", "Introduction to Economics"]
    assert b["evaluation"]["relevance"] == "mittel" and "nennen das Thema nicht" in b["evaluation_note"]
    # videos: a complete lecture series ranks above a single clip judged equally good otherwise
    clip_ = {"title": "Monetary policy in 5 minutes", "category": "videos", "evaluation": ev(coverage="direkt", quality="hoch"),
             "access": "free_online"}
    series = {"title": "Money and Banking lectures", "category": "videos",
              "evaluation": ev(coverage="direkt", quality="mittel", completeness="vollstaendig"), "access": "free_online"}
    assert LR.rank({"videos": [clip_, series]})["videos"][0] is series
    # textbook evidence for the main text
    assert LR.teaches_evidence({"title": "Geldpolitik : eine Einführung"})
    assert LR.teaches_evidence({"title": "Geldpolitik", "description": "Schlagwörter: Geldpolitik, Lehrbuch"})
    assert not LR.teaches_evidence({"title": "Geldpolitik in der Eurozone 2015"})
    hi = {"relevance": "hoch", "quality": "hoch", "teaching": "hoch", "coverage": "direkt"}
    rec = report.recommend({"books": [{"title": "Geldpolitik in der Eurozone 2015", "evaluation": hi},
                                      {"title": "Geldtheorie und Geldpolitik : Grundlagen", "evaluation": hi}]})
    assert rec["primary"]["title"].startswith("Geldtheorie")


def test_open_textbook_needs_high_relevance_to_beat_old_library_books():
    hi = {"relevance": "hoch", "quality": "mittel", "teaching": "hoch", "coverage": "direkt"}
    old = {"title": "Lehrbuch der Handelsgeschichte", "evaluation": hi, "metadata": {"year": "1874"}}
    us = {"title": "U.S. History", "kind": "book", "evaluation": {**hi, "relevance": "mittel"}}
    assert report.recommend({"books": [old], "extras": [us]})["primary"] is old
    us["evaluation"]["relevance"] = "hoch"
    assert report.recommend({"books": [old], "extras": [us]})["primary"] is us


async def test_rows_without_relevance_are_asked_again():
    from atlas_engine.research import learning_resources as LR
    from atlas_engine.learning.discover import chat_rows
    answers = iter(["0 | Ein Kurs. | direkt | hoch | umfassend | mittel | foundation | vollstaendig | gering",
                    "0 | Ein Kurs. | hoch | direkt | hoch | umfassend | mittel | foundation | vollstaendig | gering"])

    class L:
        async def chat(self, role, messages, **k):
            return next(answers)
    items = [{"category": "lectures", "kind": "course", "title": "Economic History", "description": "Economic history of Europe."}]
    await LR.evaluate(L(), items, "Wirtschaftsgeschichte", chat_rows, terms=["economic history"])
    assert items[0]["evaluation"]["relevance"] == "hoch"
