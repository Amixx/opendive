import Darwin
import Foundation

// MARK: - RPC Request Dispatcher

public final class HostDispatcher: Sendable {
    public let accessibilityTree: AccessibilityTree
    public let screenCapture: ScreenCaptureManager
    public let inputController: InputController
    public let voiceEngine: VoiceEngine
    private let overlayController: OverlayController

    @MainActor
    public init(
        accessibilityTree: AccessibilityTree = AccessibilityTree(),
        screenCapture: ScreenCaptureManager = ScreenCaptureManager(),
        inputController: InputController = InputController(),
        voiceEngine: VoiceEngine = VoiceEngine(),
        overlayController: OverlayController = OverlayController()
    ) {
        self.accessibilityTree = accessibilityTree
        self.screenCapture = screenCapture
        self.inputController = inputController
        self.voiceEngine = voiceEngine
        self.overlayController = overlayController
        self.inputController.setBargeInStateProvider { [voiceEngine] in
            voiceEngine.currentBargeInState()
        }
        self.voiceEngine.setAbortHandler { [inputController] reason in
            _ = inputController.bumpCancelGeneration(reason: reason)
        }
    }

    private static func parseCommandGuard(_ params: [String: JSONValue]) -> CommandGuard {
        CommandGuard(
            commandId: params["commandId"]?.stringValue,
            expectedCancelGeneration: params["expectedCancelGeneration"]?.uint64Value,
            expectedBundleId: params["expectedBundleId"]?.stringValue
        )
    }

    public func handleLine(_ lineData: Data) async -> RPCResponse {
        let request: RPCRequest
        do {
            request = try JSONDecoder().decode(RPCRequest.self, from: lineData)
        } catch {
            return RPCResponse(
                id: nil,
                error: RPCError(code: RPCError.parseErrorCode, message: "Invalid JSON request: \(error.localizedDescription)")
            )
        }
        return await dispatch(request)
    }

