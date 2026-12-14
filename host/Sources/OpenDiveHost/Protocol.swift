import Foundation

// MARK: - Generic Sendable JSON Value

public enum JSONValue: Sendable, Codable, Equatable {
    case null
    case bool(Bool)
    case int(Int)
    case double(Double)
    case string(String)
    case array([JSONValue])
    case object([String: JSONValue])

    public init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() {
            self = .null
        } else if let boolValue = try? container.decode(Bool.self) {
            self = .bool(boolValue)
        } else if let intValue = try? container.decode(Int.self) {
            self = .int(intValue)
        } else if let doubleValue = try? container.decode(Double.self) {
            self = .double(doubleValue)
        } else if let stringValue = try? container.decode(String.self) {
            self = .string(stringValue)
        } else if let arrayValue = try? container.decode([JSONValue].self) {
            self = .array(arrayValue)
        } else if let objectValue = try? container.decode([String: JSONValue].self) {
            self = .object(objectValue)
        } else {
            throw DecodingError.dataCorruptedError(
                in: container,
                debugDescription: "Unsupported JSON value"
            )
        }
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .null:
            try container.encodeNil()
        case .bool(let value):
            try container.encode(value)
        case .int(let value):
            try container.encode(value)
        case .double(let value):
            try container.encode(value)
        case .string(let value):
            try container.encode(value)
        case .array(let value):
            try container.encode(value)
        case .object(let value):
            try container.encode(value)
        }
    }

    public var stringValue: String? {
        if case .string(let value) = self { return value }
        return nil
    }

    public var intValue: Int? {
        switch self {
        case .int(let value): return value
        case .double(let value): return Int(value)
        default: return nil
        }
    }

    public var uint64Value: UInt64? {
        switch self {
        case .int(let value): return value >= 0 ? UInt64(value) : nil
        case .double(let value): return value >= 0 ? UInt64(value) : nil
        default: return nil
        }
    }

    public var doubleValue: Double? {
        switch self {
        case .double(let value): return value
        case .int(let value): return Double(value)
        default: return nil
        }
    }

    public var boolValue: Bool? {
        if case .bool(let value) = self { return value }
        return nil
    }

    public var arrayValue: [JSONValue]? {
        if case .array(let value) = self { return value }
        return nil
    }

    public var objectValue: [String: JSONValue]? {
        if case .object(let value) = self { return value }
        return nil
    }

    public static func fromEncodable<T: Encodable>(_ value: T) throws -> JSONValue {
        let data = try JSONEncoder().encode(value)
        return try JSONDecoder().decode(JSONValue.self, from: data)
    }

    public func decode<T: Decodable>(_ type: T.Type) throws -> T {
        let data = try JSONEncoder().encode(self)
        return try JSONDecoder().decode(type, from: data)
    }
}

// MARK: - JSON-RPC Envelope

public enum RPCMethod: String, Sendable, Codable, CaseIterable {
    case ping
    case permissions
    case axSnapshot = "ax_snapshot"
    case captureFrame = "capture_frame"
    case click
    case doubleClick = "double_click"
    case move
    case typeText = "type_text"
    case hotkey
    case scroll
    case overlayDraw = "overlay_draw"
    case overlayClear = "overlay_clear"
    case overrideStatus = "override_status"
    case resetOverride = "reset_override"
    case pointerHistory = "pointer_history"
    case voiceStart = "voice_start"
    case voiceStop = "voice_stop"
    case voiceStatus = "voice_status"
    case voiceSetContext = "voice_set_context"
    case voiceClearBargeIn = "voice_clear_barge_in"
}

public struct RPCRequest: Sendable, Codable {
    public let jsonrpc: String?
    public let id: JSONValue?
    public let method: String
    public let params: [String: JSONValue]?

    public init(jsonrpc: String? = "2.0", id: JSONValue? = nil, method: String, params: [String: JSONValue]? = nil) {
        self.jsonrpc = jsonrpc
        self.id = id
        self.method = method
        self.params = params
    }
}

public struct RPCError: Sendable, Codable {
    public let code: Int
    public let message: String

    public init(code: Int, message: String) {
        self.code = code
        self.message = message
    }

    public static let parseErrorCode = -32700
    public static let invalidRequestCode = -32600
    public static let methodNotFoundCode = -32601
    public static let invalidParamsCode = -32602
    public static let internalErrorCode = -32603
}

public struct RPCResponse: Sendable, Codable {
    public let jsonrpc: String
    public let id: JSONValue?
    public let result: JSONValue?
    public let error: RPCError?

    public init(id: JSONValue?, result: JSONValue) {
        self.jsonrpc = "2.0"
        self.id = id
        self.result = result
        self.error = nil
    }

