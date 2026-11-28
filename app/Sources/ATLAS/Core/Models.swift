import Foundation

struct Progress: Decodable, Hashable {
    let modulesTotal: Int
    let modulesDone: Int
    let fraction: Double
    let hoursTotal: Double
    let hoursLeft: Double
}

struct ModuleRef: Decodable, Hashable { let id: Int; let title: String; let position: Int }

struct ProgrammeSummary: Decodable, Identifiable, Hashable {
    let id: Int
    let title: String
    let subject: String
    let category: String?
    let depth: String
    let summary: String?
    let status: String
    let language: String
    let progress: Progress
    let currentModule: ModuleRef?
    let updatedAt: String
}

struct Mastery: Decodable, Hashable {
    let level: String
    let score: Double?
    let effective: Double?
    let reliability: Double?
    let evidenceCount: Int?
    let dimensions: [String: Double]?
    let calibration: Double?
    let trend: Double?
    let lastAssessed: String?

    var label: String {
        switch level {
        case "mastered": return "Beherrscht"
        case "proficient": return "Sicher"
        case "developing": return "Im Aufbau"
        case "introduced": return "Eingeführt"
        default: return "Nicht bewertet"
        }
    }
}

struct ConceptItem: Decodable, Hashable, Identifiable {
    var id: String { name }
    let name: String
    let description: String?
    let conceptId: Int?
    let mastery: Mastery?

    enum CodingKeys: String, CodingKey { case name, description, id, mastery }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        name = try c.decode(String.self, forKey: .name)
        description = try c.decodeIfPresent(String.self, forKey: .description)
        conceptId = try c.decodeIfPresent(Int.self, forKey: .id)
        mastery = try c.decodeIfPresent(Mastery.self, forKey: .mastery)
    }
}

struct Reading: Decodable, Hashable { let topic: String; let focus: String }
struct Exercise: Decodable, Hashable { let prompt: String; let kind: String?; let difficulty: String? }
struct RevisionStep: Decodable, Hashable { let offsetDays: Int; let label: String; let date: String? }
struct WorkedExample: Decodable, Hashable { let problem: String; let solution: String }
struct SupportExercise: Decodable, Hashable { let prompt: String; let hint: String; let difficulty: String }
struct Supplementary: Decodable, Hashable {
    let round: Int
    let focus: [String]
    let explanation: String
    let workedExamples: [WorkedExample]
    let exercises: [SupportExercise]
}

struct Module: Decodable, Identifiable, Hashable {
    let id: Int
    let programmeId: Int
    let position: Int
    let title: String
    let summary: String?
    let depth: String?
    let objectives: [String]
    let prerequisites: [String]
    let concepts: [ConceptItem]
    let readings: [Reading]
    let exercises: [Exercise]
    let applications: [String]
    let checkQuestions: [String]
    let estimatedHours: Double?
    let status: String
    let placementScore: Double?
    let supportLevel: Int
    let revisionPlan: [RevisionStep]
    let supplementary: [Supplementary]?
    let completedAt: String?
    let review: JSONValue?
}

struct Programme: Decodable, Identifiable, Hashable {
    let id: Int
    let title: String
    let subject: String
    let category: String?
    let depth: String
    let goal: String?
    let summary: String?
    let status: String
    let language: String
    let currentModuleId: Int?
    let modules: [Module]
    let progress: Progress
}

struct Discovery: Decodable, Identifiable, Hashable {
    let id: Int?
    let topic: String
    let category: String?
    let introduction: String?
    let whyInteresting: String?
    let whatYouLearn: String?
    let applications: String?
    let estimatedHours: Double?
    let difficulty: String?
    let startingResource: JSONValue?
    let evidence: JSONValue?
    let reason: String?
    var topicEn: String? = nil
    var relation: String? = nil
    var relationLabel: String? = nil
    var relevance: String? = nil
    var relevanceLabel: String? = nil
    var assessment: JSONValue? = nil
    var sources: JSONValue? = nil
    var query: String? = nil
    var stableId: String { id.map(String.init) ?? topic }
}

