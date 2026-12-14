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
    public let overrideReason: String?
    public let cancelGeneration: UInt64
    public let frontmostBundleId: String?
    public let timestamp: Double?
    public let thresholdPixels: Double
    public let monitorMode: String
    public let syntheticTagHex: String

    public init(
        overridden: Bool,
        overrideReason: String? = nil,
        cancelGeneration: UInt64 = 0,
        frontmostBundleId: String? = nil,
        timestamp: Double?,
        thresholdPixels: Double,
        monitorMode: String,
        syntheticTagHex: String = "0x4F504456"
    ) {
        self.overridden = overridden
        self.overrideReason = overrideReason
        self.cancelGeneration = cancelGeneration
        self.frontmostBundleId = frontmostBundleId
        self.timestamp = timestamp
        self.thresholdPixels = thresholdPixels
        self.monitorMode = monitorMode
        self.syntheticTagHex = syntheticTagHex
    }
}

public final class InputController: @unchecked Sendable {
    public static let syntheticEventTag: Int64 = 0x4F504456 // "OPDV"

    private struct PointerRingBuffer: Sendable {
        static let capacity = 128
        static let minIntervalMs: Int64 = 30
        static let dwellRadiusPx: Double = 16.0

        private var storage: [PointerSample?] = Array(repeating: nil, count: capacity)
        private var head: Int = 0
        private var count: Int = 0
        private var lastTimestampMs: Int64 = 0

        var isEmpty: Bool { count == 0 }

        mutating func append(x: Double, y: Double, timestampMs: Int64, force: Bool = false) {
            if !force && count > 0 && (timestampMs - lastTimestampMs) < Self.minIntervalMs {
                return
            }
            storage[head] = PointerSample(x: x, y: y, timestampMs: timestampMs)
            head = (head + 1) % Self.capacity
            if count < Self.capacity {
                count += 1
            }
            lastTimestampMs = timestampMs
        }

        func allOrderedSamples() -> [PointerSample] {
            guard count > 0 else { return [] }
            var result: [PointerSample] = []
            result.reserveCapacity(count)
            let start = (head - count + Self.capacity) % Self.capacity
            for i in 0..<count {
                let idx = (start + i) % Self.capacity
                if let sample = storage[idx] {
                    result.append(sample)
                }
            }
            return result
        }
    }

    private struct OverrideState: Sendable {
        var overridden: Bool = false
        var overrideReason: String? = nil
        var cancelGeneration: UInt64 = 0
        var lastCancelReason: String? = nil
        var frontmostBundleId: String? = nil
        var lastOverrideTimestamp: Double? = nil
        var lastPoint: CGPoint? = nil
        var accumulatedDistance: Double = 0
        var thresholdPixels: Double = 24.0
        var monitorMode: String = "inactive"
        var pointerRing = PointerRingBuffer()
    }

    private let stateLock = OSAllocatedUnfairLock(initialState: OverrideState())
    private let bargeInProviderLock = OSAllocatedUnfairLock<(@Sendable () -> String)?>(initialState: nil)
    private var tapThread: Thread?
    private var tapRunLoop: CFRunLoop?
    private var eventTap: CFMachPort?
    private var nsGlobalMonitor: Any?
    private var workspaceObserver: NSObjectProtocol?

    public init(thresholdPixels: Double = 24.0) {
        let initialBundleId = NSWorkspace.shared.frontmostApplication?.bundleIdentifier
        stateLock.withLock { state in
            state.thresholdPixels = thresholdPixels
            state.frontmostBundleId = initialBundleId
        }
    }

    deinit {
        stopOverrideMonitor()
    }

    // MARK: - Physical Input Override & Focus Monitor

