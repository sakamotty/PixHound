import AppKit
import SwiftUI

enum MainWindowLayout {
    static let titleBarHeight: CGFloat = 32
    static let defaultSize = NSSize(width: 1260, height: 820)
}

@MainActor
final class WindowFramePersistence {
    static let mainAutosaveName = "ImageCollector.mainWindow"
    private struct Geometry: Codable {
        var frame: NSRect
        var maximized: Bool
        var restoreFrame: NSRect?
    }

    private let preferences: UserDefaults
    private weak var window: NSWindow?
    private var name = mainAutosaveName
    private var observers: [NSObjectProtocol] = []
    private var mouseMonitor: Any?
    private var pendingGeometry: Geometry?
    private var restoreFrame: NSRect?
    private var enteringFullScreen = false
    private var finishedRestoring = false
    private var storageKey: String { name + ".geometry" }

    init(preferences: UserDefaults = .standard) { self.preferences = preferences }

    func attach(to window: NSWindow, name: String? = nil) {
        guard self.window !== window else { return }
        observers.forEach(NotificationCenter.default.removeObserver)
        if let mouseMonitor { NSEvent.removeMonitor(mouseMonitor) }
        observers = []
        self.window = window
        self.name = name ?? Self.mainAutosaveName
        finishedRestoring = false
        enteringFullScreen = false
        // AppKit's descriptor also replays tiling state, which can override a resized frame.
        // Keep our own rectangle and let SwiftUI finish showing the window before the final restore.
        window.setFrameAutosaveName("")
        pendingGeometry = loadGeometry()
        restoreFrame = pendingGeometry?.restoreFrame
        applyPendingGeometry()
        observe(NSWindow.didBecomeKeyNotification, object: window) { $0.finishRestoring() }
        for event in [NSWindow.didMoveNotification, NSWindow.didResizeNotification, NSWindow.didEndLiveResizeNotification] {
            observe(event, object: window) { $0.save() }
        }
        observe(NSWindow.willCloseNotification, object: window) { $0.save() }
        observe(NSApplication.willTerminateNotification, object: NSApp) { $0.save() }
        observe(NSWindow.willEnterFullScreenNotification, object: window) { $0.save(); $0.enteringFullScreen = true }
        observe(NSWindow.didExitFullScreenNotification, object: window) { $0.enteringFullScreen = false; $0.save() }
        if window.isVisible { finishRestoring() }
        mouseMonitor = NSEvent.addLocalMonitorForEvents(matching: .leftMouseDown) { [weak self, weak window] event in
            let handled = MainActor.assumeIsolated {
                guard let self, let window, event.window === window, event.clickCount == 2,
                      window.attachedSheet == nil, !window.styleMask.contains(.fullScreen),
                      event.locationInWindow.y >= window.frame.height - MainWindowLayout.titleBarHeight else { return false }
                let controlsEnd = [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton]
                    .compactMap { window.standardWindowButton($0) }.map { $0.convert($0.bounds, to: nil).maxX }.max() ?? 80
                guard event.locationInWindow.x > controlsEnd + 8 else { return false }
                self.toggleMaximize()
                return true
            }
            return handled ? nil : event
        }
    }

    private func observe(_ event: Notification.Name, object: AnyObject?, action: @escaping @MainActor (WindowFramePersistence) -> Void) {
        observers.append(NotificationCenter.default.addObserver(forName: event, object: object, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { if let self { action(self) } }
        })
    }

