import Foundation

struct EngineEvent: Decodable {
    let event: String
    var id: String?
    var message: String?
    var detail: String?
    /// The original engine's message in the app's language, when it could be translated.
    var displayMessage: String?
    /// The warnings to show when the run ends, in the app's language; the report keeps the engine's text.
    var displayIssues: [String]?
    var messageKey: String?
    var authentication: Bool?
    var question: String?
    var imagePath: String?
    var comparisonPath: String?
    var pageURL: String?
    var title: String?
    var status: String?
    var reason: String?
    var path: String?
    var width: Int?
    var height: Int?
    var reportPath: String?
    var exitCode: Int?
    var report: RunReport?
    var matches: [ReviewMatch]?
    var candidateWidth: Int?
    var candidateHeight: Int?
    var paths: [String]?
    var engine: String?
    var state: String?
    var checked: Int?
    var limit: Int?
    var related: Int?
    var skipped: Int?
    /// A review shown again after the user undid its decision.
    var undo: Bool?
    /// A result decided by the user, which can be undone while the search runs.
    var undoable: Bool?
    /// Why the engine asks to move files to the Trash: "replace" or "undo".
    var purpose: String?

    enum CodingKeys: String, CodingKey {
        case detail
        case event, id, message, authentication, question, title, status, reason, path, width, height, report, matches, paths
        case engine, state, checked, limit, related, skipped, undo, undoable, purpose
        case candidateWidth = "candidate_width", candidateHeight = "candidate_height"
        case imagePath = "image_path", comparisonPath = "comparison_path", pageURL = "page_url"
        case reportPath = "report_path", exitCode = "exit_code"
        case messageKey = "message_key", displayMessage = "display_message", displayIssues = "display_issues"
    }
}

/// A file shown in the duplicate comparison: a saved image (EXISTING) or one excluded earlier in this run.
struct ReviewMatch: Decodable, Hashable {
    var label: String
    var kind: String
    var path: String
    var width: Int
    var height: Int
    var replaceable: Bool
}

/// How far one search source has got: preparing, searching, done or failed.
struct SearchProgress: Identifiable, Equatable {
    var engine: String
    var state: String
    var checked: Int
    var limit: Int
    var related: Int
    var skipped = 0
    var id: String { engine }

    var engineName: String { L10n.string("engine.duckduckgo") }
    var fraction: Double { state == "done" ? 1 : limit > 0 ? min(Double(checked) / Double(limit), 1) : 0 }
    var summary: String { skipped > 0 ? status + L10n.format("progress.skipped", skipped) : status }
    private var status: String {
        switch state {
        case "preparing": return L10n.format("progress.preparing", engineName)
        case "done": return L10n.format("progress.done", engineName, checked)
        case "failed": return L10n.format("progress.failed", engineName)
        default: return L10n.format("progress.searching", engineName, checked, limit)
        }
    }
    var detail: String? { related > 0 ? L10n.format("progress.related", related) : nil }
}

/// A search the user ran, offered again from the query field.
struct RecentSearch: Codable, Hashable {
    var query: String
    var mode: SearchMode
}

struct RunReport: Decodable {
    var complete: Bool
    var savedCount: Int
    var output: String
    var interruption: String?
    var previewError: String?
    var searchErrors: [String: String]
    var results: [ReportResult]?

    enum CodingKeys: String, CodingKey {
        case complete, output, interruption, results
        case savedCount = "saved_count", previewError = "preview_error", searchErrors = "search_errors"
    }
}

struct ReportResult: Decodable {
    var status: String
}

struct ResultItem: Identifiable {
    let id = UUID()
    var status: String
    var title: String
    var reason: String
    var path: String?
    var dimensions: String
}

/// The current engine operation, with a fresh elapsed time for each attempt.
struct SearchActivity {
    var message: String
    var detail: String
    var startedAt = Date()
}
