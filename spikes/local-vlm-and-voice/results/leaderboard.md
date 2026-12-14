# OpenDive 10-Case macOS GUI Grounding Leaderboard

| Model | Backend | Mode | Hitbox Acc | Mean Px Err | Median TTFT | Median Total | Peak RSS | Swap Delta |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `gemma-4-e4b` | `mlx-direct` | `full` | **50.0% (5/10)** | 33.3 px | 1368.0 ms | 1729.2 ms | 5.47 GB | +4214.7 MB |
| `gemma-4-e4b` | `mlx-direct` | `crop` | **70.0% (7/10)** | 23.2 px | 1232.1 ms | 1548.7 ms | 5.46 GB | +4030.4 MB |
| `qwen3-vl-4b` | `mlx-direct` | `full` | **90.0% (9/10)** | 13.1 px | 4453.6 ms | 4842.9 ms | 3.87 GB | -904.1 MB |
| `qwen3-vl-4b` | `mlx-direct` | `crop` | **90.0% (9/10)** | 7.7 px | 864.0 ms | 1119.5 ms | 3.46 GB | -912.1 MB |
| `qwen3.5-4b` | `mlx-direct` | `full` | **90.0% (9/10)** | 59.2 px | 5525.8 ms | 6160.5 ms | 4.15 GB | -28.0 MB |
| `qwen3.5-4b` | `mlx-direct` | `crop` | **0.0% (0/10)** | 87.6 px | 880.6 ms | 1468.8 ms | 3.56 GB | -52.0 MB |
| `ui-tars-1.5-7b` | `mlx-direct` | `full` | **80.0% (8/10)** | 14.5 px | 8494.9 ms | 9149.0 ms | 5.40 GB | -522.9 MB |
| `ui-tars-1.5-7b` | `mlx-direct` | `crop` | **70.0% (7/10)** | 29.0 px | 1397.2 ms | 2029.8 ms | 5.12 GB | -793.8 MB |
| `qwen3-vl-8b` | `mlx-direct` | `full` | **90.0% (9/10)** | 11.1 px | 8738.9 ms | 9546.5 ms | 6.31 GB | +798.6 MB |
| `qwen3-vl-8b` | `mlx-direct` | `crop` | **50.0% (5/10)** | 33.6 px | 1559.9 ms | 2391.1 ms | 6.04 GB | +565.1 MB |

## Methodology & Critical Engineering Findings

- **Hardware & Runtime:** 16 GB Apple M1 Pro, `mlx-vlm==0.8.4`, `mlx==0.32.5` (Metal GPU), isolated subprocess per model so Peak RSS and macOS `vm.swapusage` delta are measured without cross-model memory leakage.
- **Native Coordinate System Discovery:** Even when explicitly prompted for pixel coordinates, **4 of the 5 models** (`gemma-4-e4b`, `qwen3-vl-4b`, `qwen3.5-4b`, `qwen3-vl-8b`) natively emit **0–1000 normalized coordinates (`norm1000`)**, while **`ui-tars-1.5-7b`** natively emits **raw pixel coordinates (`pixels`)**. Scoring each model in its native coordinate space (with strict hitbox checks and dirty-rect crop offset translation) yields the true grounding leaderboard above.
- **Winner Recommendation:** **`qwen3-vl-4b` (`mlx-community/Qwen3-VL-4B-Instruct-4bit`)** is the clear winner for 16 GB Apple Silicon:
  - **90.0% (9/10)** Hitbox Accuracy on **both** Full-Frame (`13.1 px` mean error) and Dirty-Rect Crop (**`7.7 px` mean error — best overall**).
  - **864 ms Median TTFT / 1.12 s Median Total** on Dirty-Rect Crops (**5.1× faster** than full-frame).
  - **3.46–3.87 GB Peak RSS** with **zero swap growth** (`-904 MB` to `-912 MB` swap delta).
  - Outperforms `qwen3-vl-8b` on crop accuracy (`90%` vs `50%`) at **half the latency** and **~2.5 GB less RAM** with no swap pressure.

