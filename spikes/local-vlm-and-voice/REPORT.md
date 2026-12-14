# Spike Report: Local Apple Silicon VLM + Streaming Voice Stack (16 GB M1 Pro)

**Date:** 2026-12-14  
**Target Hardware:** Apple M1 Pro (10-core: 8P+2E, ~200 GB/s unified memory bandwidth), 16 GB RAM, macOS 27.2.1 (`26B131`), Swift 6.4.2  
**Harness:** [bench_voice_and_vlm.py](file:///Users/imantsliepins/Personal/opendive/spikes/local-vlm-and-voice/bench_voice_and_vlm.py) | **Test Fixture:** [test_ui.png](file:///Users/imantsliepins/Personal/opendive/spikes/local-vlm-and-voice/test_ui.png)

---

## 1. Local Machine & Tooling Audit (Read-Only)

| Component | Status | Details |
| :--- | :--- | :--- |
| **OS / Swift** | Installed | macOS 27.2.1 (`arm64-apple-macosx27.2.0`), Swift 6.4.2 — **supports native macOS 26/27 `SpeechAnalyzer`** |
| **Ollama** | Running (`:11434`) | `ollama 0.40.22` at `/usr/local/bin/ollama`; **0 models pulled** |
| **llama.cpp** | Installed | `llama-cli` & `llama-server` v1.1.1 (build 12977, Homebrew arm64) |
| **whisper.cpp** | Installed | `whisper-cli` (Homebrew); no cached `.bin` weights |
| **FFmpeg / Audio** | Installed | `ffmpeg` (Homebrew); AVFoundation detects `[0] MacBook Pro Microphone` and `[1] Microsoft Teams Audio` |
| **Python / uv** | Installed | `uv 0.13.4`, Python 3.12.0 (`PIL`, `openai`, `anthropic`, `google` present globally) |
| **MLX / PortAudio** | Not installed | No `mlx-vlm`, `mlx-whisper`, `portaudio`, or cached HuggingFace weights (`~/.cache/huggingface/hub` is empty) |

> **Key takeaway:** Because `portaudio` is absent and OpenDive's host is native Swift (`opendive-mac`), Python audio benchmarks should use `ffmpeg` AVFoundation (zero extra brew deps) while production capture uses Swift `AVAudioEngine` + `SpeechAnalyzer`.

---

## 2. Exact 16 GB M1 Pro Memory Budget

Live `vm_stat` / `memory_pressure` snapshot on this machine during normal dev use:
- **Wired:** ~2.66 GB (`170,096` × 16 KB pages)
- **Active:** ~3.88 GB | **Inactive:** ~3.86 GB | **Anonymous working set:** ~5.15 GB
- **Historical swap I/O:** 1.79M swapins / 2.44M swapouts (macOS already compresses/swaps under daily-driver load).

On a 16 GB Mac running a browser, IDE, and target apps, **safe non-swapping unified memory headroom for OpenDive is ~4.5–6.0 GB** (and macOS Metal defaults to ~10.6 GB max wired GPU allocation across the whole system). Exceeding ~6 GB resident for OpenDive causes swap thrashing and multi-second VLM stalls.

| Subsystem | 100% Local Mode (Tight Fit) | Hybrid Mode (Recommended Daily Driver) |
| :--- | :---: | :---: |
| macOS Kernel + WindowServer + Services | ~3.0 GB | ~3.0 GB |
| User Apps (Browser, IDE, target app) | ~6.5–7.5 GB | ~6.5–8.5 GB |
| OpenDive Swift Host (`SCKit`, `AX`, Overlay, `AVAudioEngine`) | ~0.15 GB | ~0.15 GB |
| OpenDive Python Agent Brain + IPC | ~0.15 GB | ~0.15 GB |
| **Streaming Voice (VAD + STT)** | **~0.05–0.15 GB** (`SpeechAnalyzer` on ANE) *or* ~0.6–1.2 GB (`parakeet-mlx`) | **~0.05–0.15 GB** (`SpeechAnalyzer` on ANE) |
| **GUI Grounding VLM (4-bit MLX)** | **~3.2–4.0 GB** (`Qwen3-VL-4B-4bit` + KV + vision encoder) | **0 GB** (or optional on-demand 4B fallback) |
| **Total Working Set** | **~13.1–15.0 GB** *(fits without heavy swap)* | **~9.8–12.0 GB** *(plenty of headroom)* |

> **Implication:** A **7B–8B 4-bit VLM** (~5.2–6.2 GB resident with vision encoder + KV cache) **will push a 16 GB M1 Pro into swap** whenever a browser + IDE are open, especially if paired with a GPU-resident STT model. Running STT on the **Apple Neural Engine (`SpeechAnalyzer`)** saves 0.8–1.5 GB of unified memory and avoids GPU contention with MLX.

---

## 3. Component Evaluations (Late 2026)

### 3.1 Local GUI Grounding VLMs (MLX 4-bit on M1 Pro)

M1 Pro effective Metal memory bandwidth for 4-bit decode is ~140–160 GB/s (of 200 GB/s theoretical), so decode speed scales roughly as `~150 / weights_GB` tok/s. Because grounding replies are tiny (~15–30 tokens: `{"x": 1055, "y": 94}`), **vision-encoder prefill TTFT dominates latency** — making dirty-rect crops critical.

In our harness fixture ([test_ui.png](file:///Users/imantsliepins/Personal/opendive/spikes/local-vlm-and-voice/test_ui.png)), a `ScreenCaptureKit` dirty-rect crop around a target shrinks payload from **`1280×800` (21.8 KB, ~1.02M px) → `390×234` (4.1 KB, ~91K px)** — an **11.2× pixel / ~90% vision-token reduction**.

| Model (HuggingFace / MLX 4-bit) | Params | 4-bit Resident RAM (Weights + Vision + KV) | ScreenSpot-Pro Accuracy | Est. Decode (M1 Pro) | Est. TTFT (Full vs Crop) | 16 GB Fit |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`mlx-community/Qwen3-VL-4B-Instruct-4bit`** | 4B | **~3.2–3.8 GB** | **~49.2%** (up to ~59% w/ thinking) | **~45–55 tok/s** | ~0.9–1.5 s / **~0.25–0.45 s** | **Best 16 GB default** |
| **`mlx-community/Qwen3-VL-8B-Instruct-4bit`** | 8B | ~5.6–6.5 GB | **~54.6%** | ~24–30 tok/s | ~1.8–2.8 s / ~0.5–0.8 s | Tight (swaps w/ heavy apps) |
| **`mlx-community/UI-TARS-1.5-7B-4bit`** | 7B (~8B eff.) | ~5.4–6.2 GB | **~49.6%** | ~25–30 tok/s | ~1.7–2.5 s / ~0.5–0.8 s | Tight; strong GUI action priors |
| **`mlx-community/Qwen2.5-VL-3B-Instruct-4bit`** | 3B | ~2.5–3.0 GB | ~25–30% | ~55–65 tok/s | ~0.7–1.2 s / ~0.2–0.35 s | Fits easily; lower dense-UI accuracy |
| **`mlx-community/Qwen2.5-VL-7B-Instruct-4bit`** | 7B | ~5.2–6.0 GB | ~35–40% | ~25–32 tok/s | ~1.7–2.5 s / ~0.5–0.8 s | Superseded by Qwen3-VL-4B/8B |
| `OS-Atlas-7B` / `ShowUI-2B` | 7B / 2B | ~5.0 GB / ~1.8 GB | 18.9% / 7.7% | ~28 / ~75 tok/s | — | **Obsolete** on dense desktop UIs |

**Verdict:** `Qwen3-VL-4B-Instruct-4bit` is the standout breakthrough for 16 GB Macs — it matches `UI-TARS-1.5-7B` on ScreenSpot-Pro (~49%) at **half the RAM (~3.5 GB)** and **~2× the speed**. `UI-TARS-1.5-7B-4bit` or `Qwen3-VL-8B-Instruct-4bit` remain great opt-in upgrades for 24–32 GB+ Macs or dedicated-session 16 GB runs.

### 3.2 Local Streaming Voice (VAD + STT) & Barge-In

Barge-in ("wait, stop") requires **<150–250 ms** from speech onset to action pause. Our synthetic 32 ms frame reflex VAD benchmark (`bench_voice_and_vlm.py audio-vad --synthetic`) measured on this M1 Pro:
- **Per-frame VAD compute:** `p50 = 9.79 µs`, `p95 = 11.42 µs`, `p99 = 25.03 µs`
- **Algorithmic onset-to-trigger floor (3 × 32 ms frames):** **`96.0 ms`** (zero GPU usage).

| Voice Stack | Runtime / Accelerator | Resident RAM | Streaming / Barge-In Latency | Languages | Pros / Cons for OpenDive |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Apple `SpeechAnalyzer`** (macOS 26/27) | Swift native / **Neural Engine** | **~50–150 MB** (system-managed) | **Sub-200 ms** live partials (`AsyncSequence`) | Apple system locales | **Best fit for macOS Swift host:** zero GPU contention with MLX, supports `contextualStrings` (up to 100 app/UI hints), 100% offline. macOS-only. |
| **Silero VAD + `sherpa-onnx`** (Zipformer/Paraformer) | ONNX Runtime / CPU | **~200–400 MB** (~15 MB VAD) | **~100–300 ms** partials (<1 ms/frame VAD) | EN / multilingual packs | **Best cross-platform fallback:** tiny RAM, zero GPU contention, fast C++/Python/Swift bindings. |
| **`parakeet-mlx`** (`parakeet-tdt-0.6b-v3`) | MLX / Metal GPU | ~0.8–1.2 GB | **~160–250 ms** chunk streaming (60–80× RTF) | EN + 25 EU languages | Higher accuracy than Whisper on EN/EU; shares GPU bandwidth with MLX VLM. |
| **`moonshine`** (`mlx-audio` tiny/base) | MLX / Metal GPU | ~150–400 MB | **~100–200 ms** short-utterance TTFT | Primarily EN | Great ultra-low-RAM edge fallback if avoiding Apple frameworks. |
| **`mlx-whisper`** (`large-v3-turbo` / `tiny` / `base`) | MLX / Metal GPU | ~0.3 GB (`tiny`) – ~1.8 GB (`turbo`) | ~500–1500 ms (unless `Lightning-SimulWhisper`) | 99 languages | Best 99-language coverage, but non-streaming by default; `turbo` eats GPU RAM needed by VLM. |
| **`whisper.cpp`** (`whisper-cli`, installed) | Metal / CoreML | ~0.3–1.6 GB | ~400–1200 ms (chunked) | 99 languages | Already installed via Homebrew; better for batch/turn-based than true sub-200 ms barge-in. |

**Verdict:** Pair **instant local VAD / energy+Silero reflex (~96 ms)** (for immediate pause/ducking or push-to-talk gating) with **Apple `SpeechAnalyzer`** in the Swift host for zero-GPU-overhead streaming transcripts and `contextualStrings` UI vocabulary biasing. Keep `Silero VAD + sherpa-onnx` as the portable fallback for Linux/Windows or older macOS.

### 3.3 Remote Realtime & Fast VLM Options (Hybrid Path)

| Provider / Endpoint | Pricing (per 1M tokens, late 2026) | Typical TTFT | Vision / Streaming Fit | Best Role in OpenDive |
| :--- | :--- | :---: | :--- | :--- |
| **Gemini 2.5 Flash / Gemini 3 Flash** (HTTP SSE + dirty-rect crops) | **$0.30–$0.50 in** / **$2.50–$3.00 out** (cached in: $0.03–$0.05) | **~300–500 ms** | Native vision + bounding-box grounding; tiny cost with cropped regions | **Best default Hybrid System 2 + VLM fallback** (cheapest, fastest vision TTFT) |
| **Gemini Live API** (WebSocket) | Token-billed (~25 tok/s audio + video frames; Flash tier) | **~300–500 ms** (S2S) | Native interleaved audio + screen video + server barge-in | Best **full cloud voice+screen** mode when user wants zero local STT/TTS |
| **Claude Haiku 5.5 / Sonnet 5.5** (HTTP SSE + dirty-rect crops) | Haiku: **$0.10 / $0.50**; Sonnet: **$2.00 / $10.00** (90% cache discount) | Haiku: **~350–600 ms**; Sonnet: ~0.9–1.8 s | `(w×h)/750` image tokens (~122 tok for `390×234` crop vs ~1,365 full); strong computer-use reasoning | **Sonnet 5.5** for complex multi-step System 2 planning; **Haiku 5.5** for ultra-cheap fast routing |
| **OpenAI GPT-5** (HTTP SSE) | $1.25 in / $10.00 out (90% cache discount) | ~0.8–2.2 s (depends on reasoning effort) | Strong multimodal reasoning; set minimal reasoning effort for reflex calls | Optional BYO System 2 planner |
| **OpenAI Realtime API** (`gpt-realtime-2.1` / `mini`) | Flagship: **$32 / $64 audio**; Mini: **$10 / $20 audio** ($5/1M img) | **~300–500 ms** (S2S) | Native speech-to-speech + image snapshots (~$0.10–$0.25/min uncached) | Expensive for continuous idle listening — **only activate on local VAD speech**, never stream silence |

---

## 4. Concrete Stack Recommendations

### Mode A: 100% Local Mode (Zero Cloud, Fits 16 GB M1 Pro)
- **Voice (Always-On):** Swift `AVAudioEngine` → lightweight reflex VAD (~96 ms) + **Apple `SpeechAnalyzer`** (Neural Engine, ~100 MB RAM, `contextualStrings` populated from live `AXUIElement` labels).
- **System 1 Grounding:** `AXUIElement` live tree match first (<5 ms, 0 MB) → fallback to **`mlx-community/Qwen3-VL-4B-Instruct-4bit`** served via `mlx_vlm.server` (OpenAI-compatible) on **dirty-rect crops** (~3.5 GB RAM, ~250–450 ms TTFT).
- **System 2 Planning:** Same `Qwen3-VL-4B-Instruct-4bit` instance (zero extra RAM; no model swapping). *(On 24 GB+ Macs, upgrade to `Qwen3-VL-8B-Instruct-4bit` or `UI-TARS-1.5-7B-4bit`.)*

### Mode B: Hybrid Mode (Recommended Daily Driver on 16 GB M1 Pro)
- **Voice (Always-On, Local):** Swift `AVAudioEngine` + **Apple `SpeechAnalyzer`** (zero cloud audio surveillance, zero per-minute Realtime API burn during silence).
- **System 1 Grounding (Local):** `AXUIElement` tree first → optional on-demand `Qwen3-VL-4B-Instruct-4bit` for private/sensitive windows, or fast remote crop grounding.
- **System 2 Planner + Hard Vision (Cloud BYO):** **`Gemini 3 Flash` / `Gemini 2.5 Flash`** (sub-500 ms TTFT, ~$0.30–$0.50/1M in) or **`Claude Sonnet 5.5`** (with prompt caching + dirty-rect crops) for complex multi-step workflows.

### Running the Benchmark Harness
```bash
cd /Users/imantsliepins/Personal/opendive/spikes/local-vlm-and-voice

# 1. Environment & synthetic VAD baseline (runs immediately, no downloads)
uv run bench_voice_and_vlm.py env
uv run bench_voice_and_vlm.py audio-vad --synthetic

# 2. Live MacBook Pro Microphone + AVFoundation VAD latency
uv run bench_voice_and_vlm.py audio-vad --live --device 0 --seconds 4

# 3. Local VLM (after pulling e.g. `ollama pull qwen3-vl:4b` or starting `mlx_vlm.server`)
uv run bench_voice_and_vlm.py vlm-local --provider ollama --model qwen3-vl:4b --crop
uv run bench_voice_and_vlm.py vlm-local --provider openai-compat \
  --base-url http://127.0.0.1:8080/v1 --model mlx-community/Qwen3-VL-4B-Instruct-4bit --crop

# 4. Remote VLM comparison (full frame vs dirty-rect crop)
GEMINI_API_KEY=... uv run bench_voice_and_vlm.py vlm-remote --provider gemini --model gemini-2.5-flash --crop
```

---

## 5. Open Architectural Decisions for the User

1. **Voice Stack (macOS-native vs Cross-Platform First):**
   - **Recommended:** **Apple `SpeechAnalyzer`** inside `opendive-mac` (Swift) for near-zero RAM/GPU overhead on macOS 26/27, with a clean socket event interface (`transcript.partial`, `transcript.final`, `vad.speech_start`) so `Silero VAD + sherpa-onnx` can plug in later for Linux/Windows.
   - *Alternative:* Build `Silero VAD + sherpa-onnx` or `parakeet-mlx` in Python from day one (cross-platform immediately, but costs 0.3–1.2 GB RAM + extra audio IPC).
2. **Default Local VLM for 16 GB Macs:**
   - **Recommended:** **`mlx-community/Qwen3-VL-4B-Instruct-4bit`** (~3.5 GB resident, ~49% ScreenSpot-Pro, fits alongside browser+IDE without swap).
   - *Alternative:* `UI-TARS-1.5-7B-4bit` or `Qwen3-VL-8B-Instruct-4bit` (~5.5–6.5 GB resident — stronger on raw full-screen grounding, but risks swapping on 16 GB).
3. **Default Remote VLM for Hybrid Mode:**
   - **Recommended:** **Fast HTTP SSE Vision with dirty-rect crops** (`Gemini 2.5/3 Flash` default, `Claude Sonnet 5.5` opt-in for heavy reasoning) — avoids per-minute audio billing and preserves local-only mic privacy.
   - *Alternative:* **Gemini Live API** or **OpenAI Realtime API** WebSocket (native speech-to-speech UX, but streams audio/video to cloud and incurs higher token burn).
4. **Barge-In Trigger Policy ("wait, stop"):**
   - **Recommended (Two-Stage):** Local reflex VAD speech onset (~96 ms) **immediately pauses** pending synthetic clicks (soft pause), while `SpeechAnalyzer` partial transcript confirms a stop keyword ("wait", "stop", "cancel") within ~200 ms to abort or redirect the plan (preventing false aborts from coughs/background noise without risking extra clicks).
   - *Alternative:* Hard abort on any VAD speech onset (fastest, ~96 ms, but sensitive to ambient noise) or keyword-only abort (~200–350 ms, risks 1–2 extra clicks before stopping).
