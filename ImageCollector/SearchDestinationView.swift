import SwiftUI

struct SearchDestinationView: View {
    @ObservedObject var model: SearchModel
    let request: SearchSetup
    @State private var destination: String
    @State private var validationError: String?

    init(model: SearchModel, request: SearchSetup) {
        self.model = model
        self.request = request
        _destination = State(initialValue: request.initialDestination)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Text(L10n.string("destination.search_title")).font(.system(size: 22, weight: .semibold))
            LabeledContent(L10n.string("destination.query"), value: request.configuration.query)
            TextField(L10n.string("destination.search_path"), text: $destination)
                .textFieldStyle(.roundedBorder).accessibilityIdentifier("searchDestination")
                .onSubmit(confirm)
            HStack {
                Button(L10n.string("action.choose"), action: chooseDirectory)
                Button(L10n.string("action.use_default_destination")) { destination = request.initialDestination; validationError = nil }
                Spacer()
            }
            Text(L10n.string("destination.search_help")).font(.caption).foregroundStyle(.secondary)
            if let validationError { Text(validationError).font(.caption).foregroundStyle(.red) }
            HStack {
                Spacer()
                Button(L10n.string("action.cancel")) { model.pendingSearch = nil }.keyboardShortcut(.cancelAction)
                Button(L10n.string("action.start"), action: confirm)
                    .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                    .disabled(destination.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    .accessibilityIdentifier("confirmSearchDestination")
            }
        }.padding(28).frame(width: 600)
    }

    private func confirm() {
        do { try model.confirmSearch(destination: destination) }
        catch { validationError = error.localizedDescription }
    }

    private func chooseDirectory() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false; panel.canChooseDirectories = true
        panel.canCreateDirectories = true; panel.allowsMultipleSelection = false
        panel.message = L10n.string("destination.panel_message")
        panel.prompt = L10n.string("destination.panel_prompt")
        if var url = try? SearchConfiguration.directoryURL(destination) {
            while !FileManager.default.fileExists(atPath: url.path), url.path != "/" { url.deleteLastPathComponent() }
            panel.directoryURL = url
        }
        if panel.runModal() == .OK, let url = panel.url { destination = url.path; validationError = nil }
    }
}
