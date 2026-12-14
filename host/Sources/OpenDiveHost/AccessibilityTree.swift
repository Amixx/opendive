import AppKit
import ApplicationServices
import Foundation

public struct AXElementInfo: Sendable, Codable {
    public let id: String
    public let role: String
    public let title: String?
    public let value: String?
    public let description: String?
    public let frame: RectDTO
    public let center: PointDTO

    public init(
        id: String,
        role: String,
        title: String?,
        value: String?,
        description: String?,
        frame: RectDTO,
        center: PointDTO
    ) {
        self.id = id
        self.role = role
        self.title = title
        self.value = value
        self.description = description
        self.frame = frame
        self.center = center
    }
}

public struct AXSnapshotResult: Sendable, Codable {
    public let permitted: Bool
    public let appName: String?
    public let appBundleId: String?
    public let pid: Int32?
    public let elements: [AXElementInfo]
    public let visitedNodes: Int
    public let truncated: Bool
    public let elapsedMs: Double
    public let error: String?

    public init(
        permitted: Bool,
        appName: String?,
        appBundleId: String?,
        pid: Int32?,
        elements: [AXElementInfo],
        visitedNodes: Int,
        truncated: Bool,
        elapsedMs: Double,
        error: String?
    ) {
        self.permitted = permitted
        self.appName = appName
        self.appBundleId = appBundleId
        self.pid = pid
        self.elements = elements
        self.visitedNodes = visitedNodes
        self.truncated = truncated
        self.elapsedMs = elapsedMs
        self.error = error
    }
}

public final class AccessibilityTree: Sendable {
    private static let interactiveRoles: Set<String> = [
        "AXButton",
        "AXTextField",
        "AXTextArea",
        "AXSearchField",
        "AXCheckBox",
        "AXRadioButton",
        "AXPopUpButton",
        "AXComboBox",
        "AXMenuButton",
        "AXMenuItem",
        "AXLink",
        "AXTab",
        "AXTabGroup",
        "AXSlider",
        "AXIncrementor",
        "AXSwitch",
        "AXSegmentedControl",
        "AXDisclosureTriangle",
        "AXCell",
        "AXRow",
        "AXToolbarButton",
        "AXStaticText"
    ]

    private static let interactiveActions: Set<String> = [
        "AXPress",
        "AXConfirm",
        "AXPick",
        "AXShowMenu",
        "AXIncrement",
        "AXDecrement"
    ]

    public init() {}

    public static func isTrusted() -> Bool {
        AXIsProcessTrusted()
    }

    public func snapshot(
        maxDepth: Int = 12,
        maxNodes: Int = 500,
        includeNonInteractive: Bool = false
    ) -> AXSnapshotResult {
        let startNs = DispatchTime.now().uptimeNanoseconds

        guard Self.isTrusted() else {
            let elapsed = Self.elapsedMs(since: startNs)
            return AXSnapshotResult(
                permitted: false,
                appName: nil,
                appBundleId: nil,
                pid: nil,
                elements: [],
                visitedNodes: 0,
                truncated: false,
                elapsedMs: elapsed,
                error: "Accessibility permission not granted. Enable Accessibility for this terminal/binary in System Settings > Privacy & Security > Accessibility."
            )
        }

        let frontApp = NSWorkspace.shared.frontmostApplication
        guard let app = frontApp else {
            let elapsed = Self.elapsedMs(since: startNs)
            return AXSnapshotResult(
                permitted: true,
                appName: nil,
                appBundleId: nil,
                pid: nil,
                elements: [],
                visitedNodes: 0,
                truncated: false,
                elapsedMs: elapsed,
                error: "No frontmost application found."
            )
        }

        let pid = app.processIdentifier
        let appElement = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(appElement, 1.0)

        var elements: [AXElementInfo] = []
        elements.reserveCapacity(min(maxNodes, 256))
        var visitedNodes = 0
        var truncated = false

        var stack: [(AXUIElement, Int)] = []
        if let focusedWindow = Self.copyElementAttribute(appElement, attribute: kAXFocusedWindowAttribute as CFString) {
            stack.append((focusedWindow, 0))
        } else if let windows = Self.copyElementArrayAttribute(appElement, attribute: kAXWindowsAttribute as CFString), !windows.isEmpty {
            for win in windows.reversed() {
                stack.append((win, 0))
            }
        } else {
            stack.append((appElement, 0))
        }

        while let (element, depth) = stack.popLast() {
            if visitedNodes >= maxNodes {
                truncated = true
                break
            }
            visitedNodes += 1

            let role = Self.copyStringAttribute(element, attribute: kAXRoleAttribute as CFString) ?? "AXUnknown"
            let title = Self.nonEmptyString(Self.copyStringAttribute(element, attribute: kAXTitleAttribute as CFString))
            let desc = Self.nonEmptyString(Self.copyStringAttribute(element, attribute: kAXDescriptionAttribute as CFString))
            let value = Self.nonEmptyString(Self.copyValueString(element))

            if let rect = Self.copyFrame(element), rect.w > 1, rect.h > 1 {
                let isInteractive = Self.isElementInteractive(
                    element: element,
                    role: role,
                    title: title,
                    description: desc,
                    value: value
                )
                if includeNonInteractive || isInteractive {
                    let elemId = "e\(elements.count + 1)"
                    let center = PointDTO(
                        x: Self.round2(rect.x + rect.w / 2.0),
                        y: Self.round2(rect.y + rect.h / 2.0)
                    )
                    elements.append(
                        AXElementInfo(
                            id: elemId,
                            role: role,
                            title: title,
                            value: value,
                            description: desc,
                            frame: RectDTO(
                                x: Self.round2(rect.x),
                                y: Self.round2(rect.y),
                                w: Self.round2(rect.w),
                                h: Self.round2(rect.h)
                            ),
                            center: center
                        )
                    )
                }
            }

            if depth < maxDepth {
                if let children = Self.copyElementArrayAttribute(element, attribute: kAXChildrenAttribute as CFString), !children.isEmpty {
                    for child in children.reversed() {
                        stack.append((child, depth + 1))
                    }
                }
            }
        }

        let elapsed = Self.elapsedMs(since: startNs)
        return AXSnapshotResult(
            permitted: true,
            appName: app.localizedName,
            appBundleId: app.bundleIdentifier,
            pid: pid,
            elements: elements,
            visitedNodes: visitedNodes,
            truncated: truncated,
            elapsedMs: elapsed,
            error: nil
        )
    }