    public func dispatch(_ request: RPCRequest) async -> RPCResponse {
        let params = request.params ?? [:]

        switch request.method {
        case RPCMethod.ping.rawValue:
            return .success(id: request.id, payload: PingResult())

        case RPCMethod.permissions.rawValue:
            let status = PermissionsStatus(
                accessibility: AccessibilityTree.isTrusted(),
                screenRecording: ScreenCaptureManager.hasPermission(),
                microphone: VoiceEngine.hasMicrophonePermission(),
                speechRecognition: VoiceEngine.hasSpeechPermission()
            )
            return .success(id: request.id, payload: status)

        case RPCMethod.axSnapshot.rawValue:
            let maxDepth = params["maxDepth"]?.intValue ?? 12
            let maxNodes = params["maxNodes"]?.intValue ?? 500
            let includeNonInteractive = params["includeNonInteractive"]?.boolValue ?? false
            let snapshot = accessibilityTree.snapshot(
                maxDepth: maxDepth,
                maxNodes: maxNodes,
                includeNonInteractive: includeNonInteractive
            )
            return .success(id: request.id, payload: snapshot)

        case RPCMethod.captureFrame.rawValue:
            let quality = params["quality"]?.doubleValue ?? 0.72
            let maxWidth = params["maxWidth"]?.intValue ?? 1280
            let gridCols = params["gridCols"]?.intValue ?? 16
            let gridRows = params["gridRows"]?.intValue ?? 9
            let includeImage = params["includeImage"]?.boolValue ?? true
            let cropToDirtyRect = params["cropToDirtyRect"]?.boolValue ?? false
            let result = await screenCapture.captureFrame(
                quality: quality,
                maxWidth: maxWidth,
                gridCols: gridCols,
                gridRows: gridRows,
                includeImage: includeImage,
                cropToDirtyRect: cropToDirtyRect
            )
            return .success(id: request.id, payload: result)

        case RPCMethod.move.rawValue:
            guard let x = params["x"]?.doubleValue, let y = params["y"]?.doubleValue else {
                return RPCResponse(id: request.id, error: RPCError(code: RPCError.invalidParamsCode, message: "Missing required numeric params: x, y"))
            }
            let ack = inputController.move(x: x, y: y, guardContext: Self.parseCommandGuard(params))
            return .success(id: request.id, payload: ack)

        case RPCMethod.click.rawValue:
            guard let x = params["x"]?.doubleValue, let y = params["y"]?.doubleValue else {
                return RPCResponse(id: request.id, error: RPCError(code: RPCError.invalidParamsCode, message: "Missing required numeric params: x, y"))
            }
            let button = MouseButtonType(rawValue: (params["button"]?.stringValue ?? "left").lowercased()) ?? .left
            let ack = inputController.click(x: x, y: y, button: button, guardContext: Self.parseCommandGuard(params))
            return .success(id: request.id, payload: ack)

        case RPCMethod.doubleClick.rawValue:
            guard let x = params["x"]?.doubleValue, let y = params["y"]?.doubleValue else {
                return RPCResponse(id: request.id, error: RPCError(code: RPCError.invalidParamsCode, message: "Missing required numeric params: x, y"))
            }
            let button = MouseButtonType(rawValue: (params["button"]?.stringValue ?? "left").lowercased()) ?? .left
            let ack = inputController.doubleClick(x: x, y: y, button: button, guardContext: Self.parseCommandGuard(params))
            return .success(id: request.id, payload: ack)

        case RPCMethod.typeText.rawValue:
            guard let text = params["text"]?.stringValue else {
                return RPCResponse(id: request.id, error: RPCError(code: RPCError.invalidParamsCode, message: "Missing required string param: text"))
            }
            let intervalMs = params["intervalMs"]?.intValue ?? 8
            let ack = inputController.typeText(text, intervalMs: intervalMs, guardContext: Self.parseCommandGuard(params))
            return .success(id: request.id, payload: ack)

        case RPCMethod.hotkey.rawValue:
            var keys: [String] = []
            if let keyArray = params["keys"]?.arrayValue {
                keys = keyArray.compactMap { $0.stringValue }
            } else {
                if let mods = params["modifiers"]?.arrayValue {
                    keys.append(contentsOf: mods.compactMap { $0.stringValue })
                }
                if let key = params["key"]?.stringValue {
                    keys.append(key)
                }
            }
            guard !keys.isEmpty else {
                return RPCResponse(id: request.id, error: RPCError(code: RPCError.invalidParamsCode, message: "Missing required param: keys (or key + modifiers)"))
            }
            let ack = inputController.hotkey(keys: keys, guardContext: Self.parseCommandGuard(params))
            return .success(id: request.id, payload: ack)

        case RPCMethod.scroll.rawValue:
            guard let dy = params["dy"]?.doubleValue else {
                return RPCResponse(id: request.id, error: RPCError(code: RPCError.invalidParamsCode, message: "Missing required numeric param: dy"))
            }
            let dx = params["dx"]?.doubleValue ?? 0
            let x = params["x"]?.doubleValue
            let y = params["y"]?.doubleValue
            let ack = inputController.scroll(dx: dx, dy: dy, x: x, y: y, guardContext: Self.parseCommandGuard(params))
            return .success(id: request.id, payload: ack)

        case RPCMethod.overlayDraw.rawValue:
            let replace = params["replace"]?.boolValue ?? true
            var commands: [OverlayCommand] = []
            if let arrayVal = params["commands"] {
                do {
                    commands = try arrayVal.decode([OverlayCommand].self)
                } catch {
                    return RPCResponse(id: request.id, error: RPCError(code: RPCError.invalidParamsCode, message: "Invalid overlay commands array: \(error.localizedDescription)"))
                }
            } else if params["type"]?.stringValue != nil {
                do {
                    let single = try JSONValue.object(params).decode(OverlayCommand.self)
                    commands = [single]
                } catch {
                    return RPCResponse(id: request.id, error: RPCError(code: RPCError.invalidParamsCode, message: "Invalid overlay command: \(error.localizedDescription)"))
                }
            } else {
                return RPCResponse(id: request.id, error: RPCError(code: RPCError.invalidParamsCode, message: "Provide 'commands' array or a single overlay command object"))
            }
            let ack = await MainActor.run {
                self.overlayController.draw(commands: commands, replace: replace)
            }
            return .success(id: request.id, payload: ack)

        case RPCMethod.overlayClear.rawValue:
            let ack = await MainActor.run {
                self.overlayController.clear()
            }
            return .success(id: request.id, payload: ack)

        case RPCMethod.overrideStatus.rawValue:
            let status = inputController.overrideStatus()
            return .success(id: request.id, payload: status)

        case RPCMethod.resetOverride.rawValue:
            let status = inputController.resetOverride()
            return .success(id: request.id, payload: status)

        case RPCMethod.pointerHistory.rawValue:
            let windowMs = Int64(params["windowMs"]?.intValue ?? 3000)
            let result = inputController.pointerHistory(windowMs: windowMs)
            return .success(id: request.id, payload: result)

        case RPCMethod.voiceStart.rawValue:
            let allowCloudSpeech = params["allowCloudSpeech"]?.boolValue ?? false
            let status = voiceEngine.start(allowCloudSpeech: allowCloudSpeech)
            return .success(id: request.id, payload: status)

        case RPCMethod.voiceStop.rawValue:
            let status = voiceEngine.stop()
            return .success(id: request.id, payload: status)

        case RPCMethod.voiceStatus.rawValue:
            let status = voiceEngine.status()
            return .success(id: request.id, payload: status)

        case RPCMethod.voiceSetContext.rawValue:
            guard let stringValues = params["strings"]?.arrayValue else {
                return RPCResponse(id: request.id, error: RPCError(code: RPCError.invalidParamsCode, message: "Missing required array param: strings"))
            }
            let strings = stringValues.compactMap { $0.stringValue }
            let ack = voiceEngine.setContextualStrings(strings)
            return .success(id: request.id, payload: ack)

        case RPCMethod.voiceClearBargeIn.rawValue:
            let status = voiceEngine.clearBargeIn()
            return .success(id: request.id, payload: status)

        default:
            return RPCResponse(
                id: request.id,
                error: RPCError(code: RPCError.methodNotFoundCode, message: "Unknown method: \(request.method)")
            )
        }
    }
}

