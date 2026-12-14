# Select Qwen3-VL-4B-Instruct-4bit (norm1000 + dirty-rect crops) as default local VLM on 16 GB Apple Silicon

2026-12-14 — **[MODELS]**

Adopt `mlx-community/Qwen3-VL-4B-Instruct-4bit` with explicit per-model `norm1000` coordinate decoding and dirty-rect cropping as the default local VLM for 16 GB Apple Silicon Macs, based on our 5-model head-to-head benchmark (`spikes/local-vlm-and-voice/results/leaderboard.md`) across 3 model families (`gemma-4-e4b`, `qwen3-vl-4b`, `qwen3.5-4b`, `ui-tars-1.5-7b`, `qwen3-vl-8b`).

_Why._ On the 10-case macOS GUI suite (`mlx-vlm 0.8.4`, M1 Pro 16 GB), `qwen3-vl-4b` achieved the highest accuracy (**90% full / 90% crop**), lowest mean pixel error (**7.7 px** on crops), fastest crop TTFT (**864 ms**, a 5.15× speedup over 4,454 ms full-frame), and smallest peak memory (**3.46–3.87 GB**, zero swap increase). `qwen3.5-4b` collapsed on crops (0/10), `qwen3-vl-8b` ran 2× slower with swap pressure and regressed on crops (5/10), and `gemma-4-e4b` was fastest full-frame (1,368 ms) but lower precision (50% full / 70% crop, 5.47 GB). Caveat: timings were collected on a shared working laptop with concurrent worktree activity; future sweeps will separate process RSS from Metal peak memory and add real app traces + absent-target cases.
