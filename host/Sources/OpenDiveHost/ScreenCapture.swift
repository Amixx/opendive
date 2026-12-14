import CoreGraphics
import CoreMedia
import CoreVideo
import Foundation
import ImageIO
import os
import ScreenCaptureKit
import UniformTypeIdentifiers
import VideoToolbox

public struct CaptureFrameResult: Sendable, Codable {
    public let permitted: Bool
    public let width: Int
    public let height: Int
    public let displayWidth: Int
    public let displayHeight: Int
    public let jpegBase64: String?
    public let jpegBytes: Int
    public let dirtyRect: RectDTO?
    public let cropped: Bool
    public let changedTiles: Int
    public let totalTiles: Int
    public let changedRatio: Double
    public let isFirstFrame: Bool
    public let captureSource: String
    public let frameAgeMs: Double?
    public let captureMs: Double
    public let deltaMs: Double
    public let encodeMs: Double
    public let elapsedMs: Double
    public let error: String?

    public init(
        permitted: Bool,
        width: Int,
        height: Int,
        displayWidth: Int,
        displayHeight: Int,
        jpegBase64: String?,
        jpegBytes: Int,
        dirtyRect: RectDTO?,
        cropped: Bool = false,
        changedTiles: Int,
        totalTiles: Int,
        changedRatio: Double,
        isFirstFrame: Bool,
        captureSource: String = "sc_screenshot",
        frameAgeMs: Double? = nil,
        captureMs: Double,
        deltaMs: Double,
        encodeMs: Double,
        elapsedMs: Double,
        error: String?
    ) {
        self.permitted = permitted
        self.width = width
        self.height = height
        self.displayWidth = displayWidth
        self.displayHeight = displayHeight
        self.jpegBase64 = jpegBase64
        self.jpegBytes = jpegBytes
        self.dirtyRect = dirtyRect
        self.cropped = cropped
        self.changedTiles = changedTiles
        self.totalTiles = totalTiles
        self.changedRatio = changedRatio
        self.isFirstFrame = isFirstFrame
        self.captureSource = captureSource
        self.frameAgeMs = frameAgeMs
        self.captureMs = captureMs
        self.deltaMs = deltaMs
        self.encodeMs = encodeMs
        self.elapsedMs = elapsedMs
        self.error = error
    }
}

// MARK: - Lock-Protected SCStream Frame Slot

private final class PixelBufferBox: @unchecked Sendable {
    let pixelBuffer: CVPixelBuffer

    init(_ pixelBuffer: CVPixelBuffer) {
        self.pixelBuffer = pixelBuffer
    }
}

private struct BufferedFrame: Sendable {
    let bufferBox: PixelBufferBox
    let displayWidth: Int
    let displayHeight: Int
    let capturedAtNs: UInt64
    let sequence: UInt64
}

private struct StreamSlotState: Sendable {
    var latestFrame: BufferedFrame? = nil
    var streamRunning: Bool = false
    var lastStreamError: String? = nil
    var sequenceCounter: UInt64 = 0
}