    public func startOverrideMonitor() {
        let alreadyActive = stateLock.withLock { $0.monitorMode != "inactive" }
        guard !alreadyActive else { return }

        if let initialLoc = CGEvent(source: nil)?.location {
            let nowMs = Self.nowMs()
            stateLock.withLock { state in
                state.pointerRing.append(
                    x: Double(initialLoc.x),
                    y: Double(initialLoc.y),
                    timestampMs: nowMs,
                    force: state.pointerRing.isEmpty
                )
            }
        }

        if workspaceObserver == nil {
            let currentBundleId = NSWorkspace.shared.frontmostApplication?.bundleIdentifier
            stateLock.withLock { state in
                if state.frontmostBundleId == nil {
                    state.frontmostBundleId = currentBundleId
                }
            }
            workspaceObserver = NSWorkspace.shared.notificationCenter.addObserver(
                forName: NSWorkspace.didActivateApplicationNotification,
                object: nil,
                queue: nil
            ) { [weak self] notification in
                guard let self else { return }
                let app = notification.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
                let bundleId = app?.bundleIdentifier ?? NSWorkspace.shared.frontmostApplication?.bundleIdentifier
                self.recordFocusChange(bundleId: bundleId)
            }
        }

        // Prefer CGEventTap (sees eventSourceUserData directly)
        let eventMask: CGEventMask =
            (1 << CGEventType.mouseMoved.rawValue) |
            (1 << CGEventType.leftMouseDragged.rawValue) |
            (1 << CGEventType.rightMouseDragged.rawValue) |
            (1 << CGEventType.otherMouseDragged.rawValue) |
            (1 << CGEventType.leftMouseDown.rawValue) |
            (1 << CGEventType.rightMouseDown.rawValue) |
            (1 << CGEventType.otherMouseDown.rawValue) |
            (1 << CGEventType.keyDown.rawValue)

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
                switch type {
                case .leftMouseDown, .rightMouseDown, .otherMouseDown:
                    controller.recordPhysicalTakeover(reason: "physical_mouse_click")
                case .keyDown:
                    controller.recordPhysicalTakeover(reason: "physical_key_press")
                default:
                    let loc = event.location
                    controller.recordPhysicalMouseSample(point: loc)
                }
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
                matching: [
                    .mouseMoved,
                    .leftMouseDragged,
                    .rightMouseDragged,
                    .otherMouseDragged,
                    .leftMouseDown,
                    .rightMouseDown,
                    .otherMouseDown,
                    .keyDown
                ]
            ) { [weak self] nsEvent in
                guard let self = self else { return }
                if let cgEvent = nsEvent.cgEvent {
                    let userData = cgEvent.getIntegerValueField(.eventSourceUserData)
                    if userData == InputController.syntheticEventTag {
                        return
                    }
                }
                switch nsEvent.type {
                case .leftMouseDown, .rightMouseDown, .otherMouseDown:
                    self.recordPhysicalTakeover(reason: "physical_mouse_click")
                case .keyDown:
                    self.recordPhysicalTakeover(reason: "physical_key_press")
                default:
                    if let cgEvent = nsEvent.cgEvent {
                        self.recordPhysicalMouseSample(point: cgEvent.location)
                    } else {
                        self.recordPhysicalMouseSample(point: nsEvent.locationInWindow)
                    }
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
        if let observer = workspaceObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(observer)
            workspaceObserver = nil
        }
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
        let nowMs = Self.nowMs()
        stateLock.withLock { state in
            state.pointerRing.append(x: Double(point.x), y: Double(point.y), timestampMs: nowMs)
            if let prev = state.lastPoint {
                let dx = Double(point.x - prev.x)
                let dy = Double(point.y - prev.y)
                let dist = (dx * dx + dy * dy).squareRoot()
                state.accumulatedDistance += dist
                if state.accumulatedDistance >= state.thresholdPixels {
                    state.overridden = true
                    state.overrideReason = "physical_mouse_moved"
                    state.lastOverrideTimestamp = Date().timeIntervalSince1970
                    state.cancelGeneration &+= 1
                    state.lastCancelReason = "physical_mouse_moved"
                    state.accumulatedDistance = 0
                }
            }
            state.lastPoint = point
        }
    }

    private func recordPhysicalTakeover(reason: String) {
        stateLock.withLock { state in
            state.overridden = true
            state.overrideReason = reason
            state.lastOverrideTimestamp = Date().timeIntervalSince1970
            state.cancelGeneration &+= 1
            state.lastCancelReason = reason
        }
    }

    private func recordFocusChange(bundleId: String?) {
        stateLock.withLock { state in
            state.frontmostBundleId = bundleId
            state.cancelGeneration &+= 1
            state.lastCancelReason = "focus_changed"
        }
    }

    @discardableResult
    public func bumpCancelGeneration(reason: String) -> UInt64 {
        stateLock.withLock { state in
            state.cancelGeneration &+= 1
            state.lastCancelReason = reason
            return state.cancelGeneration
        }
    }

    public func currentCancelGeneration() -> UInt64 {
        stateLock.withLock { $0.cancelGeneration }
    }

