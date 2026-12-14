import AppKit
import Foundation

@MainActor
private final class OverlayCanvasView: NSView {
    var commands: [OverlayCommand] = []

    override var isFlipped: Bool { true }
    override var isOpaque: Bool { false }

    override func draw(_ dirtyRect: NSRect) {
        NSColor.clear.setFill()
        dirtyRect.fill()

        guard let ctx = NSGraphicsContext.current?.cgContext else { return }

        for cmd in commands {
            let color = Self.parseColor(cmd.color) ?? NSColor(red: 0.0, green: 0.90, blue: 1.0, alpha: 1.0)
            let lineWidth = CGFloat(cmd.strokeWidth ?? 2.5)
            let fillAlpha = CGFloat(cmd.fillAlpha ?? 0.14)

            switch cmd.type.lowercased() {
            case "circle":
                let cx = CGFloat(cmd.x ?? 0)
                let cy = CGFloat(cmd.y ?? 0)
                let radius = CGFloat(cmd.radius ?? 18)
                let rect = CGRect(x: cx - radius, y: cy - radius, width: radius * 2, height: radius * 2)
                ctx.saveGState()
                ctx.setFillColor(color.withAlphaComponent(fillAlpha).cgColor)
                ctx.fillEllipse(in: rect)
                ctx.setStrokeColor(color.cgColor)
                ctx.setLineWidth(lineWidth)
                ctx.strokeEllipse(in: rect)
                ctx.restoreGState()

            case "rect":
                let rect = CGRect(
                    x: CGFloat(cmd.x ?? 0),
                    y: CGFloat(cmd.y ?? 0),
                    width: CGFloat(cmd.w ?? 100),
                    height: CGFloat(cmd.h ?? 40)
                )
                let path = NSBezierPath(roundedRect: rect, xRadius: 6, yRadius: 6)
                color.withAlphaComponent(fillAlpha).setFill()
                path.fill()
                color.setStroke()
                path.lineWidth = lineWidth
                path.stroke()

            case "label":
                let text = cmd.text ?? ""
                guard !text.isEmpty else { continue }
                let x = CGFloat(cmd.x ?? 0)
                let y = CGFloat(cmd.y ?? 0)
                let attrs: [NSAttributedString.Key: Any] = [
                    .font: NSFont.systemFont(ofSize: 13, weight: .semibold),
                    .foregroundColor: NSColor.white
                ]
                let nsText = text as NSString
                let size = nsText.size(withAttributes: attrs)
                let padX: CGFloat = 8
                let padY: CGFloat = 4
                let bgRect = CGRect(x: x, y: y, width: size.width + padX * 2, height: size.height + padY * 2)
                let bgPath = NSBezierPath(roundedRect: bgRect, xRadius: 6, yRadius: 6)
                NSColor.black.withAlphaComponent(0.78).setFill()
                bgPath.fill()
                color.setStroke()
                bgPath.lineWidth = 1.25
                bgPath.stroke()
                nsText.draw(at: CGPoint(x: x + padX, y: y + padY), withAttributes: attrs)

            case "status_pill":
                let text = cmd.text ?? "OpenDive Active"
                let attrs: [NSAttributedString.Key: Any] = [
                    .font: NSFont.systemFont(ofSize: 13, weight: .semibold),
                    .foregroundColor: NSColor.white
                ]
                let nsText = text as NSString
                let textSize = nsText.size(withAttributes: attrs)
                let dotDiameter: CGFloat = 8
                let padX: CGFloat = 14
                let padY: CGFloat = 8
                let pillW = textSize.width + padX * 2 + dotDiameter + 8
                let pillH = textSize.height + padY * 2
                let defaultX = (bounds.width - pillW) / 2.0
                let x = CGFloat(cmd.x ?? Double(defaultX))
                let y = CGFloat(cmd.y ?? 16.0)
                let pillRect = CGRect(x: x, y: y, width: pillW, height: pillH)
                let pillPath = NSBezierPath(roundedRect: pillRect, xRadius: pillH / 2.0, yRadius: pillH / 2.0)

                NSColor(white: 0.08, alpha: 0.86).setFill()
                pillPath.fill()
                color.withAlphaComponent(0.9).setStroke()
                pillPath.lineWidth = 1.5
                pillPath.stroke()

                let dotRect = CGRect(
                    x: x + padX,
                    y: y + (pillH - dotDiameter) / 2.0,
                    width: dotDiameter,
                    height: dotDiameter
                )
                ctx.saveGState()
                ctx.setFillColor(color.cgColor)
                ctx.fillEllipse(in: dotRect)
                ctx.restoreGState()

                nsText.draw(
                    at: CGPoint(x: x + padX + dotDiameter + 8, y: y + padY),
                    withAttributes: attrs
                )

            case "clear":
                continue

            default:
                continue
            }
        }
    }