private final class StreamOutputDelegate: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    private let slotLock: OSAllocatedUnfairLock<StreamSlotState>
    private let displayWidth: Int
    private let displayHeight: Int

    init(
        slotLock: OSAllocatedUnfairLock<StreamSlotState>,
        displayWidth: Int,
        displayHeight: Int
    ) {
        self.slotLock = slotLock
        self.displayWidth = displayWidth
        self.displayHeight = displayHeight
        super.init()
    }

    func stream(
        _ stream: SCStream,
        didOutputSampleBuffer sampleBuffer: CMSampleBuffer,
        of type: SCStreamOutputType
    ) {
        guard type == .screen, CMSampleBufferIsValid(sampleBuffer) else {
            return
        }

        if let attachments = CMSampleBufferGetSampleAttachmentsArray(sampleBuffer, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
           let statusRaw = attachments.first?[SCStreamFrameInfo.status] as? Int,
           let status = SCFrameStatus(rawValue: statusRaw) {
            if status != .complete && status != .started {
                return
            }
        }

        guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else {
            return
        }

        let nowNs = DispatchTime.now().uptimeNanoseconds
        let box = PixelBufferBox(pixelBuffer)
        let dw = displayWidth
        let dh = displayHeight

        slotLock.withLock { state in
            state.sequenceCounter &+= 1
            state.latestFrame = BufferedFrame(
                bufferBox: box,
                displayWidth: dw,
                displayHeight: dh,
                capturedAtNs: nowNs,
                sequence: state.sequenceCounter
            )
            state.streamRunning = true
            state.lastStreamError = nil
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        let message = error.localizedDescription
        slotLock.withLock { state in
            state.streamRunning = false
            state.lastStreamError = message
        }
    }
}

// MARK: - ScreenCaptureManager

public actor ScreenCaptureManager {
    private struct FrameSample: Sendable {
        let width: Int
        let height: Int
        let luma: [UInt8]
    }

    private var frameHistory: [FrameSample] = []
    private let maxHistoryFrames: Int = 4

    private let streamSlot = OSAllocatedUnfairLock(initialState: StreamSlotState())
    private let streamQueue = DispatchQueue(label: "opendive.screen-stream", qos: .userInteractive)
    private var activeStream: SCStream?
    private var streamDelegate: StreamOutputDelegate?
    private var isStartingStream: Bool = false
    private var configuredMaxWidth: Int = 1280

    public init() {}

    public static func hasPermission() -> Bool {
        CGPreflightScreenCaptureAccess()
    }

    public func resetBuffer() {
        frameHistory.removeAll()
    }

    public func isStreamRunning() -> Bool {
        streamSlot.withLock { $0.streamRunning }
    }

    public func hasBufferedFrame() -> Bool {
        streamSlot.withLock { $0.latestFrame != nil }
    }

    @discardableResult
    public func startStream(maxWidth: Int = 1280, fps: Int = 15) async -> Bool {
        let streamAlreadyRunning = streamSlot.withLock { $0.streamRunning }
        guard streamAlreadyRunning || Self.hasPermission() else {
            return false
        }

        let alreadyRunning = streamSlot.withLock { $0.streamRunning }
        if activeStream != nil && alreadyRunning {
            return true
        }
        if isStartingStream {
            return false
        }

        isStartingStream = true
        defer { isStartingStream = false }

        // Clean up any stale stopped stream before creating a new one
        if let oldStream = activeStream {
            try? await oldStream.stopCapture()
            activeStream = nil
            streamDelegate = nil
        }

        do {
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
            let mainDisplayID = CGMainDisplayID()
            guard let display = content.displays.first(where: { $0.displayID == mainDisplayID }) ?? content.displays.first else {
                return false
            }

            let displayWidth = display.width
            let displayHeight = display.height
            let targetWidth = max(64, min(displayWidth, maxWidth))
            let scale = Double(targetWidth) / Double(max(displayWidth, 1))
            let targetHeight = max(64, Int((Double(displayHeight) * scale).rounded()))

            let filter = SCContentFilter(display: display, excludingWindows: [])
            let config = SCStreamConfiguration()
            config.width = targetWidth
            config.height = targetHeight
            config.minimumFrameInterval = CMTime(value: 1, timescale: CMTimeScale(max(1, min(fps, 60))))
            config.queueDepth = 3
            config.showsCursor = false
            config.capturesAudio = false
            config.pixelFormat = kCVPixelFormatType_32BGRA

            let delegate = StreamOutputDelegate(
                slotLock: streamSlot,
                displayWidth: displayWidth,
                displayHeight: displayHeight
            )
            let stream = SCStream(filter: filter, configuration: config, delegate: delegate)
            try stream.addStreamOutput(delegate, type: .screen, sampleHandlerQueue: streamQueue)
            try await stream.startCapture()

            self.activeStream = stream
            self.streamDelegate = delegate
            self.configuredMaxWidth = maxWidth
            streamSlot.withLock { state in
                state.streamRunning = true
                state.lastStreamError = nil
            }
            return true
        } catch {
            let msg = error.localizedDescription
            streamSlot.withLock { state in
                state.streamRunning = false
                state.lastStreamError = msg
            }
            return false
        }
    }

    public func stopStream() async {
        if let stream = activeStream {
            try? await stream.stopCapture()
        }
        activeStream = nil
        streamDelegate = nil
        streamSlot.withLock { state in
            state.streamRunning = false
            state.latestFrame = nil
        }
    }

    public func waitForWarmStream(timeoutMs: Int = 500) async -> Double {
        let startNs = DispatchTime.now().uptimeNanoseconds
        let deadlineNs = startNs + UInt64(max(0, timeoutMs)) * 1_000_000

        while DispatchTime.now().uptimeNanoseconds < deadlineNs {
            if streamSlot.withLock({ $0.latestFrame != nil }) {
                break
            }
            try? await Task.sleep(nanoseconds: 10_000_000) // 10 ms
        }
        return Self.elapsedMs(since: startNs)
    }

    public func captureFrame(
        quality: Double = 0.72,
        maxWidth: Int = 1280,
        gridCols: Int = 16,
        gridRows: Int = 9,
        includeImage: Bool = true,
        cropToDirtyRect: Bool = false,
        forceOneShot: Bool = false
    ) async -> CaptureFrameResult {
        let totalStart = DispatchTime.now().uptimeNanoseconds

        let streamAlreadyRunning = streamSlot.withLock { $0.streamRunning }
        guard streamAlreadyRunning || Self.hasPermission() else {
            return CaptureFrameResult(
                permitted: false,
                width: 0,
                height: 0,
                displayWidth: 0,
                displayHeight: 0,
                jpegBase64: nil,
                jpegBytes: 0,
                dirtyRect: nil,
                cropped: false,
                changedTiles: 0,
                totalTiles: gridCols * gridRows,
                changedRatio: 0,
                isFirstFrame: frameHistory.isEmpty,
                captureSource: "none",
                frameAgeMs: nil,
                captureMs: 0,
                deltaMs: 0,
                encodeMs: 0,
                elapsedMs: Self.elapsedMs(since: totalStart),
                error: "Screen Recording permission not granted. Enable Screen Recording for this terminal/binary in System Settings > Privacy & Security > Screen & System Audio Recording."
            )
        }

        // Lazily start background SCStream on first non-forced capture so subsequent frames hit the ring buffer
        if !forceOneShot && activeStream == nil && !isStartingStream {
            Task {
                await self.startStream(maxWidth: maxWidth)
            }
        }

        do {
            let captureStart = DispatchTime.now().uptimeNanoseconds
            let cgImage: CGImage
            let displayWidth: Int
            let displayHeight: Int
            let captureSource: String
            let frameAgeMs: Double?

            if !forceOneShot,
               let buffered = streamSlot.withLock({ $0.latestFrame }),
               let streamImage = Self.makeCGImage(from: buffered.bufferBox.pixelBuffer) {
                let nowNs = DispatchTime.now().uptimeNanoseconds
                let ageNs = nowNs >= buffered.capturedAtNs ? (nowNs - buffered.capturedAtNs) : 0
                frameAgeMs = Self.round2(Double(ageNs) / 1_000_000.0)
                displayWidth = buffered.displayWidth
                displayHeight = buffered.displayHeight
                if maxWidth > 0 && streamImage.width > maxWidth,
                   let scaled = Self.resizeCGImage(streamImage, maxWidth: maxWidth) {
                    cgImage = scaled
                } else {
                    cgImage = streamImage
                }
                captureSource = "sc_stream"
            } else {
                let oneShot = try await Self.captureOneShot(maxWidth: maxWidth)
                cgImage = oneShot.image
                displayWidth = oneShot.displayWidth
                displayHeight = oneShot.displayHeight
                captureSource = forceOneShot ? "sc_screenshot" : "sc_screenshot_fallback"
                frameAgeMs = 0
            }

            let captureMs = Self.elapsedMs(since: captureStart)

            // Delta calculation using rolling luma frame buffer
            let deltaStart = DispatchTime.now().uptimeNanoseconds
            let safeCols = max(1, min(gridCols, 64))
            let safeRows = max(1, min(gridRows, 64))
            let totalTiles = safeCols * safeRows
            let currentSample = Self.extractLumaSample(from: cgImage, targetWidth: 320)
            let previousSample = frameHistory.last

            let isFirstFrame: Bool
            let changedTiles: Int
            let dirtyRect: RectDTO?

            if let prev = previousSample,
               prev.width == currentSample.width,
               prev.height == currentSample.height {
                isFirstFrame = false
                let delta = Self.computeTileDelta(
                    previous: prev,
                    current: currentSample,
                    cols: safeCols,
                    rows: safeRows,
                    displayWidth: displayWidth,
                    displayHeight: displayHeight,
                    threshold: 8.0
                )
                changedTiles = delta.changedTiles
                dirtyRect = delta.dirtyRect
            } else {
                isFirstFrame = true
                changedTiles = totalTiles
                dirtyRect = RectDTO(x: 0, y: 0, w: Double(displayWidth), h: Double(displayHeight))
            }

            frameHistory.append(currentSample)
            if frameHistory.count > maxHistoryFrames {
                frameHistory.removeFirst(frameHistory.count - maxHistoryFrames)
            }
            let deltaMs = Self.elapsedMs(since: deltaStart)

            // Optional dirty-rect crop
            var imageToEncode = cgImage
            var didCrop = false
            if cropToDirtyRect,
               !isFirstFrame,
               let rect = dirtyRect,
               rect.w > 0,
               rect.h > 0,
               displayWidth > 0,
               displayHeight > 0 {
                let scaleX = Double(cgImage.width) / Double(displayWidth)
                let scaleY = Double(cgImage.height) / Double(displayHeight)
                let fullBounds = CGRect(x: 0, y: 0, width: cgImage.width, height: cgImage.height)
                let pixelRect = CGRect(
                    x: floor(rect.x * scaleX),
                    y: floor(rect.y * scaleY),
                    width: ceil(rect.w * scaleX),
                    height: ceil(rect.h * scaleY)
                ).intersection(fullBounds)

                if !pixelRect.isEmpty,
                   (Int(pixelRect.width) < cgImage.width || Int(pixelRect.height) < cgImage.height),
                   let croppedImage = cgImage.cropping(to: pixelRect) {
                    imageToEncode = croppedImage
                    didCrop = true
                }
            }

            // JPEG encoding
            let encodeStart = DispatchTime.now().uptimeNanoseconds
            let clampedQuality = max(0.1, min(1.0, quality))
            let jpegData = Self.encodeJPEG(imageToEncode, quality: clampedQuality)
            let encodeMs = Self.elapsedMs(since: encodeStart)

            let changedRatio = totalTiles > 0 ? Self.round4(Double(changedTiles) / Double(totalTiles)) : 0.0
            let totalMs = Self.elapsedMs(since: totalStart)

            return CaptureFrameResult(
                permitted: true,
                width: imageToEncode.width,
                height: imageToEncode.height,
                displayWidth: displayWidth,
                displayHeight: displayHeight,
                jpegBase64: includeImage ? jpegData?.base64EncodedString() : nil,
                jpegBytes: jpegData?.count ?? 0,
                dirtyRect: dirtyRect,
                cropped: didCrop,
                changedTiles: changedTiles,
                totalTiles: totalTiles,
                changedRatio: changedRatio,
                isFirstFrame: isFirstFrame,
                captureSource: captureSource,
                frameAgeMs: frameAgeMs,
                captureMs: captureMs,
                deltaMs: deltaMs,
                encodeMs: encodeMs,
                elapsedMs: totalMs,
                error: jpegData == nil ? "JPEG encoding failed" : nil
            )
        } catch {
            return CaptureFrameResult(
                permitted: Self.hasPermission(),
                width: 0,
                height: 0,
                displayWidth: 0,
                displayHeight: 0,
                jpegBase64: nil,
                jpegBytes: 0,
                dirtyRect: nil,
                cropped: false,
                changedTiles: 0,
                totalTiles: gridCols * gridRows,
                changedRatio: 0,
                isFirstFrame: frameHistory.isEmpty,
                captureSource: forceOneShot ? "sc_screenshot" : "sc_screenshot_fallback",
                frameAgeMs: nil,
                captureMs: 0,
                deltaMs: 0,
                encodeMs: 0,
                elapsedMs: Self.elapsedMs(since: totalStart),
                error: "ScreenCaptureKit error: \(error.localizedDescription)"
            )
        }
    }

    // MARK: - Private Helpers

    private static func captureOneShot(maxWidth: Int) async throws -> (image: CGImage, displayWidth: Int, displayHeight: Int) {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        let mainDisplayID = CGMainDisplayID()
        guard let display = content.displays.first(where: { $0.displayID == mainDisplayID }) ?? content.displays.first else {
            throw NSError(domain: "OpenDiveHost", code: 2, userInfo: [NSLocalizedDescriptionKey: "No display available for ScreenCaptureKit."])
        }

        let displayWidth = display.width
        let displayHeight = display.height
        let targetWidth = max(64, min(displayWidth, maxWidth))
        let scale = Double(targetWidth) / Double(max(displayWidth, 1))
        let targetHeight = max(64, Int((Double(displayHeight) * scale).rounded()))

        let filter = SCContentFilter(display: display, excludingWindows: [])
        let config = SCStreamConfiguration()
        config.width = targetWidth
        config.height = targetHeight
        config.showsCursor = false
        config.capturesAudio = false
        config.pixelFormat = kCVPixelFormatType_32BGRA

        let cgImage = try await SCScreenshotManager.captureImage(
            contentFilter: filter,
            configuration: config
        )
        return (cgImage, displayWidth, displayHeight)
    }

    private static func makeCGImage(from pixelBuffer: CVPixelBuffer) -> CGImage? {
        var cgImage: CGImage?
        let status = VTCreateCGImageFromCVPixelBuffer(pixelBuffer, options: nil, imageOut: &cgImage)
        if status == noErr, let cgImage {
            return cgImage
        }

        // Fallback via CGContext copy if VideoToolbox conversion fails
        CVPixelBufferLockBaseAddress(pixelBuffer, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(pixelBuffer, .readOnly) }

        guard let baseAddress = CVPixelBufferGetBaseAddress(pixelBuffer) else {
            return nil
        }
        let width = CVPixelBufferGetWidth(pixelBuffer)
        let height = CVPixelBufferGetHeight(pixelBuffer)
        let bytesPerRow = CVPixelBufferGetBytesPerRow(pixelBuffer)
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        let bitmapInfo = CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue

        guard let ctx = CGContext(
            data: baseAddress,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: bytesPerRow,
            space: colorSpace,
            bitmapInfo: bitmapInfo
        ) else {
            return nil
        }
        return ctx.makeImage()
    }

    private static func resizeCGImage(_ image: CGImage, maxWidth: Int) -> CGImage? {
        guard maxWidth > 0, image.width > maxWidth else { return image }
        let targetW = max(64, maxWidth)
        let targetH = max(64, Int((Double(image.height) * Double(targetW) / Double(image.width)).rounded()))
        let colorSpace = image.colorSpace ?? CGColorSpaceCreateDeviceRGB()
        let bitmapInfo = CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue
        guard let ctx = CGContext(
            data: nil,
            width: targetW,
            height: targetH,
            bitsPerComponent: 8,
            bytesPerRow: 0,
            space: colorSpace,
            bitmapInfo: bitmapInfo
        ) else {
            return nil
        }
        ctx.interpolationQuality = .medium
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: targetW, height: targetH))
        return ctx.makeImage()
    }

    private static func extractLumaSample(from image: CGImage, targetWidth: Int) -> FrameSample {
        let srcW = max(image.width, 1)
        let srcH = max(image.height, 1)
        let sampleW = min(srcW, targetWidth)
        let sampleH = max(1, Int((Double(srcH) * Double(sampleW) / Double(srcW)).rounded()))

        var buffer = [UInt8](repeating: 0, count: sampleW * sampleH)
        let colorSpace = CGColorSpaceCreateDeviceGray()
        buffer.withUnsafeMutableBytes { rawPtr in
            if let baseAddr = rawPtr.baseAddress,
               let ctx = CGContext(
                   data: baseAddr,
                   width: sampleW,
                   height: sampleH,
                   bitsPerComponent: 8,
                   bytesPerRow: sampleW,
                   space: colorSpace,
                   bitmapInfo: CGImageAlphaInfo.none.rawValue
               ) {
                ctx.interpolationQuality = .low
                ctx.draw(image, in: CGRect(x: 0, y: 0, width: sampleW, height: sampleH))
            }
        }
        return FrameSample(width: sampleW, height: sampleH, luma: buffer)
    }

    private static func computeTileDelta(
        previous: FrameSample,
        current: FrameSample,
        cols: Int,
        rows: Int,
        displayWidth: Int,
        displayHeight: Int,
        threshold: Double
    ) -> (changedTiles: Int, dirtyRect: RectDTO?) {
        let w = current.width
        let h = current.height
        var changedCount = 0
        var minCol = cols
        var minRow = rows
        var maxCol = -1
        var maxRow = -1

        for r in 0..<rows {
            let y0 = (r * h) / rows
            let y1 = max(y0 + 1, ((r + 1) * h) / rows)
            for c in 0..<cols {
                let x0 = (c * w) / cols
                let x1 = max(x0 + 1, ((c + 1) * w) / cols)

                var diffSum = 0
                var pixelCount = 0
                for y in y0..<min(y1, h) {
                    let rowOffset = y * w
                    for x in x0..<min(x1, w) {
                        let idx = rowOffset + x
                        let d = Int(current.luma[idx]) - Int(previous.luma[idx])
                        diffSum += d < 0 ? -d : d
                        pixelCount += 1
                    }
                }

                let meanDiff = pixelCount > 0 ? Double(diffSum) / Double(pixelCount) : 0.0
                if meanDiff >= threshold {
                    changedCount += 1
                    if c < minCol { minCol = c }
                    if r < minRow { minRow = r }
                    if c > maxCol { maxCol = c }
                    if r > maxRow { maxRow = r }
                }
            }
        }

        guard changedCount > 0 else {
            return (0, nil)
        }

        let tileDisplayW = Double(displayWidth) / Double(cols)
        let tileDisplayH = Double(displayHeight) / Double(rows)
        let rect = RectDTO(
            x: round2(Double(minCol) * tileDisplayW),
            y: round2(Double(minRow) * tileDisplayH),
            w: round2(Double(maxCol - minCol + 1) * tileDisplayW),
            h: round2(Double(maxRow - minRow + 1) * tileDisplayH)
        )
        return (changedCount, rect)
    }

    private static func encodeJPEG(_ image: CGImage, quality: Double) -> Data? {
        let data = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(
            data as CFMutableData,
            UTType.jpeg.identifier as CFString,
            1,
            nil
        ) else {
            return nil
        }
        let options: [CFString: Any] = [
            kCGImageDestinationLossyCompressionQuality: quality
        ]
        CGImageDestinationAddImage(dest, image, options as CFDictionary)
        guard CGImageDestinationFinalize(dest) else {
            return nil
        }
        return data as Data
    }

    private static func round2(_ value: Double) -> Double {
        (value * 100.0).rounded() / 100.0
    }

    private static func round4(_ value: Double) -> Double {
        (value * 10_000.0).rounded() / 10_000.0
    }

    private static func elapsedMs(since startNs: UInt64) -> Double {
        let diff = DispatchTime.now().uptimeNanoseconds - startNs
        return ((Double(diff) / 1_000_000.0) * 100.0).rounded() / 100.0
    }
}
