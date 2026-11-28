import Foundation
import Testing
@testable import ATLAS

/// Every screen decodes the engine's real JSON (fixtures from engine/tests/contract/dump_fixtures.py)
/// with the same decoder the app uses. A renamed or newly-null field fails here instead of
/// producing an empty list in the UI.
struct ScreenContractTests {
    private func fixture(_ name: String) throws -> Data {
        let url = try #require(Bundle.module.url(forResource: "Fixtures/\(name)", withExtension: "json"))
        return try Data(contentsOf: url)
    }

    private func decode<T: Decodable>(_ t: T.Type, _ name: String) throws -> T {
        try API.decode(T.self, fixture(name), name)
    }

    // MARK: Notebook

    @Test func testNotebookList() throws {
        let notes = try decode([NoteSummary].self, "notes")
        #expect(notes.count == 3)                                     // incl. the pending proposal (V8.2)
        #expect(notes.contains { $0.tags.contains("qm") })
        #expect(!(notes.contains { ($0.preview ?? "").contains(":::") }), Comment(rawValue: "previews must not show Markdown markers"))
    }

    @Test func testNoteDetailTypedAndImported() throws {
        let typed = try decode(NoteDetail.self, "note")
        #expect(typed.latexStatus == "ok")
        #expect(typed.latex?.contains("\\begin{definition}") == true)
        let imported = try decode(NoteDetail.self, "note_import")
        #expect(imported.pages.count == 12)
        #expect(imported.pages.first?.transcriptionSource == "pdf_text")
        let checks = imported.pages.first?.mathChecks?.array ?? []
        #expect(checks.map { EquationStatus($0["status"]?.string).label } == ["Leser stimmen überein", "Korrektur nötig", "von dir bestätigt"])
        #expect(checks[1]["formulaReader"]?.string == "texteller-3.0")
    }

    // MARK: Examinations

    @Test func testExamListAndOpenExamHidesAnswers() throws {
        let list = try decode(ExamList.self, "exams")
        #expect(list.exams.count == 2)
        let open = try decode(ExamDetail.self, "exam_open")
        #expect(open.status == "open")
        #expect(open.questions.allSatisfy { $0.correctOption == nil && $0.rubric == nil }, Comment(rawValue: "answers must stay hidden until graded"))
    }

    @Test func testGradedExamResults() throws {
        let e = try decode(ExamDetail.self, "exam_graded")
        #expect(e.status == "graded")
        #expect(e.result?["overall"]?.double != nil)
        #expect(e.result?["dimensions"] != nil)
        #expect(e.questions.allSatisfy { $0.answer?.score != nil })
        #expect(e.questions.first(where: { $0.qtype == "mcq" })?.correctOption == 1)
    }

    @Test func testRevision() throws {
        _ = try decode([DueCard].self, "revision_due")
        struct F: Decodable { let forecast: [ForecastDay]; let stats: JSONValue }
        #expect(try decode(F.self, "revision_forecast").forecast.count == 30)
    }

    // MARK: Knowledge graph

    @Test func testGraphAndConceptInspector() throws {
        let g = try decode(GraphData.self, "graph")
        #expect(!(g.nodes.isEmpty))
        let ids = Set(g.nodes.map(\.id))
        #expect(g.edges.allSatisfy { ids.contains($0.source) && ids.contains($0.target) }, Comment(rawValue: "edges must reference existing nodes"))
        _ = try decode(ConceptDetail.self, "concept")
    }

    @Test func testPlainLabelsRemoveTeX() {
        #expect(plainLabel("$\\mathbb{R}^n$ vs. $\\mathbb{C}^n$") == "ℝⁿ vs. ℂⁿ")
        #expect(plainLabel("Eigenvalue") == "Eigenvalue")
        // V8.1.3: a root must survive, as must exponents in braces; Markdown and LaTeX quotes are cleaned
        #expect(plainLabel("$$ \\left| z \\right|= \\sqrt{a^{2}+b^{2}} $$", limit: 80) == " | z |= √(a²+b²) ")
        #expect(plainLabel("*Legende:* Zahl\\ der\\ Elektronen ,,Elektronengas''", limit: 80) == "Legende: Zahl der Elektronen „Elektronengas“")
    }

