# Split native macOS host (Swift) from agent brain (Python) over Unix socket

2026-12-14 — **[ARCH]**

Build the macOS OS plumbing (`ScreenCaptureKit`, `AXUIElement`, `CGEvent`, `CGEventTap`, and transparent click-through `NSWindow` overlay) as a standalone SwiftPM executable (`host/`) communicating over a local Unix domain socket (newline-delimited JSON-RPC) with a `uv`-managed Python orchestrator (`agent/`).

_Why._ Native macOS frameworks (`ScreenCaptureKit`, `AppKit` overlays, low-latency `CGEventTap`) are dramatically faster, cleaner, and less brittle in Swift than through PyObjC bridges, while the ML/VLM/voice ecosystem (`mlx-vlm`, `mlx-whisper`, OpenAI/Gemini/Anthropic SDKs) moves fastest in Python. Decoupling them over a local Unix socket keeps IPC latency sub-millisecond and lets us later swap in Windows or Linux hosts without touching the agent brain.
