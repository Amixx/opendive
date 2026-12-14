# DECISIONS

Append-only log of decisions that shape OpenDive. Each decision is one file under `decisions/`; this page indexes them by date, newest at the bottom. To reverse a decision, add a new one and mark the old index entry `(superseded)` without rewriting the old note.

To add a decision, write `decisions/YYYY-MM-DD-<area>-<short-kebab-slug>.md` with an H1 title, a `YYYY-MM-DD — **[AREA]**` line, the decision, and its `_Why._`. Append one link to the matching date section below, or add a new date section at the end.

## 2026-12-14

- **[ARCH]** [Split native macOS host (Swift) from agent brain (Python) over Unix socket](decisions/2026-12-14-arch-swift-host-python-agent-split.md)
- **[MODELS]** [Support both local MLX/server VLMs and remote VLMs behind one provider interface](decisions/2026-12-14-models-dual-local-and-remote-vlm-interface.md)
- **[GROUNDING]** [Use AX-first System 1 grounding before escalating to VLM](decisions/2026-12-14-grounding-ax-first-before-vlm.md)
- **[SAFETY]** [Tag synthetic CGEvents and trip instant override on physical mouse movement](decisions/2026-12-14-safety-physical-mouse-override-and-action-gate.md)
- **[VOICE]** [Use native Apple SpeechAnalyzer in Swift host with AX contextualStrings](decisions/2026-12-14-voice-apple-speechanalyzer-in-swift-host.md)
- **[BARGE-IN]** [Use two-stage barge-in: 96 ms VAD soft-pause then partial transcript confirmation](decisions/2026-12-14-bargein-two-stage-vad-soft-pause-then-partial-confirm.md)
- **[MODELS]** [Benchmark top 5 local open-weight VLMs head-to-head on 16 GB M1 Pro before locking default](decisions/2026-12-14-models-benchmark-top-5-local-vlms-on-16gb-m1-pro.md)
- **[REPO]** [Use cheap Ubuntu-only CI for agent checks and simple sibling worktrees](decisions/2026-12-14-repo-cheap-ubuntu-ci-and-simple-worktrees.md)
- **[PRODUCT]** [Focus first real-world wedge on Blender scene cleanup with verified object-ID adapter](decisions/2026-12-14-product-blender-scene-cleanup-wedge.md)
- **[MOAT]** [Rank frontier bets: temporal target ranker, speculative preview, outcome verifier, bounded MLX KV](decisions/2026-12-14-moat-frontier-bet-order.md)
- **[SAFETY]** [Keep live input off by default (preview-only) until Swift-authoritative command contract ships](decisions/2026-12-14-safety-preview-only-default-until-swift-authority.md)
- **[MODELS]** [Select Qwen3-VL-4B-Instruct-4bit (norm1000 + dirty-rect crops) as default local VLM on 16 GB Apple Silicon](decisions/2026-12-14-models-select-qwen3-vl-4b-default-local-vlm.md)