    // MARK: Library & Research

    @Test func testLibraryAndResourceInspector() throws {
        let lib = try decode(LibraryPayload.self, "library")
        #expect(lib.resources.count == 4)
        #expect(lib.resources.contains { $0.asResource.accessLabel?.0 == "Immatrikulation erforderlich" })
        _ = try decode(LibraryResource.self, "resource")
        let pr = try decode(ResourceList.self, "programme_resources")
        #expect(pr.resources.count == 4)
    }

    @Test func testResearch() throws {
        let list = try decode([ReportSummary].self, "research_list")
        #expect(Set(list.map(\.status)) == ["completed", "failed"])          // legacy "done" is reported as completed
        #expect(list.first(where: { $0.status == "failed" })?.failureCode == "model_unavailable")
        // a report from before the institutional restriction still decodes
        let old = try decode(ReportDetail.self, "research_report")
        #expect(old.sources.first?["type"]?.string == "preprint")
        let r = try decode(ReportDetail.self, "research_report_new")
        #expect(r.meta?["institutions"]?["bsb"]?["status"]?.string == "partial")
        #expect(r.sources.first?["institutions"]?.strings == ["bsb", "lmu"])
        #expect(r.sources.first?["findings"]?.array.first?["page"]?.int == 12)
        #expect(r.sources.first?["catalogueLinks"]?.array.count == 4)
        let f = try decode(ReportDetail.self, "research_report_failed")
        #expect(f.meta?["failure"]?["stage"]?.string == "analysing")
        #expect(f.meta?["catalogue"]?.array.count == 2)
    }

    // MARK: ATLAS 2.0

    @Test func testDiscoverV2AndResearchV2() throws {
        let d = try decode([Discovery].self, "discover_history")
        let m = try #require(d.first { $0.relevance != nil })
        #expect(m.relevance == "sehr_hoch")
        #expect(m.topicEn == "Maxwell's equations")
        #expect(m.sources?.array.first?["institution"]?.string == "MIT")
        #expect(m.assessment?["criteria"]?["learningValue"]?.string == "hoch")
        let r = try decode(ReportDetail.self, "research_report_v2")
        #expect(r.meta?["recommendation"]?["lecture"]?.string == "R2")
        #expect(r.meta?["resources"]?["lectures"]?.array.first?["accessLabel"]?.string == "Frei zugänglich")
        #expect(r.meta?["resources"]?["lectures"]?.array.first?["evaluation"]?["Vollständigkeit"]?.string == "vollständiger Kurs")
    }

    @Test func testSubjectsAndOrganisation() throws {
        let t = try decode(SubjectTree.self, "subjects")
        let physik = try #require(t.tree.first { $0.name == "Physik" })
        #expect(physik.children.first?.name == "Quantenmechanik")
        let o = try decode(JSONValue.self, "note_organisation")
        #expect(o["subjects"]?.array.first?["label"]?.string == "Physik › Quantenmechanik")
        #expect(o["subjects"]?.array.first?["state"]?.string == "auto")
        let notes = try decode([NoteSummary].self, "notes_by_subject")
        #expect(notes.contains { $0.subjectPath == "Quantenmechanik" })
    }

    // MARK: Other screens used by the workflow

    @Test func testHomeAndProgramme() throws {
        _ = try decode(HomeData.self, "home")
        let p = try decode(Programme.self, "programme")
        #expect(!(p.modules.isEmpty))
        _ = try decode([ProgrammeSummary].self, "programmes")
    }

    // MARK: Handwritten notes

