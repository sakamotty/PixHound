import SwiftUI

final class AppDelegate: NSObject, NSApplicationDelegate {
    weak var model: SearchModel?
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        MainActor.assumeIsolated { model?.requestQuit() ?? .terminateNow }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

@main
struct ImageCollectorApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = SearchModel()

    var body: some Scene {
        Window(AppIdentity.displayName, id: "main") {
            ContentView(model: model)
                .frame(minWidth: 1020, minHeight: 690)
                .background(MainWindowFrameReader().frame(width: 0, height: 0).allowsHitTesting(false))
                .onAppear { delegate.model = model }
        }
        .defaultSize(width: MainWindowLayout.defaultSize.width, height: MainWindowLayout.defaultSize.height)
        .windowStyle(.hiddenTitleBar)
        .commands {
            CommandGroup(replacing: .appInfo) {
                Button(L10n.format("menu.about", AppIdentity.displayName)) { showAboutPanel() }
                Button(L10n.string("menu.sponsor")) {
                    if let url = URL(string: "https://github.com/sponsors/sakamotty") {
                        NSWorkspace.shared.open(url)
                    }
                }
            }
            CommandGroup(replacing: .newItem) {}
            CommandGroup(replacing: .appSettings) {
                Button(L10n.string("menu.settings")) { model.showSettings = true }.keyboardShortcut(",").disabled(model.pendingSearch != nil)
            }
            CommandMenu(L10n.string("menu.search")) {
                Button(L10n.string("action.start")) { model.start() }.keyboardShortcut("r").disabled(!model.canStart)
                Button(L10n.string("action.stop_search")) { model.stop() }.keyboardShortcut(".").disabled(!model.running)
                Divider()
                Button(L10n.string("action.open_destination")) { model.openOutput() }.keyboardShortcut("o", modifiers: [.command, .shift])
            }
        }
    }

    private func showAboutPanel() {
        let paragraph = NSMutableParagraphStyle()
        paragraph.alignment = .center
        let credits = NSAttributedString(string: L10n.string("app.tagline"), attributes: [
            .font: NSFont.systemFont(ofSize: NSFont.smallSystemFontSize),
            .foregroundColor: NSColor.secondaryLabelColor,
            .paragraphStyle: paragraph,
        ])
        NSApp.orderFrontStandardAboutPanel(options: [.credits: credits])
        NSApp.activate(ignoringOtherApps: true)
    }
}