    private static func isElementInteractive(
        element: AXUIElement,
        role: String,
        title: String?,
        description: String?,
        value: String?
    ) -> Bool {
        if role == "AXStaticText" {
            // Include static text only when it carries readable text
            return title != nil || value != nil || description != nil
        }
        if interactiveRoles.contains(role) {
            return true
        }
        if let actions = copyActionNames(element) {
            for action in actions where interactiveActions.contains(action) {
                return true
            }
        }
        return false
    }

    private static func copyAttribute(_ element: AXUIElement, attribute: CFString) -> CFTypeRef? {
        var value: CFTypeRef?
        let err = AXUIElementCopyAttributeValue(element, attribute, &value)
        guard err == .success else { return nil }
        return value
    }

    private static func copyStringAttribute(_ element: AXUIElement, attribute: CFString) -> String? {
        guard let raw = copyAttribute(element, attribute: attribute) else { return nil }
        if let str = raw as? String {
            return str
        }
        return nil
    }

    private static func copyValueString(_ element: AXUIElement) -> String? {
        guard let raw = copyAttribute(element, attribute: kAXValueAttribute as CFString) else { return nil }
        if let str = raw as? String {
            return String(str.prefix(200))
        }
        if let num = raw as? NSNumber {
            return num.stringValue
        }
        return nil
    }

    private static func copyElementAttribute(_ element: AXUIElement, attribute: CFString) -> AXUIElement? {
        guard let raw = copyAttribute(element, attribute: attribute) else { return nil }
        if CFGetTypeID(raw) == AXUIElementGetTypeID() {
            return unsafeDowncast(raw, to: AXUIElement.self)
        }
        return nil
    }

    private static func copyElementArrayAttribute(_ element: AXUIElement, attribute: CFString) -> [AXUIElement]? {
        guard let raw = copyAttribute(element, attribute: attribute) else { return nil }
        guard let array = raw as? [Any] else { return nil }
        var result: [AXUIElement] = []
        result.reserveCapacity(array.count)
        for item in array {
            let cf = item as CFTypeRef
            if CFGetTypeID(cf) == AXUIElementGetTypeID() {
                result.append(unsafeDowncast(cf, to: AXUIElement.self))
            }
        }
        return result
    }

    private static func copyActionNames(_ element: AXUIElement) -> [String]? {
        var actionsRef: CFArray?
        let err = AXUIElementCopyActionNames(element, &actionsRef)
        guard err == .success, let cfArray = actionsRef else { return nil }
        return cfArray as? [String]
    }

    private static func copyFrame(_ element: AXUIElement) -> RectDTO? {
        guard let posRaw = copyAttribute(element, attribute: kAXPositionAttribute as CFString),
              let sizeRaw = copyAttribute(element, attribute: kAXSizeAttribute as CFString),
              CFGetTypeID(posRaw) == AXValueGetTypeID(),
              CFGetTypeID(sizeRaw) == AXValueGetTypeID() else {
            return nil
        }

        let posVal = unsafeDowncast(posRaw, to: AXValue.self)
        let sizeVal = unsafeDowncast(sizeRaw, to: AXValue.self)

        var point = CGPoint.zero
        var size = CGSize.zero
        guard AXValueGetValue(posVal, .cgPoint, &point),
              AXValueGetValue(sizeVal, .cgSize, &size) else {
            return nil
        }
        return RectDTO(x: point.x, y: point.y, w: size.width, h: size.height)
    }

    private static func nonEmptyString(_ s: String?) -> String? {
        guard let trimmed = s?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }

    private static func round2(_ value: Double) -> Double {
        (value * 100.0).rounded() / 100.0
    }

    private static func elapsedMs(since startNs: UInt64) -> Double {
        let diff = DispatchTime.now().uptimeNanoseconds - startNs
        return ((Double(diff) / 1_000_000.0) * 100.0).rounded() / 100.0
    }
}
