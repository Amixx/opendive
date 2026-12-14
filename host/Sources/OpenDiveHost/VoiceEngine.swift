import AVFoundation
import Foundation
import os
import Speech

public enum BargeInState: String, Sendable, Codable {
    case none = "none"
    case softPaused = "soft_paused"
    case aborted = "aborted"
}

public struct VoiceStatus: Sendable, Codable {
    public let running: Bool
    public let vadActive: Bool
    public let bargeInState: String
    public let partialTranscript: String
    public let finalTranscript: String
    public let finalUtteranceId: UInt64
    public let bargeInGeneration: UInt64
    public let lastTranscriptMs: Int64?
    public let contextualStringsCount: Int
    public let onDeviceRecognition: Bool
    public let micPermission: String
    public let speechPermission: String
    public let error: String?

    public init(
        running: Bool,
        vadActive: Bool,
        bargeInState: String,
        partialTranscript: String,
        finalTranscript: String,
        finalUtteranceId: UInt64,
        bargeInGeneration: UInt64,
        lastTranscriptMs: Int64?,
        contextualStringsCount: Int,
        onDeviceRecognition: Bool,
        micPermission: String,
        speechPermission: String,
        error: String? = nil
    ) {
        self.running = running
        self.vadActive = vadActive
        self.bargeInState = bargeInState
        self.partialTranscript = partialTranscript
        self.finalTranscript = finalTranscript
        self.finalUtteranceId = finalUtteranceId
        self.bargeInGeneration = bargeInGeneration
        self.lastTranscriptMs = lastTranscriptMs
        self.contextualStringsCount = contextualStringsCount
        self.onDeviceRecognition = onDeviceRecognition
        self.micPermission = micPermission
        self.speechPermission = speechPermission
        self.error = error
    }
}

private final class RecognitionRequestBox: @unchecked Sendable {
    let request: SFSpeechAudioBufferRecognitionRequest
    init(_ request: SFSpeechAudioBufferRecognitionRequest) {
        self.request = request
    }
}

public final class VoiceEngine: @unchecked Sendable {
    // 32 ms reflex VAD parameters (3 consecutive frames = 96 ms onset)
    private static let vadFrameDurationSec: Double = 0.032
    private static let vadOnsetFrames: Int = 3
    private static let vadHangoverFrames: Int = 10
    private static let vadRmsThreshold: Float = 0.015
    private static let vadStrongRmsThreshold: Float = 0.045
    private static let vadMinZcr: Double = 0.008
    private static let vadMaxZcr: Double = 0.35

    private static let stopKeywords: [String] = [
        "stop",
        "wait",
        "cancel",
        "hold on",
        "abort"
    ]

    private struct SharedState: Sendable {
        var running: Bool = false
        var vadActive: Bool = false
        var bargeInState: BargeInState = .none
        var partialTranscript: String = ""
        var finalTranscript: String = ""
        var finalUtteranceId: UInt64 = 0
        var bargeInGeneration: UInt64 = 0
        var lastTranscriptMs: Int64? = nil
        var contextualStrings: [String] = []
        var onDeviceRecognition: Bool = false
        var allowCloudSpeech: Bool = false
        var lastError: String? = nil
        var consecutiveSpeechFrames: Int = 0
        var consecutiveSilenceFrames: Int = 0
        var activeTaskID: UInt64 = 0
    }

    private let stateLock = OSAllocatedUnfairLock(initialState: SharedState())
    private let vadSampleLock = OSAllocatedUnfairLock(initialState: [Float]())
    private let activeRequestLock = OSAllocatedUnfairLock<RecognitionRequestBox?>(initialState: nil)
    private let abortHandlerLock = OSAllocatedUnfairLock<(@Sendable (String) -> Void)?>(initialState: nil)
    private let controlQueue = DispatchQueue(label: "opendive.voice-control", qos: .userInitiated)

    // Owned exclusively by controlQueue
    private var audioEngine: AVAudioEngine?
    private var speechRecognizer: SFSpeechRecognizer?
    private var recognitionTask: SFSpeechRecognitionTask?

