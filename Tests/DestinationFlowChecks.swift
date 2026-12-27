import AppKit

@main
struct DestinationFlowChecks {
    @MainActor
    static func main() throws {
        let bundledBrowser = AppIdentity.browserExecutable(in: .main, environment: [:])
        assert(bundledBrowser.path.hasSuffix("Contents/Frameworks/Browser.app/Contents/MacOS/Electron"))
        let environment = AppIdentity.engineEnvironment(in: .main, environment: ["IMAGE_COLLECTOR_WINDOWLESS_BROWSER": "0"])
        assert(environment["IMAGE_COLLECTOR_WINDOWLESS_BROWSER"] == "1")
        assert(environment["IMAGE_COLLECTOR_BROWSER_EXECUTABLE"] == bundledBrowser.path)
        let override = AppIdentity.browserExecutable(in: .main, environment: ["IMAGE_COLLECTOR_BROWSER_EXECUTABLE": "/tmp/owned-browser"])
        assert(override.path == "/tmp/owned-browser")
        let suiteName = "test.imagecollector.destination.\(UUID().uuidString)"
        let preferences = UserDefaults(suiteName: suiteName)!
        defer { preferences.removePersistentDomain(forName: suiteName) }
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        assert(!AppIdentity.isExecutableFile(at: directory.path))
        let runtimeFixture = directory.appendingPathComponent("owned-browser")
        try Data("#!/bin/sh\nexit 0\n".utf8).write(to: runtimeFixture)
        try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: runtimeFixture.path)
        assert(!AppIdentity.isExecutableFile(at: runtimeFixture.path))
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: runtimeFixture.path)
        assert(AppIdentity.isExecutableFile(at: runtimeFixture.path))
        var configuration = SearchConfiguration()
        configuration.query = "first query"
        configuration.parentDirectory = directory.path
        preferences.set(try JSONEncoder().encode(configuration), forKey: "searchConfiguration")
        let upgraded = SearchModel(preferences: preferences)
        assert(upgraded.configuration.query.isEmpty && !upgraded.canStart)
        assert(upgraded.configuration.parentDirectory == directory.path)
        let model = SearchModel(configuration: configuration, preferences: preferences, browserRuntimeAvailable: { true })
        model.configuration.minimumSize = 700
        let restored = SearchModel(preferences: preferences)
        assert(restored.configuration.parentDirectory == directory.path)
        assert(restored.configuration.minimumSize == 700)
        assert(restored.configuration.query.isEmpty && !restored.canStart)
        assert(model.configuration.query == "first query")
        do {
            model.start()
            assert(model.pendingSearch?.initialDestination == directory.appendingPathComponent("first query").path)
            assert(!model.running && !model.canStart)
            let requestID = model.pendingSearch!.id
            model.start()
            assert(model.pendingSearch?.id == requestID)
            do { try model.confirmSearch(destination: "relative"); fatalError("Invalid path was accepted") } catch {}
            assert(model.pendingSearch != nil && !model.running)
            let file = directory.appendingPathComponent("file.txt")
            try Data("owned fixture".utf8).write(to: file)
            do { try model.confirmSearch(destination: file.path); fatalError("A file was accepted as a directory") } catch {}
            assert(model.pendingSearch != nil && !model.running)
            model.pendingSearch = nil
            assert(!model.running && model.canStart)
            assert(!FileManager.default.fileExists(atPath: directory.appendingPathComponent("first query").path))
            model.configuration.query = "second query"
            model.start()
            assert(model.pendingSearch?.initialDestination == directory.appendingPathComponent("second query").path)
            assert(!model.running)
            model.pendingSearch = nil
        }
        // Recent searches: most recent first, unique per query and mode, limited, and cleared when turned off.
        let history = SearchModel(configuration: configuration, preferences: preferences)
        assert(history.remembersSearches && history.recentSearches.isEmpty)
        assert(history.historyLimit == 30)
        var searched = configuration
        for index in 0..<(history.historyLimit + 2) {
            searched.query = "query \(index)"
            history.recordSearch(searched)
        }
        searched.query = "  query 5  "
        history.recordSearch(searched)
        searched.mode = .general
        history.recordSearch(searched)
        assert(history.recentSearches.count == history.historyLimit)
        assert(history.recentSearches.prefix(2) == [RecentSearch(query: "query 5", mode: .general), RecentSearch(query: "query 5", mode: .person)])
        assert(history.recentSearches.filter { $0.query == "query 5" }.count == 2)
        assert(!history.recentSearches.contains { $0.query == "query 0" })
        let reopened = SearchModel(preferences: preferences)
        assert(reopened.recentSearches == history.recentSearches && reopened.configuration.query.isEmpty)
        reopened.useRecentSearch(RecentSearch(query: "query 5", mode: .general))
        assert(reopened.configuration.query == "query 5" && reopened.configuration.mode == .general)
        // Both modes share a persisted limit; shrinking drops only the oldest entries.
        let newest = Array(reopened.recentSearches.prefix(3))
        reopened.setHistoryLimit(3)
        assert(reopened.recentSearches == newest)
        let reduced = SearchModel(preferences: preferences)
        assert(reduced.historyLimit == 3 && reduced.recentSearches == newest)
        reduced.setHistoryLimit(120)
        let increased = SearchModel(preferences: preferences)
        assert(increased.historyLimit == 120 && increased.recentSearches == newest)
        for index in 0..<125 {
            searched.query = "new query \(index)"
            searched.mode = index.isMultiple(of: 2) ? .person : .general
            increased.recordSearch(searched)
        }
        assert(increased.recentSearches.count == 120)
        assert(increased.recentSearches.first == RecentSearch(query: "new query 124", mode: .person))
        assert(increased.recentSearches.last == RecentSearch(query: "new query 5", mode: .general))
        let restoredHistory = SearchModel(preferences: preferences)
        assert(restoredHistory.historyLimit == 120 && restoredHistory.recentSearches == increased.recentSearches)
        for invalid in [0, -5] {
            restoredHistory.setHistoryLimit(invalid)
            assert(restoredHistory.historyLimit == 1 && restoredHistory.recentSearches.count == 1)
            assert(SearchModel(preferences: preferences).historyLimit == 1)
        }
        reopened.setHistoryLimit(42)
        reopened.remembersSearches = false
        assert(reopened.recentSearches.isEmpty)
        reopened.recordSearch(searched)
        assert(reopened.recentSearches.isEmpty)
        let disabled = SearchModel(preferences: preferences)
        assert(!disabled.remembersSearches && disabled.recentSearches.isEmpty && disabled.historyLimit == 42)
        disabled.remembersSearches = true
        assert(SearchModel(preferences: preferences).recentSearches.isEmpty)
        // Sidebar thumbnails are reduced copies that keep the aspect ratio.
        let wide = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1200, pixelsHigh: 400, bitsPerSample: 8, samplesPerPixel: 4,
                                    hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        let widePath = directory.appendingPathComponent("wide.png")
        try wide.representation(using: .png, properties: [:])!.write(to: widePath)
        let thumbnail = SearchModel.thumbnail(at: widePath.path, maximumPixels: SearchModel.thumbnailPixels)!
        assert(thumbnail.size.width == 84 && thumbnail.size.height == 28)
        assert(SearchModel.thumbnail(at: directory.appendingPathComponent("missing.png").path, maximumPixels: 84) == nil)
        // A long search must keep every saved image, even across thousands of exclusions.
        let collection = SearchModel(configuration: configuration, preferences: preferences)
        func send(_ event: [String: Any]) throws {
            let data = try JSONSerialization.data(withJSONObject: event)
            collection.receive(String(decoding: data, as: UTF8.self))
        }
        for index in 0..<13 {
            try send(["event": "result", "status": "saved", "title": "saved \(index)"])
        }
        let originalIDs = collection.savedResults.map(\.id)
        for _ in 0..<2500 { try send(["event": "result", "status": "excluded"]) }
        assert(collection.savedCount == 13 && collection.savedResults.map(\.id) == originalIDs)
        // There is no 1,000-image limit on the saved collection itself either.
        for index in 13..<1013 {
            try send(["event": "result", "status": "saved", "title": "saved \(index)"])
        }
        assert(collection.savedCount == 1013 && collection.savedResults.count == 1013)
        assert(Array(collection.savedResults.suffix(13)).map(\.id) == originalIDs)
        // Replacement, restoration and undo still remove/reinstate only the affected result.
        try send(["event": "result", "status": "saved", "title": "replaceable", "path": widePath.path, "undoable": true])
        let replaceableID = collection.savedResults.first!.id
        for _ in 0..<1100 { try send(["event": "result", "status": "excluded"]) }
        try send(["event": "superseded", "path": widePath.path])
        assert(collection.savedCount == 1013 && !collection.savedResults.contains { $0.id == replaceableID })
        try send(["event": "restored", "path": widePath.path])
        assert(collection.savedCount == 1014 && collection.savedResults.first?.id == replaceableID)
        try send(["event": "undone"])
        assert(collection.savedCount == 1013 && collection.savedResults.count == 1013)
        assert(!collection.results.contains { $0.id == replaceableID })
        // Activity events stay visible even when the original engine emits its generic log lines.
        try send(["event": "activity", "state": "downloading", "message": "Downloading", "detail": "images.example.com · 1/2"])
        let firstAttempt = collection.activity!.startedAt
        try send(["event": "log", "message": "Checking for duplicates"])
        assert(collection.activity?.message == "Downloading" && collection.status == "Downloading")
        assert(collection.activity?.detail == "images.example.com · 1/2")
        try send(["event": "activity", "state": "retrying", "message": "Retrying", "detail": "images.example.com · 2/2"])
        assert(collection.activity?.message == "Retrying" && collection.activity!.startedAt >= firstAttempt)
        try send(["event": "activity", "state": "host_skipped", "message": "Skipped", "detail": "images.example.com skipped for this search"])
        try send(["event": "result", "status": "excluded"])
        assert(collection.activity == nil)
        assert(collection.skippedHostNotice == "images.example.com skipped for this search")
        try send(["event": "activity", "state": "loading_page", "message": "Checking page", "detail": "other.example.com"])
        assert(collection.activity?.message == "Checking page" && collection.skippedHostNotice != nil)
        _ = NSApplication.shared
        try send(["event": "review", "id": "authentication-test", "authentication": true])
        assert(collection.activity == nil)
        try send(["event": "activity", "state": "downloading", "message": "Must not hide review"])
        assert(collection.activity == nil && collection.review?.id == "authentication-test")
        // Clearing exclusions removes only the exclusion records, never the saved-image index.
        let indexes = directory.appendingPathComponent("cache/indexes", isDirectory: true)
        try FileManager.default.createDirectory(at: indexes, withIntermediateDirectories: true)
        try Data(#"[{"image_url":"https://example.com/a.png"},{"image_url":"https://example.com/b.png"}]"#.utf8).write(to: indexes.appendingPathComponent("one.excluded.json"))
        try Data(#"[{"image_url":"https://example.com/c.png"}]"#.utf8).write(to: indexes.appendingPathComponent("two.excluded.json"))
        try Data("[]".utf8).write(to: indexes.appendingPathComponent("one.json"))
        let cache = directory.appendingPathComponent("cache")
        assert(SearchModel.exclusionRecordCount(in: cache) == 3)
        try SearchModel.clearExclusionRecords(in: cache)
        assert(SearchModel.exclusionRecordCount(in: cache) == 0)
        assert(FileManager.default.fileExists(atPath: indexes.appendingPathComponent("one.json").path))
        assert(SearchModel.exclusionRecordCount(in: directory.appendingPathComponent("missing")) == 0)
        print("Per-search destination confirmation, cancellation, preference, search history, thumbnail, saved collection retention and exclusion record checks passed")
    }
}
