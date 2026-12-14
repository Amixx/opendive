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
    let captureSource: String?
    let resolution: String?
    let avgJpegBytes: Int?
    let streamWarmupMs: Double?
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
    let screenCaptureCold: CaptureBenchResult
    let screenCaptureStream: CaptureBenchResult
    let overlay: OverlayBenchResult
    let voice: VoiceStatus
}

// MARK: - CLI Helpers

func printUsage() {
    let usage = """
    opendive-host — Native macOS perception, input & overlay host

    Usage:
      opendive-host --serve [--socket /tmp/opendive.sock]
      opendive-host --stdio
      opendive-host --permissions
      opendive-host --request-voice-permissions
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
    let micPermitted = VoiceEngine.hasMicrophonePermission()
    let speechPermitted = VoiceEngine.hasSpeechPermission()
    let perms = PermissionsStatus(
        accessibility: axPermitted,
        screenRecording: screenPermitted,
        microphone: micPermitted,
        speechRecognition: speechPermitted
    )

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

    // 2. ScreenCaptureKit Cold One-Shot vs SCStream Rolling Ring Buffer Benchmark
    let coldCaptureResult: CaptureBenchResult
    let streamCaptureResult: CaptureBenchResult
    if screenPermitted {
        let capturer = ScreenCaptureManager()

        // 2a. Cold One-Shot SCScreenshotManager (3 runs)
        var coldCapMs: [Double] = []
        var coldDeltaMs: [Double] = []
        var coldEncodeMs: [Double] = []
        var coldTotalMs: [Double] = []
        var coldJpegSizes: [Int] = []
        var coldResolution: String?
        var coldError: String?

        for _ in 0..<3 {
            let frame = await capturer.captureFrame(
                quality: 0.72,
                maxWidth: 1280,
                gridCols: 16,
                gridRows: 9,
                includeImage: false,
                forceOneShot: true
            )
            if let err = frame.error, frame.width == 0 {
                coldError = err
                break
            }
            coldResolution = "\(frame.width)x\(frame.height) (display \(frame.displayWidth)x\(frame.displayHeight))"
            coldCapMs.append(frame.captureMs)
            coldDeltaMs.append(frame.deltaMs)
            coldEncodeMs.append(frame.encodeMs)
            coldTotalMs.append(frame.elapsedMs)
            coldJpegSizes.append(frame.jpegBytes)
        }

        if coldTotalMs.isEmpty {
            coldCaptureResult = CaptureBenchResult(
                status: "error",
                reason: coldError ?? "ScreenCaptureKit one-shot returned no frames",
                captureSource: "sc_screenshot",
                resolution: nil,
                avgJpegBytes: nil,
                streamWarmupMs: nil,
                captureLatency: nil,
                deltaLatency: nil,
                encodeLatency: nil,
                totalLatency: nil
            )
        } else {
            let avgBytes = coldJpegSizes.reduce(0, +) / max(coldJpegSizes.count, 1)
            coldCaptureResult = CaptureBenchResult(
                status: "ok",
                reason: nil,
                captureSource: "sc_screenshot",
                resolution: coldResolution,
                avgJpegBytes: avgBytes,
                streamWarmupMs: nil,
                captureLatency: MetricStats.compute(coldCapMs),
                deltaLatency: MetricStats.compute(coldDeltaMs),
                encodeLatency: MetricStats.compute(coldEncodeMs),
                totalLatency: MetricStats.compute(coldTotalMs)
            )
        }

        // 2b. Persistent SCStream Ring Buffer (warm up ~300 ms, then 5 steady-state runs)
        await capturer.resetBuffer()
        let warmupStart = DispatchTime.now().uptimeNanoseconds
        let started = await capturer.startStream(maxWidth: 1280, fps: 15)
        if started {
            _ = await capturer.waitForWarmStream(timeoutMs: 500)
            // Ensure at least ~300 ms total warmup so stream is in steady state
            let elapsedWarmupNs = DispatchTime.now().uptimeNanoseconds - warmupStart
            let targetWarmupNs: UInt64 = 300_000_000
            if elapsedWarmupNs < targetWarmupNs {
                try? await Task.sleep(nanoseconds: targetWarmupNs - elapsedWarmupNs)
            }
        }
        let warmupMs = (((Double(DispatchTime.now().uptimeNanoseconds - warmupStart) / 1_000_000.0) * 100.0).rounded()) / 100.0

        var streamCapMs: [Double] = []
        var streamDeltaMs: [Double] = []
        var streamEncodeMs: [Double] = []
        var streamTotalMs: [Double] = []
        var streamJpegSizes: [Int] = []
        var streamResolution: String?
        var streamSource: String?
        var streamError: String?

        for _ in 0..<5 {
            let frame = await capturer.captureFrame(
                quality: 0.72,
                maxWidth: 1280,
                gridCols: 16,
                gridRows: 9,
                includeImage: false
            )
            if let err = frame.error, frame.width == 0 {
                streamError = err
                break
            }
            streamResolution = "\(frame.width)x\(frame.height) (display \(frame.displayWidth)x\(frame.displayHeight))"
            streamSource = frame.captureSource
            streamCapMs.append(frame.captureMs)
            streamDeltaMs.append(frame.deltaMs)
            streamEncodeMs.append(frame.encodeMs)
            streamTotalMs.append(frame.elapsedMs)
            streamJpegSizes.append(frame.jpegBytes)
        }

        await capturer.stopStream()

        if streamTotalMs.isEmpty {
            streamCaptureResult = CaptureBenchResult(
                status: "error",
                reason: streamError ?? "SCStream returned no frames",
                captureSource: streamSource,
                resolution: nil,
                avgJpegBytes: nil,
                streamWarmupMs: warmupMs,
                captureLatency: nil,
                deltaLatency: nil,
                encodeLatency: nil,
                totalLatency: nil
            )
        } else {
            let avgBytes = streamJpegSizes.reduce(0, +) / max(streamJpegSizes.count, 1)
            streamCaptureResult = CaptureBenchResult(
                status: "ok",
                reason: nil,
                captureSource: streamSource,
                resolution: streamResolution,
                avgJpegBytes: avgBytes,
                streamWarmupMs: warmupMs,
                captureLatency: MetricStats.compute(streamCapMs),
                deltaLatency: MetricStats.compute(streamDeltaMs),
                encodeLatency: MetricStats.compute(streamEncodeMs),
                totalLatency: MetricStats.compute(streamTotalMs)
            )
        }
    } else {
        let skipped = CaptureBenchResult(
            status: "skipped",
            reason: "Screen Recording permission not granted",
            captureSource: nil,
            resolution: nil,
            avgJpegBytes: nil,
            streamWarmupMs: nil,
            captureLatency: nil,
            deltaLatency: nil,
            encodeLatency: nil,
            totalLatency: nil
        )
        coldCaptureResult = skipped
        streamCaptureResult = skipped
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

    // 4. Voice Engine status check
    let voiceEngine = VoiceEngine()
    let voiceStatus = voiceEngine.status()

    return BenchmarkReport(
        hostVersion: "0.3.0",
        macOSVersion: osVer,
        permissions: perms,
        axSnapshot: axResult,
        screenCaptureCold: coldCaptureResult,
        screenCaptureStream: streamCaptureResult,
        overlay: overlayResult,
        voice: voiceStatus
    )
}

func printMarkdownSummary(_ report: BenchmarkReport) {
    print("")
    print("## OpenDive Host Benchmark Summary")
    print("")
    print("- **macOS**: \(report.macOSVersion)")
    print("- **Accessibility Permission**: \(report.permissions.accessibility ? "granted" : "missing")")
    print("- **Screen Recording Permission**: \(report.permissions.screenRecording ? "granted" : "missing")")
    print("- **Microphone Permission**: \(report.voice.micPermission)")
    print("- **Speech Recognition Permission**: \(report.voice.speechPermission) (onDevice=\(report.voice.onDeviceRecognition))")
    print("")
    print("| Subsystem | Status | Avg (ms) | Median (ms) | Min / Max (ms) | Notes |")
    print("| :--- | :--- | :---: | :---: | :---: | :--- |")

    if let ax = report.axSnapshot.latency {
        let notes = "app=\(report.axSnapshot.frontmostApp ?? "n/a"), elems=\(report.axSnapshot.avgElements ?? 0), visited=\(report.axSnapshot.avgVisitedNodes ?? 0)"
        print("| AX Snapshot (5 runs) | \(report.axSnapshot.status) | \(ax.avgMs) | \(ax.medianMs) | \(ax.minMs) / \(ax.maxMs) | \(notes) |")
    } else {
        print("| AX Snapshot (5 runs) | \(report.axSnapshot.status) | - | - | - | \(report.axSnapshot.reason ?? "") |")
    }

    if let cap = report.screenCaptureCold.totalLatency,
       let rawCap = report.screenCaptureCold.captureLatency,
       let delta = report.screenCaptureCold.deltaLatency,
       let enc = report.screenCaptureCold.encodeLatency {
        let notes = "\(report.screenCaptureCold.resolution ?? ""), jpeg=\(report.screenCaptureCold.avgJpegBytes ?? 0)B (cap=\(rawCap.avgMs)ms, delta=\(delta.avgMs)ms, enc=\(enc.avgMs)ms)"
        print("| ScreenCapture Cold One-Shot (3 runs) | \(report.screenCaptureCold.status) | \(cap.avgMs) | \(cap.medianMs) | \(cap.minMs) / \(cap.maxMs) | \(notes) |")
    } else {
        print("| ScreenCapture Cold One-Shot (3 runs) | \(report.screenCaptureCold.status) | - | - | - | \(report.screenCaptureCold.reason ?? "") |")
    }

    if let cap = report.screenCaptureStream.totalLatency,
       let rawCap = report.screenCaptureStream.captureLatency,
       let delta = report.screenCaptureStream.deltaLatency,
       let enc = report.screenCaptureStream.encodeLatency {
        let notes = "src=\(report.screenCaptureStream.captureSource ?? "n/a"), warmup=\(report.screenCaptureStream.streamWarmupMs ?? 0)ms, jpeg=\(report.screenCaptureStream.avgJpegBytes ?? 0)B (cap=\(rawCap.avgMs)ms, delta=\(delta.avgMs)ms, enc=\(enc.avgMs)ms)"
        print("| ScreenCapture SCStream Steady-State (5 runs) | \(report.screenCaptureStream.status) | \(cap.avgMs) | \(cap.medianMs) | \(cap.minMs) / \(cap.maxMs) | \(notes) |")
    } else {
        print("| ScreenCapture SCStream Steady-State (5 runs) | \(report.screenCaptureStream.status) | - | - | - | \(report.screenCaptureStream.reason ?? "") |")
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
        screenRecording: ScreenCaptureManager.hasPermission(),
        microphone: VoiceEngine.hasMicrophonePermission(),
        speechRecognition: VoiceEngine.hasSpeechPermission()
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
    if ScreenCaptureManager.hasPermission() {
        Task {
            await dispatcher.screenCapture.startStream()
        }
    }
    Task.detached {
        await StdioServer.run(dispatcher: dispatcher)
        _ = dispatcher.voiceEngine.stop()
        await dispatcher.screenCapture.stopStream()
        exit(0)
    }
    RunLoop.main.run()
} else if args.contains("--request-voice-permissions") {
    Task {
        let result = await VoiceEngine.requestVoicePermissions()
        struct VoicePermPromptResult: Encodable {
            let microphone: String
            let speechRecognition: String
            let onDeviceRecognition: Bool
            let error: String?
        }
        let voice = VoiceEngine()
        printJSON(
            VoicePermPromptResult(
                microphone: result.mic,
                speechRecognition: result.speech,
                onDeviceRecognition: voice.status().onDeviceRecognition,
                error: result.error
            )
        )
        exit(result.error == nil ? 0 : 1)
    }
    RunLoop.main.run()
} else if args.contains("--serve") {
    var socketPath = "/tmp/opendive.sock"
    if let idx = args.firstIndex(of: "--socket"), idx + 1 < args.count {
        socketPath = args[idx + 1]
    }

    let dispatcher = HostDispatcher()
    dispatcher.inputController.startOverrideMonitor()
    if ScreenCaptureManager.hasPermission() {
        Task {
            await dispatcher.screenCapture.startStream()
        }
    }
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
        _ = dispatcher.voiceEngine.stop()
        server.stop()
        exit(0)
    }
    sigIntSrc.resume()

    let sigTermSrc = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
    sigTermSrc.setEventHandler {
        _ = dispatcher.voiceEngine.stop()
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
