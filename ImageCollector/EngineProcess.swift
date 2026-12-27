import Foundation

/// Drain both pipes off the main thread. Completion follows all delivered lines.
final class EngineProcess: @unchecked Sendable {
    private let process = Process()
    private let input = Pipe()
    private let output = Pipe()
    private let errors = Pipe()
    private let lock = NSLock()
    private var completed = false
    /// True once the engine and everything holding its output have finished and onExit was delivered.
    var hasFinished: Bool { lock.withLock { completed } }

    func start(script: URL, arguments: [String],
               onLine: @escaping @MainActor @Sendable (String) -> Void,
               onExit: @escaping @MainActor @Sendable (Int32) -> Void) throws {
        process.executableURL = URL(fileURLWithPath: "/bin/bash")
        process.arguments = [script.path] + arguments
        var environment = AppIdentity.engineEnvironment(in: .main, environment: ProcessInfo.processInfo.environment)
        environment["PYTHONUNBUFFERED"] = "1"
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["IMAGE_COLLECTOR_CACHE"] = AppIdentity.cacheURL.path
        // The engine writes its own messages in the language the app's UI uses.
        environment["IMAGE_COLLECTOR_LANGUAGE"] = Bundle.main.preferredLocalizations.first ?? "ja"
        process.environment = environment
        process.standardInput = input
        process.standardOutput = output
        process.standardError = errors
        let group = DispatchGroup()
        // Enter before launching: an immediate process failure must still drain both pipes.
        for _ in 0..<2 { group.enter() }
        process.terminationHandler = { [weak self] task in
            group.notify(queue: .main) {
                self?.lock.withLock { self?.completed = true }
                MainActor.assumeIsolated { onExit(task.terminationStatus) }
            }
        }
        try process.run()
        for pipe in [output, errors] {
            DispatchQueue.global(qos: .userInitiated).async {
                var pending = Data()
                while true {
                    let chunk = pipe.fileHandleForReading.availableData
                    if chunk.isEmpty { break }
                    pending.append(chunk)
                    while let newline = pending.firstIndex(of: 10) {
                        let line = String(decoding: pending[..<newline], as: UTF8.self)
                        pending.removeSubrange(...newline)
                        DispatchQueue.main.async { onLine(line) }
                    }
                }
                if !pending.isEmpty {
                    let line = String(decoding: pending, as: UTF8.self)
                    DispatchQueue.main.async { onLine(line) }
                }
                group.leave()
            }
        }
    }

    func answer(id: String, action: String, extra: [String: Any] = [:]) throws {
        var data = try JSONSerialization.data(withJSONObject: extra.merging(["id": id, "action": action]) { _, fixed in fixed })
        data.append(10)
        try input.fileHandleForWriting.write(contentsOf: data)
    }

    /// Signals only the engine itself. `Process.interrupt()` would signal its whole process group, so Chrome and
    /// the browser driver would exit first and the engine could wait forever while closing them.
    func interrupt() {
        guard process.isRunning else { return }
        kill(process.processIdentifier, SIGINT)
    }

    /// Last resort when the engine does not finish after an interrupt: end its process group,
    /// including the driver. The embedded browser exits when its driver pipe closes (regression tested).
    /// The launcher may already have exited while the engine it
    /// started still holds the output open, so this does not depend on the launcher still running.
    func forceStop(grace: TimeInterval = 3) {
        guard !hasFinished, process.processIdentifier > 0 else { return }
        let group = process.processIdentifier
        killpg(group, SIGTERM)
        DispatchQueue.global().asyncAfter(deadline: .now() + grace) { [weak self] in
            guard let self, !self.hasFinished else { return }
            killpg(group, SIGKILL)
        }
    }

    var isRunning: Bool { process.isRunning }

    func closeInput() { try? input.fileHandleForWriting.close() }

    deinit { closeInput() }
}
