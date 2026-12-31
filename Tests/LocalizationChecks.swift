import Foundation

@main
struct LocalizationChecks {
    static func main() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        // Renaming only bundle metadata must update every caller of AppIdentity.
        let cases = [("First Name", "stable-fixture-cache"), ("Renamed Collector", "stable-fixture-cache"),
                     ("Isolated Test", directory.appendingPathComponent("temporary-cache").path)]
        for (index, entry) in cases.enumerated() {
            let (name, cacheDirectory) = entry
            let url = directory.appendingPathComponent("Fixture\(index).bundle")
            let resources = url.appendingPathComponent("Contents/Resources/ja.lproj")
            try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
            let info: [String: Any] = ["CFBundleIdentifier": "test.identity.\(index)", "CFBundleName": "ImageCollector",
                                       "CFBundleDisplayName": name, "CFBundleDevelopmentRegion": "ja",
                                       "ImageCollectorCacheDirectory": cacheDirectory]
            let plist = try PropertyListSerialization.data(fromPropertyList: info, format: .xml, options: 0)
            try plist.write(to: url.appendingPathComponent("Contents/Info.plist"))
            try FileManager.default.copyItem(at: URL(fileURLWithPath: CommandLine.arguments[1]),
                                            to: resources.appendingPathComponent("Localizable.strings"))
            let bundle = Bundle(url: url)!
            assert(AppIdentity.displayName(in: bundle) == name)
            assert(L10n.string("menu.sponsor", bundle: bundle) == "❤️ 開発を応援する")
            assert(L10n.string("action.save", bundle: bundle) == "保存")
            assert(L10n.string("mode.person", bundle: bundle) == "人物")
            assert(L10n.format("status.completed", bundle: bundle, 3, 7) == "完了 · 保存 3枚・除外 7件")
            let cache = AppIdentity.cacheURL(in: bundle, environment: [:], home: directory)
            let expectedCache = cacheDirectory.hasPrefix("/") ? URL(fileURLWithPath: cacheDirectory)
                : directory.appendingPathComponent("Library/Caches").appendingPathComponent(cacheDirectory)
            assert(cache == expectedCache)
            assert(AppIdentity.cacheURL(in: bundle, environment: ["IMAGE_COLLECTOR_CACHE": "/tmp/override"]).path == "/tmp/override")
            assert(AppIdentity.cacheURL(in: bundle, environment: ["PIXHOUND_CACHE": "/tmp/private-cache"], home: directory) == expectedCache)
        }
        // English uses the same keys and formats.
        let url = directory.appendingPathComponent("English.bundle")
        let resources = url.appendingPathComponent("Contents/Resources/en.lproj")
        try FileManager.default.createDirectory(at: resources, withIntermediateDirectories: true)
        let info: [String: Any] = ["CFBundleIdentifier": "test.identity.en", "CFBundleDevelopmentRegion": "en"]
        try PropertyListSerialization.data(fromPropertyList: info, format: .xml, options: 0)
            .write(to: url.appendingPathComponent("Contents/Info.plist"))
        try FileManager.default.copyItem(at: URL(fileURLWithPath: CommandLine.arguments[2]),
                                        to: resources.appendingPathComponent("Localizable.strings"))
        let english = Bundle(url: url)!
        assert(L10n.string("menu.sponsor", bundle: english) == "❤️ Support Development")
        assert(L10n.string("action.save", bundle: english) == "Save")
        assert(L10n.format("status.completed", bundle: english, 3, 7) == "Done · Saved 3 · Skipped 7")
        print("Bundle branding, localization, formatting and stable cache checks passed")
    }
}
