# Architecture

OpenDive is designed around four decoupled layers so every piece can be benchmarked, swapped, and upgraded independently.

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

## Process Split

- **`host/` (`opendive-host`, SwiftPM):** Native macOS daemon owning `ScreenCaptureKit` frame capture + tile delta detection, `AXUIElement` tree snapshots, `CGEvent` input injection + physical-mouse override tap, and the click-through transparent `NSWindow` overlay. Exposes newline-delimited JSON-RPC over a local Unix domain socket (`/tmp/opendive.sock`) or `--stdio`.
- **`agent/` (`opendive-agent`, Python + `uv`):** Orchestrator owning voice/VAD, System 1 `AXUIElement` grounding, dual local (`mlx-vlm` / Ollama / vLLM) and remote (OpenAI / Anthropic / Gemini) VLM providers, and the local sub-millisecond safety gate.

For durable architectural choices and their rationales, see [DECISIONS.md](DECISIONS.md).