struct DueCard: Decodable, Identifiable, Hashable {
    let id: Int
    let conceptId: Int
    let name: String
    let subject: String?
    let description: String?
    let programmeTitle: String?
    let due: String
    let state: String
    let retrievability: Double?
    let overdueDays: Double?
    let reps: Int
}

struct ForecastDay: Decodable, Hashable { let date: String; let count: Int }

struct HomeStats: Decodable {
    let subjects: Int
    let programmes: Int
    let learningHours: Double
    let assessments: Int
    let conceptsTotal: Int
    let conceptsAssessed: Int
    let mastered: Int
    let proficient: Int
    let needsRevision: Int
    let dueNow: Int
}

struct SessionRef: Decodable { let id: Int; let title: String?; let programmeId: Int?; let moduleId: Int?; let mode: String }

struct HomeData: Decodable {
    let `continue`: [ProgrammeSummary]
    let lastSession: SessionRef?
    let stats: HomeStats
    let discoveries: [Discovery]
    let revision: [DueCard]
    let revisionForecast: [ForecastDay]
}

struct TutorMessage: Decodable, Identifiable, Hashable {
    let id: Int
    let role: String
    let content: String
    let meta: JSONValue?
    let createdAt: String
}

struct TutorSession: Decodable, Identifiable, Hashable {
    let id: Int
    let programmeId: Int?
    let moduleId: Int?
    let conceptId: Int?
    let mode: String
    let title: String?
    let concept: String?
    let messages: [TutorMessage]?
    let messageCount: Int?
    let programmeTitle: String?
    let updatedAt: String
}

struct FeynmanResult: Decodable, Hashable {
    struct Scores: Decodable, Hashable { let accuracy: Double; let completeness: Double; let understanding: Double; let logic: Double }
    let scores: Scores
    let verdict: String
    let correctPoints: [String]
    let errors: [String]
    let misconceptions: [String]
    let missingRelationships: [String]
    let jargonWithoutExplanation: [String]
    let followUpQuestions: [String]
    let feedback: String
    let overall: Double
    let conceptId: Int
    let sessionId: Int
    let mastery: Mastery
}

struct IntentResult: Decodable {
    let action: String
    let programmeId: Int?
    let jobId: Int?
    let sessionId: Int?
    let query: String?
    let question: String?
}

struct CreatedProgramme: Decodable { let programmeId: Int; let jobId: Int }

// MARK: - Formatting helpers

