// The 2.7 updater opens a signed .app beside itself. Hand off to the
// verified installation without running the desktop backend in this folder.
import AppKit

let resources = Bundle.main.resourceURL!.appendingPathComponent("app")
#if DESK_TEST
let home = Bundle.main.bundleURL.deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent().path
#else
let home = NSHomeDirectory()
#endif

// The two apps share an identifier. Let this process exit before calling
// Launch Services so it cannot redirect the request back to this launcher.
let handoff = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
import releases
label = releases.latest(releases.DIST)
if not label or releases.version_key(label) < releases.version_key(releases.VERSION):
    sys.exit(1)
parent = int(sys.argv[2])
print('1', flush=True)
deadline = time.monotonic() + 30
while os.getppid() == parent:
    if time.monotonic() >= deadline:
        sys.exit(1)
    time.sleep(0.08)
releases.launch(releases.verified(releases.DIST, label))
"""

let task = Process()
let ready = Pipe()
task.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
task.arguments = ["-IB", "-c", handoff, resources.path, String(getpid())]
task.environment = ["HOME":home, "PATH":"/usr/bin:/bin", "LANG":"en_US.UTF-8"]
task.currentDirectoryURL = URL(fileURLWithPath: home)
task.standardInput = FileHandle.nullDevice
task.standardOutput = ready
task.standardError = FileHandle.nullDevice
do {
    try task.run()
    if ready.fileHandleForReading.readData(ofLength: 1) == Data("1".utf8) {
        exit(0)
    }
} catch {}
#if !DESK_TEST
let alert = NSAlert()
alert.messageText = "无法验证已安装的 Trio"
alert.informativeText = "请检查 ~/Applications/同桌 中的应用和构建记录。原有讨论和设置已保留。"
alert.runModal()
#endif
exit(1)
