import Foundation

enum SearchMode: String, Codable, CaseIterable, Identifiable {
    case person, general
    var id: String { rawValue }
    var title: String { self == .person ? L10n.string("mode.person") : L10n.string("mode.general") }
    var symbol: String { self == .person ? "person.crop.rectangle" : "photo.on.rectangle.angled" }
    var detail: String {
        self == .person ? L10n.string("mode.person_help") : L10n.string("mode.general_help")
    }
}

struct SearchConfiguration: Codable {
    static let defaultParentDirectory = "~/Pictures"
    var mode: SearchMode = .person
    var query = ""
    private(set) var engine = "duckduckgo"
    var safeSearch = "moderate"
    var minimumSize = 500
    var count = -1
    var maximumCandidates = 50
    var pageImages = 30
    var siblingPages = 1
    var relatedPages = 1
    var parentDirectory = defaultParentDirectory
    var openPreview = true
    /// Kept only so older saved settings still decode; the app runs its embedded Python.
    var pythonPath = ""

    init() {}

    // Older preferences have no parentDirectory. Retain the other settings on upgrade.
    init(from decoder: Decoder) throws {
        self.init()
        let values = try decoder.container(keyedBy: CodingKeys.self)
        mode = try values.decodeIfPresent(SearchMode.self, forKey: .mode) ?? mode
        query = try values.decodeIfPresent(String.self, forKey: .query) ?? query
        // Search is always DuckDuckGo, including when decoding settings with an older engine value.
        safeSearch = try values.decodeIfPresent(String.self, forKey: .safeSearch) ?? safeSearch
        minimumSize = try values.decodeIfPresent(Int.self, forKey: .minimumSize) ?? minimumSize
        count = try values.decodeIfPresent(Int.self, forKey: .count) ?? count
        maximumCandidates = try values.decodeIfPresent(Int.self, forKey: .maximumCandidates) ?? maximumCandidates
        pageImages = try values.decodeIfPresent(Int.self, forKey: .pageImages) ?? pageImages
        siblingPages = try values.decodeIfPresent(Int.self, forKey: .siblingPages) ?? siblingPages
        relatedPages = try values.decodeIfPresent(Int.self, forKey: .relatedPages) ?? relatedPages
        parentDirectory = try values.decodeIfPresent(String.self, forKey: .parentDirectory) ?? parentDirectory
        openPreview = try values.decodeIfPresent(Bool.self, forKey: .openPreview) ?? openPreview
        pythonPath = try values.decodeIfPresent(String.self, forKey: .pythonPath) ?? pythonPath
    }

    private enum CodingKeys: String, CodingKey {
        case mode, query, engine, safeSearch, minimumSize, count, maximumCandidates
        case pageImages, siblingPages, relatedPages, parentDirectory, openPreview, pythonPath
    }

    private func validateQuery() throws {
        let name = query
        guard !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, name != ".", name != "..",
              name.rangeOfCharacter(from: CharacterSet(charactersIn: "/\\\0\n\r")) == nil else {
            throw ConfigurationError.invalid(L10n.string("error.query_invalid"))
        }
    }

    static func directoryURL(_ path: String) throws -> URL {
        let expanded = (path as NSString).expandingTildeInPath
        guard expanded.hasPrefix("/"), expanded.rangeOfCharacter(from: .controlCharacters) == nil else {
            throw ConfigurationError.invalid(L10n.string("error.destination_invalid"))
        }
        return URL(fileURLWithPath: expanded, isDirectory: true).standardizedFileURL
    }

    func defaultDestination() throws -> URL {
        try validateQuery()
        return try Self.directoryURL(parentDirectory).appendingPathComponent(query, isDirectory: true)
    }

    func arguments(destination: String? = nil) throws -> [String] {
        try validateQuery()
        guard minimumSize > 0, maximumCandidates > 0 else {
            throw ConfigurationError.invalid(L10n.string("error.size_invalid"))
        }
        guard count == -1 || count > 0 else {
            throw ConfigurationError.invalid(L10n.string("error.count_invalid"))
        }
        guard pageImages >= -1, siblingPages >= -1 else {
            throw ConfigurationError.invalid(L10n.string("error.discovery_invalid"))
        }
        guard relatedPages == -1 || relatedPages >= 1 else {
            throw ConfigurationError.invalid(L10n.string("error.related_pages_invalid"))
        }
        guard engine == "duckduckgo", ["off", "moderate", "strict"].contains(safeSearch) else {
            throw ConfigurationError.invalid(L10n.string("error.engine_invalid"))
        }
        var result = ["--mode", mode.rawValue, query, "--engine", engine,
                      "--duckduckgo-safesearch", safeSearch, "--min-size", String(minimumSize),
                      "--count", String(count), "--max-candidates", String(maximumCandidates),
                      "--page-images", String(pageImages), "--sibling-pages", String(siblingPages),
                      "--related-pages", String(relatedPages)]
        let directory = try destination.map(Self.directoryURL) ?? defaultDestination()
        result += ["--dest", directory.path]
        if !openPreview { result.append("--no-preview") }
        return result
    }

    enum ConfigurationError: LocalizedError {
        case invalid(String)
        var errorDescription: String? { if case let .invalid(text) = self { return text }; return nil }
    }
}

struct SearchSetup: Identifiable {
    let id = UUID()
    let configuration: SearchConfiguration
    let initialDestination: String

    init(configuration: SearchConfiguration) throws {
        self.configuration = configuration
        initialDestination = try configuration.defaultDestination().path
    }
}