    private func finishRestoring() {
        guard !finishedRestoring else { return }
        finishedRestoring = true
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            self.applyPendingGeometry()
            self.pendingGeometry = nil
            self.save()
        }
    }

    private func applyPendingGeometry() {
        guard let window, let geometry = pendingGeometry, let screen = screen(for: geometry.frame) else { return }
        let frame = geometry.maximized ? screen.visibleFrame : constrained(geometry.frame, to: screen.visibleFrame)
        window.setFrame(frame, display: window.isVisible)
    }

    private func save() {
        guard pendingGeometry == nil, let window, !enteringFullScreen, !window.styleMask.contains(.fullScreen),
              Self.valid(window.frame), let screen = window.screen else { return }
        let geometry = Geometry(frame: window.frame, maximized: Self.matches(window.frame, screen.visibleFrame), restoreFrame: restoreFrame)
        if let data = try? JSONEncoder().encode(geometry) { preferences.set(data, forKey: storageKey) }
    }

    private func toggleMaximize() {
        guard let window, let screen = window.screen, !window.styleMask.contains(.fullScreen) else { return }
        let visible = screen.visibleFrame
        let target: NSRect
        if Self.matches(window.frame, visible) {
            let fallback = NSRect(x: visible.midX - MainWindowLayout.defaultSize.width / 2,
                                  y: visible.midY - MainWindowLayout.defaultSize.height / 2,
                                  width: MainWindowLayout.defaultSize.width, height: MainWindowLayout.defaultSize.height)
            target = constrained(restoreFrame ?? fallback, to: visible)
        } else {
            restoreFrame = window.frame
            target = visible
        }
        window.setFrame(target, display: true)
        save()
    }

    private func loadGeometry() -> Geometry? {
        if let data = preferences.data(forKey: storageKey),
           var geometry = try? JSONDecoder().decode(Geometry.self, from: data), Self.valid(geometry.frame) {
            if let frame = geometry.restoreFrame, !Self.valid(frame) { geometry.restoreFrame = nil }
            return geometry
        }
        // Migrate our original autosave entry's eight coordinates without replaying its trailing tiling metadata.
        guard let legacy = preferences.string(forKey: "NSWindow Frame " + name) else { return nil }
        let numbers = legacy.split(whereSeparator: { $0.isWhitespace }).prefix(8).compactMap { Double($0) }
        guard numbers.count == 8 else { return nil }
        let frame = NSRect(x: numbers[0], y: numbers[1], width: numbers[2], height: numbers[3])
        let screen = NSRect(x: numbers[4], y: numbers[5], width: numbers[6], height: numbers[7])
        guard Self.valid(frame), Self.valid(screen) else { return nil }
        return Geometry(frame: frame, maximized: Self.matches(frame, screen), restoreFrame: nil)
    }

    private func screen(for frame: NSRect) -> NSScreen? {
        let best = NSScreen.screens.max { a, b in
            let lhs = frame.intersection(a.visibleFrame), rhs = frame.intersection(b.visibleFrame)
            return (lhs.isNull ? 0 : lhs.width * lhs.height) < (rhs.isNull ? 0 : rhs.width * rhs.height)
        }
        if let best, frame.intersects(best.visibleFrame) { return best }
        return window?.screen ?? NSScreen.main
    }

    private func constrained(_ frame: NSRect, to visible: NSRect) -> NSRect {
        let width = min(frame.width, visible.width), height = min(frame.height, visible.height)
        return NSRect(x: min(max(frame.minX, visible.minX), visible.maxX - width),
                      y: min(max(frame.minY, visible.minY), visible.maxY - height), width: width, height: height)
    }

    private static func valid(_ frame: NSRect) -> Bool {
        [frame.origin.x, frame.origin.y, frame.width, frame.height].allSatisfy { $0.isFinite } && frame.width > 0 && frame.height > 0
    }

    private static func matches(_ a: NSRect, _ b: NSRect) -> Bool {
        abs(a.minX - b.minX) < 2 && abs(a.minY - b.minY) < 2 && abs(a.width - b.width) < 2 && abs(a.height - b.height) < 2
    }

    deinit {
        observers.forEach(NotificationCenter.default.removeObserver)
        if let mouseMonitor { NSEvent.removeMonitor(mouseMonitor) }
    }
}

struct MainWindowFrameReader: NSViewRepresentable {
    func makeNSView(context: Context) -> FrameView { FrameView() }
    func updateNSView(_ view: FrameView, context: Context) { view.attachWhenReady() }

    final class FrameView: NSView {
        private let persistence = WindowFramePersistence()
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            attachWhenReady()
        }
        func attachWhenReady() {
            guard let window else { return }
            DispatchQueue.main.async { [weak self, weak window] in
                guard let self, let window, self.window === window else { return }
                self.persistence.attach(to: window)
            }
        }
    }
}
