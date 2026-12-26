import SwiftUI

/// A standalone preview host: normal macOS app lifecycle, no command-line arguments.
/// Built only in the temporary preview copy, never in the production target's sources.
@main
struct WaitingPreviewApp: App {
    @StateObject private var model = SearchModel()
    @State private var stage = 1

    var body: some Scene {
        Window(AppIdentity.displayName, id: "main") {
            VStack(spacing: 0) {
                HStack {
                    Text("表示プレビュー（テストデータ）").font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Picker("表示する状態", selection: $stage) {
                        Text("取得中").tag(0)
                        Text("再試行中").tag(1)
                        Text("スキップ後").tag(2)
                    }.pickerStyle(.segmented).frame(width: 300).accessibilityIdentifier("previewStage")
                }.padding(.horizontal, 16).padding(.vertical, 10)
                Divider()
                ContentView(model: model)
            }
            .frame(minWidth: 1080, minHeight: 760)
            .onAppear { model.showWaitingPreview(stage) }
            .onChange(of: stage) { _, value in model.showWaitingPreview(value) }
        }
        .defaultSize(width: 1180, height: 800)
        .windowStyle(.hiddenTitleBar)
    }
}
