import Foundation

enum AppIdentity {
    static var displayName: String { displayName(in: .main) }
    static var cacheURL: URL { cacheURL(in: .main, environment: ProcessInfo.processInfo.environment) }
    static var browserExecutableURL: URL { browserExecutable(in: .main, environment: ProcessInfo.processInfo.environment) }

    static func browserExecutable(in bundle: Bundle, environment: [String: String]) -> URL {
        if let override = environment["IMAGE_COLLECTOR_BROWSER_EXECUTABLE"], !override.isEmpty {
            return URL(fileURLWithPath: (override as NSString).expandingTildeInPath)
        }
        return bundle.bundleURL.appendingPathComponent("Contents/Frameworks/Browser.app/Contents/MacOS/Electron")
    }

    static func engineEnvironment(in bundle: Bundle, environment: [String: String]) -> [String: String] {
        var result = environment
        result["IMAGE_COLLECTOR_WINDOWLESS_BROWSER"] = "1"
        result["IMAGE_COLLECTOR_BROWSER_EXECUTABLE"] = browserExecutable(in: bundle, environment: environment).path
        return result
    }

    static var browserIsAvailable: Bool {
        isExecutableFile(at: browserExecutableURL.path)
    }

    static func isExecutableFile(at path: String) -> Bool {
        var directory: ObjCBool = false
        return FileManager.default.fileExists(atPath: path, isDirectory: &directory)
            && !directory.boolValue && FileManager.default.isExecutableFile(atPath: path)
    }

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
