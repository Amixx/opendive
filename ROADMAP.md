# Roadmap

OpenDive is being built in the open from day one. Here is the path from zero to daily-driver:

- [ ] **Phase 1 — Native macOS Spine (`opendive-host`)**
  - [ ] `ScreenCaptureKit` live frame capture with tile/region delta detection
  - [ ] `AXUIElement` live accessibility tree snapshotter for the frontmost app
  - [ ] `CGEvent` mouse/keyboard injector with instant physical-mouse override detection
  - [ ] Always-on-top click-through transparent overlay window (draw circles, arrows, labels)
- [ ] **Phase 2 — Voice & Reflex Loop**
  - [ ] Low-latency local VAD + streaming speech-to-text (barge-in / "wait, stop" support)
  - [ ] Fast local grounding pipeline (AX-first + open-weight GUI grounder fallback like UI-TARS / Qwen-VL)
  - [ ] Sub-second single-command execution ("click the export button", "circle the layer mask")
- [ ] **Phase 3 — Synchronous Agent & Safety**
  - [ ] Hybrid System 1 / System 2 orchestrator with mid-action user steering
  - [ ] Local safety policy gate pausing destructive/external actions
  - [ ] Support for both 100% local (Apple Silicon MLX / Ollama / vLLM) and BYO Realtime/VLM APIs
- [ ] **Phase 4 — Cross-Platform & Ecosystem**
  - [ ] Windows (Desktop Duplication API + UI Automation) & Linux (Wayland/X11) backends
  - [ ] Plugin/skill hooks for dense pro apps (Blender, Photoshop, Figma, DAWs, browsers)
