import Foundation
import CoreGraphics

// Observe only window-owner PIDs and visibility. Never record titles or screen contents.
let folder = URL(fileURLWithPath: CommandLine.arguments[1])
let pidFile = folder.appendingPathComponent("pid")
let beginFile = folder.appendingPathComponent("begin")
let doneFile = folder.appendingPathComponent("done")
let reportFile = folder.appendingPathComponent("report.json")
try "ready".write(to: folder.appendingPathComponent("ready"), atomically: true, encoding: .utf8)
let deadline = ProcessInfo.processInfo.systemUptime + 30
var base: TimeInterval?
var samples: [(time: TimeInterval, owners: Set<Int>)] = []
var unavailable = false
while ProcessInfo.processInfo.systemUptime < deadline {
    if FileManager.default.fileExists(atPath: beginFile.path) {
        if base == nil { base = ProcessInfo.processInfo.systemUptime }
        if let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] {
            var owners = Set<Int>()
            for window in windows {
                guard let pid = window[kCGWindowOwnerPID as String] as? Int,
                      let layer = window[kCGWindowLayer as String] as? Int, layer == 0,
                      let bounds = window[kCGWindowBounds as String] as? [String: Any],
                      (bounds["Width"] as? Double ?? 0) > 10,
                      (bounds["Height"] as? Double ?? 0) > 10 else { continue }
                owners.insert(pid)
            }
            samples.append((ProcessInfo.processInfo.systemUptime - base!, owners))
        } else { unavailable = true }
        if FileManager.default.fileExists(atPath: doneFile.path) { break }
    }
    Thread.sleep(forTimeInterval: 0.01)
}
guard let value = try? String(contentsOf: pidFile, encoding: .utf8), let pid = Int(value) else {
    fatalError("The dedicated browser PID was not provided")
}
let visible = samples.filter { $0.owners.contains(pid) }
let first = visible.first?.time
let last = visible.last?.time
let hiddenAfter = last.flatMap { lastTime in samples.first(where: { $0.time > lastTime && !$0.owners.contains(pid) })?.time }
let gaps = zip(samples.dropFirst(), samples).map { $0.time - $1.time }
var report: [String: Any] = ["pid": pid, "samples": samples.count, "onscreen_samples": visible.count,
    "window_list_unavailable": unavailable, "visible_at_end": samples.last?.owners.contains(pid) ?? false,
    "max_sample_gap_ms": (gaps.max() ?? 0) * 1000]
if let first { report["first_visible_ms"] = first * 1000 }
if let last { report["last_visible_ms"] = last * 1000 }
if let first, let hiddenAfter { report["visible_span_ms"] = (hiddenAfter - first) * 1000 }
let data = try JSONSerialization.data(withJSONObject: report, options: [.sortedKeys, .prettyPrinted])
try data.write(to: reportFile, options: .atomic)
