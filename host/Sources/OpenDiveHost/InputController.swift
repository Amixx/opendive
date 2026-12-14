import AppKit
import CoreGraphics
import Foundation
import os

public enum MouseButtonType: String, Sendable, Codable {
    case left
    case right
    case center
}

public struct OverrideStatus: Sendable, Codable {
    public let overridden: Bool
    public let timestamp: Double?
    public let thresholdPixels: Double
    public let monitorMode: String
    public let syntheticTagHex: String

    public init(
        overridden: Bool,
        timestamp: Double?,
        thresholdPixels: Double,
        monitorMode: String,
        syntheticTagHex: String = "0x4F504456"
    ) {
        self.overridden = overridden
        self.timestamp = timestamp
        self.thresholdPixels = thresholdPixels
        self.monitorMode = monitorMode
        self.syntheticTagHex = syntheticTagHex
    }
}

public final class InputController: @unchecked Sendable {
    public static let syntheticEventTag: Int64 = 0x4F504456 // "OPDV"

    private struct OverrideState: Sendable {
        var overridden: Bool = false
        var lastOverrideTimestamp: Double? = nil
        var lastPoint: CGPoint? = nil
        var accumulatedDistance: Double = 0
        var thresholdPixels: Double = 24.0
        var monitorMode: String = "inactive"
    }

    private let stateLock = OSAllocatedUnfairLock(initialState: OverrideState())
    private let bargeInProviderLock = OSAllocatedUnfairLock<(@Sendable () -> String)?>(initialState: nil)
    private var tapThread: Thread?
    private var tapRunLoop: CFRunLoop?
    private var eventTap: CFMachPort?
    private var nsGlobalMonitor: Any?

    public init(thresholdPixels: Double = 24.0) {
        stateLock.withLock { state in
            state.thresholdPixels = thresholdPixels
        }
    }

    deinit {
        stopOverrideMonitor()
    }

    // MARK: - Physical Mouse Override Monitor

    public func startOverrideMonitor() {
        let alreadyActive = stateLock.withLock { $0.monitorMode != "inactive" }
        guard !alreadyActive else { return }

        // Prefer CGEventTap (sees eventSourceUserData directly)
        let eventMask: CGEventMask =
            (1 << CGEventType.mouseMoved.rawValue) |
            (1 << CGEventType.leftMouseDragged.rawValue) |
            (1 << CGEventType.rightMouseDragged.rawValue) |
            (1 << CGEventType.otherMouseDragged.rawValue)

        let selfPtr = Unmanaged.passUnretained(self).toOpaque()
        let callback: CGEventTapCallBack = { _, type, event, userInfo in
            guard let userInfo = userInfo else {
                return Unmanaged.passUnretained(event)
            }
            let controller = Unmanaged<InputController>.fromOpaque(userInfo).takeUnretainedValue()
            if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
                if let tap = controller.eventTap {
                    CGEvent.tapEnable(tap: tap, enable: true)
                }
                return Unmanaged.passUnretained(event)
            }

            let userData = event.getIntegerValueField(.eventSourceUserData)
            if userData != InputController.syntheticEventTag {
                let loc = event.location
                controller.recordPhysicalMouseSample(point: loc)
            }
            return Unmanaged.passUnretained(event)
        }

        if let tap = CGEvent.tapCreate(
            tap: .cgSessionEventTap,
            place: .headInsertEventTap,
            options: .listenOnly,
            eventsOfInterest: eventMask,
            callback: callback,
            userInfo: selfPtr
        ) {
            self.eventTap = tap
            stateLock.withLock { $0.monitorMode = "cg_event_tap" }

            let thread = Thread { [weak self] in
                guard let self = self, let tap = self.eventTap else { return }
                let source = CFMachPortCreateRunLoopSource(kCFAllocatorDefault, tap, 0)
                let runLoop = CFRunLoopGetCurrent()
                self.tapRunLoop = runLoop
                CFRunLoopAddSource(runLoop, source, .commonModes)
                CGEvent.tapEnable(tap: tap, enable: true)
                CFRunLoopRun()
            }
            thread.name = "opendive.override-monitor"
            thread.start()
            self.tapThread = thread
            return
        }

