<div align="center">

# 🪂 OpenDive

**The open-source, local-first alternative to OpenAI Skydive.**

*Real-time voice & screen computer-use for macOS — zero cloud surveillance, zero weekly hour caps, bring your own models.*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Status: Early Alpha](https://img.shields.io/badge/Status-Pre--Alpha-orange.svg)](#roadmap)
[![Platform: macOS](https://img.shields.io/badge/Platform-macOS%20(Apple%20Silicon)-black.svg)](#)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](#contributing)

[Why OpenDive?](#why-opendive) • [Architecture](#architecture) • [Roadmap](#roadmap) • [Contributing](#contributing)

</div>

---

## Why OpenDive?

OpenAI's **Skydive** proved that computer use doesn't have to be a slow, turn-based screenshot loop. When an agent can watch your desktop live, listen to your voice, click at human+ speeds, and draw annotations directly on your screen, AI shifts from an asynchronous background chore to **synchronous, speed-of-thought pair-working**.

But Skydive comes with two dealbreakers for daily-driver and enterprise use:

1. **Always-on cloud screen surveillance.** Streaming your entire desktop and microphone to a closed cloud is a non-starter for private work, regulated enterprises, and anyone who values local control.
2. **Brutal usage metering.** Idle listening burns quota, capping $100/mo plans at ~5 hours/week (and <3 hours/week on the fastest tier).

**OpenDive** is an open-source effort to bring the Skydive paradigm to your own machine — **local-first, model-agnostic, and hackable from top to bottom.**

| Capability | OpenAI Skydive | OpenDive (Target) |
| :--- | :--- | :--- |
| **Interaction Model** | Real-time voice + live screen + overlays | Real-time voice + live screen + overlays |
| **Privacy** | Continuous desktop video streamed to OpenAI cloud | **Local-first** (on-device capture, optional BYO API/local models) |
| **Usage Limits** | ~5 hrs/week (Pro 100) / metered per minute | **Unlimited** (your hardware, your keys) |
| **Models** | Locked to GPT-6.1 Terra | **Model-agnostic** (local MLX/vLLM + any cloud VLM/Realtime API) |
| **Safety & Override** | Cloud-side guardrails + hardware mouse override | **Local policy engine** + instant hardware mouse/hotkey kill-switch |
| **Extensibility** | Closed binary | **MIT-licensed**, hackable Swift + Python/Rust stack |

---

## Core Design Principles

- **Kill the Screenshot Loop:** Continuous low-overhead capture via macOS `ScreenCaptureKit` paired with frame-delta diffing and live `AXUIElement` accessibility trees — never burn tokens re-encoding unchanged pixels.
- **Hybrid System 1 + System 2:** Instead of brute-forcing a massive frontier model on raw 60fps video, OpenDive pairs ultra-fast local reflexes (streaming ASR + lightweight GUI grounding + accessibility tree lookup) with an optional System 2 planner (local or cloud) for complex multi-step reasoning.
- **Human-in-the-Loop First:** Move your physical mouse or hit the kill-switch and you immediately take back control. Visual overlays circle and highlight UI elements before or while acting.
- **Safety at High Speed:** When an agent can click 100+ times a minute, guardrails can't be an afterthought. Destructive or external actions (sending messages, deleting files, terminal mutations) trigger a local confirmation gate without slowing down benign navigation.

---

## Architecture

OpenDive is designed around four decoupled layers so every piece can be benchmarked, swapped, and upgraded independently:

```mermaid
flowchart LR
    subgraph OS["1. Native OS Layer (Swift / macOS)"]
        SC["ScreenCaptureKit\n(Frame Deltas)"]
        AX["AXUIElement\n(Live UI Tree)"]
        MIC["AVAudioEngine\n(Streaming Mic)"]
        INJ["CGEvent Injector\n+ Mouse Override"]
        OVL["Transparent Overlay\n(Annotations / Circles)"]
    end

    subgraph S1["2. System 1 — Fast Reflexes"]
        ASR["Streaming ASR\n(Local VAD + STT)"]
        GRD["Fast GUI Grounder\n(Local VLM / AX Matcher)"]
        SAFE["Local Safety Gate\n(Destructive Action Pause)"]
    end

    subgraph S2["3. System 2 — Reasoning & Planning"]
        PLAN["Multimodal Planner\n(Local MLX / vLLM or BYO Cloud)"]
    end

    SC --> GRD
    AX --> GRD
    MIC --> ASR
    ASR --> PLAN
    ASR --> GRD
    GRD --> SAFE
    PLAN --> GRD
    SAFE --> INJ
    GRD --> OVL
    PLAN --> OVL
```

---

## Roadmap

OpenDive is being built in the open from day one. Here is the path from zero to daily-driver:

- [ ] **Phase 1 — Native macOS Spine (`opendive-mac`)**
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

---

## Contributing

We are just getting started and actively exploring the architecture. If you've worked with:
- macOS `ScreenCaptureKit`, `AXUIElement`, `CGEvent`, or Metal/CoreGraphics overlays
- Local Apple Silicon inference (`MLX`, `mlx-vlm`, `whisper.cpp`, `sherpa-onnx`)
- Open-weight GUI grounding models (`UI-TARS`, `Qwen-VL`, `CUA`)
- Real-time multimodal streaming & KV-cache management

**Open an issue, start a discussion, or submit a PR.** Let's build the open, local, unlimited computer-use interface together.

---

## License

[MIT](LICENSE)