    public init() {
        let recognizer = SFSpeechRecognizer(locale: Locale(identifier: "en-US")) ?? SFSpeechRecognizer()
        let onDevice = recognizer?.supportsOnDeviceRecognition ?? false
        self.speechRecognizer = recognizer
        stateLock.withLock { state in
            state.onDeviceRecognition = onDevice
        }
    }

    deinit {
        _ = stop()
    }

    // MARK: - Permission Helpers

    public static func microphonePermissionStatus() -> String {
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized:
            return "authorized"
        case .denied:
            return "denied"
        case .restricted:
            return "restricted"
        case .notDetermined:
            return "not_determined"
        @unknown default:
            return "unknown"
        }
    }

    public static func speechPermissionStatus() -> String {
        switch SFSpeechRecognizer.authorizationStatus() {
        case .authorized:
            return "authorized"
        case .denied:
            return "denied"
        case .restricted:
            return "restricted"
        case .notDetermined:
            return "not_determined"
        @unknown default:
            return "unknown"
        }
    }

    public static func hasMicrophonePermission() -> Bool {
        AVCaptureDevice.authorizationStatus(for: .audio) == .authorized
    }

    public static func hasSpeechPermission() -> Bool {
        SFSpeechRecognizer.authorizationStatus() == .authorized
    }

    public static func hasVoiceUsageDescriptions() -> Bool {
        let info = Bundle.main.infoDictionary
        return info?["NSMicrophoneUsageDescription"] != nil
            && info?["NSSpeechRecognitionUsageDescription"] != nil
    }

    public static func requestVoicePermissions() async -> (mic: String, speech: String, error: String?) {
        guard hasVoiceUsageDescriptions() else {
            return (
                microphonePermissionStatus(),
                speechPermissionStatus(),
                "Info.plist usage descriptions missing. Run via host/.build/OpenDiveHost.app/Contents/MacOS/opendive-host --request-voice-permissions."
            )
        }

        if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
            _ = await withCheckedContinuation { continuation in
                AVCaptureDevice.requestAccess(for: .audio) { granted in
                    continuation.resume(returning: granted)
                }
            }
        }

        if SFSpeechRecognizer.authorizationStatus() == .notDetermined {
            _ = await withCheckedContinuation { continuation in
                SFSpeechRecognizer.requestAuthorization { status in
                    continuation.resume(returning: status)
                }
            }
        }

        return (microphonePermissionStatus(), speechPermissionStatus(), nil)
    }

    // MARK: - Public API

    public func currentBargeInState() -> String {
        stateLock.withLock { $0.bargeInState.rawValue }
    }

    public func setAbortHandler(_ handler: (@Sendable (String) -> Void)?) {
        abortHandlerLock.withLock { $0 = handler }
    }

    public func status() -> VoiceStatus {
        let micPerm = Self.microphonePermissionStatus()
        let speechPerm = Self.speechPermissionStatus()
        return stateLock.withLock { state in
            VoiceStatus(
                running: state.running,
                vadActive: state.vadActive,
                bargeInState: state.bargeInState.rawValue,
                partialTranscript: state.partialTranscript,
                finalTranscript: state.finalTranscript,
                finalUtteranceId: state.finalUtteranceId,
                bargeInGeneration: state.bargeInGeneration,
                lastTranscriptMs: state.lastTranscriptMs,
                contextualStringsCount: state.contextualStrings.count,
                onDeviceRecognition: state.onDeviceRecognition,
                micPermission: micPerm,
                speechPermission: speechPerm,
                error: state.lastError
            )
        }
    }

    public func start(allowCloudSpeech: Bool = false) -> VoiceStatus {
        let micPerm = Self.microphonePermissionStatus()
        let speechPerm = Self.speechPermissionStatus()

        if micPerm != "authorized" || speechPerm != "authorized" {
            var missing: [String] = []
            if micPerm != "authorized" {
                missing.append("Microphone (\(micPerm))")
            }
            if speechPerm != "authorized" {
                missing.append("Speech Recognition (\(speechPerm))")
            }
            let msg = "Voice permission not granted: \(missing.joined(separator: ", ")). Grant Microphone and Speech Recognition access in System Settings > Privacy & Security."
            stateLock.withLock { state in
                state.running = false
                state.lastError = msg
            }
            return status()
        }

        controlQueue.sync {
            let alreadyRunning = stateLock.withLock { $0.running }
            if alreadyRunning {
                return
            }

            let recognizer = self.speechRecognizer ?? SFSpeechRecognizer(locale: Locale(identifier: "en-US")) ?? SFSpeechRecognizer()
            guard let recognizer else {
                stateLock.withLock { state in
                    state.running = false
                    state.lastError = "SFSpeechRecognizer unavailable for current locale."
                }
                return
            }
            self.speechRecognizer = recognizer

            guard recognizer.isAvailable else {
                stateLock.withLock { state in
                    state.running = false
                    state.lastError = "Speech recognizer is currently unavailable."
                }
                return
            }

            let onDevice = recognizer.supportsOnDeviceRecognition
            if !onDevice && !allowCloudSpeech {
                stateLock.withLock { state in
                    state.running = false
                    state.onDeviceRecognition = false
                    state.allowCloudSpeech = false
                    state.lastError = "On-device speech recognition is unavailable on this Mac/locale. Pass allowCloudSpeech: true to opt into Apple cloud speech."
                }
                return
            }

            stateLock.withLock { state in
                state.onDeviceRecognition = onDevice
                state.allowCloudSpeech = allowCloudSpeech
                state.lastError = nil
                state.vadActive = false
                state.consecutiveSpeechFrames = 0
                state.consecutiveSilenceFrames = 0
            }
            vadSampleLock.withLock { $0.removeAll(keepingCapacity: true) }

            let engine = AVAudioEngine()
            let inputNode = engine.inputNode
            let inputFormat = inputNode.outputFormat(forBus: 0)

            guard inputFormat.sampleRate > 0, inputFormat.channelCount > 0 else {
                stateLock.withLock { state in
                    state.running = false
                    state.lastError = "No active audio input device detected."
                }
                return
            }

            self.audioEngine = engine
            self.startRecognitionTaskLocked(recognizer: recognizer)

            let bufferFrames = AVAudioFrameCount(max(256, Int((inputFormat.sampleRate * Self.vadFrameDurationSec).rounded())))
            inputNode.removeTap(onBus: 0)
            inputNode.installTap(onBus: 0, bufferSize: bufferFrames, format: inputFormat) { [weak self] buffer, _ in
                guard let self else { return }
                self.processAudioBuffer(buffer, sampleRate: inputFormat.sampleRate)
            }

            engine.prepare()
            do {
                try engine.start()
                stateLock.withLock { state in
                    state.running = true
                    state.lastError = nil
                }
            } catch {
                inputNode.removeTap(onBus: 0)
                self.stopRecognitionTaskLocked()
                self.audioEngine = nil
                let errMsg = "Failed to start AVAudioEngine: \(error.localizedDescription)"
                stateLock.withLock { state in
                    state.running = false
                    state.lastError = errMsg
                }
            }
        }

        return status()
    }

    public func stop() -> VoiceStatus {
        controlQueue.sync {
            if let engine = self.audioEngine {
                engine.inputNode.removeTap(onBus: 0)
                engine.stop()
                self.audioEngine = nil
            }
            self.stopRecognitionTaskLocked()
            vadSampleLock.withLock { $0.removeAll(keepingCapacity: false) }
            stateLock.withLock { state in
                state.running = false
                state.vadActive = false
                state.consecutiveSpeechFrames = 0
                state.consecutiveSilenceFrames = 0
                state.activeTaskID &+= 1
            }
        }
        return status()
    }

    public func setContextualStrings(_ strings: [String]) -> ActionAck {
        let startNs = DispatchTime.now().uptimeNanoseconds
        var seen = Set<String>()
        var cleaned: [String] = []
        cleaned.reserveCapacity(min(strings.count, 200))
        for raw in strings {
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty || seen.contains(trimmed) { continue }
            seen.insert(trimmed)
            cleaned.append(trimmed)
            if cleaned.count >= 200 { break }
        }

        let finalCleaned = cleaned
        let isRunning = stateLock.withLock { state -> Bool in
            state.contextualStrings = finalCleaned
            return state.running
        }

        // If recognition is live, refresh the recognition request so contextualStrings apply immediately
        if isRunning {
            controlQueue.async { [weak self] in
                guard let self, let recognizer = self.speechRecognizer else { return }
                let stillRunning = self.stateLock.withLock { $0.running }
                if stillRunning {
                    self.startRecognitionTaskLocked(recognizer: recognizer)
                }
            }
        }

        return ActionAck(
            ok: true,
            elapsedMs: Self.elapsedMs(since: startNs),
            detail: "contextualStrings updated (\(cleaned.count) entries)"
        )
    }

    public func clearBargeIn() -> VoiceStatus {
        stateLock.withLock { state in
            state.bargeInState = .none
            state.vadActive = false
            state.consecutiveSpeechFrames = 0
            state.consecutiveSilenceFrames = 0
        }
        return status()
    }

    // MARK: - Audio Processing & Reflex VAD (32 ms frames, 96 ms onset)

    private func processAudioBuffer(_ buffer: AVAudioPCMBuffer, sampleRate: Double) {
        // 1. Feed audio buffer directly to active speech recognition request
        if let requestBox = activeRequestLock.withLock({ $0 }) {
            requestBox.request.append(buffer)
        }

        // 2. Run 32 ms frame RMS + ZCR reflex VAD
        let frameLength = Int(buffer.frameLength)
        guard frameLength > 0, let channelData = buffer.floatChannelData else {
            return
        }

        let incomingSamples = Array(UnsafeBufferPointer(start: channelData[0], count: frameLength))
        let frameSize = max(64, Int((sampleRate * Self.vadFrameDurationSec).rounded()))

        let readyFrames = vadSampleLock.withLock { pending -> [[Float]] in
            pending.append(contentsOf: incomingSamples)
            var frames: [[Float]] = []
            while pending.count >= frameSize {
                frames.append(Array(pending[0..<frameSize]))
                pending.removeFirst(frameSize)
            }
            return frames
        }

        for frame in readyFrames {
            let (rms, zcr) = Self.computeRmsAndZcr(frame)
            let isSpeechFrame = (rms >= Self.vadRmsThreshold && zcr >= Self.vadMinZcr && zcr <= Self.vadMaxZcr)
                || (rms >= Self.vadStrongRmsThreshold)

            stateLock.withLock { state in
                if isSpeechFrame {
                    state.consecutiveSpeechFrames += 1
                    state.consecutiveSilenceFrames = 0
                    if state.consecutiveSpeechFrames >= Self.vadOnsetFrames {
                        state.vadActive = true
                        if state.bargeInState == .none {
                            state.bargeInState = .softPaused
                        }
                    }
                } else {
                    state.consecutiveSilenceFrames += 1
                    state.consecutiveSpeechFrames = 0
                    if state.consecutiveSilenceFrames >= Self.vadHangoverFrames {
                        state.vadActive = false
                    }
                }
            }
        }
    }

    private static func computeRmsAndZcr(_ frame: [Float]) -> (rms: Float, zcr: Double) {
        let count = frame.count
        guard count > 1 else { return (0, 0) }
        var sumSq: Float = 0
        var zeroCrossings = 0
        var prev = frame[0]
        sumSq += prev * prev

        for i in 1..<count {
            let curr = frame[i]
            sumSq += curr * curr
            if (prev >= 0 && curr < 0) || (prev < 0 && curr >= 0) {
                zeroCrossings += 1
            }
            prev = curr
        }
        let rms = (sumSq / Float(count)).squareRoot()
        let zcr = Double(zeroCrossings) / Double(count - 1)
        return (rms, zcr)
    }

    // MARK: - On-Device Speech Recognition Lifecycle (controlQueue only)

    private func startRecognitionTaskLocked(recognizer: SFSpeechRecognizer) {
        stopRecognitionTaskLocked()

        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = true
        let (contextStrings, taskID, allowCloud) = stateLock.withLock { state -> ([String], UInt64, Bool) in
            state.activeTaskID &+= 1
            return (state.contextualStrings, state.activeTaskID, state.allowCloudSpeech)
        }
        if recognizer.supportsOnDeviceRecognition || !allowCloud {
            request.requiresOnDeviceRecognition = true
        }
        if !contextStrings.isEmpty {
            request.contextualStrings = contextStrings
        }

        let requestBox = RecognitionRequestBox(request)
        activeRequestLock.withLock { $0 = requestBox }
        self.recognitionTask = recognizer.recognitionTask(with: request) { [weak self] result, error in
            guard let self else { return }

            var shouldRestart = false

            if let result {
                let transcript = result.bestTranscription.formattedString
                let isFinal = result.isFinal
                let nowMs = Int64(Date().timeIntervalSince1970 * 1000.0)
                let isStop = Self.matchesStopKeyword(transcript)

                let didAbort = self.stateLock.withLock { state -> Bool in
                    guard state.activeTaskID == taskID else { return false }
                    state.lastTranscriptMs = nowMs
                    if isStop {
                        state.bargeInState = .aborted
                        state.bargeInGeneration &+= 1
                        state.partialTranscript = transcript
                        return true
                    }
                    if isFinal {
                        let cleaned = transcript.trimmingCharacters(in: .whitespacesAndNewlines)
                        if !cleaned.isEmpty {
                            state.finalTranscript = cleaned
                            state.finalUtteranceId &+= 1
                        }
                        state.partialTranscript = ""
                    } else {
                        state.partialTranscript = transcript
                    }
                    return false
                }

                if didAbort {
                    let handler = self.abortHandlerLock.withLock { $0 }
                    handler?("voice_barge_in_aborted")
                }

                if isFinal {
                    shouldRestart = true
                }
            }

            if let error {
                let msg = error.localizedDescription
                self.stateLock.withLock { state in
                    guard state.activeTaskID == taskID else { return }
                    state.lastError = msg
                }
                shouldRestart = true
            }

            if shouldRestart {
                self.controlQueue.asyncAfter(deadline: .now() + 0.15) { [weak self] in
                    guard let self else { return }
                    let (stillRunning, currentTaskID) = self.stateLock.withLock { ($0.running, $0.activeTaskID) }
                    guard stillRunning, currentTaskID == taskID, let rec = self.speechRecognizer else { return }
                    self.startRecognitionTaskLocked(recognizer: rec)
                }
            }
        }
    }

    private func stopRecognitionTaskLocked() {
        let oldRequest = activeRequestLock.withLock { box -> RecognitionRequestBox? in
            let current = box
            box = nil
            return current
        }
        oldRequest?.request.endAudio()
        recognitionTask?.cancel()
        recognitionTask = nil
    }

    // MARK: - Stop / Cancel Keyword Matcher

    public static func matchesStopKeyword(_ transcript: String) -> Bool {
        let lower = transcript.lowercased()
        var normalized = ""
        normalized.reserveCapacity(lower.count + 2)
        normalized.append(" ")
        for scalar in lower.unicodeScalars {
            if CharacterSet.alphanumerics.contains(scalar) {
                normalized.unicodeScalars.append(scalar)
            } else {
                normalized.append(" ")
            }
        }
        normalized.append(" ")

        for keyword in stopKeywords {
            if normalized.contains(" \(keyword) ") {
                return true
            }
        }
        return false
    }

    private static func elapsedMs(since startNs: UInt64) -> Double {
        let diff = DispatchTime.now().uptimeNanoseconds - startNs
        return ((Double(diff) / 1_000_000.0) * 100.0).rounded() / 100.0
    }
}