    public init(id: JSONValue?, error: RPCError) {
        self.jsonrpc = "2.0"
        self.id = id
        self.result = nil
        self.error = error
    }

    public static func success<T: Encodable>(id: JSONValue?, payload: T) -> RPCResponse {
        do {
            let value = try JSONValue.fromEncodable(payload)
            return RPCResponse(id: id, result: value)
        } catch {
            return RPCResponse(
                id: id,
                error: RPCError(code: RPCError.internalErrorCode, message: "Failed to encode response: \(error.localizedDescription)")
            )
        }
    }

    public func toJSONLine() -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        var data = (try? encoder.encode(self)) ?? Data("{\"jsonrpc\":\"2.0\",\"error\":{\"code\":-32603,\"message\":\"Encoding failure\"}}".utf8)
        data.append(0x0A) // newline
        return data
    }
}

// MARK: - Shared DTOs

public struct RectDTO: Sendable, Codable, Equatable {
    public let x: Double
    public let y: Double
    public let w: Double
    public let h: Double

    public init(x: Double, y: Double, w: Double, h: Double) {
        self.x = x
        self.y = y
        self.w = w
        self.h = h
    }
}

public struct PointDTO: Sendable, Codable, Equatable {
    public let x: Double
    public let y: Double

    public init(x: Double, y: Double) {
        self.x = x
        self.y = y
    }
}

public struct PointerSample: Sendable, Codable, Equatable {
    public let x: Double
    public let y: Double
    public let timestampMs: Int64

    public init(x: Double, y: Double, timestampMs: Int64) {
        self.x = x
        self.y = y
        self.timestampMs = timestampMs
    }
}

public struct PointerHistoryResult: Sendable, Codable, Equatable {
    public let samples: [PointerSample]
    public let current: PointDTO
    public let dwellMs: Int64

    public init(samples: [PointerSample], current: PointDTO, dwellMs: Int64) {
        self.samples = samples
        self.current = current
        self.dwellMs = dwellMs
    }
}

public struct PingResult: Sendable, Codable {
    public let status: String
    public let hostVersion: String
    public let timestamp: Double

    public init(status: String = "ok", hostVersion: String = "0.3.0", timestamp: Double = Date().timeIntervalSince1970) {
        self.status = status
        self.hostVersion = hostVersion
        self.timestamp = timestamp
    }
}

public struct PermissionsStatus: Sendable, Codable {
    public let accessibility: Bool
    public let screenRecording: Bool
    public let microphone: Bool
    public let speechRecognition: Bool
    public let timestamp: Double

    public init(
        accessibility: Bool,
        screenRecording: Bool,
        microphone: Bool = false,
        speechRecognition: Bool = false,
        timestamp: Double = Date().timeIntervalSince1970
    ) {
        self.accessibility = accessibility
        self.screenRecording = screenRecording
        self.microphone = microphone
        self.speechRecognition = speechRecognition
        self.timestamp = timestamp
    }
}

public struct CommandGuard: Sendable, Codable, Equatable {
    public let commandId: String?
    public let expectedCancelGeneration: UInt64?
    public let expectedBundleId: String?

    public init(
        commandId: String? = nil,
        expectedCancelGeneration: UInt64? = nil,
        expectedBundleId: String? = nil
    ) {
        self.commandId = commandId
        self.expectedCancelGeneration = expectedCancelGeneration
        self.expectedBundleId = expectedBundleId
    }
}

public struct ActionAck: Sendable, Codable {
    public let ok: Bool
    public let status: String
    public let commandId: String?
    public let cancelGeneration: UInt64
    public let elapsedMs: Double
    public let detail: String?

    public init(
        ok: Bool = true,
        status: String? = nil,
        commandId: String? = nil,
        cancelGeneration: UInt64 = 0,
        elapsedMs: Double,
        detail: String? = nil
    ) {
        self.ok = ok
        self.status = status ?? (ok ? "dispatched" : "error")
        self.commandId = commandId
        self.cancelGeneration = cancelGeneration
        self.elapsedMs = elapsedMs
        self.detail = detail
    }
}

public struct OverlayCommand: Sendable, Codable {
    public let type: String
    public let x: Double?
    public let y: Double?
    public let w: Double?
    public let h: Double?
    public let radius: Double?
    public let text: String?
    public let color: String?
    public let strokeWidth: Double?
    public let fillAlpha: Double?

    public init(
        type: String,
        x: Double? = nil,
        y: Double? = nil,
        w: Double? = nil,
        h: Double? = nil,
        radius: Double? = nil,
        text: String? = nil,
        color: String? = nil,
        strokeWidth: Double? = nil,
        fillAlpha: Double? = nil
    ) {
        self.type = type
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.radius = radius
        self.text = text
        self.color = color
        self.strokeWidth = strokeWidth
        self.fillAlpha = fillAlpha
    }
}