// MARK: - Unix Domain Socket Server

public final class UnixSocketServer: @unchecked Sendable {
    public let socketPath: String
    private let dispatcher: HostDispatcher
    private var listenFD: Int32 = -1
    private var isRunning: Bool = false

    public init(socketPath: String = "/tmp/opendive.sock", dispatcher: HostDispatcher) {
        self.socketPath = socketPath
        self.dispatcher = dispatcher
    }

    public func start() throws {
        signal(SIGPIPE, SIG_IGN)

        let fd = socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else {
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }

        unlink(socketPath)

        var addr = sockaddr_un()
        addr.sun_family = sa_family_t(AF_UNIX)
        let pathBytes = Array(socketPath.utf8)
        let maxPathLen = MemoryLayout.size(ofValue: addr.sun_path) - 1
        guard pathBytes.count <= maxPathLen else {
            close(fd)
            throw NSError(domain: "OpenDiveHost", code: 1, userInfo: [NSLocalizedDescriptionKey: "Socket path too long: \(socketPath)"])
        }

        withUnsafeMutablePointer(to: &addr.sun_path) { ptr in
            ptr.withMemoryRebound(to: UInt8.self, capacity: maxPathLen + 1) { dst in
                for i in 0..<pathBytes.count {
                    dst[i] = pathBytes[i]
                }
                dst[pathBytes.count] = 0
            }
        }

        let addrLen = socklen_t(MemoryLayout<sockaddr_un>.size)
        let bindResult = withUnsafePointer(to: &addr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sockPtr in
                bind(fd, sockPtr, addrLen)
            }
        }
        guard bindResult == 0 else {
            let err = errno
            close(fd)
            throw POSIXError(POSIXErrorCode(rawValue: err) ?? .EADDRINUSE)
        }

