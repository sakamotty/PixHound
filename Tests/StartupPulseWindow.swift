import AppKit

// Self-authored, borderless positive control. No screen contents or user images are read.
let folder = URL(fileURLWithPath: CommandLine.arguments[1])
let duration = Double(CommandLine.arguments[2])! / 1000
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let window = NSWindow(contentRect: NSRect(x: 120, y: 120, width: 640, height: 480),
                      styleMask: .borderless, backing: .buffered, defer: false)
window.animationBehavior = .none
window.backgroundColor = .systemBlue
try String(ProcessInfo.processInfo.processIdentifier).write(to: folder.appendingPathComponent("pid"), atomically: true, encoding: .utf8)
let start = ProcessInfo.processInfo.systemUptime
window.orderFrontRegardless()
RunLoop.current.run(until: Date(timeIntervalSinceNow: duration))
window.orderOut(nil)
let elapsed = (ProcessInfo.processInfo.systemUptime - start) * 1000
let timing = try JSONSerialization.data(withJSONObject: ["ordered_visible_ms": elapsed])
try timing.write(to: folder.appendingPathComponent("pulse.json"), options: .atomic)
RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.05))
try "done".write(to: folder.appendingPathComponent("done"), atomically: true, encoding: .utf8)
