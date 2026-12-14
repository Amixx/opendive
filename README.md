# OpenDive

OpenDive is an open-source, local-first computer-use agent for macOS that you control by voice or text. You say or type what you want, it finds the control on screen, draws an overlay around it, and clicks it if you allow live input. In the default local mode, screenshots and accessibility data stay on your Mac.

OpenDive is pre-alpha research code, MIT-licensed. It previews actions by default and does not click until you pass `--live-input`.

## What works today

- A native Swift host reads the screen continuously (ScreenCaptureKit), snapshots the accessibility tree, draws a click-through overlay, and posts tagged mouse and keyboard events.
- Speech uses Apple's speech recognizer, on-device when the Mac supports it. Otherwise macOS may send audio to Apple. Speaking pauses the agent, and "stop" cancels it.
- Grounding tries the accessibility tree first, then a local vision-language model behind any OpenAI-compatible server, such as mlx-vlm, Ollama or vLLM. Cloud models (OpenAI, Anthropic, Gemini) are used only with `--allow-cloud`.
- The Swift host rejects an action if you moved or clicked the mouse, pressed a key, switched apps or said "stop" since the agent planned it. Deleting, sending and similar actions need typed confirmation in `opendive run` and are refused in voice mode.

## Current limits

- **No default local model is settled.** A 10-case synthetic benchmark on a 16 GB M1 Pro ([leaderboard](spikes/local-vlm-and-voice/results/leaderboard.md)) favors Qwen3-VL-4B, which hit 9 of 10 targets, but each model's coordinate units were fitted on those same cases. The CLI still defaults to Qwen2.5-VL-7B.
- Clicks are confirmed as sent, not as having done the right thing. Nothing yet checks the outcome.

## Where it fits

If an app has a good API or MCP server, use that: it edits by ID, exactly and undoably. OpenDive is for the rest:

- Apps and web portals with no integration, or where you can't install one.
- Dialogs and prompts that block an app's API.
- Showing a person where a control is instead of doing the step for them.
- One supervised task that crosses several apps, where you interrupt and redirect it as it works.

## Research direction (planned)

None of this is built yet. The aim is an agent that understands corrections such as "no, the other one", stops before the wrong edit and can show that the right edit happened:

1. Pick the target from timing: pointer movement, speech timing and recent selections, with "none" and "ask" as answers.
2. Prepare previews from unfinished speech and withdraw them when you correct yourself.
3. Check the result independently of the model that acted.
4. Learn from verified corrections.

Reusing a streaming KV cache in MLX is a separate, time-boxed experiment. The first planned pilot is a door review in Archicad: point at doors while speaking, correct the selection mid-sentence, and check a door schedule for exactly which doors changed.

## Quick start

Requires macOS 14+, Apple Silicon, Swift 6, Python 3.12 with [uv](https://docs.astral.sh/uv/), and a local OpenAI-compatible VLM server at `http://localhost:8080/v1` (or set `OPENDIVE_LOCAL_VLM_URL` and `OPENDIVE_LOCAL_VLM_MODEL`).

```bash
cd host && ./build.sh
.build/OpenDiveHost.app/Contents/MacOS/opendive-host --request-voice-permissions
.build/OpenDiveHost.app/Contents/MacOS/opendive-host --serve --socket /tmp/opendive.sock

# in another terminal
cd agent
export OPENDIVE_HOST_SOCKET=/tmp/opendive.sock
uv run opendive doctor
uv run opendive run "click Export"   # preview only; add --live-input to click
uv run opendive listen               # voice commands
```

Grant Accessibility, Screen Recording, Microphone and Speech Recognition when macOS asks. Host commands and the JSON-RPC protocol are in [host/README.md](host/README.md).

More: [ARCHITECTURE.md](ARCHITECTURE.md), [ROADMAP.md](ROADMAP.md), [DECISIONS.md](DECISIONS.md).

## Contributing

Issues and pull requests are welcome, especially from people who know ScreenCaptureKit, the accessibility API, MLX or GUI grounding models. Run `make check` before opening a pull request, and `make release-gate-mac` on a Mac when you change the host.

## License

[MIT](LICENSE)