    @Test func testHandwrittenDocuments() throws {
        let docs = try decode([HWDocSummary].self, "hw_documents")
        #expect(docs.first?.status == "ready")
        let d = try decode(HWDocDetail.self, "hw_document")
        #expect(d.compileOk == 1)
        #expect(d.items.contains { $0.kind == "word" && $0.status == "corrected" })
        #expect(d.recognition?.figures?.first?.n == 1)
        #expect(!(d.history.isEmpty), Comment(rawValue: "the version before the correction must be kept"))
        #expect(d.pages == ["page-001.png"])
    }

    @Test func testHandwritingV5LayoutOverlay() throws {
        let l = try decode(HWLayout.self, "hw_layout_v5")
        let p = try #require(l.pages.first)
        #expect(p.segmentation == "v5")
        #expect(p.width != nil && p.height != nil)
        #expect(p.frames.count == 1 && p.graphs.count == 1)
        #expect(p.figures.contains { $0.kind == "graph" })
        #expect(p.regions.contains { $0.frame != nil }, Comment(rawValue: "framed regions must carry their frame"))
        #expect(p.regions.allSatisfy { ["text", "formula", "mixed", "unread"].contains($0.kind) })
    }

    @Test func testLearningReport() throws {
        let r = try decode(HWLearningReport.self, "hw_learning")
        #expect(r.corrections >= 1 && r.verified >= r.corrections)
        #expect(["off", "text", "text_math"].contains(r.mode))
        #expect(r.evaluation.status == "NOT ESTABLISHED", Comment(rawValue: "too few real corrections must never be reported as measured"))
        #expect(r.recent.allSatisfy { $0.active })
    }

    @Test func testHandwrittenCompileErrorAndProfile() throws {
        let r = try decode(HWCompileResult.self, "hw_compile_failed")
        #expect(!(r.ok))
        #expect(r.errors.first?.line != nil)
        let prof = try decode(HWProfileStats.self, "hw_profile")
        #expect(prof.confirmed == 1)
        #expect(prof.misreadings.first?.machine == "kontroll")
        let samples = try decode([HWSample].self, "hw_samples")
        #expect(samples.first?.origin == "correction")
    }

    @Test func testHandwritingV2RegionsConsensusAndDrawing() throws {
        let d = try decode(HWDocDetail.self, "hw_document_v2")
        let c = try #require(d.recognition?.completeness)
        #expect(c.regions == 4 && c.read == 3 && c.secondOnly == 1 && c.unread == 0)
        #expect(d.recognition?.readers?.primary == "fake-hw")
        #expect(d.recognition?.reading == "regions")
        let f = try #require(d.recognition?.figures?.first)
        #expect(f.method == "trace" && (f.geometry?.f1 ?? 0) > 0.5)
        let sources = Set(d.items.compactMap { $0.meta?["source"]?.string })
        #expect(sources.isSuperset(of: ["disagreement", "consensus", "second_only"]))
        #expect(d.items.contains { $0.kind == "region" && $0.status == "open" })
        let why = d.items.first { $0.meta?["source"]?.string == "consensus" }?.meta?["why"]?.string ?? ""
        #expect(why.hasPrefix("Leser uneinig"))
        let p = try decode(HWProfileStats.self, "hw_profile_v2")
        let h = try #require(p.corrections)
        #expect(h.contains { $0.origin == "correction" && $0.text == "konkret" && $0.machine == "kontroll" })
        #expect(h.first { $0.text == "konkret" }?.context?.contains("gerichtet") == true)
    }