    public func overrideStatus() -> OverrideStatus {
        stateLock.withLock { state in
            OverrideStatus(
                overridden: state.overridden,
                overrideReason: state.overrideReason,
                cancelGeneration: state.cancelGeneration,
                frontmostBundleId: state.frontmostBundleId,
                timestamp: state.lastOverrideTimestamp,
                thresholdPixels: state.thresholdPixels,
                monitorMode: state.monitorMode
            )
        }
    }

    public func resetOverride() -> OverrideStatus {
        stateLock.withLock { state in
            state.overridden = false
            state.overrideReason = nil
            state.lastOverrideTimestamp = nil
            state.lastPoint = nil
            state.accumulatedDistance = 0
            return OverrideStatus(
                overridden: state.overridden,
                overrideReason: state.overrideReason,
                cancelGeneration: state.cancelGeneration,
                frontmostBundleId: state.frontmostBundleId,
                timestamp: state.lastOverrideTimestamp,
                thresholdPixels: state.thresholdPixels,
                monitorMode: state.monitorMode
            )
        }
    }

    public func pointerHistory(windowMs: Int64 = 3000) -> PointerHistoryResult {
        let nowMs = Self.nowMs()
        let clampedWindowMs = max(0, windowMs)
        let cutoffMs = nowMs - clampedWindowMs
        let liveLocation = CGEvent(source: nil)?.location

        return stateLock.withLock { state in
            if let liveLocation {
                state.pointerRing.append(
                    x: Double(liveLocation.x),
                    y: Double(liveLocation.y),
                    timestampMs: nowMs,
                    force: state.pointerRing.isEmpty
                )
            }

            let allSamples = state.pointerRing.allOrderedSamples()
            let current: PointDTO
            if let liveLocation {
                current = PointDTO(x: Double(liveLocation.x), y: Double(liveLocation.y))
            } else if let latest = allSamples.last {
                current = PointDTO(x: latest.x, y: latest.y)
            } else {
                current = PointDTO(x: 0, y: 0)
            }

            let dwellRadiusSq = PointerRingBuffer.dwellRadiusPx * PointerRingBuffer.dwellRadiusPx
            var dwellStartMs = nowMs
            for sample in allSamples.reversed() {
                let dx = sample.x - current.x
                let dy = sample.y - current.y
                if (dx * dx + dy * dy) <= dwellRadiusSq {
                    dwellStartMs = sample.timestampMs
                } else {
                    break
                }
            }
            let dwellMs = max(0, nowMs - dwellStartMs)
            let windowSamples = allSamples.filter { $0.timestampMs >= cutoffMs }

            return PointerHistoryResult(
                samples: windowSamples,
                current: current,
                dwellMs: dwellMs
            )
        }
    }

    public func setBargeInStateProvider(_ provider: (@Sendable () -> String)?) {
        bargeInProviderLock.withLock { $0 = provider }
    }

    private func evaluateGuard(
        _ guardContext: CommandGuard,
        startNs: UInt64
    ) -> (generation: UInt64, rejection: ActionAck?) {
        let bargeProvider = bargeInProviderLock.withLock { $0 }
        let bargeState = bargeProvider?() ?? "none"

        let (gen, rejectReason): (UInt64, String?) = stateLock.withLock { state in
            let currentGen = state.cancelGeneration
            if state.overridden {
                return (currentGen, "overridden")
            }
            if bargeState != "none" {
                let reason: String
                switch bargeState {
                case "soft_paused":
                    reason = "barge_in_soft_paused"
                case "aborted":
                    reason = "barge_in_aborted"
                default:
                    reason = "barge_in_\(bargeState)"
                }
                return (currentGen, reason)
            }
            if let expectedGen = guardContext.expectedCancelGeneration, currentGen != expectedGen {
                return (currentGen, "stale_generation")
            }
            if let expectedBundle = guardContext.expectedBundleId, state.frontmostBundleId != expectedBundle {
                return (currentGen, "focus_changed")
            }
            return (currentGen, nil)
        }

        if let reason = rejectReason {
            let ack = ActionAck(
                ok: false,
                status: "rejected",
                commandId: guardContext.commandId,
                cancelGeneration: gen,
                elapsedMs: Self.elapsedMs(since: startNs),
                detail: reason
            )
            return (gen, ack)
        }
        return (gen, nil)
    }

    // MARK: - Synthetic Input Injection

    public func move(x: Double, y: Double, guardContext: CommandGuard = CommandGuard()) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        let (gen, rejection) = evaluateGuard(guardContext, startNs: start)
        if let rejection { return rejection }

