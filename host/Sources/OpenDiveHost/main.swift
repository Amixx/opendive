import AppKit
import Darwin
import Foundation

// MARK: - Benchmark DTOs

struct MetricStats: Sendable, Codable {
    let runs: Int
    let minMs: Double
    let medianMs: Double
    let avgMs: Double
    let maxMs: Double

    static func compute(_ samples: [Double]) -> MetricStats {
        guard !samples.isEmpty else {
            return MetricStats(runs: 0, minMs: 0, medianMs: 0, avgMs: 0, maxMs: 0)
        }
        let sorted = samples.sorted()
        let mid = sorted.count / 2
        let median = sorted.count % 2 == 0
            ? (sorted[mid - 1] + sorted[mid]) / 2.0
            : sorted[mid]
        let avg = sorted.reduce(0, +) / Double(sorted.count)
        return MetricStats(
            runs: sorted.count,
            minMs: round2(sorted.first ?? 0),
            medianMs: round2(median),
            avgMs: round2(avg),
            maxMs: round2(sorted.last ?? 0)
        )
    }

    private static func round2(_ v: Double) -> Double {
        (v * 100.0).rounded() / 100.0
    }
}

struct AXBenchResult: Sendable, Codable {
    let status: String
    let reason: String?
    let frontmostApp: String?
    let avgElements: Double?
    let avgVisitedNodes: Double?
    let latency: MetricStats?
}

struct CaptureBenchResult: Sendable, Codable {
    let status: String
    let reason: String?
    let resolution: String?
    let avgJpegBytes: Int?
    let captureLatency: MetricStats?
    let deltaLatency: MetricStats?
    let encodeLatency: MetricStats?
    let totalLatency: MetricStats?
}

struct OverlayBenchResult: Sendable, Codable {
    let status: String
    let windowCreateMs: Double
    let drawLatency: MetricStats
    let clearLatency: MetricStats
}

struct BenchmarkReport: Sendable, Codable {
    let hostVersion: String
    let macOSVersion: String
    let permissions: PermissionsStatus
    let axSnapshot: AXBenchResult
    let screenCapture: CaptureBenchResult
    let overlay: OverlayBenchResult
}

// MARK: - CLI Helpers

func printUsage() {
    let usage = """
    opendive-host — Native macOS perception, input & overlay host

    Usage:
      opendive-host --serve [--socket /tmp/opendive.sock]
      opendive-host --stdio
      opendive-host --permissions
      opendive-host --bench
      opendive-host --help
    """
    print(usage)
}

func printJSON<T: Encodable>(_ value: T, pretty: Bool = true) {
    let encoder = JSONEncoder()
    encoder.outputFormatting = pretty ? [.prettyPrinted, .sortedKeys] : [.sortedKeys]
    if let data = try? encoder.encode(value), let str = String(data: data, encoding: .utf8) {
        print(str)
    }
}

