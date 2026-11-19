import XCTest
@testable import ATLAS

/// Every screen decodes the engine's real JSON (fixtures from engine/tests/contract/dump_fixtures.py)
/// with the same decoder the app uses. A renamed or newly-null field fails here instead of
/// producing an empty list in the UI.
final class ScreenContractTests: XCTestCase {
    private func fixture(_ name: String) throws -> Data {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "Fixtures/\(name)", withExtension: "json"))
        return try Data(contentsOf: url)
    }

    private func decode<T: Decodable>(_ t: T.Type, _ name: String) throws -> T {
        try API.decode(T.self, fixture(name), name)
    }

    // MARK: Notebook

    func testNotebookList() throws {
        let notes = try decode([NoteSummary].self, "notes")
        XCTAssertEqual(notes.count, 2)
        XCTAssertTrue(notes.contains { $0.tags.contains("qm") })
        XCTAssertFalse(notes.contains { ($0.preview ?? "").contains(":::") }, "previews must not show Markdown markers")
    }

    func testNoteDetailTypedAndImported() throws {
        let typed = try decode(NoteDetail.self, "note")
        XCTAssertEqual(typed.latexStatus, "ok")
        XCTAssertTrue(typed.latex?.contains("\\begin{definition}") == true)
        let imported = try decode(NoteDetail.self, "note_import")
        XCTAssertEqual(imported.pages.count, 12)
        XCTAssertEqual(imported.pages.first?.transcriptionSource, "pdf_text")
        let checks = imported.pages.first?.mathChecks?.array ?? []
        XCTAssertEqual(checks.map { EquationStatus($0["status"]?.string).label }, ["Leser stimmen überein", "Korrektur nötig", "von dir bestätigt"])
        XCTAssertEqual(checks[1]["formulaReader"]?.string, "texteller-3.0")
    }

    // MARK: Examinations

    func testExamListAndOpenExamHidesAnswers() throws {
        let list = try decode(ExamList.self, "exams")
        XCTAssertEqual(list.exams.count, 2)
        let open = try decode(ExamDetail.self, "exam_open")
        XCTAssertEqual(open.status, "open")
        XCTAssertTrue(open.questions.allSatisfy { $0.correctOption == nil && $0.rubric == nil }, "answers must stay hidden until graded")
    }

    func testGradedExamResults() throws {
        let e = try decode(ExamDetail.self, "exam_graded")
        XCTAssertEqual(e.status, "graded")
        XCTAssertNotNil(e.result?["overall"]?.double)
        XCTAssertNotNil(e.result?["dimensions"])
        XCTAssertTrue(e.questions.allSatisfy { $0.answer?.score != nil })
        XCTAssertEqual(e.questions.first(where: { $0.qtype == "mcq" })?.correctOption, 1)
    }

    func testRevision() throws {
        _ = try decode([DueCard].self, "revision_due")
        struct F: Decodable { let forecast: [ForecastDay]; let stats: JSONValue }
        XCTAssertEqual(try decode(F.self, "revision_forecast").forecast.count, 30)
    }

    // MARK: Knowledge graph

    func testGraphAndConceptInspector() throws {
        let g = try decode(GraphData.self, "graph")
        XCTAssertFalse(g.nodes.isEmpty)
        let ids = Set(g.nodes.map(\.id))
        XCTAssertTrue(g.edges.allSatisfy { ids.contains($0.source) && ids.contains($0.target) }, "edges must reference existing nodes")
        _ = try decode(ConceptDetail.self, "concept")
    }

    func testPlainLabelsRemoveTeX() {
        XCTAssertEqual(plainLabel("$\\mathbb{R}^n$ vs. $\\mathbb{C}^n$"), "ℝⁿ vs. ℂⁿ")
        XCTAssertEqual(plainLabel("Eigenvalue"), "Eigenvalue")
    }

    // MARK: Library & Research

    func testLibraryAndResourceInspector() throws {
        let lib = try decode(LibraryPayload.self, "library")
        XCTAssertEqual(lib.resources.count, 4)
        XCTAssertTrue(lib.resources.contains { $0.asResource.accessLabel?.0 == "Immatrikulation erforderlich" })
        _ = try decode(LibraryResource.self, "resource")
        let pr = try decode(ResourceList.self, "programme_resources")
        XCTAssertEqual(pr.resources.count, 4)
    }

    func testResearch() throws {
        let list = try decode([ReportSummary].self, "research_list")
        XCTAssertEqual(Set(list.map(\.status)), ["completed", "failed"])          // legacy "done" is reported as completed
        XCTAssertEqual(list.first(where: { $0.status == "failed" })?.failureCode, "model_unavailable")
        // a report from before the institutional restriction still decodes
        let old = try decode(ReportDetail.self, "research_report")
        XCTAssertEqual(old.sources.first?["type"]?.string, "preprint")
        let r = try decode(ReportDetail.self, "research_report_new")
        XCTAssertEqual(r.meta?["institutions"]?["bsb"]?["status"]?.string, "partial")
        XCTAssertEqual(r.sources.first?["institutions"]?.strings, ["bsb", "lmu"])
        XCTAssertEqual(r.sources.first?["findings"]?.array.first?["page"]?.int, 12)
        XCTAssertEqual(r.sources.first?["catalogueLinks"]?.array.count, 4)
        let f = try decode(ReportDetail.self, "research_report_failed")
        XCTAssertEqual(f.meta?["failure"]?["stage"]?.string, "analysing")
        XCTAssertEqual(f.meta?["catalogue"]?.array.count, 2)
    }

    // MARK: ATLAS 2.0

    func testDiscoverV2AndResearchV2() throws {
        let d = try decode([Discovery].self, "discover_history")
        let m = try XCTUnwrap(d.first { $0.relevance != nil })
        XCTAssertEqual(m.relevance, "sehr_hoch")
        XCTAssertEqual(m.topicEn, "Maxwell's equations")
        XCTAssertEqual(m.sources?.array.first?["institution"]?.string, "MIT")
        XCTAssertEqual(m.assessment?["criteria"]?["learningValue"]?.string, "hoch")
        let r = try decode(ReportDetail.self, "research_report_v2")
        XCTAssertEqual(r.meta?["recommendation"]?["lecture"]?.string, "R2")
        XCTAssertEqual(r.meta?["resources"]?["lectures"]?.array.first?["accessLabel"]?.string, "Frei zugänglich")
        XCTAssertEqual(r.meta?["resources"]?["lectures"]?.array.first?["evaluation"]?["Vollständigkeit"]?.string, "vollständiger Kurs")
    }

    func testSubjectsAndOrganisation() throws {
        let t = try decode(SubjectTree.self, "subjects")
        let physik = try XCTUnwrap(t.tree.first { $0.name == "Physik" })
        XCTAssertEqual(physik.children.first?.name, "Quantenmechanik")
        let o = try decode(JSONValue.self, "note_organisation")
        XCTAssertEqual(o["subjects"]?.array.first?["label"]?.string, "Physik › Quantenmechanik")
        XCTAssertEqual(o["subjects"]?.array.first?["state"]?.string, "auto")
        let notes = try decode([NoteSummary].self, "notes_by_subject")
        XCTAssertTrue(notes.contains { $0.subjectPath == "Quantenmechanik" })
    }

    // MARK: Other screens used by the workflow

    func testHomeAndProgramme() throws {
        _ = try decode(HomeData.self, "home")
        let p = try decode(Programme.self, "programme")
        XCTAssertFalse(p.modules.isEmpty)
        _ = try decode([ProgrammeSummary].self, "programmes")
    }

    // MARK: Handwritten notes

    func testHandwrittenDocuments() throws {
        let docs = try decode([HWDocSummary].self, "hw_documents")
        XCTAssertEqual(docs.first?.status, "ready")
        let d = try decode(HWDocDetail.self, "hw_document")
        XCTAssertEqual(d.compileOk, 1)
        XCTAssertTrue(d.items.contains { $0.kind == "word" && $0.status == "corrected" })
        XCTAssertEqual(d.recognition?.figures?.first?.n, 1)
        XCTAssertFalse(d.history.isEmpty, "the version before the correction must be kept")
        XCTAssertEqual(d.pages, ["page-001.png"])
    }

    func testHandwrittenCompileErrorAndProfile() throws {
        let r = try decode(HWCompileResult.self, "hw_compile_failed")
        XCTAssertFalse(r.ok)
        XCTAssertNotNil(r.errors.first?.line)
        let prof = try decode(HWProfileStats.self, "hw_profile")
        XCTAssertEqual(prof.confirmed, 1)
        XCTAssertEqual(prof.misreadings.first?.machine, "kontroll")
        let samples = try decode([HWSample].self, "hw_samples")
        XCTAssertEqual(samples.first?.origin, "correction")
    }
}