    @Test func testHandwritingV3Verification() throws {
        let d = try decode(HWDocDetail.self, "hw_document_v2")
        let v = try #require(d.recognition?.verification)
        #expect(v.compilation == "PASS")
        #expect(v.overall == "NEEDS REVIEW")               // open review items: never "verified"
        #expect((v.score ?? 0) > 0 && (v.score ?? 0) <= 100)
        let f = try #require(v.formulas)
        #expect(f.detected >= 1 && f.missing == 0)
        #expect(v.formulaLedger?.allSatisfy { $0.fid.hasPrefix($0.rid + "-f") } == true)
        #expect(v.text?.coverage == 1.0)
        #expect(HWVerificationBadge.label(v.overall) == "Konvertierung: prüfen")
        // V4 region level: every written region has a check; unconfirmed ones carry their reasons
        let rg = try #require(v.regions)
        #expect(rg.total == (rg.items ?? []).count && rg.verified < rg.total)
        #expect((rg.items ?? []).filter { !$0.verified }.allSatisfy { !($0.reasons ?? []).isEmpty })
        // the reading class comes from the V4 arbitration, which only runs with V3 blocks; V5 regions carry none
        #expect((rg.items ?? []).allSatisfy { $0.kind == nil || ["prose", "mixed", "math"].contains($0.kind!) })
        #expect(HWVerificationReport.kindLabel("mixed") == "Text + Formel")
    }

    // MARK: V8 unified Notizbuch

    @Test func testUnifiedNotebookOverviewAndList() throws {
        let o = try decode(NotebookOverview.self, "notebook_overview")
        #expect(o.all == 3 && o.favorites == 1)
        let physik = try #require(o.tree.first { $0.name == "Physik" })
        let qm = try #require(physik.children.first { $0.name == "Quantenmechanik" })
        #expect(qm.children.first?.name == "Hilbertraum")                 // any depth
        let fav = try decode([NoteSummary].self, "notes_favorites")
        #expect(fav.count == 1 && fav[0].favorite == 1 && fav[0].genre == "theory")
        #expect(fav[0].subjectPathFull == ["Physik", "Quantenmechanik"] && fav[0].topicCount == 1)
        #expect(DocKind.genre(fav[0].genre) == "Theorie")
    }

