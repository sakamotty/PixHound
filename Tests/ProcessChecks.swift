import Foundation

@main
struct ProcessChecks {
    @MainActor
    static func main() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let script = directory.appendingPathComponent("fixture.sh")
        let body = """
        printf '%s\\n' "$1"
        printf 'stderr-fixture\\n' >&2
        IFS= read -r -t 10 task_answer || exit 3
        printf '%s\\n' "$task_answer"
        for ((task_index=0; task_index<200; task_index++)); do printf 'drain-%s\\n' "$task_index"; done
        exit 7
        """
        try body.write(to: script, atomically: true, encoding: .utf8)
        let task = EngineProcess()
        let literal = "写真 $() `literal`"
        var lines: [String] = []
        let code: Int32 = try await withCheckedThrowingContinuation { continuation in
            do {
                try task.start(script: script, arguments: [literal], onLine: { line in
                    lines.append(line)
                    if line == literal { try? task.answer(id: "request-一", action: "exclude") }
                }, onExit: { status in continuation.resume(returning: status) })
            } catch { continuation.resume(throwing: error) }
        }
        assert(code == 7)
        assert(lines.contains(literal))
        assert(lines.contains("stderr-fixture"))
        assert(lines.filter { $0.hasPrefix("drain-") }.count == 200)
        let answer = lines.first { $0.hasPrefix("{") }!
        let json = try JSONSerialization.jsonObject(with: Data(answer.utf8)) as! [String: String]
        assert(json == ["id": "request-一", "action": "exclude"])

        // An interrupt reaches only the engine; a helper it started (like Chrome) is left for the engine to close.
        let group = directory.appendingPathComponent("group.sh")
        try """
        /usr/bin/python3 -c 'import signal, sys, time
        def caught(*_):
            print("helper-interrupted", flush=True); sys.exit(0)
        signal.signal(signal.SIGINT, caught)
        print("helper-ready", flush=True)
        time.sleep(3)
        print("helper-finished", flush=True)' &
        trap 'printf "engine-interrupted\\n"; wait; exit 5' INT
        sleep 0.5
        printf 'engine-ready\\n'
        while true; do sleep 0.1; done
        """.write(to: group, atomically: true, encoding: .utf8)
        let engine = EngineProcess()
        var groupLines: [String] = []
        let groupCode: Int32 = try await withCheckedThrowingContinuation { continuation in
            do {
                try engine.start(script: group, arguments: [], onLine: { line in
                    groupLines.append(line)
                    if line == "engine-ready" { engine.interrupt() }
                }, onExit: { status in continuation.resume(returning: status) })
            } catch { continuation.resume(throwing: error) }
        }
        assert(groupCode == 5, "\(groupCode) \(groupLines)")
        assert(groupLines.contains("engine-interrupted"))
        assert(!groupLines.contains("helper-interrupted") && groupLines.contains("helper-finished"), "\(groupLines)")

        // An engine that ignores the interrupt is ended with everything it started.
        let stuck = directory.appendingPathComponent("stuck.sh")
        try """
        trap '' INT TERM
        /bin/sleep 60 &
        printf 'stuck-ready\\n'
        while true; do sleep 0.1; done
        """.write(to: stuck, atomically: true, encoding: .utf8)
        let hung = EngineProcess()
        let started = Date()
        let hungCode: Int32 = try await withCheckedThrowingContinuation { continuation in
            do {
                try hung.start(script: stuck, arguments: [], onLine: { line in
                    if line == "stuck-ready" { hung.interrupt(); hung.forceStop(grace: 0.5) }
                }, onExit: { status in continuation.resume(returning: status) })
            } catch { continuation.resume(throwing: error) }
        }
        assert(hungCode != 0 && hung.hasFinished && Date().timeIntervalSince(started) < 10)

        // The launcher exits first while the engine it started still holds the output open:
        // a forced stop must still end it instead of leaving the app waiting.
        let orphan = directory.appendingPathComponent("orphan.sh")
        try """
        /bin/bash -c 'trap "" INT TERM; while true; do sleep 0.1; done' &
        printf 'orphan-ready\\n'
        exit 0
        """.write(to: orphan, atomically: true, encoding: .utf8)
        let left = EngineProcess()
        let orphanStarted = Date()
        let orphanCode: Int32 = try await withCheckedThrowingContinuation { continuation in
            do {
                try left.start(script: orphan, arguments: [], onLine: { line in
                    guard line == "orphan-ready" else { return }
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
                        assert(!left.isRunning && !left.hasFinished)
                        left.forceStop(grace: 0.5)
                    }
                }, onExit: { status in continuation.resume(returning: status) })
            } catch { continuation.resume(throwing: error) }
        }
        assert(orphanCode == 0 && left.hasFinished && Date().timeIntervalSince(orphanStarted) < 10)
        print("Swift process transport, pipe draining, interrupt and forced stop checks passed")
    }
}
