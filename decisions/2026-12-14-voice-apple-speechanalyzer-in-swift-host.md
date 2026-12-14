# Use native Apple SpeechAnalyzer in Swift host with AX contextualStrings

2026-12-14 — **[VOICE]**

Run always-on streaming speech recognition inside `opendive-host` (Swift) using `AVAudioEngine` and Apple's native `SpeechAnalyzer` (with `SFSpeechRecognizer` fallback where needed), dynamically feeding active `AXUIElement` button/menu labels into `contextualStrings`, and emitting clean JSON-RPC voice events (`vad.speech_start`, `transcript.partial`, `transcript.final`) to `opendive-agent`.

_Why._ On a 16 GB Apple Silicon Mac, running Whisper/Parakeet on the Metal GPU competes directly with the local VLM for unified memory and GPU bandwidth. Apple's on-device speech stack runs on the Neural Engine at ~50–150 MB RAM with zero GPU contention, stays 100% offline, and exposes the exact same event contract so `Silero VAD + sherpa-onnx` can be plugged in later for Linux/Windows.
