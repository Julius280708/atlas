// Inspection without disturbing the user: navigate ATLAS (inspection mode) and capture its window by ID.
//   inspect nav <command>          e.g. notebook/note/1
//   inspect shot <out.png>         captures the ATLAS window even when it is behind other windows
import AppKit
import CoreGraphics
let a = CommandLine.arguments
if a[1] == "nav" {
    DistributedNotificationCenter.default().postNotificationName(Notification.Name("local.atlas.inspect.navigate"), object: a[2], userInfo: nil, deliverImmediately: true)
    RunLoop.current.run(until: Date().addingTimeInterval(0.3))
    exit(0)
}
let list = CGWindowListCopyWindowInfo([.optionAll], kCGNullWindowID) as! [[String: Any]]
// the main window is the titled, on-screen layer-0 window (helper windows from WebKit have no title)
// only the inspection instance (its pid in ATLAS_INSPECT_PID) — never another ATLAS the user is working in
let onlyPid = ProcessInfo.processInfo.environment["ATLAS_INSPECT_PID"].flatMap { Int($0) }
guard let w = list.first(where: { ($0[kCGWindowOwnerName as String] as? String) == "ATLAS" && ($0[kCGWindowLayer as String] as? Int) == 0
                                  && (onlyPid == nil || ($0[kCGWindowOwnerPID as String] as? Int) == onlyPid)
                                  && !((($0[kCGWindowName as String] as? String) ?? "").isEmpty) }),
      let id = w[kCGWindowNumber as String] as? Int else { print("no window"); exit(1) }
let p = Process()
p.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
p.arguments = ["-x", "-o", "-l", String(id), a[2]]
try! p.run(); p.waitUntilExit()
