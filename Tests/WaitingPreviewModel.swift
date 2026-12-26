import Foundation

// Only in the temporary preview copy. Fixed event strings come from the adapter's formatter.
extension SearchModel {
    func showWaitingPreview(_ stage: Int) {
        configuration.mode = .general
        configuration.query = "待機表示のプレビュー"
        running = true
        stopping = false
        review = nil
        image = nil
        errorMessage = nil
        progress = [SearchProgress(engine: "duckduckgo", state: "searching", checked: 24, limit: 50, related: 7)]
        activity = nil
        skippedHostNotice = nil
        let language = Bundle.main.preferredLocalizations.first == "en" ? "en" : "ja"
        guard let url = Bundle.main.url(forResource: "waiting-preview-" + language, withExtension: "json", subdirectory: "Engine"),
              let data = try? Data(contentsOf: url),
              let states = try? JSONDecoder().decode([[String]].self, from: data),
              states.indices.contains(stage) else { return }
        for event in states[stage] { receive(event) }
        activity?.startedAt = Date().addingTimeInterval(stage == 1 ? -7 : -3)
    }
}