func runBenchmarks() async -> BenchmarkReport {
    let osVer = ProcessInfo.processInfo.operatingSystemVersionString
    let axPermitted = AccessibilityTree.isTrusted()
    let screenPermitted = ScreenCaptureManager.hasPermission()
    let perms = PermissionsStatus(accessibility: axPermitted, screenRecording: screenPermitted)

    // 1. AX Snapshot Benchmark (5 runs)
    let axResult: AXBenchResult
    if axPermitted {
        let ax = AccessibilityTree()
        var latencies: [Double] = []
        var elemCounts: [Int] = []
        var visitedCounts: [Int] = []
        var appName: String?

        for _ in 0..<5 {
            let snap = ax.snapshot(maxDepth: 12, maxNodes: 500)
            latencies.append(snap.elapsedMs)
            elemCounts.append(snap.elements.count)
            visitedCounts.append(snap.visitedNodes)
            if appName == nil { appName = snap.appName }
        }
        let avgElems = Double(elemCounts.reduce(0, +)) / Double(max(elemCounts.count, 1))
        let avgVisited = Double(visitedCounts.reduce(0, +)) / Double(max(visitedCounts.count, 1))
        axResult = AXBenchResult(
            status: "ok",
            reason: nil,
            frontmostApp: appName,
            avgElements: (avgElems * 100.0).rounded() / 100.0,
            avgVisitedNodes: (avgVisited * 100.0).rounded() / 100.0,
            latency: MetricStats.compute(latencies)
        )
    } else {
        axResult = AXBenchResult(
            status: "skipped",
            reason: "Accessibility permission not granted",
            frontmostApp: nil,
            avgElements: nil,
            avgVisitedNodes: nil,
            latency: nil
        )
    }

    // 2. ScreenCaptureKit + Delta + JPEG Benchmark (5 runs)
    let captureResult: CaptureBenchResult
    if screenPermitted {
        let capturer = ScreenCaptureManager()
        var captureMs: [Double] = []
        var deltaMs: [Double] = []
        var encodeMs: [Double] = []
        var totalMs: [Double] = []
        var jpegSizes: [Int] = []
        var resolution: String?
        var lastError: String?

        for _ in 0..<5 {
            let frame = await capturer.captureFrame(
                quality: 0.72,
                maxWidth: 1280,
                gridCols: 16,
                gridRows: 9,
                includeImage: false
            )
            if let err = frame.error, frame.width == 0 {
                lastError = err
                break
            }
            resolution = "\(frame.width)x\(frame.height) (display \(frame.displayWidth)x\(frame.displayHeight))"
            captureMs.append(frame.captureMs)
            deltaMs.append(frame.deltaMs)
            encodeMs.append(frame.encodeMs)
            totalMs.append(frame.elapsedMs)
            jpegSizes.append(frame.jpegBytes)
        }

        if totalMs.isEmpty {
            captureResult = CaptureBenchResult(
                status: "error",
                reason: lastError ?? "ScreenCaptureKit returned no frames",
                resolution: nil,
                avgJpegBytes: nil,
                captureLatency: nil,
                deltaLatency: nil,
                encodeLatency: nil,
                totalLatency: nil
            )
        } else {
            let avgBytes = jpegSizes.reduce(0, +) / max(jpegSizes.count, 1)
            captureResult = CaptureBenchResult(
                status: "ok",
                reason: nil,
                resolution: resolution,
                avgJpegBytes: avgBytes,
                captureLatency: MetricStats.compute(captureMs),
                deltaLatency: MetricStats.compute(deltaMs),
                encodeLatency: MetricStats.compute(encodeMs),
                totalLatency: MetricStats.compute(totalMs)
            )
        }
    } else {
        captureResult = CaptureBenchResult(
            status: "skipped",
            reason: "Screen Recording permission not granted",
            resolution: nil,
            avgJpegBytes: nil,
            captureLatency: nil,
            deltaLatency: nil,
            encodeLatency: nil,
            totalLatency: nil
        )
    }

    // 3. Overlay Window Creation + Draw + Clear Benchmark (5 runs)
    let overlayResult: OverlayBenchResult = await MainActor.run {
        let overlay = OverlayController()
        let createMs = overlay.ensureWindow()

        let sampleCommands: [OverlayCommand] = [
            OverlayCommand(type: "status_pill", text: "OpenDive Bench", color: "#00E5FF"),
            OverlayCommand(type: "rect", x: 120, y: 120, w: 280, h: 140, color: "#00E5FF"),
            OverlayCommand(type: "circle", x: 260, y: 190, radius: 16, color: "#34C759"),
            OverlayCommand(type: "label", x: 120, y: 92, text: "Target Button", color: "#00E5FF")
        ]

        var drawSamples: [Double] = []
        var clearSamples: [Double] = []

        for _ in 0..<5 {
            let drawAck = overlay.draw(commands: sampleCommands, replace: true)
            drawSamples.append(drawAck.elapsedMs)
            let clearAck = overlay.clear()
            clearSamples.append(clearAck.elapsedMs)
        }

        overlay.close()

        return OverlayBenchResult(
            status: "ok",
            windowCreateMs: createMs,
            drawLatency: MetricStats.compute(drawSamples),
            clearLatency: MetricStats.compute(clearSamples)
        )
    }

    return BenchmarkReport(
        hostVersion: "0.1.0",
        macOSVersion: osVer,
        permissions: perms,
        axSnapshot: axResult,
        screenCapture: captureResult,
        overlay: overlayResult
    )
}

