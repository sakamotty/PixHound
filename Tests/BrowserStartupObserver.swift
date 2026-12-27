import Foundation
import CoreGraphics
import AppKit

// Observe only window-owner PIDs and visibility. Never record titles or screen contents.
let folder = URL(fileURLWithPath: CommandLine.arguments[1])
let pidFile = folder.appendingPathComponent("pid")
let beginFile = folder.appendingPathComponent("begin")
let doneFile = folder.appendingPathComponent("done")
let reportFile = folder.appendingPathComponent("report.json")
let deadline = ProcessInfo.processInfo.systemUptime + 30
var base: TimeInterval?
var samples: [(time: TimeInterval, owners: Set<Int>)] = []
var allSamples: [(time: TimeInterval, owners: Set<Int>)] = []
var frontmost: [Int] = []
let initialFrontmost = NSWorkspace.shared.frontmostApplication?.processIdentifier
var unavailable = false
try "ready".write(to: folder.appendingPathComponent("ready"), atomically: true, encoding: .utf8)
while ProcessInfo.processInfo.systemUptime < deadline {
    if FileManager.default.fileExists(atPath: beginFile.path) {
        if base == nil { base = ProcessInfo.processInfo.systemUptime }
        if let windows = CGWindowListCopyWindowInfo([.excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] {
            var owners = Set<Int>()
            var allOwners = Set<Int>()
            for window in windows {
                guard let pid = window[kCGWindowOwnerPID as String] as? Int,
                      let layer = window[kCGWindowLayer as String] as? Int, layer == 0,
                      let bounds = window[kCGWindowBounds as String] as? [String: Any],
                      (bounds["Width"] as? Double ?? 0) > 10,
                      (bounds["Height"] as? Double ?? 0) > 10 else { continue }
                allOwners.insert(pid)
                if (window[kCGWindowIsOnscreen as String] as? Bool) == true { owners.insert(pid) }
            }
            let time = ProcessInfo.processInfo.systemUptime - base!
            samples.append((time, owners))
            allSamples.append((time, allOwners))
        } else { unavailable = true }
        if let app = NSWorkspace.shared.frontmostApplication { frontmost.append(Int(app.processIdentifier)) }
        if FileManager.default.fileExists(atPath: doneFile.path) { break }
    }
    RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.001))
}
guard let value = try? String(contentsOf: pidFile, encoding: .utf8), let pid = Int(value) else {
    fatalError("The dedicated browser PID was not provided")
}
let visible = samples.filter { $0.owners.contains(pid) }
let first = visible.first?.time
let last = visible.last?.time
let hiddenAfter = last.flatMap { lastTime in samples.first(where: { $0.time > lastTime && !$0.owners.contains(pid) })?.time }
let gaps = zip(samples.dropFirst(), samples).map { $0.time - $1.time }
let sortedGaps = gaps.sorted()
func percentile(_ value: Double) -> Double {
    sortedGaps.isEmpty ? 0 : sortedGaps[min(sortedGaps.count - 1, Int(Double(sortedGaps.count - 1) * value))] * 1000
}
var report: [String: Any] = ["pid": pid, "samples": samples.count, "onscreen_samples": visible.count,
    "window_list_unavailable": unavailable, "visible_at_end": samples.last?.owners.contains(pid) ?? false,
    "max_sample_gap_ms": (gaps.max() ?? 0) * 1000,
    "p50_sample_gap_ms": percentile(0.5), "p95_sample_gap_ms": percentile(0.95),
    "browser_became_frontmost": frontmost.contains(pid),
    "original_focus_at_end": NSWorkspace.shared.frontmostApplication?.processIdentifier == initialFrontmost]
if let first { report["first_visible_ms"] = first * 1000 }
if let last { report["last_visible_ms"] = last * 1000 }
if let first, let hiddenAfter { report["visible_span_ms"] = (hiddenAfter - first) * 1000 }
if let index = allSamples.firstIndex(where: { $0.owners.contains(pid) }) {
    report["first_window_ms"] = allSamples[index].time * 1000
    if index > 0 { report["window_appearance_sample_gap_ms"] = (allSamples[index].time - allSamples[index - 1].time) * 1000 }
}
let data = try JSONSerialization.data(withJSONObject: report, options: [.sortedKeys, .prettyPrinted])
try data.write(to: reportFile, options: .atomic)
