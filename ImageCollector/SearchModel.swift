import AppKit
import ImageIO
import SwiftUI

@MainActor
final class SearchModel: ObservableObject {
    private let preferences: UserDefaults
    @Published var configuration: SearchConfiguration {
        didSet {
            var settings = configuration
            settings.query = ""
            if let data = try? JSONEncoder().encode(settings) { preferences.set(data, forKey: "searchConfiguration") }
        }
    }
    @Published private(set) var running = false
    @Published private(set) var stopping = false
    @Published private(set) var status = L10n.string("status.ready")
    @Published private(set) var logs: [String] = []
    /// The same lines as `logs`, as the engine wrote them.
    private var originalLogs: [String] = []
    @Published private(set) var results: [ResultItem] = []
    /// Small copies of saved images for the sidebar, made once per result instead of decoding the original on every redraw.
    @Published private(set) var thumbnails: [UUID: NSImage] = [:]
    @Published private(set) var savedCount = 0
    @Published private(set) var excludedCount = 0
    @Published private(set) var review: EngineEvent?
    @Published private(set) var image: NSImage?
    @Published private(set) var comparison: NSImage?
    /// Full images of the files in the comparison sheet, in the same order as `review.matches`.
    @Published private(set) var matchImages: [NSImage?] = []
    /// Per review and off by default: move smaller saved copies to the Trash after saving.
    @Published var replaceSmallerExisting = false
    @Published private(set) var outputPath: String?
    @Published private(set) var reportPath: String?
    @Published private(set) var activeDestination: String?
    /// Per search source, in the order the engine reports them. Reset for each run.
    @Published private(set) var progress: [SearchProgress] = []
    @Published private(set) var activity: SearchActivity?
    @Published private(set) var skippedHostNotice: String?
    /// Most recent first. Kept only while `remembersSearches` is on.
    @Published private(set) var recentSearches: [RecentSearch] = []
    @Published var remembersSearches: Bool {
        didSet {
            preferences.set(remembersSearches, forKey: Self.historyEnabledKey)
            if !remembersSearches { clearSearchHistory() }
        }
    }
    static let defaultHistoryLimit = 30
    @Published private(set) var historyLimit: Int
    private static let historyKey = "searchHistory"
    private static let historyEnabledKey = "searchHistory.enabled"
    private static let historyLimitKey = "searchHistory.limit"
    @Published var pendingSearch: SearchSetup?
    @Published var errorMessage: String?
    @Published var showSettings = false
    @Published var showLogs = false
    private var runner: EngineProcess?
    private var receivedFinish = false
    private var quitAfterStop = false
    private var pendingTrash: Set<String> = []
    /// How long the engine may take to close Chrome and save its report after an interrupt.
    var stopTimeout: TimeInterval = 30
    private var forcedStop = false
    /// The last result the user decided, which ⌘Z can reopen during the run.
    @Published private(set) var lastDecision: ResultItem?
    @Published private(set) var undoRequested = false

    init(configuration initial: SearchConfiguration? = nil, preferences: UserDefaults = .standard) {
        self.preferences = preferences
        if let initial { configuration = initial }
        else if let data = preferences.data(forKey: "searchConfiguration"),
           var saved = try? JSONDecoder().decode(SearchConfiguration.self, from: data) {
            // Older versions persisted the last query alongside the reusable settings.
            saved.query = ""
            configuration = saved
        } else { configuration = SearchConfiguration() }
        historyLimit = max(1, preferences.object(forKey: Self.historyLimitKey) as? Int ?? Self.defaultHistoryLimit)
        remembersSearches = preferences.object(forKey: Self.historyEnabledKey) as? Bool ?? true
        if remembersSearches, let data = preferences.data(forKey: Self.historyKey),
           let saved = try? JSONDecoder().decode([RecentSearch].self, from: data) {
            recentSearches = Array(saved.prefix(historyLimit))
        }
    }