    /// V8.1.3: readings of one original, a document listed through a further subject, region readings — the exact
    /// JSON shape the engine sends (snake_case), through the app's own decoder.
    @Test func testReadingsScopeAndRegionDetails() throws {
        let json = #"""
        [{"id": 6, "title": "Test", "origin": "handwriting", "status": "needs_review", "created_at": "2026-11-23T18:59:37+00:00",
          "updated_at": "2026-11-27T14:14:33+00:00", "page_count": 2, "review_count": 0, "tags": [],
          "reading": {"group_id": 1, "state": "proposed", "canonical_note_id": 3, "canonical": false, "size": 3,
                      "source": "Handschrift-Studio", "date": "2026-11-23T18:59:37+00:00"}},
         {"id": 3, "title": "Metallische Bindung und Elektronengas", "origin": "import", "status": "needs_review",
          "created_at": "2026-11-27T08:01:53+00:00", "updated_at": "2026-11-27T08:01:53+00:00", "page_count": 2,
          "review_count": 2, "tags": [], "subject_path_full": ["Physik", "Festkörperphysik"], "reading": null,
          "in_scope_as": {"path": ["Mathematik", "Mechanik"], "role": "secondary"}}]
        """#
        let notes = try API.decode([NoteSummary].self, Data(json.utf8), "readings")
        let r = try #require(notes[0].reading)
        #expect(r.line(noteId: 6).hasPrefix("#6 · Handschrift-Studio · ") && r.line(noteId: 6).hasSuffix("weitere Lesung von #3 (Vorschlag)"))
        #expect(notes[1].reading == nil && notes[1].inScopeAs?.label == "Mathematik › Mechanik (weiteres Fach)")
        let l = try decode(HWLayout.self, "hw_layout_v5")
        let regions = l.pages.flatMap(\.regions)
        #expect(regions.contains { ($0.reading ?? "").isEmpty == false })
        #expect(!regions.contains { ($0.reading ?? "").contains("\\pruefen") }, Comment(rawValue: "review markers are not part of the reading"))
        #expect(!regions.contains { ($0.reasons ?? []).contains { $0.contains("(n)") } })
        #expect(Fmt.relative(ISO8601DateFormatter().string(from: Date().addingTimeInterval(2))) == "gerade eben")
    }

    /// V8.2: the organiser shows, per proposal, the existing and the proposed filing, new folders and how it is approved;
    /// the setting "Neue Dokumente automatisch einordnen" comes from the engine (default off).
    @Test func testApprovalWorkflowContract() throws {
        let settings = try decode(JSONValue.self, "notebook_settings")
        #expect(settings["autoFile"]?.bool == false)
        let p = try decode(JSONValue.self, "notebook_preview")
        #expect(p["autoFile"]?.bool == false && p["stats"]?["newProposals"]?.int == 1)
        let d = try #require(p["documents"]?.array.first { $0["approval"]?.string == "bulk" })
        #expect(d["pending"]?.bool == true && d["current"]?.array.isEmpty == true && d["removesFiling"]?.bool == false)
        let prop = try #require(d["proposed"]?.array.first)
        #expect(prop["label"]?.string == "Physik › Quantenmechanik › Wellenfunktion" && prop["new"]?.bool == true && prop["role"]?.string == "primary")
        #expect(d["proposal"]?["kind"]?.string == "new" && d["explanation"]?.array.isEmpty == true)
        let filed = try #require(p["documents"]?.array.first { $0["title"]?.string == "Hilbertraum" })
        #expect(filed["approval"] == .null && (filed["current"]?.array.count ?? 0) >= 2)    // filed: primary + further
        let org = try decode(JSONValue.self, "note_organisation")
        #expect(org["versionOf"] == .null)
        // V8.2 (inspection fix): which new folders "Ordnung übernehmen" creates, and for which documents
        let cat = try #require(p["newCategories"]?.array.first)
        #expect(cat["onBulk"]?.bool == true && cat["noteIds"]?.array.compactMap(\.int).isEmpty == false)
    }

    @Test func testNotebookSearchCategoriesAndOrganiser() throws {
        let s = try decode(SearchResponse.self, "notebook_search")
        #expect(s.understood.core == "Hilbertraum")
        #expect(s.results.first?.subject == "Physik › Quantenmechanik" && (s.results.first?.matched.isEmpty == false))
        let c = try decode(CategoryList.self, "notebook_categories")
        #expect(c.all.contains { $0.label == "Physik › Quantenmechanik › Hilbertraum" && $0.depth == 3 })
        let p = try decode(JSONValue.self, "notebook_preview")
        #expect(p["stats"]?["analysed"] != nil && p["newCategories"] != nil && p["mergeCandidates"] != nil)
        // V8.1: two measurements, the decision and its reasons per document; duplicate groups; result kinds in search
        let pd = p["documents"]?.array.first
        #expect(pd?["outcome"]?.string != nil && pd?["recognitionLevel"]?.string != nil && pd?["decisionReasons"]?.array != nil)
        #expect(p["duplicateGroups"]?.array != nil && p["newCategoryOverlaps"]?.array != nil)
        #expect(s.results.first?.role != nil && s.results.first?.roleLabel != nil)
        let dup = try decode(JSONValue.self, "notebook_duplicates")
        #expect(dup["groups"]?.array != nil)
        let rel = try decode(JSONValue.self, "note_reliability")
        #expect(rel["recognition"]?["level"]?.string != nil)
        let inv = try decode(JSONValue.self, "notebook_inventory")
        #expect(inv["byType"] != nil && inv["hwWithoutNote"]?.array.isEmpty == true)
        let l = try decode(JSONValue.self, "notebook_learning")
        #expect(l["verifiedDocuments"]?.int == 0)
        let o = try decode(JSONValue.self, "note_organisation")
        #expect(o["subjects"]?.array.contains { $0["role"]?.string == "topic" && $0["pages"]?.array.first?.int == 1 } == true)
        #expect(o["genreLabel"]?.string == "Theorie")
    }
}
