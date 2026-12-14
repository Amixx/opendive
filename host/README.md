# `opendive-host`

Native macOS perception, continuous `SCStream` capture, streaming voice + two-stage barge-in, input injection, physical-override monitoring, and transparent overlay host for OpenDive.

## Requirements

- macOS 14.0+ (Sonoma or newer, tested on macOS 27.2.1 arm64)
- Swift 6.0+ (`swift build` or `swiftc -swift-version 6`)
- macOS Privacy permissions (for full functionality; missing permissions are handled gracefully without crashing):
  - **Accessibility** (`AXUIElement` tree snapshots, `CGEvent` injection, `CGEventTap` override monitor)
  - **Screen Recording** (persistent `SCStream` rolling ring buffer + `SCScreenshotManager` fallback)
  - **Microphone & Speech Recognition** (`AVAudioEngine` 32 ms reflex VAD + on-device `SFSpeechRecognizer` streaming STT)

## Build

```bash
cd host
./build.sh
```

> **Note:** On macOS systems whose CommandLineTools update left a stale `PackageDescription.swiftmodule/*.private.swiftinterface`, `swift build` may fail to link `Package.swift`. `./build.sh` automatically falls back cleanly to `swiftc -swift-version 6`, producing `.build/debug/opendive-host`.

## CLI Usage

```bash
# Check Accessibility, Screen Recording, Microphone & Speech permissions (non-prompting JSON)
.build/debug/opendive-host --permissions

# Run local latency benchmarks (AX, Cold One-Shot vs SCStream steady-state, Overlay, Voice status)
.build/debug/opendive-host --bench

# Start Unix domain socket JSON-RPC server (default: /tmp/opendive.sock)
.build/debug/opendive-host --serve [--socket /tmp/opendive.sock]

# Run newline-delimited JSON-RPC over stdin/stdout (great for piped testing)
.build/debug/opendive-host --stdio
```

## Benchmarks (macOS 27.2.1 arm64, 1280×827 downscaled from 1728×1117)

| Subsystem | Avg (ms) | Median (ms) | Min / Max (ms) | Notes |
| :--- | :---: | :---: | :---: | :--- |
| **ScreenCapture Cold One-Shot** (`SCScreenshotManager`, 3 runs) | **136.94** | **106.62** | 98.19 / 206.00 | raw cap=116.77 ms (median 85.62 ms), delta=5.15 ms, enc=4.69 ms |
| **ScreenCapture `SCStream` Steady-State** (15 FPS ring buffer, 5 runs) | **10.73** | **10.40** | 9.30 / 12.30 | **raw cap=0.07 ms (median 0.03 ms)**, delta=5.18 ms, enc=5.49 ms, warmup=312.13 ms |
| **AX Snapshot** (5 runs) | 15.77 | 9.67 | 6.39 / 29.68 | Frontmost `AXUIElement` tree |
| **Overlay Draw** (5 runs) | 0.05 | 0.01 | 0.01 / 0.16 | 4 primitives (pill, rect, circle, label) |
| **Overlay Clear** (5 runs) | 0.01 | 0.00 | 0.00 / 0.03 | clear + flush |

The persistent `SCStream` rolling ring buffer (15 FPS, `showsCursor = false`, `queueDepth = 3`, `VTCreateCGImageFromCVPixelBuffer` zero-copy conversion) reduces raw frame capture from **85.62 ms → 0.03 ms median** and total end-to-end `capture_frame` latency from **106.62 ms → 10.40 ms median (~10.3× speedup)**.

## JSON-RPC Protocol

Newline-delimited JSON-RPC 2.0 over Unix domain socket (`/tmp/opendive.sock`, permissions locked to `0600` immediately after `bind()`) or `--stdio`.

Request format:
```json
{"jsonrpc":"2.0","id":1,"method":"ping","params":{}}
```

Response format:
```json
{"jsonrpc":"2.0","id":1,"result":{"hostVersion":"0.3.0","status":"ok","timestamp":1797283712.23}}
```

### Authoritative Command Contract (v0.3.0)

`opendive-host` holds final, atomic authority over synthetic input dispatch:

- **Monotonic `cancelGeneration` & Global Takeover Detection**: `InputController` tracks a monotonic `cancelGeneration: UInt64` and `frontmostBundleId: String?`. The `CGEventTap` (and `NSEvent` global monitor fallback) listens for untagged physical mouse movement (>24 px), physical mouse clicks (`left`/`right`/`other`), and physical key presses (`keyDown`). Any untagged physical user input immediately sets `overridden = true`, records `overrideReason` (`"physical_mouse_moved"` | `"physical_mouse_click"` | `"physical_key_press"`), and increments `cancelGeneration`. App focus changes (`NSWorkspace.didActivateApplicationNotification`) and `VoiceEngine` stop-keyword aborts also increment `cancelGeneration`.
- **Per-Command Guard Params**: Every input method (`move`, `click`, `double_click`, `scroll`, `type_text`, `hotkey`) accepts optional guard fields:
  - `commandId?: String` — echoed in `ActionAck` for correlation.
  - `expectedCancelGeneration?: UInt64` — rejects with `"stale_generation"` if `cancelGeneration` has advanced.
  - `expectedBundleId?: String` — rejects with `"focus_changed"` if the frontmost app bundle ID differs.
