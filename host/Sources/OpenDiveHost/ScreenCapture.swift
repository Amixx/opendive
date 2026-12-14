import CoreGraphics
import Foundation
import ImageIO
import ScreenCaptureKit
import UniformTypeIdentifiers

public struct CaptureFrameResult: Sendable, Codable {
    public let permitted: Bool
    public let width: Int
    public let height: Int
    public let displayWidth: Int
    public let displayHeight: Int
    public let jpegBase64: String?
    public let jpegBytes: Int
    public let dirtyRect: RectDTO?
    public let changedTiles: Int
    public let totalTiles: Int
    public let changedRatio: Double
    public let isFirstFrame: Bool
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
        changedTiles: Int,
        totalTiles: Int,
        changedRatio: Double,
        isFirstFrame: Bool,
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
        self.changedTiles = changedTiles
        self.totalTiles = totalTiles
        self.changedRatio = changedRatio
        self.isFirstFrame = isFirstFrame
        self.captureMs = captureMs
        self.deltaMs = deltaMs
        self.encodeMs = encodeMs
        self.elapsedMs = elapsedMs
        self.error = error
    }
}

public actor ScreenCaptureManager {
    private struct FrameSample: Sendable {
        let width: Int
        let height: Int
        let luma: [UInt8]
    }

    private var frameHistory: [FrameSample] = []
    private let maxHistoryFrames: Int = 4

    public init() {}

    public static func hasPermission() -> Bool {
        CGPreflightScreenCaptureAccess()
    }

    public func resetBuffer() {
        frameHistory.removeAll()
    }

    public func captureFrame(
        quality: Double = 0.72,
        maxWidth: Int = 1280,
        gridCols: Int = 16,
        gridRows: Int = 9,
        includeImage: Bool = true
    ) async -> CaptureFrameResult {
        let totalStart = DispatchTime.now().uptimeNanoseconds

        guard Self.hasPermission() else {
            return CaptureFrameResult(
                permitted: false,
                width: 0,
                height: 0,
                displayWidth: 0,
                displayHeight: 0,
                jpegBase64: nil,
                jpegBytes: 0,
                dirtyRect: nil,
                changedTiles: 0,
                totalTiles: gridCols * gridRows,
                changedRatio: 0,
                isFirstFrame: frameHistory.isEmpty,
                captureMs: 0,
                deltaMs: 0,
                encodeMs: 0,
                elapsedMs: Self.elapsedMs(since: totalStart),
                error: "Screen Recording permission not granted. Enable Screen Recording for this terminal/binary in System Settings > Privacy & Security > Screen & System Audio Recording."
            )
        }

        do {
            let captureStart = DispatchTime.now().uptimeNanoseconds
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
            let mainDisplayID = CGMainDisplayID()
            guard let display = content.displays.first(where: { $0.displayID == mainDisplayID }) ?? content.displays.first else {
                return CaptureFrameResult(
                    permitted: true,
                    width: 0,
                    height: 0,
                    displayWidth: 0,
                    displayHeight: 0,
                    jpegBase64: nil,
                    jpegBytes: 0,
                    dirtyRect: nil,
                    changedTiles: 0,
                    totalTiles: gridCols * gridRows,
                    changedRatio: 0,
                    isFirstFrame: frameHistory.isEmpty,
                    captureMs: Self.elapsedMs(since: captureStart),
                    deltaMs: 0,
                    encodeMs: 0,
                    elapsedMs: Self.elapsedMs(since: totalStart),
                    error: "No display available for ScreenCaptureKit."
                )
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
            config.showsCursor = true
            config.capturesAudio = false
            config.pixelFormat = kCVPixelFormatType_32BGRA

            let cgImage = try await SCScreenshotManager.captureImage(
                contentFilter: filter,
                configuration: config
            )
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

            // JPEG encoding
            let encodeStart = DispatchTime.now().uptimeNanoseconds
            let clampedQuality = max(0.1, min(1.0, quality))
            let jpegData = Self.encodeJPEG(cgImage, quality: clampedQuality)
            let encodeMs = Self.elapsedMs(since: encodeStart)

            let changedRatio = totalTiles > 0 ? Self.round4(Double(changedTiles) / Double(totalTiles)) : 0.0
            let totalMs = Self.elapsedMs(since: totalStart)

            return CaptureFrameResult(
                permitted: true,
                width: cgImage.width,
                height: cgImage.height,
                displayWidth: displayWidth,
                displayHeight: displayHeight,
                jpegBase64: includeImage ? jpegData?.base64EncodedString() : nil,
                jpegBytes: jpegData?.count ?? 0,
                dirtyRect: dirtyRect,
                changedTiles: changedTiles,
                totalTiles: totalTiles,
                changedRatio: changedRatio,
                isFirstFrame: isFirstFrame,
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
                changedTiles: 0,
                totalTiles: gridCols * gridRows,
                changedRatio: 0,
                isFirstFrame: frameHistory.isEmpty,
                captureMs: 0,
                deltaMs: 0,
                encodeMs: 0,
                elapsedMs: Self.elapsedMs(since: totalStart),
                error: "ScreenCaptureKit error: \(error.localizedDescription)"
            )
        }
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
