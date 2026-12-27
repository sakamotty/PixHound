import AppKit
import SwiftUI

struct SettingsView: View {
    @ObservedObject var model: SearchModel
    @Environment(\.dismiss) private var dismiss
    @State private var exclusionCount = 0
    @State private var confirmClearExclusions = false
    @State private var historyLimit = SearchModel.defaultHistoryLimit
    @FocusState private var historyLimitFocused: Bool

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 5) {
                    Text(L10n.string("settings.title")).font(.system(size: 22, weight: .semibold))
                    Text(L10n.string("settings.subtitle")).font(.system(size: 12)).foregroundStyle(.secondary)
                }
                Spacer()
                Button(L10n.string("action.done")) { applyHistoryLimit(); dismiss() }.keyboardShortcut(.defaultAction)
            }.padding(24)
            Divider()
            Form {
                Section(L10n.string("settings.filters")) {
                    Picker(L10n.string("search.mode"), selection: $model.configuration.mode) {
                        ForEach(SearchMode.allCases) { Text($0.title).tag($0) }
                    }
                    Text(model.configuration.mode.detail).font(.caption).foregroundStyle(.secondary)
                    LabeledContent(L10n.string("search.engine"), value: L10n.string("engine.duckduckgo"))
                    Picker(L10n.string("settings.ddg_safesearch"), selection: $model.configuration.safeSearch) {
                        Text(L10n.string("safesearch.off")).tag("off")
                        Text(L10n.string("safesearch.moderate")).tag("moderate")
                        Text(L10n.string("safesearch.strict")).tag("strict")
                    }
                    Text(L10n.string("settings.ddg_access_help"))
                        .font(.caption).foregroundStyle(.secondary)
                    numberField(L10n.string("settings.minimum_size"), value: $model.configuration.minimumSize, identifier: "minimumSizeField")
                    numberField(L10n.string("settings.count"), value: $model.configuration.count, identifier: "saveCountField")
                    Text(L10n.string("settings.count_help")).font(.caption).foregroundStyle(.secondary)
                }
                Section(L10n.string("settings.discovery")) {
                    numberField(L10n.string("settings.candidates"), value: $model.configuration.maximumCandidates, identifier: "maximumCandidatesField")
                    numberField(L10n.string("settings.page_images"), value: $model.configuration.pageImages, identifier: "pageImagesField")
                    numberField(L10n.string("settings.sibling_pages"), value: $model.configuration.siblingPages, identifier: "siblingPagesField")
                    numberField(L10n.string("settings.related_pages"), value: $model.configuration.relatedPages, identifier: "relatedPagesField")
                    Text(L10n.string("settings.discovery_help"))
                        .font(.caption).foregroundStyle(.secondary)
                }
                Section(L10n.string("settings.destination")) {
                    TextField(L10n.string("settings.parent_directory"), text: $model.configuration.parentDirectory).accessibilityIdentifier("parentDirectoryField")
                    HStack {
                        Text(L10n.string("settings.destination_default")).font(.caption).foregroundStyle(.secondary)
                        Spacer()
                        Button(L10n.string("action.choose"), action: model.chooseParentDirectory)
                        Button(L10n.string("action.reset_parent")) { model.configuration.parentDirectory = SearchConfiguration.defaultParentDirectory }
                    }
                    Text(L10n.string("settings.destination_help"))
                        .font(.caption).foregroundStyle(.secondary)
                    Toggle(L10n.string("settings.preview"), isOn: $model.configuration.openPreview).accessibilityIdentifier("openSavedPreview")
                }
                Section(L10n.string("settings.history")) {
                    Toggle(L10n.string("settings.history_enabled"), isOn: $model.remembersSearches).accessibilityIdentifier("rememberSearches")
                    LabeledContent(L10n.string("settings.history_limit")) {
                        TextField(L10n.string("settings.history_limit"), value: $historyLimit, format: .number.grouping(.never))
                            .multilineTextAlignment(.trailing).frame(width: 90).labelsHidden()
                            .accessibilityIdentifier("historyLimitField")
                            .focused($historyLimitFocused)
                            .onSubmit { applyHistoryLimit() }
                    }
                    Text(L10n.string("settings.history_limit_help")).font(.caption).foregroundStyle(.secondary)
                    HStack {
                        Text(L10n.format("settings.history_help", model.historyLimit)).font(.caption).foregroundStyle(.secondary)
                        Spacer()
                        Button(L10n.string("history.clear"), action: model.clearSearchHistory).disabled(model.recentSearches.isEmpty)
                    }
                }
                Section(L10n.string("settings.exclusions")) {
                    HStack {
                        Text(L10n.format("settings.exclusions_count", exclusionCount)).accessibilityIdentifier("exclusionCount")
                        Spacer()
                        Button(L10n.string("settings.clear_exclusions")) { confirmClearExclusions = true }
                            .disabled(exclusionCount == 0).accessibilityIdentifier("clearExclusions")
                    }
                    Text(L10n.string("settings.exclusions_help")).font(.caption).foregroundStyle(.secondary)
                }
                Section(L10n.string("settings.runtime")) {
                    LabeledContent(L10n.string(model.windowlessBrowserEnabled ? "runtime.windowless" : "runtime.chrome"),
                                   value: model.browserInstalled ? L10n.string("runtime.installed") : L10n.string("runtime.missing"))
                    LabeledContent(L10n.string("runtime.python"), value: model.embeddedPythonVersion.map { L10n.format("runtime.python_embedded", $0) }
                                   ?? L10n.string("runtime.missing"))
                    Text(L10n.string("settings.python_help"))
                        .font(.caption).foregroundStyle(.secondary)
                    if let licenses = model.licensesURL {
                        Button(L10n.string("action.show_licenses")) { NSWorkspace.shared.open(licenses) }
                    }
                    Text(L10n.format("settings.cache_path", model.cacheURL.path)).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                }
            }.formStyle(.grouped).disabled(model.running)
            if model.running { Text(L10n.string("settings.locked")).font(.caption).foregroundStyle(.secondary).padding(12) }
        }
        .frame(width: 650, height: 760)
        .onAppear {
            exclusionCount = SearchModel.exclusionRecordCount(in: model.cacheURL)
            historyLimit = model.historyLimit
        }
        .onChange(of: historyLimitFocused) { focused in
            if !focused { applyHistoryLimit() }
        }
        .onDisappear { applyHistoryLimit() }
        .confirmationDialog(L10n.string("settings.clear_exclusions_confirm"), isPresented: $confirmClearExclusions) {
            Button(L10n.string("settings.clear_exclusions"), role: .destructive) {
                do { try SearchModel.clearExclusionRecords(in: model.cacheURL) }
                catch { model.errorMessage = error.localizedDescription }
                exclusionCount = SearchModel.exclusionRecordCount(in: model.cacheURL)
            }
        } message: { Text(L10n.string("settings.clear_exclusions_message")) }
    }

    private func applyHistoryLimit() {
        model.setHistoryLimit(historyLimit)
        historyLimit = model.historyLimit
    }

    private func numberField(_ title: String, value: Binding<Int>, identifier: String) -> some View {
        LabeledContent(title) {
            TextField(title, value: value, format: .number.grouping(.never))
                .multilineTextAlignment(.trailing).frame(width: 90).labelsHidden().accessibilityIdentifier(identifier)
        }
    }
}
