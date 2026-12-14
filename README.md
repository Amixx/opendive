<div align="center">

# 🪂 OpenDive

**The open-source, local-first alternative to OpenAI Skydive.**

*Real-time voice & screen computer-use for macOS — zero cloud surveillance, zero weekly hour caps, bring your own models.*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Status: Early Alpha](https://img.shields.io/badge/Status-Pre--Alpha-orange.svg)](ROADMAP.md)
[![Platform: macOS](https://img.shields.io/badge/Platform-macOS%20(Apple%20Silicon)-black.svg)](#)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](#contributing)

[Why OpenDive?](#why-opendive) • [Architecture](ARCHITECTURE.md) • [Roadmap](ROADMAP.md) • [Decisions](DECISIONS.md) • [Contributing](#contributing)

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

## Docs

- **[Architecture](ARCHITECTURE.md)** — Four-layer system diagram and Swift host / Python agent split.
- **[Roadmap](ROADMAP.md)** — Phased milestones from native macOS spine to cross-platform daily driver.
- **[Decisions](DECISIONS.md)** — Append-only log of architecture and product decisions.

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
