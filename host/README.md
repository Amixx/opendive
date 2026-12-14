# `opendive-host`

Native macOS perception, input injection, physical-override monitoring, and transparent overlay host for OpenDive.

## Requirements

- macOS 14.0+ (Sonoma or newer, tested on macOS 27.2.1 arm64)
- Swift 6.0+ (`swift build` or `swiftc -swift-version 6`)
- macOS Privacy permissions (for full functionality; missing permissions are handled gracefully without crashing):
  - **Accessibility** (`AXUIElement` tree snapshots, `CGEvent` injection, `CGEventTap` override monitor)
  - **Screen Recording** (`ScreenCaptureKit` frame capture)

## Build

```bash
cd host
swift build
```

> **Note:** On macOS systems whose CommandLineTools update left a stale `PackageDescription.swiftmodule/*.private.swiftinterface`, `swift build` may fail to link `Package.swift`. Use `./build.sh` to fall back cleanly to `swiftc -swift-version 6`, producing `.build/debug/opendive-host`.

## CLI Usage

```bash
# Check Accessibility & Screen Recording permissions (non-prompting JSON)
.build/debug/opendive-host --permissions

# Run local latency benchmarks (AX, ScreenCaptureKit + delta + JPEG, Overlay)
.build/debug/opendive-host --bench

# Start Unix domain socket JSON-RPC server (default: /tmp/opendive.sock)
.build/debug/opendive-host --serve [--socket /tmp/opendive.sock]

# Run newline-delimited JSON-RPC over stdin/stdout (great for piped testing)
.build/debug/opendive-host --stdio
```

## JSON-RPC Protocol

Newline-delimited JSON-RPC 2.0 over Unix domain socket (`/tmp/opendive.sock`) or `--stdio`.

Request format:
```json
{"jsonrpc":"2.0","id":1,"method":"ping","params":{}}
```

Response format:
```json
{"jsonrpc":"2.0","id":1,"result":{"hostVersion":"0.1.0","status":"ok","timestamp":1797283036.88}}
```

### Supported Methods

| Method | Params | Description |
| :--- | :--- | :--- |
| `ping` | — | Health check & host version. |
| `permissions` | — | Returns `{accessibility, screenRecording, timestamp}`. |
| `ax_snapshot` | `maxDepth?` (12), `maxNodes?` (500), `includeNonInteractive?` (false) | Frontmost app `AXUIElement` snapshot with `{id, role, title, value, description, frame, center}` and `elapsedMs`. |
| `capture_frame` | `quality?` (0.72), `maxWidth?` (1280), `gridCols?` (16), `gridRows?` (9), `includeImage?` (true) | `ScreenCaptureKit` frame capture with rolling frame buffer, `NxM` tile dirty-rect delta, JPEG encoding, and stage timings (`captureMs`, `deltaMs`, `encodeMs`, `elapsedMs`). |
| `move` | `x`, `y` | Moves mouse cursor (tagged with `eventSourceUserData = 0x4F504456`). |
| `click` | `x`, `y`, `button?` (`left`/`right`/`center`) | Synthetic mouse click tagged with `0x4F504456`. |
| `double_click` | `x`, `y`, `button?` | Synthetic double click tagged with `0x4F504456`. |
| `scroll` | `dy`, `dx?`, `x?`, `y?` | Pixel-unit scroll event tagged with `0x4F504456`. |
| `type_text` | `text`, `intervalMs?` (8) | Unicode keyboard typing tagged with `0x4F504456`. |
| `hotkey` | `keys: [String]` or `key` + `modifiers` | Modifier + key combo (e.g. `["cmd", "l"]`) tagged with `0x4F504456`. |
| `overlay_draw` | `commands: [...]` or single command `{type, x, y, w, h, radius, text, color, strokeWidth, fillAlpha}`, `replace?` (true) | Draws `circle`, `rect`, `label`, `status_pill`, or `clear` on a click-through `.screenSaver`-level `NSWindow`. |
| `overlay_clear` | — | Clears all overlay primitives. |
| `override_status` | — | Returns `{overridden, timestamp, thresholdPixels, monitorMode, syntheticTagHex}` from the physical-mouse override monitor. |
| `reset_override` | — | Clears the physical-mouse `overridden` flag and resets accumulated distance. |
