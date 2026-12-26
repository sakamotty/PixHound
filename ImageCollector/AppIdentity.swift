import Foundation

enum AppIdentity {
    static var displayName: String { displayName(in: .main) }
    static var cacheURL: URL { cacheURL(in: .main, environment: ProcessInfo.processInfo.environment) }

    static func displayName(in bundle: Bundle) -> String {
        (bundle.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String)
        ?? (bundle.object(forInfoDictionaryKey: "CFBundleName") as? String)
        ?? ProcessInfo.processInfo.processName
    }

    static func cacheURL(in bundle: Bundle, environment: [String: String],
                         home: URL = FileManager.default.homeDirectoryForCurrentUser) -> URL {
        // Only the neutral development override is shared with other editions.
        if let path = environment["IMAGE_COLLECTOR_CACHE"], !path.isEmpty {
            return URL(fileURLWithPath: (path as NSString).expandingTildeInPath)
        }
        let directory = bundle.object(forInfoDictionaryKey: "ImageCollectorCacheDirectory") as? String ?? "ImageCollector-Public"
        // Test builds embed an absolute temporary path so Finder launches stay isolated too.
        if directory.hasPrefix("/") { return URL(fileURLWithPath: directory) }
        return home.appendingPathComponent("Library/Caches").appendingPathComponent(directory)
    }
}