        guard chmod(socketPath, 0o600) == 0 else {
            let err = errno
            close(fd)
            unlink(socketPath)
            throw POSIXError(POSIXErrorCode(rawValue: err) ?? .EPERM)
        }

        guard listen(fd, 32) == 0 else {
            let err = errno
            close(fd)
            throw POSIXError(POSIXErrorCode(rawValue: err) ?? .EIO)
        }

        self.listenFD = fd
        self.isRunning = true

        Task.detached { [weak self] in
            self?.acceptLoop()
        }
    }

    public func stop() {
        isRunning = false
        if listenFD >= 0 {
            close(listenFD)
            listenFD = -1
        }
        unlink(socketPath)
    }

    private func acceptLoop() {
        while isRunning && listenFD >= 0 {
            var clientAddr = sockaddr_un()
            var clientLen = socklen_t(MemoryLayout<sockaddr_un>.size)
            let clientFD = withUnsafeMutablePointer(to: &clientAddr) { ptr in
                ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sockPtr in
                    accept(listenFD, sockPtr, &clientLen)
                }
            }
            if clientFD < 0 {
                if errno == EINTR { continue }
                if !isRunning { break }
                usleep(10_000)
                continue
            }

            let dispatcher = self.dispatcher
            Task.detached {
                await Self.handleClient(fd: clientFD, dispatcher: dispatcher)
            }
        }
    }

    private static func handleClient(fd: Int32, dispatcher: HostDispatcher) async {
        defer { close(fd) }

        var buffer = Data()
        var chunk = [UInt8](repeating: 0, count: 4096)

        while true {
            let bytesRead = read(fd, &chunk, chunk.count)
            if bytesRead > 0 {
                buffer.append(chunk, count: bytesRead)
                while let newlineIdx = buffer.firstIndex(of: 0x0A) {
                    let lineData = Data(buffer[..<newlineIdx])
                    buffer.removeSubrange(...newlineIdx)
                    let trimmed = lineData.filter { $0 != 0x0D }
                    guard !trimmed.isEmpty else { continue }

                    let response = await dispatcher.handleLine(trimmed)
                    let outData = response.toJSONLine()
                    Self.writeAll(fd: fd, data: outData)
                }
            } else if bytesRead == 0 {
                if !buffer.isEmpty {
                    let response = await dispatcher.handleLine(buffer)
                    Self.writeAll(fd: fd, data: response.toJSONLine())
                }
                break
            } else {
                if errno == EINTR { continue }
                break
            }
        }
    }

    private static func writeAll(fd: Int32, data: Data) {
        data.withUnsafeBytes { rawBuf in
            guard let base = rawBuf.baseAddress else { return }
            var totalSent = 0
            while totalSent < data.count {
                let sent = write(fd, base.advanced(by: totalSent), data.count - totalSent)
                if sent > 0 {
                    totalSent += sent
                } else if sent < 0 && errno == EINTR {
                    continue
                } else {
                    break
                }
            }
        }
    }
}

// MARK: - Stdio JSON-RPC Server

public enum StdioServer {
    public static func run(dispatcher: HostDispatcher) async {
        while let line = readLine(strippingNewline: true) {
            let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty { continue }
            let response = await dispatcher.handleLine(Data(trimmed.utf8))
            let outData = response.toJSONLine()
            FileHandle.standardOutput.write(outData)
            fflush(stdout)
        }
    }
}
