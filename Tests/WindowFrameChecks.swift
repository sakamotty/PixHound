import AppKit

@main
struct WindowFrameChecks {
    @MainActor
    static func main() {
        _ = NSApplication.shared
        let name = "ImageCollector.window-test.\(UUID().uuidString)"
        let preferences = UserDefaults(suiteName: name)!
        defer { preferences.removePersistentDomain(forName: name) }
        let screen = NSScreen.main!.visibleFrame
        let target = NSRect(x: screen.minX + 40, y: screen.minY + 40,
                            width: min(1120, screen.width - 80), height: min(720, screen.height - 80))
        let original = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 600, height: 400),
                                styleMask: [.titled, .resizable, .closable], backing: .buffered, defer: false)
        original.isReleasedWhenClosed = false
        let persistence = WindowFramePersistence(preferences: preferences)
        persistence.attach(to: original, name: name)
        original.setFrame(target, display: false)
        assert(preferences.data(forKey: name + ".geometry") != nil)
        original.close()
        original.setFrameAutosaveName("")
        let restored = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 400, height: 300),
                                styleMask: [.titled, .resizable, .closable], backing: .buffered, defer: false)
        restored.isReleasedWhenClosed = false
        let next = WindowFramePersistence(preferences: preferences)
        next.attach(to: restored, name: name)
        assert(abs(restored.frame.minX - target.minX) < 2)
        assert(abs(restored.frame.minY - target.minY) < 2)
        assert(abs(restored.frame.width - target.width) < 2)
        assert(abs(restored.frame.height - target.height) < 2)
        restored.close()
        restored.setFrameAutosaveName("")
        let legacyName = name + ".legacy"
        let legacy = "\(target.minX) \(target.minY) \(target.width) \(target.height) \(screen.minX) \(screen.minY) \(screen.width) \(screen.height) {\"tilingState\":{\"tilingPosition\":9}}"
        preferences.set(legacy, forKey: "NSWindow Frame " + legacyName)
        let migrated = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 400, height: 300),
                                styleMask: [.titled, .resizable, .closable], backing: .buffered, defer: false)
        migrated.isReleasedWhenClosed = false
        let migration = WindowFramePersistence(preferences: preferences)
        migration.attach(to: migrated, name: legacyName)
        assert(abs(migrated.frame.width - target.width) < 2)
        assert(abs(migrated.frame.height - target.height) < 2)
        assert(migrated.frameAutosaveName.isEmpty)
        migrated.close()
        print("Native window persistence and legacy tiling migration checks passed")
    }
}
