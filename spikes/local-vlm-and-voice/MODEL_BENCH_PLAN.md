# 5-Model Local VLM GUI Grounding Benchmark Plan (16 GB M1 Pro)

**Date:** 2026-12-14  
**Status:** Ready for user download approval (`--dry-run` verified 100%, **0 GB weights downloaded yet**)  
**Files:**
- Suite Generator: [generate_suite.py](file:///Users/imantsliepins/Personal/opendive/spikes/local-vlm-and-voice/generate_suite.py)
- Suite Manifest (10 PNGs + 10 dirty-rect crops): [suite/suite.json](file:///Users/imantsliepins/Personal/opendive/spikes/local-vlm-and-voice/suite/suite.json)
- 5-Model Benchmark Harness: [bench_5_models.py](file:///Users/imantsliepins/Personal/opendive/spikes/local-vlm-and-voice/bench_5_models.py)

---

## 1. Selected Top 5 Local Open-Weight VLMs (Verified Late 2026 — 3 Distinct Families)

Every HuggingFace repository below was verified directly against the HuggingFace Hub API (`?blobs=true`) for exact download sizes and file existence. The 5 models span **3 distinct families** (Google Gemma 4, Alibaba Qwen3-VL / Qwen3.5, ByteDance UI-TARS), **GUI-grounding specialization**, and **16 GB unified-memory fit**:

| # | Key | Verified Model ID (`mlx-vlm`) | Ollama Tag | Exact Download | Est. Resident RAM (16 GB M1 Pro) | Published ScreenSpot-Pro / OSWorld | Primary Backend | Role in Benchmark |
| :-: | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| 1 | `gemma-4-e4b` | `mlx-community/gemma-4-e4b-it-4bit` | `gemma4:e4b` | **5.18 GB** | ~5.4–6.2 GB | Google Gemma 4 multimodal (E4B) | `mlx-vlm` / `ollama` | **Google Gemma 4 challenger** (cross-family multimodal baseline) |
| 2 | `qwen3-vl-4b` | `mlx-community/Qwen3-VL-4B-Instruct-4bit` | `qwen3-vl:4b` | **3.11 GB** | ~3.4–4.0 GB | **~49.2%–60.5%** ScreenSpot-Pro | `mlx-vlm` / `ollama` | **Recommended 16 GB daily-driver default** (best accuracy-per-GB & speed sweet spot) |
| 3 | `qwen3.5-4b` | `mlx-community/Qwen3.5-4B-MLX-4bit` | `qwen3.5:4b` | **3.06 GB** | ~3.3–3.9 GB | Native multimodal 4B edge tier | `mlx-vlm` / `ollama` | **Next-gen unified 4B challenger** (tests whether unified Qwen3.5-4B beats Qwen3-VL-4B on macOS GUI grounding) |
| 4 | `ui-tars-1.5-7b` | `mlx-community/UI-TARS-1.5-7B-4bit` | *(MLX only)* | **4.89 GB** | ~5.4–6.2 GB | **49.6%** ScreenSpot-Pro / **27.5%** OSWorld (100-step) | `mlx-vlm` | **Dedicated GUI-agent specialist** (ByteDance Seed end-to-end GUI grounding model) |
| 5 | `qwen3-vl-8b` | `mlx-community/Qwen3-VL-8B-Instruct-4bit` | `qwen3-vl:8b` | **5.78 GB** | ~6.0–6.8 GB | **~54.6%–65.2%** ScreenSpot-Pro | `mlx-vlm` / `ollama` | **Accuracy ceiling / 16 GB swap stress-test** (verifies whether extra accuracy justifies swap/latency cost) |

### Disk & Download Summary
- **Total download if all 5 models are kept cached:** **22.02 GB**
- **Peak disk usage with `--cleanup-after`:** **5.78 GB** (each model's HuggingFace cache folder is deleted immediately after its 10-case full + crop run finishes)
- **Fast 2-model subset (`qwen3-vl-4b` + `qwen3.5-4b`):** **6.17 GB** total

---

## 2. 10-Case macOS GUI Grounding Suite (`1280×800`)

Generated deterministically with native macOS San Francisco (`SFNS.ttf`) & Menlo (`Menlo.ttc`) typography in [suite/suite.json](file:///Users/imantsliepins/Personal/opendive/spikes/local-vlm-and-voice/suite/suite.json). Each case is evaluated on both the **full `1280×800` frame** and its **dirty-rect crop** (testing crop-offset coordinate translation back to screen space):

| # | Case ID | Category | Difficulty | Target Size | Crop Reduction | Grounding Challenge |
| :-: | :--- | :--- | :---: | :---: | :---: | :--- |
| 1 | `01_toolbar_icon` | Dense toolbar icon | Hard | `28×28` | **33.3×** | Small gear icon among 14 adjacent IDE toolbar buttons |
| 2 | `02_modal_destructive` | Modal primary vs destructive | Easy | `102×38` | **7.3×** | Red `"Delete"` button vs adjacent `"Cancel"` in alert sheet |
| 3 | `03_dark_sidebar` | Dark-mode sidebar nav | Easy | `216×34` | **11.0×** | `"Archive"` item in 10-item dark macOS Mail sidebar |
| 4 | `04_dense_checkbox` | Small dense checkbox | Hard | `22×22` | **8.5×** | Pinpoint checkbox (not label) next to `"Show hidden files in Finder"` |
| 5 | `05_browser_tab_close` | Browser tab `×` button | Hard | `18×18` | **24.9×** | Close `×` button specifically on `"Figma - Overlay Spec"` tab |
| 6 | `06_dropdown_menu` | Overlapping dropdown | Medium | `224×32` | **9.3×** | `"Export as JSON"` inside floating menu over background cards |
| 7 | `07_text_input` | Text input placeholder | Easy | `628×42` | **5.1×** | `"Webhook URL"` input with `https://hooks.example.com/v1` placeholder |
| 8 | `08_segmented_control` | Segmented control | Medium | `94×30` | **10.8×** | `"Auto"` segment inside `Light \| Dark \| Auto` control |
| 9 | `09_dirty_rect_subpanel` | Dirty-rect sub-panel | Medium | `192×40` | **7.9×** | `"Publish Changes"` in bottom-right Inspector (`offset x=864, y=458`) |
| 10 | `10_ambiguous_spatial` | Ambiguous spatial ordinal | Hard | `96×38` | **6.1×** | `"the second 'Edit' button from the top"` across 5 identical rows |

---

## 3. Dry-Run Verification & Execution Commands

### Already Verified (`--dry-run`, 0 downloads)
`uv run bench_5_models.py --dry-run` passed **10/10 full-frame** and **10/10 dirty-rect crop** (`0.0 px` error across all 5 models, including JSON, `0..1000` norm, UI-TARS `click(start_box=...)` parsing, `psutil` RSS, and `sysctl vm.swapusage` delta).

### Commands to Run After Download Approval

```bash
cd /Users/imantsliepins/Personal/opendive/spikes/local-vlm-and-voice

# Option A: Full 5-model MLX-VLM benchmark (auto-starts mlx_vlm.server, purges weights after each model -> max 5.78 GB disk)
uv run bench_5_models.py --models all --backend mlx --auto-start-mlx --cleanup-after

# Option B: Fast 16 GB sweet-spot comparison first (Qwen3-VL-4B vs Qwen3.5-4B vs UI-TARS-1.5-7B = 11.06 GB total or 4.89 GB peak w/ cleanup)
uv run bench_5_models.py --models qwen3-vl-4b,qwen3.5-4b,ui-tars-1.5-7b --backend mlx --auto-start-mlx --cleanup-after

# Option C: Zero-MLX-install test via existing Ollama daemon (after `ollama pull qwen3-vl:2b qwen3-vl:4b qwen3-vl:8b`)
uv run bench_5_models.py --models qwen3-vl-2b,qwen3-vl-4b,qwen3-vl-8b --backend ollama

# Option D: Apples-to-apples local + remote VLM comparison (Gemini / Claude / OpenAI)
GEMINI_API_KEY=... uv run bench_5_models.py --models qwen3-vl-4b --backend mlx --auto-start-mlx --remote gemini:gemini-2.5-flash
```

Outputs are written to `results/leaderboard.md` and `results/benchmark_results.json`.