        // Fallback to NSEvent global monitor on MainActor
        Task { @MainActor [weak self] in
            guard let self = self else { return }
            let monitor = NSEvent.addGlobalMonitorForEvents(
                matching: [.mouseMoved, .leftMouseDragged, .rightMouseDragged]
            ) { [weak self] nsEvent in
                guard let self = self else { return }
                if let cgEvent = nsEvent.cgEvent {
                    let userData = cgEvent.getIntegerValueField(.eventSourceUserData)
                    if userData == InputController.syntheticEventTag {
                        return
                    }
                    self.recordPhysicalMouseSample(point: cgEvent.location)
                } else {
                    self.recordPhysicalMouseSample(point: nsEvent.locationInWindow)
                }
            }
            self.nsGlobalMonitor = monitor
            let mode = monitor != nil ? "ns_global_monitor" : "unavailable"
            self.stateLock.withLock { state in
                state.monitorMode = mode
            }
        }
    }

    public func stopOverrideMonitor() {
        if let runLoop = tapRunLoop {
            CFRunLoopStop(runLoop)
            tapRunLoop = nil
        }
        if let tap = eventTap {
            CGEvent.tapEnable(tap: tap, enable: false)
            eventTap = nil
        }
        tapThread = nil

        if let monitor = nsGlobalMonitor {
            nsGlobalMonitor = nil
            NSEvent.removeMonitor(monitor)
        }
        stateLock.withLock { $0.monitorMode = "inactive" }
    }

    private func recordPhysicalMouseSample(point: CGPoint) {
        stateLock.withLock { state in
            if let prev = state.lastPoint {
                let dx = Double(point.x - prev.x)
                let dy = Double(point.y - prev.y)
                let dist = (dx * dx + dy * dy).squareRoot()
                state.accumulatedDistance += dist
                if state.accumulatedDistance >= state.thresholdPixels {
                    state.overridden = true
                    state.lastOverrideTimestamp = Date().timeIntervalSince1970
                }
            }
            state.lastPoint = point
        }
    }

    public func overrideStatus() -> OverrideStatus {
        stateLock.withLock { state in
            OverrideStatus(
                overridden: state.overridden,
                timestamp: state.lastOverrideTimestamp,
                thresholdPixels: state.thresholdPixels,
                monitorMode: state.monitorMode
            )
        }
    }

    public func resetOverride() -> OverrideStatus {
        stateLock.withLock { state in
            state.overridden = false
            state.lastOverrideTimestamp = nil
            state.lastPoint = nil
            state.accumulatedDistance = 0
            return OverrideStatus(
                overridden: state.overridden,
                timestamp: state.lastOverrideTimestamp,
                thresholdPixels: state.thresholdPixels,
                monitorMode: state.monitorMode
            )
        }
    }

    public func setBargeInStateProvider(_ provider: (@Sendable () -> String)?) {
        bargeInProviderLock.withLock { $0 = provider }
    }

    private func checkBargeInBlock(startNs: UInt64) -> ActionAck? {
        let provider = bargeInProviderLock.withLock { $0 }
        guard let state = provider?(), state != "none" else {
            return nil
        }
        return ActionAck(
            ok: false,
            elapsedMs: Self.elapsedMs(since: startNs),
            detail: "Input blocked due to voice barge-in state: \(state)"
        )
    }

    // MARK: - Synthetic Input Injection

    public func move(x: Double, y: Double) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        if let blocked = checkBargeInBlock(startNs: start) { return blocked }
        let point = CGPoint(x: x, y: y)
        let source = CGEventSource(stateID: .hidSystemState)
        if let event = CGEvent(mouseEventSource: source, mouseType: .mouseMoved, mouseCursorPosition: point, mouseButton: .left) {
            tagAndPost(event)
            return ActionAck(ok: true, elapsedMs: Self.elapsedMs(since: start))
        }
        return ActionAck(ok: false, elapsedMs: Self.elapsedMs(since: start), detail: "Failed to create mouseMoved CGEvent")
    }

    public func click(x: Double, y: Double, button: MouseButtonType = .left) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        if let blocked = checkBargeInBlock(startNs: start) { return blocked }
        let point = CGPoint(x: x, y: y)
        let source = CGEventSource(stateID: .hidSystemState)
        let (downType, upType, cgButton) = mouseTypes(for: button)

        guard let moveEvent = CGEvent(mouseEventSource: source, mouseType: .mouseMoved, mouseCursorPosition: point, mouseButton: cgButton),
              let downEvent = CGEvent(mouseEventSource: source, mouseType: downType, mouseCursorPosition: point, mouseButton: cgButton),
              let upEvent = CGEvent(mouseEventSource: source, mouseType: upType, mouseCursorPosition: point, mouseButton: cgButton) else {
            return ActionAck(ok: false, elapsedMs: Self.elapsedMs(since: start), detail: "Failed to create click CGEvent")
        }

        downEvent.setIntegerValueField(.mouseEventClickState, value: 1)
        upEvent.setIntegerValueField(.mouseEventClickState, value: 1)

        tagAndPost(moveEvent)
        tagAndPost(downEvent)
        usleep(15_000)
        tagAndPost(upEvent)

        return ActionAck(ok: true, elapsedMs: Self.elapsedMs(since: start))
    }

    public func doubleClick(x: Double, y: Double, button: MouseButtonType = .left) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        if let blocked = checkBargeInBlock(startNs: start) { return blocked }
        let point = CGPoint(x: x, y: y)
        let source = CGEventSource(stateID: .hidSystemState)
        let (downType, upType, cgButton) = mouseTypes(for: button)

        guard let moveEvent = CGEvent(mouseEventSource: source, mouseType: .mouseMoved, mouseCursorPosition: point, mouseButton: cgButton) else {
            return ActionAck(ok: false, elapsedMs: Self.elapsedMs(since: start), detail: "Failed to create move CGEvent")
        }
        tagAndPost(moveEvent)

        for clickState in Int64(1)...Int64(2) {
            guard let downEvent = CGEvent(mouseEventSource: source, mouseType: downType, mouseCursorPosition: point, mouseButton: cgButton),
                  let upEvent = CGEvent(mouseEventSource: source, mouseType: upType, mouseCursorPosition: point, mouseButton: cgButton) else {
                return ActionAck(ok: false, elapsedMs: Self.elapsedMs(since: start), detail: "Failed to create doubleClick CGEvent")
            }
            downEvent.setIntegerValueField(.mouseEventClickState, value: clickState)
            upEvent.setIntegerValueField(.mouseEventClickState, value: clickState)
            tagAndPost(downEvent)
            usleep(12_000)
            tagAndPost(upEvent)
            if clickState == 1 {
                usleep(25_000)
            }
        }

        return ActionAck(ok: true, elapsedMs: Self.elapsedMs(since: start))
    }

    public func scroll(dx: Double, dy: Double, x: Double? = nil, y: Double? = nil) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        if let blocked = checkBargeInBlock(startNs: start) { return blocked }
        if let x = x, let y = y {
            _ = move(x: x, y: y)
        }
        let source = CGEventSource(stateID: .hidSystemState)
        guard let event = CGEvent(
            scrollWheelEvent2Source: source,
            units: .pixel,
            wheelCount: 2,
            wheel1: Int32(dy.rounded()),
            wheel2: Int32(dx.rounded()),
            wheel3: 0
        ) else {
            return ActionAck(ok: false, elapsedMs: Self.elapsedMs(since: start), detail: "Failed to create scroll CGEvent")
        }
        tagAndPost(event)
        return ActionAck(ok: true, elapsedMs: Self.elapsedMs(since: start))
    }

    public func typeText(_ text: String, intervalMs: Int = 8) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        if let blocked = checkBargeInBlock(startNs: start) { return blocked }
        let source = CGEventSource(stateID: .hidSystemState)
        let sleepUs = UInt32(max(0, min(intervalMs, 200)) * 1000)

        for scalar in text.unicodeScalars {
            if let blocked = checkBargeInBlock(startNs: start) { return blocked }
            var utf16 = Array(String(scalar).utf16)
            guard let down = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: true),
                  let up = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: false) else {
                return ActionAck(ok: false, elapsedMs: Self.elapsedMs(since: start), detail: "Failed to create keyboard CGEvent")
            }
            down.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: &utf16)
            up.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: &utf16)
            tagAndPost(down)
            tagAndPost(up)
            if sleepUs > 0 {
                usleep(sleepUs)
            }
        }

        return ActionAck(ok: true, elapsedMs: Self.elapsedMs(since: start))
    }

    public func hotkey(keys: [String]) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        if let blocked = checkBargeInBlock(startNs: start) { return blocked }
        guard !keys.isEmpty else {
            return ActionAck(ok: false, elapsedMs: Self.elapsedMs(since: start), detail: "No keys provided")
        }

        var flags: CGEventFlags = []
        var primaryKeyCode: CGKeyCode?

        for rawKey in keys {
            let key = rawKey.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            switch key {
            case "cmd", "command", "meta", "super":
                flags.insert(.maskCommand)
            case "shift":
                flags.insert(.maskShift)
            case "alt", "option", "opt":
                flags.insert(.maskAlternate)
            case "ctrl", "control":
                flags.insert(.maskControl)
            case "fn":
                flags.insert(.maskSecondaryFn)
            default:
                if let code = Self.virtualKeyCode(for: key) {
                    primaryKeyCode = code
                } else {
                    return ActionAck(ok: false, elapsedMs: Self.elapsedMs(since: start), detail: "Unsupported key: \(rawKey)")
                }
            }
        }

        guard let keyCode = primaryKeyCode else {
            return ActionAck(ok: false, elapsedMs: Self.elapsedMs(since: start), detail: "No primary key specified in hotkey")
        }

        let source = CGEventSource(stateID: .hidSystemState)
        guard let down = CGEvent(keyboardEventSource: source, virtualKey: keyCode, keyDown: true),
              let up = CGEvent(keyboardEventSource: source, virtualKey: keyCode, keyDown: false) else {
            return ActionAck(ok: false, elapsedMs: Self.elapsedMs(since: start), detail: "Failed to create hotkey CGEvent")
        }
        down.flags = flags
        up.flags = flags
        tagAndPost(down)
        usleep(15_000)
        tagAndPost(up)

        return ActionAck(ok: true, elapsedMs: Self.elapsedMs(since: start))
    }

    // MARK: - Helpers

    private func tagAndPost(_ event: CGEvent) {
        event.setIntegerValueField(.eventSourceUserData, value: Self.syntheticEventTag)
        event.post(tap: .cghidEventTap)
    }

    private func mouseTypes(for button: MouseButtonType) -> (CGEventType, CGEventType, CGMouseButton) {
        switch button {
        case .left:
            return (.leftMouseDown, .leftMouseUp, .left)
        case .right:
            return (.rightMouseDown, .rightMouseUp, .right)
        case .center:
            return (.otherMouseDown, .otherMouseUp, .center)
        }
    }

    private static func virtualKeyCode(for key: String) -> CGKeyCode? {
        let map: [String: CGKeyCode] = [
            "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
            "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
            "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26,
            "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35,
            "return": 36, "enter": 36, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42,
            ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50,
            "delete": 51, "backspace": 51, "escape": 53, "esc": 53,
            "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
            "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
            "home": 115, "pageup": 116, "forwarddelete": 117, "end": 119, "pagedown": 121,
            "left": 123, "right": 124, "down": 125, "up": 126
        ]
        return map[key]
    }

    private static func elapsedMs(since startNs: UInt64) -> Double {
        let diff = DispatchTime.now().uptimeNanoseconds - startNs
        return ((Double(diff) / 1_000_000.0) * 100.0).rounded() / 100.0
    }
}