        let point = CGPoint(x: x, y: y)
        let source = CGEventSource(stateID: .hidSystemState)
        if let event = CGEvent(mouseEventSource: source, mouseType: .mouseMoved, mouseCursorPosition: point, mouseButton: .left) {
            tagAndPost(event)
            return ActionAck(
                ok: true,
                status: "dispatched",
                commandId: guardContext.commandId,
                cancelGeneration: gen,
                elapsedMs: Self.elapsedMs(since: start)
            )
        }
        return ActionAck(
            ok: false,
            status: "error",
            commandId: guardContext.commandId,
            cancelGeneration: gen,
            elapsedMs: Self.elapsedMs(since: start),
            detail: "Failed to create mouseMoved CGEvent"
        )
    }

    public func click(x: Double, y: Double, button: MouseButtonType = .left, guardContext: CommandGuard = CommandGuard()) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        let (gen, rejection) = evaluateGuard(guardContext, startNs: start)
        if let rejection { return rejection }

        let point = CGPoint(x: x, y: y)
        let source = CGEventSource(stateID: .hidSystemState)
        let (downType, upType, cgButton) = mouseTypes(for: button)

        guard let moveEvent = CGEvent(mouseEventSource: source, mouseType: .mouseMoved, mouseCursorPosition: point, mouseButton: cgButton),
              let downEvent = CGEvent(mouseEventSource: source, mouseType: downType, mouseCursorPosition: point, mouseButton: cgButton),
              let upEvent = CGEvent(mouseEventSource: source, mouseType: upType, mouseCursorPosition: point, mouseButton: cgButton) else {
            return ActionAck(
                ok: false,
                status: "error",
                commandId: guardContext.commandId,
                cancelGeneration: gen,
                elapsedMs: Self.elapsedMs(since: start),
                detail: "Failed to create click CGEvent"
            )
        }

        downEvent.setIntegerValueField(.mouseEventClickState, value: 1)
        upEvent.setIntegerValueField(.mouseEventClickState, value: 1)

        tagAndPost(moveEvent)
        tagAndPost(downEvent)
        usleep(15_000)
        tagAndPost(upEvent)

        return ActionAck(
            ok: true,
            status: "dispatched",
            commandId: guardContext.commandId,
            cancelGeneration: gen,
            elapsedMs: Self.elapsedMs(since: start)
        )
    }

    public func doubleClick(x: Double, y: Double, button: MouseButtonType = .left, guardContext: CommandGuard = CommandGuard()) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        var (gen, rejection) = evaluateGuard(guardContext, startNs: start)
        if let rejection { return rejection }

        let point = CGPoint(x: x, y: y)
        let source = CGEventSource(stateID: .hidSystemState)
        let (downType, upType, cgButton) = mouseTypes(for: button)

        guard let moveEvent = CGEvent(mouseEventSource: source, mouseType: .mouseMoved, mouseCursorPosition: point, mouseButton: cgButton) else {
            return ActionAck(
                ok: false,
                status: "error",
                commandId: guardContext.commandId,
                cancelGeneration: gen,
                elapsedMs: Self.elapsedMs(since: start),
                detail: "Failed to create move CGEvent"
            )
        }
        tagAndPost(moveEvent)

        for clickState in Int64(1)...Int64(2) {
            if clickState == 2 {
                let recheck = evaluateGuard(guardContext, startNs: start)
                gen = recheck.generation
                if let rej = recheck.rejection { return rej }
            }
            guard let downEvent = CGEvent(mouseEventSource: source, mouseType: downType, mouseCursorPosition: point, mouseButton: cgButton),
                  let upEvent = CGEvent(mouseEventSource: source, mouseType: upType, mouseCursorPosition: point, mouseButton: cgButton) else {
                return ActionAck(
                    ok: false,
                    status: "error",
                    commandId: guardContext.commandId,
                    cancelGeneration: gen,
                    elapsedMs: Self.elapsedMs(since: start),
                    detail: "Failed to create doubleClick CGEvent"
                )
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

        return ActionAck(
            ok: true,
            status: "dispatched",
            commandId: guardContext.commandId,
            cancelGeneration: gen,
            elapsedMs: Self.elapsedMs(since: start)
        )
    }

    public func scroll(dx: Double, dy: Double, x: Double? = nil, y: Double? = nil, guardContext: CommandGuard = CommandGuard()) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        var (gen, rejection) = evaluateGuard(guardContext, startNs: start)
        if let rejection { return rejection }

        if let x = x, let y = y {
            let moveAck = move(x: x, y: y, guardContext: guardContext)
            if !moveAck.ok {
                return moveAck
            }
            let recheck = evaluateGuard(guardContext, startNs: start)
            gen = recheck.generation
            if let rej = recheck.rejection { return rej }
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
            return ActionAck(
                ok: false,
                status: "error",
                commandId: guardContext.commandId,
                cancelGeneration: gen,
                elapsedMs: Self.elapsedMs(since: start),
                detail: "Failed to create scroll CGEvent"
            )
        }
        tagAndPost(event)
        return ActionAck(
            ok: true,
            status: "dispatched",
            commandId: guardContext.commandId,
            cancelGeneration: gen,
            elapsedMs: Self.elapsedMs(since: start)
        )
    }

    public func typeText(_ text: String, intervalMs: Int = 8, guardContext: CommandGuard = CommandGuard()) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        var (gen, rejection) = evaluateGuard(guardContext, startNs: start)
        if let rejection { return rejection }

        let source = CGEventSource(stateID: .hidSystemState)
        let sleepUs = UInt32(max(0, min(intervalMs, 200)) * 1000)

        for scalar in text.unicodeScalars {
            let check = evaluateGuard(guardContext, startNs: start)
            gen = check.generation
            if let rej = check.rejection { return rej }

            var utf16 = Array(String(scalar).utf16)
            guard let down = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: true),
                  let up = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: false) else {
                return ActionAck(
                    ok: false,
                    status: "error",
                    commandId: guardContext.commandId,
                    cancelGeneration: gen,
                    elapsedMs: Self.elapsedMs(since: start),
                    detail: "Failed to create keyboard CGEvent"
                )
            }
            down.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: &utf16)
            up.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: &utf16)
            tagAndPost(down)
            tagAndPost(up)
            if sleepUs > 0 {
                usleep(sleepUs)
            }
        }

        return ActionAck(
            ok: true,
            status: "dispatched",
            commandId: guardContext.commandId,
            cancelGeneration: gen,
            elapsedMs: Self.elapsedMs(since: start)
        )
    }

    public func hotkey(keys: [String], guardContext: CommandGuard = CommandGuard()) -> ActionAck {
        let start = DispatchTime.now().uptimeNanoseconds
        let (gen, rejection) = evaluateGuard(guardContext, startNs: start)
        if let rejection { return rejection }

        guard !keys.isEmpty else {
            return ActionAck(
                ok: false,
                status: "error",
                commandId: guardContext.commandId,
                cancelGeneration: gen,
                elapsedMs: Self.elapsedMs(since: start),
                detail: "No keys provided"
            )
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
                    return ActionAck(
                        ok: false,
                        status: "error",
                        commandId: guardContext.commandId,
                        cancelGeneration: gen,
                        elapsedMs: Self.elapsedMs(since: start),
                        detail: "Unsupported key: \(rawKey)"
                    )
                }
            }
        }

        guard let keyCode = primaryKeyCode else {
            return ActionAck(
                ok: false,
                status: "error",
                commandId: guardContext.commandId,
                cancelGeneration: gen,
                elapsedMs: Self.elapsedMs(since: start),
                detail: "No primary key specified in hotkey"
            )
        }

        let source = CGEventSource(stateID: .hidSystemState)
        guard let down = CGEvent(keyboardEventSource: source, virtualKey: keyCode, keyDown: true),
              let up = CGEvent(keyboardEventSource: source, virtualKey: keyCode, keyDown: false) else {
            return ActionAck(
                ok: false,
                status: "error",
                commandId: guardContext.commandId,
                cancelGeneration: gen,
                elapsedMs: Self.elapsedMs(since: start),
                detail: "Failed to create hotkey CGEvent"
            )
        }
        down.flags = flags
        up.flags = flags
        tagAndPost(down)
        usleep(15_000)
        tagAndPost(up)

        return ActionAck(
            ok: true,
            status: "dispatched",
            commandId: guardContext.commandId,
            cancelGeneration: gen,
            elapsedMs: Self.elapsedMs(since: start)
        )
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

    private static func nowMs() -> Int64 {
        Int64(Date().timeIntervalSince1970 * 1000.0)
    }

    private static func elapsedMs(since startNs: UInt64) -> Double {
        let diff = DispatchTime.now().uptimeNanoseconds - startNs
        return ((Double(diff) / 1_000_000.0) * 100.0).rounded() / 100.0
    }
}
