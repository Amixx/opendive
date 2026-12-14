# Support both local MLX/server VLMs and remote VLMs behind one provider interface

2026-12-14 — **[MODELS]**

Define a single `VisionGrounder` / `Planner` provider interface in `agent/` with first-class implementations for both local VLMs (`mlx-vlm` on Apple Silicon and OpenAI-compatible local servers like Ollama/vLLM/llama.cpp) and remote VLMs (OpenAI / Anthropic / Gemini / OpenRouter).

_Why._ A 16 GB Apple Silicon machine can run quantized 2B–7B local GUI grounders for private, zero-cost daily use, while remote frontier/realtime VLMs deliver higher accuracy and faster end-to-end UX today on dense visual apps (Photoshop, Blender, complex web canvases). Supporting both behind one contract lets users choose privacy vs. capability per task and lets us benchmark both paths head-to-head on identical traces.