    var canStart: Bool { !running && pendingSearch == nil && !configuration.query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    var destinationDisplayPath: String { outputPath ?? activeDestination ?? configuration.parentDirectory }
    var savedResults: [ResultItem] { results.filter { $0.status == "saved" } }
    var replaceableMatches: [ReviewMatch] { review?.matches?.filter(\.replaceable) ?? [] }
    var canUndo: Bool {
        running && !stopping && !undoRequested && lastDecision != nil && review?.authentication != true && review?.undo != true
    }
    var cacheURL: URL {
        AppIdentity.cacheURL
    }
    var chromeInstalled: Bool { FileManager.default.fileExists(atPath: "/Applications/Google Chrome.app") }
    var windowlessBrowserEnabled: Bool { ProcessInfo.processInfo.environment["IMAGE_COLLECTOR_WINDOWLESS_BROWSER"] == "1" }
    var browserInstalled: Bool {
        Self.browserAvailable(environment: ProcessInfo.processInfo.environment, chromeInstalled: { chromeInstalled },
                              isExecutable: { FileManager.default.isExecutableFile(atPath: $0) })
    }
    static func browserAvailable(environment: [String: String], chromeInstalled: () -> Bool,
                                 isExecutable: (String) -> Bool) -> Bool {
        if environment["IMAGE_COLLECTOR_WINDOWLESS_BROWSER"] == "1" {
            guard let runtime = environment["IMAGE_COLLECTOR_BROWSER_EXECUTABLE"], !runtime.isEmpty else { return false }
            return isExecutable(runtime)
        }
        return chromeInstalled()
    }
    /// The Python the app embeds (see scripts/python-runtime.sh); nil in a build without it.
    var embeddedPython: URL? {
        guard let python = Bundle.main.resourceURL?.appendingPathComponent("Python/bin/python3"),
              FileManager.default.isExecutableFile(atPath: python.path) else { return nil }
        return python
    }
    /// The embedded Python's version, from the record written when it was built.
    var embeddedPythonVersion: String? {
        guard let record = Bundle.main.resourceURL?.appendingPathComponent("Python/embedded-runtime.json"),
              let data = try? Data(contentsOf: record),
              let info = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        return info["python"] as? String
    }
    var licensesURL: URL? { Bundle.main.resourceURL?.appendingPathComponent("Licenses", isDirectory: true) }
    /// Development and tests may run the engine with another Python, given in the app's environment.
    private var pythonOverride: Bool {
        let environment = ProcessInfo.processInfo.environment
        return !(environment["IMAGE_COLLECTOR_PYTHON"] ?? "").isEmpty
    }

    func start() {
        guard canStart else { return }
        do {
            _ = try configuration.arguments()
            guard browserInstalled else {
                throw ModelError.message(L10n.string(windowlessBrowserEnabled ? "browser.windowless_runtime_missing" : "error.chrome_missing"))
            }
            pendingSearch = try SearchSetup(configuration: configuration)
        } catch { errorMessage = error.localizedDescription }
    }

    func confirmSearch(destination: String) throws {
        guard let request = pendingSearch, !running else { return }
        let directory = try SearchConfiguration.directoryURL(destination)
        var isDirectory: ObjCBool = false
        if FileManager.default.fileExists(atPath: directory.path, isDirectory: &isDirectory), !isDirectory.boolValue {
            throw ModelError.message(L10n.string("error.destination_is_file"))
        }
        let arguments = try request.configuration.arguments(destination: directory.path)
        try launch(arguments: arguments)
        activeDestination = directory.path
        pendingSearch = nil
        recordSearch(request.configuration)
    }

    /// Only searches that actually started are remembered; a cancelled destination sheet is not.
    func recordSearch(_ settings: SearchConfiguration) {
        guard remembersSearches else { return }
        let entry = RecentSearch(query: settings.query.trimmingCharacters(in: .whitespacesAndNewlines), mode: settings.mode)
        guard !entry.query.isEmpty else { return }
        recentSearches = Array(([entry] + recentSearches.filter { $0 != entry }).prefix(historyLimit))
        persistSearchHistory()
    }

    func setHistoryLimit(_ limit: Int) {
        historyLimit = max(1, limit)
        preferences.set(historyLimit, forKey: Self.historyLimitKey)
        if recentSearches.count > historyLimit {
            recentSearches = Array(recentSearches.prefix(historyLimit))
            persistSearchHistory()
        }
    }

    private func persistSearchHistory() {
        if let data = try? JSONEncoder().encode(recentSearches) { preferences.set(data, forKey: Self.historyKey) }
    }

    func useRecentSearch(_ entry: RecentSearch) {
        guard !running, pendingSearch == nil else { return }
        configuration.mode = entry.mode
        configuration.query = entry.query
    }

    /// Exclusion records are kept by the engine adapter beside the saved-URL index, one file per destination.
    static func exclusionRecords(in cache: URL) -> [URL] {
        let folder = cache.appendingPathComponent("indexes", isDirectory: true)
        let files = (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
        return files.filter { $0.lastPathComponent.hasSuffix(".excluded.json") }
    }

    static func exclusionRecordCount(in cache: URL) -> Int {
        exclusionRecords(in: cache).reduce(0) { total, url in
            guard let data = try? Data(contentsOf: url), let items = try? JSONSerialization.jsonObject(with: data) as? [Any] else { return total }
            return total + items.count
        }
    }

    /// Removes only the exclusion records; saved-image indexes and files stay.
    static func clearExclusionRecords(in cache: URL) throws {
        for url in exclusionRecords(in: cache) { try FileManager.default.removeItem(at: url) }
    }

    func clearSearchHistory() {
        recentSearches = []
        preferences.removeObject(forKey: Self.historyKey)
    }

    private func launch(arguments: [String]) throws {
        guard !running else { return }
        guard embeddedPython != nil || pythonOverride else { throw ModelError.message(L10n.string("error.python_missing")) }
        guard let script = Bundle.main.url(forResource: "runtime", withExtension: "sh", subdirectory: "Engine") else {
            throw ModelError.message(L10n.string("error.engine_missing"))
        }
        logs = []; originalLogs = []; results = []; thumbnails = [:]; savedCount = 0; excludedCount = 0
        clearReview(); pendingTrash = []; lastDecision = nil; undoRequested = false; outputPath = nil; reportPath = nil
        activeDestination = nil; progress = []; activity = nil; skippedHostNotice = nil
        receivedFinish = false; stopping = false; errorMessage = nil
        status = L10n.string("status.starting")
        running = true
        let task = EngineProcess()
        runner = task
        do {
            try task.start(script: script, arguments: arguments,
                           onLine: { [weak self] in self?.receive($0) },
                           onExit: { [weak self] in self?.finished($0) })
        } catch {
            running = false; runner = nil
            throw error
        }
    }

    func receive(_ line: String) {
        guard let data = line.data(using: .utf8), let event = try? JSONDecoder().decode(EngineEvent.self, from: data) else {
            appendLog(line); return
        }
        switch event.event {
        case "log":
            if let key = event.messageKey { appendLog(L10n.string(key)) }
            else if let text = event.message { appendLog(event.displayMessage ?? text, original: text) }
        case "activity":
            guard !stopping, review == nil, let message = event.message else { return }
            activity = SearchActivity(message: message, detail: event.detail ?? "")
            status = message
            if event.state == "host_skipped" { skippedHostNotice = event.detail }
        case "run": reportPath = event.reportPath
        case "review":
            guard !stopping else { return }
            activity = nil
            review = event
            image = loadImage(event.imagePath)
            comparison = loadImage(event.comparisonPath)
            matchImages = (event.matches ?? []).map { loadImage($0.path) }
            replaceSmallerExisting = false
            if event.undo == true { undoRequested = false }
            status = event.authentication == true ? L10n.string("status.authenticate")
                : event.undo == true ? L10n.string("status.undo_review") : L10n.string("status.review")
            if event.authentication != true, image == nil || (event.comparisonPath != nil && comparison == nil) {
                errorMessage = L10n.string("error.review_unreadable")
                stop(); return
            }
            NSApp.requestUserAttention(.informationalRequest)
            if event.authentication != true { NSApp.activate(ignoringOtherApps: true) }
        case "result":
            if event.status == "saved" { savedCount += 1 } else { excludedCount += 1 }
            if let path = event.path { outputPath = URL(fileURLWithPath: path).deletingLastPathComponent().path }
            let size = event.width.flatMap { w in event.height.map { L10n.format("image.dimensions", w, $0) } } ?? ""
            let item = ResultItem(status: event.status ?? "excluded", title: event.title ?? L10n.string("result.image"),
                                  reason: event.reason ?? L10n.string("result.saved"), path: event.path, dimensions: size)
            results.insert(item, at: 0)
            // Keep the entire run: exclusions must not evict saved images or their thumbnails.
            if item.status == "saved", let path = item.path { makeThumbnail(for: item.id, path: path) }
            if event.undoable == true { lastDecision = item }
            clearReview()
            activity = nil
            if !stopping { status = L10n.string("status.next_candidate") }
        case "trash": moveReplacedToTrash(event)
        case "undone":
            // The reopened candidate leaves the results until it is decided again.
            if let last = lastDecision {
                results.removeAll { $0.id == last.id }
                thumbnails[last.id] = nil
                if last.status == "saved" { savedCount = max(0, savedCount - 1) } else { excludedCount = max(0, excludedCount - 1) }
            }
            lastDecision = nil
        case "superseded":
            // A file saved earlier in this run was replaced by a larger copy and is in the Trash.
            guard let path = event.path, let index = results.firstIndex(where: { $0.status == "saved" && $0.path == path }) else { return }
            results[index].status = "excluded"
            results[index].reason = event.reason ?? results[index].reason
            thumbnails[results[index].id] = nil
            savedCount = max(0, savedCount - 1); excludedCount += 1
        case "restored":
            guard let path = event.path, let index = results.firstIndex(where: { $0.status == "excluded" && $0.path == path }) else { return }
            results[index].status = "saved"
            results[index].reason = event.reason ?? L10n.string("result.saved")
            makeThumbnail(for: results[index].id, path: path)
            savedCount += 1; excludedCount = max(0, excludedCount - 1)
        case "undo_failed":
            undoRequested = false
            pendingTrash = []
            errorMessage = event.message
        case "progress":
            guard let engine = event.engine else { return }
            let entry = SearchProgress(engine: engine, state: event.state ?? "searching", checked: event.checked ?? 0,
                                       limit: event.limit ?? 0, related: event.related ?? 0, skipped: event.skipped ?? 0)
            if let index = progress.firstIndex(where: { $0.engine == engine }) { progress[index] = entry }
            else { progress.append(entry) }
        case "error": errorMessage = event.messageKey.map { L10n.string($0) } ?? event.displayMessage ?? event.message
        case "finished":
            receivedFinish = true
            if let report = event.report {
                savedCount = report.savedCount
                if let results = report.results { excludedCount = results.count - report.savedCount }
                outputPath = report.output
                let issues = event.displayIssues ?? ([report.interruption, report.previewError].compactMap { $0 }
                    + report.searchErrors.sorted(by: { $0.key < $1.key }).map { "\($0.key): \($0.value)" })
                // An error the engine reported before it finished is kept, with these warnings after it.
                if !issues.isEmpty && !stopping { errorMessage = ([errorMessage].compactMap { $0 } + issues).joined(separator: "\n\n") }
            } else if event.exitCode != 0 && !stopping && errorMessage == nil {
                // An error the engine reported itself is kept; otherwise the last lines as shown explain it.
                errorMessage = logs.suffix(8).joined(separator: "\n")
            }
        default: break
        }
    }

    private func clearReview() {
        review = nil; image = nil; comparison = nil; matchImages = []; replaceSmallerExisting = false
    }

    /// Only paths offered as replaceable in the answered review are moved, and only to the Trash.
    private func moveReplacedToTrash(_ event: EngineEvent) {
        guard let id = event.id else { return }
        var trashed: [[String: String]] = []
        var failed: [[String: String]] = []
        for path in event.paths ?? [] {
            guard pendingTrash.contains(path) else {
                failed.append(["path": path, "reason": L10n.string("error.replace_not_offered")]); continue
            }
            do {
                var resulting: NSURL?
                try FileManager.default.trashItem(at: URL(fileURLWithPath: path), resultingItemURL: &resulting)
                trashed.append(["path": path, "trash_path": (resulting as URL?)?.path ?? ""])
                appendLog(L10n.format(event.purpose == "undo" ? "log.undo_trashed" : "log.replaced", (path as NSString).lastPathComponent))
            } catch {
                failed.append(["path": path, "reason": error.localizedDescription])
                appendLog(L10n.format("log.replace_failed", (path as NSString).lastPathComponent, error.localizedDescription))
            }
        }
        pendingTrash = []
        do { try runner?.answer(id: id, action: "trashed", extra: ["trashed": trashed, "failed": failed]) }
        catch { errorMessage = error.localizedDescription; stop() }
    }

    private func makeThumbnail(for id: UUID, path: String) {
        Task.detached(priority: .utility) {
            guard let image = Self.thumbnail(at: path, maximumPixels: Self.thumbnailPixels) else { return }
            await MainActor.run { [weak self] in
                guard let self, self.results.contains(where: { $0.id == id }) else { return }
                self.thumbnails[id] = image
            }
        }
    }

    /// Twice the 42 pt sidebar cell, for Retina screens.
    nonisolated static let thumbnailPixels = 84

    /// Decodes only a reduced image, keeping the aspect ratio and EXIF orientation.
    nonisolated static func thumbnail(at path: String, maximumPixels: Int) -> NSImage? {
        guard let source = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil) else { return nil }
        let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                        kCGImageSourceCreateThumbnailWithTransform: true,
                                        kCGImageSourceShouldCacheImmediately: true,
                                        kCGImageSourceThumbnailMaxPixelSize: maximumPixels]
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else { return nil }
        return NSImage(cgImage: image, size: NSSize(width: image.width, height: image.height))
    }