func printMarkdownSummary(_ report: BenchmarkReport) {
    print("")
    print("## OpenDive Host Benchmark Summary")
    print("")
    print("- **macOS**: \(report.macOSVersion)")
    print("- **Accessibility Permission**: \(report.permissions.accessibility ? "granted" : "missing")")
    print("- **Screen Recording Permission**: \(report.permissions.screenRecording ? "granted" : "missing")")
    print("")
    print("| Subsystem | Status | Avg (ms) | Median (ms) | Min / Max (ms) | Notes |")
    print("| :--- | :--- | :---: | :---: | :---: | :--- |")

    if let ax = report.axSnapshot.latency {
        let notes = "app=\(report.axSnapshot.frontmostApp ?? "n/a"), elems=\(report.axSnapshot.avgElements ?? 0), visited=\(report.axSnapshot.avgVisitedNodes ?? 0)"
        print("| AX Snapshot (5 runs) | \(report.axSnapshot.status) | \(ax.avgMs) | \(ax.medianMs) | \(ax.minMs) / \(ax.maxMs) | \(notes) |")
    } else {
        print("| AX Snapshot (5 runs) | \(report.axSnapshot.status) | - | - | - | \(report.axSnapshot.reason ?? "") |")
    }

    if let cap = report.screenCapture.totalLatency,
       let rawCap = report.screenCapture.captureLatency,
       let delta = report.screenCapture.deltaLatency,
       let enc = report.screenCapture.encodeLatency {
        let notes = "\(report.screenCapture.resolution ?? ""), jpeg=\(report.screenCapture.avgJpegBytes ?? 0)B (cap=\(rawCap.avgMs)ms, delta=\(delta.avgMs)ms, enc=\(enc.avgMs)ms)"
        print("| ScreenCapture + Delta + JPEG (5 runs) | \(report.screenCapture.status) | \(cap.avgMs) | \(cap.medianMs) | \(cap.minMs) / \(cap.maxMs) | \(notes) |")
    } else {
        print("| ScreenCapture + Delta + JPEG (5 runs) | \(report.screenCapture.status) | - | - | - | \(report.screenCapture.reason ?? "") |")
    }

    let ov = report.overlay
    print("| Overlay Window Create | \(ov.status) | \(ov.windowCreateMs) | \(ov.windowCreateMs) | \(ov.windowCreateMs) / \(ov.windowCreateMs) | borderless click-through NSWindow |")
    print("| Overlay Draw (5 runs) | \(ov.status) | \(ov.drawLatency.avgMs) | \(ov.drawLatency.medianMs) | \(ov.drawLatency.minMs) / \(ov.drawLatency.maxMs) | 4 primitives (pill, rect, circle, label) |")
    print("| Overlay Clear (5 runs) | \(ov.status) | \(ov.clearLatency.avgMs) | \(ov.clearLatency.medianMs) | \(ov.clearLatency.minMs) / \(ov.clearLatency.maxMs) | clear + flush |")
}

// MARK: - Main Entrypoint

let args = Array(CommandLine.arguments.dropFirst())

if args.isEmpty || args.contains("--help") || args.contains("-h") {
    printUsage()
    exit(0)
}

if args.contains("--permissions") {
    let status = PermissionsStatus(
        accessibility: AccessibilityTree.isTrusted(),
        screenRecording: ScreenCaptureManager.hasPermission()
    )
    printJSON(status, pretty: true)
    exit(0)
}

// Initialize AppKit as an accessory process (no Dock icon, no focus steal, allows NSWindow)
let app = NSApplication.shared
app.setActivationPolicy(.accessory)

if args.contains("--bench") {
    Task {
        let report = await runBenchmarks()
        printJSON(report, pretty: true)
        printMarkdownSummary(report)
        fflush(stdout)
        exit(0)
    }
    RunLoop.main.run()
} else if args.contains("--stdio") {
    let dispatcher = HostDispatcher()
    dispatcher.inputController.startOverrideMonitor()
    Task.detached {
        await StdioServer.run(dispatcher: dispatcher)
        exit(0)
    }
    RunLoop.main.run()
} else if args.contains("--serve") {
    var socketPath = "/tmp/opendive.sock"
    if let idx = args.firstIndex(of: "--socket"), idx + 1 < args.count {
        socketPath = args[idx + 1]
    }

    let dispatcher = HostDispatcher()
    dispatcher.inputController.startOverrideMonitor()
    let server = UnixSocketServer(socketPath: socketPath, dispatcher: dispatcher)

    do {
        try server.start()
        let banner = "{\"event\":\"listening\",\"socket\":\"\(socketPath)\"}\n"
        FileHandle.standardError.write(Data(banner.utf8))
    } catch {
        let errMsg = "{\"event\":\"error\",\"message\":\"Failed to start socket server: \(error.localizedDescription)\"}\n"
        FileHandle.standardError.write(Data(errMsg.utf8))
        exit(1)
    }

    signal(SIGINT, SIG_IGN)
    signal(SIGTERM, SIG_IGN)
    let sigIntSrc = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
    sigIntSrc.setEventHandler {
        server.stop()
        exit(0)
    }
    sigIntSrc.resume()

    let sigTermSrc = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
    sigTermSrc.setEventHandler {
        server.stop()
        exit(0)
    }
    sigTermSrc.resume()

    app.run()
} else {
    fputs("Unknown arguments: \(args.joined(separator: " "))\n", stderr)
    printUsage()
    exit(1)
}