- **Atomic Pre-Dispatch Check**: Before posting any `CGEvent` (and before every keystroke in `type_text`), Swift atomically verifies `overridden == false`, `bargeInState == "none"`, `expectedCancelGeneration`, and `expectedBundleId`.
- **Dispatch vs. Verification (`ActionAck`)**: All input methods return `{ok, status, commandId?, cancelGeneration, elapsedMs, detail?}` where `status` is `"dispatched"`, `"rejected"`, or `"error"` (never `"verified"` from `CGEvent` posting). Rejection `detail` values are exact: `"overridden"`, `"barge_in_soft_paused"`, `"barge_in_aborted"`, `"stale_generation"`, or `"focus_changed"`.

### Supported Methods

| Method | Params | Description |
| :--- | :--- | :--- |
| `ping` | — | Health check & host version (`0.3.0`). |
| `permissions` | — | Returns `{accessibility, screenRecording, microphone, speechRecognition, timestamp}`. |
| `ax_snapshot` | `maxDepth?` (12), `maxNodes?` (500), `includeNonInteractive?` (false) | Frontmost app `AXUIElement` snapshot with `{id, role, title, value, description, frame, center}` and `elapsedMs`. |
| `capture_frame` | `quality?` (0.72), `maxWidth?` (1280), `gridCols?` (16), `gridRows?` (9), `includeImage?` (true), `cropToDirtyRect?` (false) | Grabs latest buffered frame from persistent `SCStream` (`sc_stream`, falling back to `SCScreenshotManager` if cold), computes `NxM` tile dirty-rect delta, optionally crops to `dirtyRect`, JPEG-encodes, and reports `captureSource`, `frameAgeMs`, `cropped`, `captureMs`, `deltaMs`, `encodeMs`, `elapsedMs`. |
| `move` | `x`, `y`, `commandId?`, `expectedCancelGeneration?`, `expectedBundleId?` | Moves mouse cursor (tagged with `eventSourceUserData = 0x4F504456`). Guarded atomically before dispatch. |
| `click` | `x`, `y`, `button?` (`left`/`right`/`center`), `commandId?`, `expectedCancelGeneration?`, `expectedBundleId?` | Synthetic mouse click tagged with `0x4F504456`. Guarded atomically before dispatch. |
| `double_click` | `x`, `y`, `button?`, `commandId?`, `expectedCancelGeneration?`, `expectedBundleId?` | Synthetic double click tagged with `0x4F504456`. Guarded atomically before each click. |
| `scroll` | `dy`, `dx?`, `x?`, `y?`, `commandId?`, `expectedCancelGeneration?`, `expectedBundleId?` | Pixel-unit scroll event tagged with `0x4F504456`. Guarded atomically before dispatch. |
| `type_text` | `text`, `intervalMs?` (8), `commandId?`, `expectedCancelGeneration?`, `expectedBundleId?` | Unicode keyboard typing tagged with `0x4F504456`. Checks the full guard atomically before every keystroke. |
| `hotkey` | `keys: [String]` or `key` + `modifiers`, `commandId?`, `expectedCancelGeneration?`, `expectedBundleId?` | Modifier + key combo (e.g. `["cmd", "l"]`) tagged with `0x4F504456`. Guarded atomically before dispatch. |
| `overlay_draw` | `commands: [...]` or single command `{type, x, y, w, h, radius, text, color, strokeWidth, fillAlpha}`, `replace?` (true) | Draws `circle`, `rect`, `label`, `status_pill`, or `clear` on a click-through `.screenSaver`-level `NSWindow`. |
| `overlay_clear` | — | Clears all overlay primitives. |
| `override_status` | — | Returns `{overridden, overrideReason?, cancelGeneration, frontmostBundleId?, timestamp?, thresholdPixels, monitorMode, syntheticTagHex}` from the physical-input override & focus monitor. |
| `reset_override` | — | Clears the `overridden` flag, `overrideReason`, and accumulated distance (`cancelGeneration` remains monotonic). |
| `pointer_history` | `windowMs?` (3000) | Returns `{samples: [{x, y, timestampMs}], current: {x, y}, dwellMs}` from the 128-sample (~30 Hz) pointer trajectory ring buffer (seeded from `CGEvent(source: nil)?.location`), where `dwellMs` is how long the pointer has stayed within 16 px of `current`. |
| `voice_start` | `allowCloudSpeech?` (false) | Starts `AVAudioEngine` 32 ms RMS/ZCR reflex VAD (3-frame = 96 ms onset → `soft_paused`) and on-device `SFSpeechRecognizer` streaming STT (stop/cancel keywords → `aborted`). Enforces on-device speech by default; refuses to start with an error if on-device recognition is unavailable unless `allowCloudSpeech: true` is passed. Gracefully returns permission details if mic/speech access is not granted. |
| `voice_stop` | — | Stops audio capture and speech recognition, returning current `VoiceStatus`. |
| `voice_status` | — | Returns `{running, vadActive, bargeInState, partialTranscript, finalTranscript, lastTranscriptMs, contextualStringsCount, onDeviceRecognition, micPermission, speechPermission, error?}`. |
| `voice_set_context` | `strings: [String]` | Updates `SFSpeechRecognitionRequest.contextualStrings` (up to 200 deduplicated labels, e.g. live `AXUIElement` button/menu titles) to bias on-device recognition. |
| `voice_clear_barge_in` | — | Resets `bargeInState` back to `"none"` and clears `vadActive`, re-enabling synthetic input actions. |
