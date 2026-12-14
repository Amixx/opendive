# Benchmark top 5 local open-weight VLMs head-to-head on 16 GB M1 Pro before locking default

2026-12-14 — **[MODELS]**

Instead of guessing a single default local VLM from published leaderboard numbers alone, build a reproducible 10-case macOS GUI grounding benchmark suite (covering full-frame and dirty-rect crops) and benchmark the top 5 candidate local VLMs head-to-head on this 16 GB M1 Pro, measuring hitbox accuracy, TTFT, total latency, peak resident RAM, and swap pressure before locking the default.

_Why._ Published benchmarks like ScreenSpot-Pro rarely measure 4-bit quantized Apple Silicon latency, dirty-rect crop accuracy, or swap-thrashing behavior under real 16 GB unified-memory headroom (~4.5–6.0 GB available). Empirically measuring the top 5 candidates ensures our default local model is chosen on real M1 Pro numbers.