    private func loadImage(_ path: String?) -> NSImage? {
        guard let path, let data = try? Data(contentsOf: URL(fileURLWithPath: path)) else { return nil }
        return NSImage(data: data)
    }

    /// `original` is the engine's own line when `text` is its translation; it is kept, not shown.
    private func appendLog(_ text: String, original: String? = nil) {
        guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        logs.append(text)
        originalLogs.append(original ?? text)
        if logs.count > 600 { logs.removeFirst(logs.count - 600); originalLogs.removeFirst(originalLogs.count - 600) }
        if review == nil && !stopping { status = activity?.message ?? text }
    }

    private func finished(_ code: Int32) {
        let wasStopping = stopping
        runner?.closeInput(); runner = nil
        running = false; stopping = false
        defer { forcedStop = false }
        clearReview(); activity = nil; skippedHostNotice = nil
        if forcedStop { status = L10n.format("status.force_stopped", savedCount) }
        else if wasStopping { status = L10n.format("status.stopped", savedCount) }
        else if code == 0 { status = L10n.format("status.completed", savedCount, excludedCount) }
        else {
            status = L10n.string("status.failed")
            if !receivedFinish && errorMessage == nil { errorMessage = logs.suffix(8).joined(separator: "\n") }
        }
        if quitAfterStop { NSApp.reply(toApplicationShouldTerminate: true) }
    }