enum Fmt {
    /// Subject fields are stored in English (engine values, existing data); shown in German.
    static let categoryDE: [String: String] = [
        "Physics": "Physik", "Mathematics": "Mathematik", "Computer Science": "Informatik",
        "Artificial Intelligence": "Künstliche Intelligenz", "Economics": "Wirtschaft", "Politics": "Politik",
        "History": "Geschichte", "Philosophy": "Philosophie", "Psychology": "Psychologie", "Biology": "Biologie",
        "Chemistry": "Chemie", "Engineering": "Ingenieurwissenschaften", "Geography": "Geografie",
        "Astronomy": "Astronomie", "Law": "Rechtswissenschaft", "Technology": "Technik", "Literature": "Literatur",
    ]
    /// ATLAS speaks German regardless of the system language.
    static let locale = Locale(identifier: "de_DE")
    static func category(_ c: String?) -> String { c.map { categoryDE[$0] ?? $0 } ?? "" }
    /// German labels for engine enum values (stored in English).
    static let termDE: [String: String] = [
        "foundation": "Grundlagen", "intermediate": "Mittelstufe", "advanced": "Fortgeschritten",
        "easy": "Leicht", "medium": "Mittel", "hard": "Schwer",
        "reading": "Lese ich", "planned": "Geplant", "finished": "Gelesen", "none": "Keiner",
        "quick": "Kurztest", "chapter": "Kapitelprüfung", "subject": "Fach", "university": "Universitätsniveau",
        "difficult": "Schwere Prüfung", "revision": "Wiederholung", "placement": "Einstufungstest",
        "programme": "Lernprogramm", "concept": "Konzept", "note": "Notiz", "resource": "Ressource", "module": "Modul",
        "book": "Buch", "paper": "Publikation", "video": "Video", "playlist": "Vorlesungsreihe", "course": "Kurs",
        "lecture": "Vorlesung", "website": "Webseite", "interactive": "Interaktiv", "pdf": "PDF",
        "conceptual": "Verständnis", "computational": "Rechnung", "proof": "Beweis", "application": "Anwendung",
        "relevance": "Relevanz", "credibility": "Glaubwürdigkeit", "depth_fit": "Passendes Niveau",
        "accessibility": "Zugänglichkeit", "impact": "Wirkung", "recency": "Aktualität",
        "accuracy": "Genauigkeit", "understanding": "Verständnis", "completeness": "Vollständigkeit",
        "reasoning": "Begründung", "logic": "Logik",
        "mastered": "Beherrscht", "proficient": "Sicher", "developing": "Im Aufbau", "introduced": "Eingeführt",
        "model": "Modell", "user": "Du", "content": "Inhalt", "curriculum": "Lehrplan", "exam": "Prüfung",
        "related": "verwandt", "prerequisite": "Voraussetzung", "bridge": "fächerübergreifend", "contains": "enthält",
        "covers": "behandelt", "teaches": "lehrt", "explanation": "Erklärung", "feynman": "Feynman-Übung",
        "srs": "Wiederholung", "tutor": "Professor",
        "queued": "In Warteschlange", "running": "Läuft", "done": "Fertig", "failed": "Fehlgeschlagen",
    ]
    static func de(_ s: String?) -> String {
        guard let s else { return "" }
        return termDE[s] ?? termDE[s.lowercased()] ?? s.capitalized
    }
    static func depth(_ d: String?) -> String {
        switch d {
        case "foundation": return "Grundlagen"
        case "intermediate": return "Mittelstufe"
        case "advanced": return "Fortgeschritten"
        default: return d ?? ""
        }
    }

    static let iso: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    static func date(_ s: String?) -> Date? {
        guard let s else { return nil }
        if let d = iso.date(from: s) { return d }
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd"
        return f.date(from: String(s.prefix(10)))
    }

    static func relative(_ s: String?) -> String {
        guard let d = date(s) else { return "" }
        // "Bearbeitet in 0 Sekunden": a time stamp a moment ahead of this clock read as the future
        if d.timeIntervalSinceNow > -45 { return "gerade eben" }
        let f = RelativeDateTimeFormatter()
        f.locale = Fmt.locale
        f.unitsStyle = .full
        return f.localizedString(for: d, relativeTo: Date())
    }

    static func day(_ s: String?) -> String {
        guard let d = date(s) else { return s ?? "" }
        return d.formatted(.dateTime.day().month(.abbreviated).year().locale(Fmt.locale))
    }

    /// Time for today, weekday within a week, otherwise a date.
    static func short(_ s: String?) -> String {
        guard let d = date(s) else { return "" }
        let cal = Calendar.current
        if cal.isDateInToday(d) { return d.formatted(.dateTime.hour().minute().locale(Fmt.locale)) }
        if cal.isDateInYesterday(d) { return "Gestern" }
        if let w = cal.date(byAdding: .day, value: -6, to: Date()), d > w { return d.formatted(.dateTime.weekday(.wide).locale(Fmt.locale)) }
        return d.formatted(.dateTime.day().month(.abbreviated).year().locale(Fmt.locale))
    }

    static func hours(_ h: Double?) -> String {
        guard let h, h > 0 else { return "" }
        if h < 1 { return "\(Int(h * 60)) min" }
        return h == h.rounded() ? "\(Int(h)) Std." : String(format: "%.1f Std.", h).replacingOccurrences(of: ".", with: ",", options: [], range: nil).replacingOccurrences(of: "Std,", with: "Std.")
    }

    static func percent(_ v: Double?) -> String {
        guard let v else { return "–" }
        return "\(Int((v * 100).rounded()))%"
    }
}