    private static func parseColor(_ raw: String?) -> NSColor? {
        guard let raw = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return nil
        }
        switch raw.lowercased() {
        case "cyan": return .systemTeal
        case "green": return .systemGreen
        case "red": return .systemRed
        case "yellow": return .systemYellow
        case "orange": return .systemOrange
        case "blue": return .systemBlue
        case "purple": return .systemPurple
        case "white": return .white
        default: break
        }
        var hex = raw
        if hex.hasPrefix("#") {
            hex.removeFirst()
        }
        guard hex.count == 6 || hex.count == 8, let value = UInt64(hex, radix: 16) else {
            return nil
        }
        if hex.count == 6 {
            let r = CGFloat((value >> 16) & 0xFF) / 255.0
            let g = CGFloat((value >> 8) & 0xFF) / 255.0
            let b = CGFloat(value & 0xFF) / 255.0
            return NSColor(red: r, green: g, blue: b, alpha: 1.0)
        } else {
            let r = CGFloat((value >> 24) & 0xFF) / 255.0
            let g = CGFloat((value >> 16) & 0xFF) / 255.0
            let b = CGFloat((value >> 8) & 0xFF) / 255.0
            let a = CGFloat(value & 0xFF) / 255.0
            return NSColor(red: r, green: g, blue: b, alpha: a)
        }
    }
}

@MainActor
public final class OverlayController {
    private var window: NSWindow?
    private var canvasView: OverlayCanvasView?

    public init() {}

    public func ensureWindow() -> Double {
        let start = DispatchTime.now().uptimeNanoseconds
        if window != nil {
            return Self.elapsedMs(since: start)
        }

        let frame = NSScreen.main?.frame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let win = NSWindow(
            contentRect: frame,
            styleMask: [.borderless],
            backing: .buffered,
            defer: false
        )
        win.isOpaque = false
        win.backgroundColor = .clear
        win.hasShadow = false
        win.ignoresMouseEvents = true
        win.level = .screenSaver
        win.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        win.isReleasedWhenClosed = false

        let view = OverlayCanvasView(frame: NSRect(origin: .zero, size: frame.size))
        view.autoresizingMask = [.width, .height]
        win.contentView = view
        win.orderFrontRegardless()

        self.window = win
        self.canvasView = view
        return Self.elapsedMs(since: start)
    }

    public func draw(commands: [OverlayCommand], replace: Bool = true) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        _ = ensureWindow()
        guard let canvasView = self.canvasView else {
            return ActionAck(ok: false, elapsedMs: Self.elapsedMs(since: start), detail: "Overlay canvas unavailable")
        }

        if commands.contains(where: { $0.type.lowercased() == "clear" }) {
            let remaining = commands.filter { $0.type.lowercased() != "clear" }
            canvasView.commands = remaining
        } else if replace {
            canvasView.commands = commands
        } else {
            canvasView.commands.append(contentsOf: commands)
        }

        canvasView.needsDisplay = true
        canvasView.displayIfNeeded()
        window?.orderFrontRegardless()

        return ActionAck(
            ok: true,
            elapsedMs: Self.elapsedMs(since: start),
            detail: "Rendered \(canvasView.commands.count) overlay command(s)"
        )
    }

    public func clear() -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        if let canvasView = self.canvasView {
            canvasView.commands.removeAll()
            canvasView.needsDisplay = true
            canvasView.displayIfNeeded()
        }
        return ActionAck(ok: true, elapsedMs: Self.elapsedMs(since: start), detail: "Overlay cleared")
    }

    public func close() {
        window?.orderOut(nil)
        window?.close()
        window = nil
        canvasView = nil
    }

    private static func elapsedMs(since startNs: UInt64) -> Double {
        let diff = DispatchTime.now().uptimeNanoseconds - startNs
        return ((Double(diff) / 1_000_000.0) * 100.0).rounded() / 100.0
    }
}