    func answer(_ action: String) {
        guard !stopping, let id = review?.id else { return }
        let replacing = action == "save" && replaceSmallerExisting ? replaceableMatches.map(\.path) : []
        do {
            pendingTrash = Set(replacing)
            try runner?.answer(id: id, action: action, extra: replacing.isEmpty ? [:] : ["replace": true])
            clearReview()
            status = L10n.string("status.continuing")
        } catch { errorMessage = error.localizedDescription; stop() }
    }

    /// Reopens the last saved or excluded candidate. A saved file may be moved to the Trash for it.
    func undo() {
        guard canUndo, let last = lastDecision else { return }
        if last.status == "saved", let path = last.path { pendingTrash.insert(path) }
        do {
            try runner?.answer(id: "undo", action: "undo")
            undoRequested = true
            status = L10n.string("status.undo_requested")
        } catch { errorMessage = error.localizedDescription; stop() }
    }

    func stop() {
        guard running, !stopping else { return }
        stopping = true; clearReview(); activity = nil; undoRequested = false
        status = L10n.string("status.stopping")
        guard let task = runner else { return }
        task.interrupt()
        let timeout = stopTimeout
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(timeout))
            guard let self, self.runner === task, self.stopping, !task.hasFinished else { return }
            // Never stay "stopping" forever: end the engine and anything it started.
            self.forcedStop = true
            self.appendLog(L10n.string("log.force_stopped"))
            task.forceStop()
        }
    }

    func requestQuit() -> NSApplication.TerminateReply {
        guard running else { return .terminateNow }
        quitAfterStop = true
        stop()
        return .terminateLater
    }

    func chooseParentDirectory() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false; panel.canChooseDirectories = true
        panel.canCreateDirectories = true; panel.allowsMultipleSelection = false
        panel.message = L10n.string("destination.parent_panel_message")
        panel.prompt = L10n.string("destination.parent_panel_prompt")
        panel.directoryURL = try? SearchConfiguration.directoryURL(configuration.parentDirectory)
        if panel.runModal() == .OK, let url = panel.url { configuration.parentDirectory = url.path }
    }

    func openOutput() {
        let path = destinationDisplayPath
        let url = URL(fileURLWithPath: (path as NSString).expandingTildeInPath)
        guard FileManager.default.fileExists(atPath: url.path) else {
            errorMessage = L10n.string("error.destination_not_created"); return
        }
        NSWorkspace.shared.open(url)
    }

    func openSource() {
        guard let id = review?.id else { return }
        do { try runner?.answer(id: id, action: "source") }
        catch { errorMessage = error.localizedDescription }
    }

    enum ModelError: LocalizedError {
        case message(String)
        var errorDescription: String? { if case let .message(text) = self { return text }; return nil }
    }
}
