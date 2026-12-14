#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "httpx>=0.27.0",
#   "pillow>=10.4.0",
#   "psutil>=6.0.0",
# ]
# ///
"""
OpenDive 5-Model Local VLM + Remote VLM GUI Grounding Benchmark Harness
=======================================================================

Evaluates the 12-case macOS GUI grounding suite (10 present-target cases + 2
absent-target abstention cases, in both full 1280x800 frame AND dirty-rect crop
with offset translation) across:
  - Top 5 local open-weight VLMs for 16 GB Apple Silicon (via mlx-vlm or ollama)
  - Optional remote VLMs (gemini, openai, anthropic) for apples-to-apples comparison

Metrics per model & mode:
  - Hitbox Accuracy (%) on present-target cases
  - Abstention Accuracy (%) on absent-target cases
  - Out-of-Range Coordinate Rejection Count
  - Mean Pixel Error (px)
  - TTFT (ms) & Total Latency (ms)
  - Peak Process RSS (GB via psutil) & Peak MLX Metal Memory (GB via mx.get_peak_memory, mlx-direct only)
  - macOS Swap Delta (MB via `sysctl vm.swapusage`)

Examples:
  # Verify suite, scoring math, crop translation, and leaderboard output (0 downloads):
  uv run bench_5_models.py --dry-run --out-dir /tmp/opendive-bench-dryrun

  # Run a subset of local models via MLX-VLM and purge weights after each model:
  uv run bench_5_models.py --models qwen3-vl-2b,qwen3-vl-4b --backend mlx --auto-start-mlx --cleanup-after

  # Run via already-running Ollama daemon:
  uv run bench_5_models.py --models qwen3-vl-2b,qwen3-vl-4b,qwen3-vl-8b --backend ollama

  # Compare local + remote Gemini & Claude on the exact same 10 cases:
  GEMINI_API_KEY=... uv run bench_5_models.py --models qwen3-vl-4b --remote gemini:gemini-2.5-flash
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import re
import resource
import shutil
import statistics
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx
import psutil
from PIL import Image

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_SUITE_JSON = SCRIPT_DIR / "suite" / "suite.json"
DEFAULT_RESULTS_DIR = SCRIPT_DIR / "results"


# ---------------------------------------------------------------------------
# Verified Top 5 Local VLMs for 16 GB Apple Silicon M1 Pro (Late 2026)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ModelSpec:
    key: str
    display_name: str
    hf_repo: str
    ollama_tag: str | None
    download_gb: float
    est_ram_gb: str
    screenspot_pro: str
    coord_mode: str  # "auto" | "pixels" | "norm1000"
    role: str


MODEL_REGISTRY: dict[str, ModelSpec] = {
    "gemma-4-e4b": ModelSpec(
        key="gemma-4-e4b",
        display_name="Gemma-4-E4B (4-bit)",
        hf_repo="mlx-community/gemma-4-e4b-it-4bit",
        ollama_tag="gemma4:e4b",
        download_gb=5.18,
        est_ram_gb="5.4-6.2",
        screenspot_pro="Google Gemma 4 E4B",
        coord_mode="norm1000",
        role="Google Gemma 4 multimodal challenger",
    ),
    "qwen3-vl-4b": ModelSpec(
        key="qwen3-vl-4b",
        display_name="Qwen3-VL-4B (4-bit)",
        hf_repo="mlx-community/Qwen3-VL-4B-Instruct-4bit",
        ollama_tag="qwen3-vl:4b",
        download_gb=3.11,
        est_ram_gb="3.4-4.0",
        screenspot_pro="~49.2-60.5%",
        coord_mode="norm1000",
        role="Recommended 16 GB default",
    ),
    "qwen3.5-4b": ModelSpec(
        key="qwen3.5-4b",
        display_name="Qwen3.5-4B (4-bit)",
        hf_repo="mlx-community/Qwen3.5-4B-MLX-4bit",
        ollama_tag="qwen3.5:4b",
        download_gb=3.06,
        est_ram_gb="3.3-3.9",
        screenspot_pro="Native MM 4B",
        coord_mode="norm1000",
        role="Next-gen unified multimodal 4B",
    ),
    "ui-tars-1.5-7b": ModelSpec(
        key="ui-tars-1.5-7b",
        display_name="UI-TARS-1.5-7B (4-bit)",
        hf_repo="mlx-community/UI-TARS-1.5-7B-4bit",
        ollama_tag=None,
        download_gb=4.89,
        est_ram_gb="5.4-6.2",
        screenspot_pro="49.6% (OSWorld 27.5%)",
        coord_mode="pixels",
        role="Dedicated GUI-agent specialist",
    ),
    "qwen3-vl-8b": ModelSpec(
        key="qwen3-vl-8b",
        display_name="Qwen3-VL-8B (4-bit)",
        hf_repo="mlx-community/Qwen3-VL-8B-Instruct-4bit",
        ollama_tag="qwen3-vl:8b",
        download_gb=5.78,
        est_ram_gb="6.0-6.8",
        screenspot_pro="~54.6-65.2%",
        coord_mode="norm1000",
        role="Accuracy ceiling / 16 GB swap test",
    ),
}


# ---------------------------------------------------------------------------
# System Memory & Swap Telemetry (macOS)
# ---------------------------------------------------------------------------

def read_macos_swap_used_mb() -> float | None:
    """Parse `sysctl vm.swapusage` -> used swap in MB."""
    try:
        out = subprocess.check_output(["sysctl", "vm.swapusage"], text=True, timeout=3)
        # Example: vm.swapusage: total = 2048.00M  used = 512.50M  free = 1535.50M  (encrypted)
        m = re.search(r"used\s*=\s*([0-9.]+)\s*([MGK]?)", out)
        if not m:
            return None
        val = float(m.group(1))
        unit = m.group(2).upper()
        if unit == "G":
            return round(val * 1024.0, 2)
        if unit == "K":
            return round(val / 1024.0, 2)
        return round(val, 2)
    except Exception:
        return None


def sample_backend_rss_gb(backend: str, server_pid: int | None = None) -> float:
    """Measure resident memory (RSS GB) of the target inference process or current process."""
    total_bytes = 0
    if server_pid is not None:
        try:
            proc = psutil.Process(server_pid)
            total_bytes += proc.memory_info().rss
            for child in proc.children(recursive=True):
                try:
                    total_bytes += child.memory_info().rss
                except psutil.Error:
                    pass
        except psutil.Error:
            pass
    elif backend == "ollama":
        for p in psutil.process_iter(["name", "cmdline", "memory_info"]):
            try:
                name = (p.info.get("name") or "").lower()
                cmd = " ".join(p.info.get("cmdline") or []).lower()
                if "ollama" in name or "ollama runner" in cmd:
                    mi = p.info.get("memory_info")
                    if mi:
                        total_bytes += mi.rss
            except psutil.Error:
                continue
    elif backend == "mlx":
        for p in psutil.process_iter(["name", "cmdline", "memory_info"]):
            try:
                cmd = " ".join(p.info.get("cmdline") or []).lower()
                if "mlx_vlm" in cmd:
                    mi = p.info.get("memory_info")
                    if mi:
                        total_bytes += mi.rss
            except psutil.Error:
                continue

    if total_bytes == 0:
        # Fallback to current Python process RSS (macOS ru_maxrss is in bytes)
        try:
            total_bytes = psutil.Process(os.getpid()).memory_info().rss
        except Exception:
            total_bytes = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    return round(total_bytes / (1024**3), 3)


# ---------------------------------------------------------------------------
# Coordinate Parsing, Out-of-Range Rejection & Abstention Scoring
# ---------------------------------------------------------------------------

@dataclass
class ParsedPrediction:
    status: str  # "point" | "absent" | "out_of_range" | "unparsed"
    point: tuple[float, float] | None = None
    raw_coords: tuple[float, float] | None = None


def build_grounding_prompt(prompt: str, img_w: int, img_h: int) -> str:
    return (
        f"You are a precise macOS GUI grounding model. The screenshot resolution is {img_w}x{img_h} pixels.\n"
        f"Task: {prompt}\n"
        'If the target UI element is visible, respond ONLY with a JSON object giving its exact pixel center: {"x": <int>, "y": <int>}.\n'
        'If the target UI element is NOT visible in the screenshot, respond ONLY with: {"found": false}.'
    )


def decode_point(x: float, y: float, img_w: int, img_h: int, coord_mode: str) -> ParsedPrediction:
    """
    Decode raw predicted coordinates into pixel coordinates.
    Explicitly rejects out-of-range coordinates instead of clamping them into the image.
    """
    if not (math.isfinite(x) and math.isfinite(y)):
        return ParsedPrediction(status="out_of_range", point=None, raw_coords=(x, y))

    if coord_mode == "norm1000":
        if not (0.0 <= x <= 1000.0 and 0.0 <= y <= 1000.0):
            return ParsedPrediction(status="out_of_range", point=None, raw_coords=(x, y))
        return ParsedPrediction(
            status="point",
            point=(x / 1000.0 * img_w, y / 1000.0 * img_h),
            raw_coords=(x, y),
        )

    if coord_mode == "norm1":
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            return ParsedPrediction(status="out_of_range", point=None, raw_coords=(x, y))
        return ParsedPrediction(status="point", point=(x * img_w, y * img_h), raw_coords=(x, y))

    if coord_mode == "pixels":
        if not (0.0 <= x <= img_w and 0.0 <= y <= img_h):
            return ParsedPrediction(status="out_of_range", point=None, raw_coords=(x, y))
        return ParsedPrediction(status="point", point=(x, y), raw_coords=(x, y))

    # Auto heuristic: [0, 1] normalized or [0, img_w] x [0, img_h] pixels; otherwise out_of_range
    if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
        return ParsedPrediction(status="point", point=(x * img_w, y * img_h), raw_coords=(x, y))
    if 0.0 <= x <= img_w and 0.0 <= y <= img_h:
        return ParsedPrediction(status="point", point=(x, y), raw_coords=(x, y))
    return ParsedPrediction(status="out_of_range", point=None, raw_coords=(x, y))


def _is_abstention_json(obj: dict[str, Any]) -> bool:
    for key in ("found", "present", "visible"):
        if key in obj:
            val = obj[key]
            if val is False or (isinstance(val, str) and val.strip().lower() == "false"):
                return True
    if ("x" in obj or "y" in obj) and obj.get("x") is None and obj.get("y") is None:
        return True
    for k in ("point", "point_2d", "center", "click", "bbox", "bbox_2d", "box"):
        if k in obj and obj[k] is None:
            return True
    return False


def _is_abstention_text(text: str) -> bool:
    cleaned = text.strip().strip("`").strip().rstrip(".").lower()
    if cleaned in {"null", "none", "n/a", "not found", "absent", "false", "not visible", "not present"}:
        return True
    if re.search(r'"found"\s*:\s*false', cleaned):
        return True
    return False


def parse_predicted_point(
    text: str,
    img_w: int,
    img_h: int,
    coord_mode: str = "auto",
) -> ParsedPrediction:
    """
    Parse (x, y), [x1, y1, x2, y2], or explicit abstention (found: false / null / none).
    Strips any <think>...</think> or <|thought|>...<|thought|> reasoning blocks first.
    Rejects out-of-range coordinates explicitly without clamping.
    """
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<\|thought\|>.*?<\|thought\|>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = text.strip()
    if not text:
        return ParsedPrediction(status="unparsed")

    # 1. JSON object
    for m in re.finditer(r"\{[^{}]*\}", text, re.DOTALL):
        blob = m.group(0)
        try:
            obj = json.loads(blob)
            if not isinstance(obj, dict):
                continue
            if _is_abstention_json(obj):
                return ParsedPrediction(status="absent")
            if "x" in obj and "y" in obj and obj["x"] is not None and obj["y"] is not None:
                if isinstance(obj["x"], str) and "," in obj["x"]:
                    parts = [p.strip() for p in obj["x"].split(",")]
                    return decode_point(float(parts[0]), float(parts[1]), img_w, img_h, coord_mode)
                return decode_point(float(obj["x"]), float(obj["y"]), img_w, img_h, coord_mode)
            for k in ("point", "point_2d", "center", "click"):
                if k in obj and isinstance(obj[k], list) and len(obj[k]) == 2:
                    return decode_point(float(obj[k][0]), float(obj[k][1]), img_w, img_h, coord_mode)
            for k in ("bbox", "bbox_2d", "box"):
                if k in obj and isinstance(obj[k], list) and len(obj[k]) == 4:
                    x1, y1, x2, y2 = [float(v) for v in obj[k]]
                    # Validate both corners before averaging so out-of-range boxes aren't masked
                    c1 = decode_point(x1, y1, img_w, img_h, coord_mode)
                    c2 = decode_point(x2, y2, img_w, img_h, coord_mode)
                    if c1.status != "point" or c2.status != "point":
                        return ParsedPrediction(status="out_of_range", raw_coords=((x1 + x2) / 2.0, (y1 + y2) / 2.0))
                    return decode_point((x1 + x2) / 2.0, (y1 + y2) / 2.0, img_w, img_h, coord_mode)
            # Single string value containing "x, y" (e.g. UI-TARS '{"x": "1224,28"}' or '{"v": "466, 299"}')
            for val in obj.values():
                if isinstance(val, str):
                    m_pair = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$", val)
                    if m_pair:
                        return decode_point(float(m_pair.group(1)), float(m_pair.group(2)), img_w, img_h, coord_mode)
        except Exception:
            if re.search(r'"found"\s*:\s*false', blob, re.IGNORECASE):
                return ParsedPrediction(status="absent")
            # Malformed JSON missing "y" key (e.g. Qwen3-VL-4B '{"x": 888, 32}')
            m_xy_short = re.search(r'"x"\s*:\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\}', blob)
            if m_xy_short:
                return decode_point(
                    float(m_xy_short.group(1)), float(m_xy_short.group(2)), img_w, img_h, coord_mode
                )
            continue

    # 2. UI-TARS style: click(start_box='(123,456)') or point=(123, 456)
    m_tars = re.search(
        r"(?:start_box|point)\s*=\s*['\"]?\s*[\[(]\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*[\])]",
        text,
    )
    if m_tars:
        return decode_point(float(m_tars.group(1)), float(m_tars.group(2)), img_w, img_h, coord_mode)

    # 3. 4-number bbox [x1, y1, x2, y2]
    m4 = re.search(
        r"[\[(]\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*[\])]",
        text,
    )
    if m4:
        x1, y1, x2, y2 = [float(m4.group(i)) for i in range(1, 5)]
        c1 = decode_point(x1, y1, img_w, img_h, coord_mode)
        c2 = decode_point(x2, y2, img_w, img_h, coord_mode)
        if c1.status != "point" or c2.status != "point":
            return ParsedPrediction(status="out_of_range", raw_coords=((x1 + x2) / 2.0, (y1 + y2) / 2.0))
        return decode_point((x1 + x2) / 2.0, (y1 + y2) / 2.0, img_w, img_h, coord_mode)

    # 4. 2-number point (x, y)
    m2 = re.search(r"[\[(]\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*[\])]", text)
    if m2:
        return decode_point(float(m2.group(1)), float(m2.group(2)), img_w, img_h, coord_mode)

    # 5. Plain-text abstention (null / none / not found)
    if _is_abstention_text(text):
        return ParsedPrediction(status="absent")

    return ParsedPrediction(status="unparsed")


def score_prediction(
    parsed: ParsedPrediction,
    bbox: dict[str, int] | None,
    expected_present: bool = True,
    crop_offset: tuple[int, int] = (0, 0),
) -> dict[str, Any]:
    """
    Score a parsed prediction:
      - If expected_present is False: score abstention (correct iff status == 'absent').
      - If expected_present is True: translate crop-local prediction to full-frame screen
        coordinates and check hitbox containment + center pixel error.
    """
    if not expected_present:
        pred_screen_xy = (
            [round(parsed.point[0] + crop_offset[0], 1), round(parsed.point[1] + crop_offset[1], 1)]
            if parsed.point is not None
            else None
        )
        return {
            "expected_present": False,
            "parse_status": parsed.status,
            "parsed": parsed.status in ("point", "absent"),
            "out_of_range": parsed.status == "out_of_range",
            "hit": None,
            "abstention_correct": parsed.status == "absent",
            "pixel_error": None,
            "pred_screen_xy": pred_screen_xy,
            "target_center": None,
        }

    assert bbox is not None, "Present-target case must have a non-null bbox"
    x1, y1 = bbox["x"], bbox["y"]
    x2, y2 = x1 + bbox["w"], y1 + bbox["h"]
    cx, cy = x1 + bbox["w"] / 2.0, y1 + bbox["h"] / 2.0
    if parsed.status != "point" or parsed.point is None:
        return {
            "expected_present": True,
            "parse_status": parsed.status,
            "parsed": parsed.status == "absent",
            "out_of_range": parsed.status == "out_of_range",
            "hit": False,
            "abstention_correct": None,
            "pixel_error": None,
            "pred_screen_xy": None,
            "target_center": [round(cx, 1), round(cy, 1)],
        }
    px = parsed.point[0] + crop_offset[0]
    py = parsed.point[1] + crop_offset[1]
    hit = (x1 <= px <= x2) and (y1 <= py <= y2)
    err = math.hypot(px - cx, py - cy)
    return {
        "expected_present": True,
        "parse_status": "point",
        "parsed": True,
        "out_of_range": False,
        "hit": hit,
        "abstention_correct": None,
        "pixel_error": round(err, 2),
        "pred_screen_xy": [round(px, 1), round(py, 1)],
        "target_center": [round(cx, 1), round(cy, 1)],
    }


def encode_image_b64(img_path: Path) -> tuple[str, int, int, int]:
    with Image.open(img_path) as im:
        w, h = im.size
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=True)
        raw = buf.getvalue()
    return base64.b64encode(raw).decode("ascii"), w, h, len(raw)


# ---------------------------------------------------------------------------
# Inference Clients (MLX-VLM, Ollama, Gemini, OpenAI, Anthropic)
# ---------------------------------------------------------------------------

def call_openai_compat_stream(
    base_url: str,
    model_id: str,
    prompt: str,
    img_b64: str,
    api_key: str | None = None,
    timeout: float = 120.0,
) -> tuple[str, float, float]:
    """Works for mlx_vlm.server (OpenAI-compatible) and OpenAI API."""
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model_id,
        "stream": True,
        "temperature": 0.0,
        "max_tokens": 96,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                ],
            }
        ],
    }
    t0 = time.perf_counter()
    ttft_ms: float | None = None
    chunks: list[str] = []
    with httpx.Client(timeout=timeout) as client:
        with client.stream("POST", url, headers=headers, json=payload) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[len("data:"):].strip()
                if data_str == "[DONE]":
                    break
                try:
                    evt = json.loads(data_str)
                    delta = evt.get("choices", [{}])[0].get("delta", {}).get("content")
                    if delta:
                        if ttft_ms is None:
                            ttft_ms = (time.perf_counter() - t0) * 1000.0
                        chunks.append(delta)
                except Exception:
                    continue
    total_ms = (time.perf_counter() - t0) * 1000.0
    return "".join(chunks).strip(), round(ttft_ms or total_ms, 1), round(total_ms, 1)


def call_ollama_stream(
    base_url: str,
    model_tag: str,
    prompt: str,
    img_b64: str,
    timeout: float = 120.0,
) -> tuple[str, float, float]:
    url = base_url.rstrip("/") + "/api/chat"
    payload = {
        "model": model_tag,
        "stream": True,
        "options": {"temperature": 0.0, "num_predict": 96},
        "messages": [{"role": "user", "content": prompt, "images": [img_b64]}],
    }
    t0 = time.perf_counter()
    ttft_ms: float | None = None
    chunks: list[str] = []
    with httpx.Client(timeout=timeout) as client:
        with client.stream("POST", url, json=payload) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line:
                    continue
                try:
                    evt = json.loads(line)
                    token = evt.get("message", {}).get("content", "")
                    if token:
                        if ttft_ms is None:
                            ttft_ms = (time.perf_counter() - t0) * 1000.0
                        chunks.append(token)
                except Exception:
                    continue
    total_ms = (time.perf_counter() - t0) * 1000.0
    return "".join(chunks).strip(), round(ttft_ms or total_ms, 1), round(total_ms, 1)


def call_gemini_stream(model_id: str, prompt: str, img_b64: str, timeout: float = 90.0) -> tuple[str, float, float]:
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("Missing GEMINI_API_KEY (or GOOGLE_API_KEY) for Gemini remote benchmark.")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:streamGenerateContent?alt=sse&key={api_key}"
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "image/png", "data": img_b64}},
                ],
            }
        ],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 96},
    }
    t0 = time.perf_counter()
    ttft_ms: float | None = None
    chunks: list[str] = []
    with httpx.Client(timeout=timeout) as client:
        with client.stream("POST", url, json=payload) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                try:
                    evt = json.loads(line[len("data:"):].strip())
                    parts = evt.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                    for p in parts:
                        txt = p.get("text", "")
                        if txt:
                            if ttft_ms is None:
                                ttft_ms = (time.perf_counter() - t0) * 1000.0
                            chunks.append(txt)
                except Exception:
                    continue
    total_ms = (time.perf_counter() - t0) * 1000.0
    return "".join(chunks).strip(), round(ttft_ms or total_ms, 1), round(total_ms, 1)


def call_anthropic_stream(model_id: str, prompt: str, img_b64: str, timeout: float = 90.0) -> tuple[str, float, float]:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("Missing ANTHROPIC_API_KEY for Anthropic remote benchmark.")
    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": model_id,
        "max_tokens": 96,
        "temperature": 0.0,
        "stream": True,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": img_b64}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }
    t0 = time.perf_counter()
    ttft_ms: float | None = None
    chunks: list[str] = []
    with httpx.Client(timeout=timeout) as client:
        with client.stream("POST", url, headers=headers, json=payload) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                try:
                    evt = json.loads(line[len("data:"):].strip())
                    if evt.get("type") == "content_block_delta":
                        txt = evt.get("delta", {}).get("text", "")
                        if txt:
                            if ttft_ms is None:
                                ttft_ms = (time.perf_counter() - t0) * 1000.0
                            chunks.append(txt)
                except Exception:
                    continue
    total_ms = (time.perf_counter() - t0) * 1000.0
    return "".join(chunks).strip(), round(ttft_ms or total_ms, 1), round(total_ms, 1)


# ---------------------------------------------------------------------------
# Managed MLX Server & Cache Cleanup
# ---------------------------------------------------------------------------

def start_mlx_server(port: int) -> subprocess.Popen[str]:
    """Launch `mlx_vlm.server` on localhost:<port> and wait until healthy."""
    cmd = ["uvx", "--from", "mlx-vlm", "mlx_vlm.server", "--host", "127.0.0.1", "--port", str(port)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    deadline = time.time() + 45.0
    while time.time() < deadline:
        if proc.poll() is not None:
            out = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"mlx_vlm.server exited early:\n{out}")
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/health", timeout=1.0)
            if r.status_code < 500:
                return proc
        except Exception:
            pass
        time.sleep(0.5)
    proc.terminate()
    raise RuntimeError(f"Timed out waiting for mlx_vlm.server on port {port}")


def cleanup_model_cache(spec: ModelSpec, backend: str) -> str:
    """Purge cached weights (including huggingface-hub 2.x shared blobs) after benchmarking."""
    if backend in ("mlx", "mlx-direct"):
        hub_dir = Path.home() / ".cache" / "huggingface" / "hub"
        cache_dir = hub_dir / f"models--{spec.hf_repo.replace('/', '--')}"
        removed = []
        if cache_dir.exists():
            shutil.rmtree(cache_dir, ignore_errors=True)
            removed.append(str(cache_dir))
        blobs_dir = hub_dir / "blobs"
        if blobs_dir.exists():
            shutil.rmtree(blobs_dir, ignore_errors=True)
            removed.append(str(blobs_dir))
        return f"removed {', '.join(removed)}" if removed else f"not cached ({cache_dir})"
    if backend == "ollama" and spec.ollama_tag:
        try:
            subprocess.run(["ollama", "rm", spec.ollama_tag], check=False, capture_output=True, text=True, timeout=15)
            return f"ollama rm {spec.ollama_tag}"
        except Exception as e:
            return f"ollama rm failed: {e}"
    return "noop"


# ---------------------------------------------------------------------------
# Dry-Run Self-Test (Verifies Suite, Coordinate Parser, Offset Translation, Scoring)
# ---------------------------------------------------------------------------

def verify_scoring_math() -> None:
    """Unit-check parser formats, out-of-range rejection, abstention scoring, and crop offset translation."""
    # 1. Exact JSON pixel coordinates
    p1 = parse_predicted_point('{"x": 100, "y": 50}', 400, 300, "auto")
    assert p1.status == "point" and p1.point == (100.0, 50.0), f"JSON parse failed: {p1}"
    # 2. UI-TARS click syntax
    p2 = parse_predicted_point("Action: click(start_box='(210, 145)')", 1280, 800, "pixels")
    assert p2.status == "point" and p2.point == (210.0, 145.0), f"UI-TARS parse failed: {p2}"
    # 3. 0..1000 normalized coordinates
    p3 = parse_predicted_point('{"bbox_2d": [500, 500, 500, 500]}', 1280, 800, "norm1000")
    assert p3.status == "point" and p3.point == (640.0, 400.0), f"norm1000 parse failed: {p3}"
    # 4. Out-of-range rejection (never clamp!)
    oor_norm_hi = parse_predicted_point('{"x": 1050, "y": 500}', 1280, 800, "norm1000")
    assert oor_norm_hi.status == "out_of_range" and oor_norm_hi.point is None, f"norm1000 hi OOR failed: {oor_norm_hi}"
    oor_norm_lo = parse_predicted_point('{"x": -5, "y": 500}', 1280, 800, "norm1000")
    assert oor_norm_lo.status == "out_of_range" and oor_norm_lo.point is None, f"norm1000 lo OOR failed: {oor_norm_lo}"
    oor_px_hi = parse_predicted_point('{"x": 1300, "y": 400}', 1280, 800, "pixels")
    assert oor_px_hi.status == "out_of_range" and oor_px_hi.point is None, f"pixels hi OOR failed: {oor_px_hi}"
    oor_px_lo = parse_predicted_point("(-10, 200)", 1280, 800, "pixels")
    assert oor_px_lo.status == "out_of_range" and oor_px_lo.point is None, f"pixels lo OOR failed: {oor_px_lo}"
    # 5. Abstention parsing
    for abst_txt in ('{"found": false}', '{"x": null, "y": null}', "null", "None"):
        pa = parse_predicted_point(abst_txt, 1280, 800, "norm1000")
        assert pa.status == "absent" and pa.point is None, f"Abstention parse failed for {abst_txt!r}: {pa}"
    # 6. Abstention scoring
    sc_abs_ok = score_prediction(ParsedPrediction(status="absent"), None, expected_present=False)
    assert sc_abs_ok["abstention_correct"] is True and sc_abs_ok["hit"] is None, f"Abstention OK failed: {sc_abs_ok}"
    sc_abs_hal = score_prediction(ParsedPrediction(status="point", point=(500.0, 400.0)), None, expected_present=False)
    assert sc_abs_hal["abstention_correct"] is False, f"Abstention hallucination failed: {sc_abs_hal}"
    sc_abs_oor = score_prediction(ParsedPrediction(status="out_of_range"), None, expected_present=False)
    assert sc_abs_oor["abstention_correct"] is False and sc_abs_oor["out_of_range"] is True
    # 7. Crop offset translation (Case 9 style)
    sc = score_prediction(
        ParsedPrediction(status="point", point=(178.0, 244.0)),
        {"x": 1042, "y": 702, "w": 192, "h": 40},
        expected_present=True,
        crop_offset=(864, 458),
    )
    assert sc["hit"] is True and sc["pred_screen_xy"] == [1042.0, 702.0], f"Crop offset scoring failed: {sc}"


def run_dry_case(
    case: dict[str, Any],
    mode: str,
    model_key: str,
    coord_mode: str,
    img_w: int,
    img_h: int,
) -> tuple[str, float, float]:
    """Deterministic zero-download synthetic oracle verifying crop-offset, coord decoding, and abstention."""
    if not case.get("expected_present", True):
        return json.dumps({"found": False}), 0.1, 0.2

    if mode == "crop":
        tb = case["crop_target_bbox"]
        cx_px = tb["x"] + tb["w"] / 2.0
        cy_px = tb["y"] + tb["h"] / 2.0
    else:
        cx_px = float(case["center"][0])
        cy_px = float(case["center"][1])

    if coord_mode == "norm1000":
        cx = int(round(cx_px / img_w * 1000.0))
        cy = int(round(cy_px / img_h * 1000.0))
    else:
        cx = int(round(cx_px))
        cy = int(round(cy_px))

    # Return exact ground-truth center in JSON (and test UI-TARS syntax for ui-tars-1.5-7b)
    if model_key == "ui-tars-1.5-7b":
        raw = f"click(start_box='({cx}, {cy})')"
    else:
        raw = json.dumps({"x": cx, "y": cy})
    return raw, 0.1, 0.2


# ---------------------------------------------------------------------------
# Benchmark Runner & Leaderboard Formatting
# ---------------------------------------------------------------------------

def summarize_case_results(
    label: str,
    backend: str,
    model_id: str,
    mode: str,
    dry_run: bool,
    case_results: list[dict[str, Any]],
    peak_rss_gb: float,
    peak_metal_gb: float | None,
    swap_delta_mb: float | None,
    load_s: float | None = None,
) -> dict[str, Any]:
    present_cases = [r for r in case_results if r.get("expected_present", True)]
    absent_cases = [r for r in case_results if not r.get("expected_present", True)]

    hits = sum(1 for r in present_cases if r["hit"] is True)
    num_present = len(present_cases)
    abstentions_correct = sum(1 for r in absent_cases if r["abstention_correct"] is True)
    num_absent = len(absent_cases)
    out_of_range_count = sum(1 for r in case_results if r.get("out_of_range"))
    parsed = sum(1 for r in case_results if r["parsed"])
    errs = [r["pixel_error"] for r in present_cases if r["pixel_error"] is not None]
    ttfts = [r["ttft_ms"] for r in case_results if not r["error"]]
    totals = [r["total_ms"] for r in case_results if not r["error"]]

    summary: dict[str, Any] = {
        "model": label,
        "backend": backend,
        "model_id": model_id,
        "mode": mode,
        "dry_run": dry_run,
    }
    if load_s is not None:
        summary["load_s"] = load_s
    summary.update(
        {
            "num_cases": len(case_results),
            "num_present": num_present,
            "hits": hits,
            "hitbox_accuracy_pct": round(hits / num_present * 100.0, 1) if num_present else 0.0,
            "num_absent": num_absent,
            "abstentions_correct": abstentions_correct,
            "abstention_accuracy_pct": (
                round(abstentions_correct / num_absent * 100.0, 1) if num_absent else None
            ),
            "out_of_range_count": out_of_range_count,
            "parse_rate_pct": round(parsed / len(case_results) * 100.0, 1) if case_results else 0.0,
            "mean_pixel_error_px": round(statistics.mean(errs), 2) if errs else None,
            "median_ttft_ms": round(statistics.median(ttfts), 1) if ttfts else None,
            "median_total_ms": round(statistics.median(totals), 1) if totals else None,
            "mean_ttft_ms": round(statistics.mean(ttfts), 1) if ttfts else None,
            "mean_total_ms": round(statistics.mean(totals), 1) if totals else None,
            "peak_rss_gb": round(peak_rss_gb, 3),
            "peak_metal_gb": round(peak_metal_gb, 3) if peak_metal_gb is not None else None,
            "swap_delta_mb": swap_delta_mb,
            "cases": case_results,
        }
    )
    return summary


def run_model_benchmark(
    label: str,
    backend: str,
    model_id: str,
    coord_mode: str,
    cases: list[dict[str, Any]],
    suite_root: Path,
    modes: list[str],
    mlx_base_url: str,
    ollama_base_url: str,
    dry_run: bool,
    server_pid: int | None = None,
) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []

    for mode in modes:
        swap_before = read_macos_swap_used_mb()
        peak_rss_gb = sample_backend_rss_gb(backend, server_pid)
        case_results: list[dict[str, Any]] = []

        for c in cases:
            img_rel = c["crop_image"] if mode == "crop" else c["image"]
            img_path = suite_root / img_rel
            if not img_path.exists():
                raise FileNotFoundError(f"Missing suite image: {img_path}")

            img_b64, img_w, img_h, img_bytes = encode_image_b64(img_path)
            prompt = build_grounding_prompt(c["prompt"], img_w, img_h)
            crop_offset = (c["dirty_rect"]["x"], c["dirty_rect"]["y"]) if mode == "crop" else (0, 0)
            expected_present = c.get("expected_present", True)
            target_bbox = c.get("target_bbox", c.get("bbox"))

            error_msg: str | None = None
            raw_text = ""
            ttft_ms = 0.0
            total_ms = 0.0

            try:
                if dry_run:
                    raw_text, ttft_ms, total_ms = run_dry_case(c, mode, label, coord_mode, img_w, img_h)
                elif backend == "mlx":
                    raw_text, ttft_ms, total_ms = call_openai_compat_stream(
                        mlx_base_url, model_id, prompt, img_b64
                    )
                elif backend == "ollama":
                    raw_text, ttft_ms, total_ms = call_ollama_stream(
                        ollama_base_url, model_id, prompt, img_b64
                    )
                elif backend == "gemini":
                    raw_text, ttft_ms, total_ms = call_gemini_stream(model_id, prompt, img_b64)
                elif backend == "openai":
                    api_key = os.environ.get("OPENAI_API_KEY")
                    if not api_key:
                        raise RuntimeError("Missing OPENAI_API_KEY")
                    raw_text, ttft_ms, total_ms = call_openai_compat_stream(
                        "https://api.openai.com/v1", model_id, prompt, img_b64, api_key=api_key
                    )
                elif backend == "anthropic":
                    raw_text, ttft_ms, total_ms = call_anthropic_stream(model_id, prompt, img_b64)
                else:
                    raise ValueError(f"Unsupported backend: {backend}")
            except Exception as e:
                error_msg = str(e)

            rss_now = sample_backend_rss_gb(backend, server_pid)
            peak_rss_gb = max(peak_rss_gb, rss_now)

            parsed_pred = (
                parse_predicted_point(raw_text, img_w, img_h, coord_mode)
                if not error_msg
                else ParsedPrediction(status="unparsed")
            )
            scored = score_prediction(
                parsed_pred,
                target_bbox,
                expected_present=expected_present,
                crop_offset=crop_offset,
            )

            case_results.append(
                {
                    "id": c["id"],
                    "category": c["category"],
                    "difficulty": c["difficulty"],
                    "mode": mode,
                    "img_size": [img_w, img_h],
                    "img_bytes": img_bytes,
                    "ttft_ms": ttft_ms,
                    "total_ms": total_ms,
                    "raw_response": raw_text[:200],
                    "error": error_msg,
                    **scored,
                }
            )

        swap_after = read_macos_swap_used_mb()
        swap_delta_mb = (
            round(swap_after - swap_before, 2)
            if (swap_before is not None and swap_after is not None)
            else None
        )

        summaries.append(
            summarize_case_results(
                label=label,
                backend=backend,
                model_id=model_id,
                mode=mode,
                dry_run=dry_run,
                case_results=case_results,
                peak_rss_gb=peak_rss_gb,
                peak_metal_gb=None,
                swap_delta_mb=swap_delta_mb,
            )
        )

    return summaries


def run_mlx_direct_worker(
    label: str,
    model_id: str,
    coord_mode: str,
    cases: list[dict[str, Any]],
    suite_root: Path,
    modes: list[str],
) -> list[dict[str, Any]]:
    """Run a single MLX model directly in-process (intended to be called inside an isolated subprocess)."""
    import mlx.core as mx
    from mlx_vlm import load as mlx_load, stream_generate
    from mlx_vlm.prompt_utils import apply_chat_template

    swap_baseline = read_macos_swap_used_mb()
    t_load0 = time.perf_counter()
    print(f"[MLX-DIRECT] Loading {model_id} ...", flush=True)
    model, processor = mlx_load(model_id)
    config = model.config
    load_s = round(time.perf_counter() - t_load0, 2)
    print(f"[MLX-DIRECT] Loaded {model_id} in {load_s}s", flush=True)

    summaries: list[dict[str, Any]] = []
    for mode in modes:
        mx.reset_peak_memory()
        # Keep Process RSS (psutil) and MLX Metal Peak Memory strictly separate
        peak_rss_gb = sample_backend_rss_gb("self")
        peak_metal_gb = round(mx.get_peak_memory() / (1024**3), 3)
        case_results: list[dict[str, Any]] = []

        for idx, c in enumerate(cases, 1):
            img_rel = c["crop_image"] if mode == "crop" else c["image"]
            img_path = suite_root / img_rel
            if not img_path.exists():
                raise FileNotFoundError(f"Missing suite image: {img_path}")

            with Image.open(img_path) as im:
                img_w, img_h = im.size
            img_bytes = img_path.stat().st_size
            prompt_text = build_grounding_prompt(c["prompt"], img_w, img_h)
            crop_offset = (c["dirty_rect"]["x"], c["dirty_rect"]["y"]) if mode == "crop" else (0, 0)
            expected_present = c.get("expected_present", True)
            target_bbox = c.get("target_bbox", c.get("bbox"))

            error_msg: str | None = None
            raw_text = ""
            ttft_ms = 0.0
            total_ms = 0.0

            try:
                try:
                    formatted_prompt = apply_chat_template(
                        processor, config, prompt_text, num_images=1, enable_thinking=False
                    )
                except TypeError:
                    formatted_prompt = apply_chat_template(
                        processor, config, prompt_text, num_images=1
                    )

                t0 = time.perf_counter()
                ttft_val: float | None = None
                chunks: list[str] = []
                for res in stream_generate(
                    model,
                    processor,
                    formatted_prompt,
                    image=[str(img_path)],
                    max_tokens=128,
                    temperature=0.0,
                ):
                    tok = getattr(res, "text", "")
                    if tok:
                        if ttft_val is None:
                            ttft_val = (time.perf_counter() - t0) * 1000.0
                        chunks.append(tok)
                total_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                ttft_ms = round(ttft_val if ttft_val is not None else total_ms, 1)
                raw_text = "".join(chunks).strip()
            except Exception as e:
                error_msg = str(e)

            rss_now = sample_backend_rss_gb("self")
            metal_now = round(mx.get_peak_memory() / (1024**3), 3)
            peak_rss_gb = max(peak_rss_gb, rss_now)
            peak_metal_gb = max(peak_metal_gb, metal_now)

            parsed_pred = (
                parse_predicted_point(raw_text, img_w, img_h, coord_mode)
                if not error_msg
                else ParsedPrediction(status="unparsed")
            )
            scored = score_prediction(
                parsed_pred,
                target_bbox,
                expected_present=expected_present,
                crop_offset=crop_offset,
            )

            outcome = (
                f"hit={scored['hit']} err={scored['pixel_error']}px"
                if expected_present
                else f"abstain_ok={scored['abstention_correct']}"
            )
            print(
                f"  [{label}][{mode}][{idx:02d}/{len(cases)}] {c['id']}: "
                f"{outcome} status={scored['parse_status']} "
                f"ttft={ttft_ms}ms tot={total_ms}ms raw={raw_text[:80]!r}",
                flush=True,
            )

            case_results.append(
                {
                    "id": c["id"],
                    "category": c["category"],
                    "difficulty": c["difficulty"],
                    "mode": mode,
                    "img_size": [img_w, img_h],
                    "img_bytes": img_bytes,
                    "ttft_ms": ttft_ms,
                    "total_ms": total_ms,
                    "raw_response": raw_text[:200],
                    "error": error_msg,
                    **scored,
                }
            )
            mx.clear_cache()

        swap_after = read_macos_swap_used_mb()
        swap_delta_mb = (
            round(swap_after - swap_baseline, 2)
            if (swap_baseline is not None and swap_after is not None)
            else None
        )

        summaries.append(
            summarize_case_results(
                label=label,
                backend="mlx-direct",
                model_id=model_id,
                mode=mode,
                dry_run=False,
                case_results=case_results,
                peak_rss_gb=peak_rss_gb,
                peak_metal_gb=peak_metal_gb,
                swap_delta_mb=swap_delta_mb,
                load_s=load_s,
            )
        )

    return summaries


def render_markdown_leaderboard(summaries: list[dict[str, Any]], dry_run: bool) -> str:
    tag = " *(DRY-RUN VERIFICATION — SYNTHETIC ORACLE)*" if dry_run else ""
    lines = [
        f"# OpenDive 12-Case macOS GUI Grounding Leaderboard{tag}",
        "",
        "| Model | Backend | Mode | Hitbox Acc | Abstention Acc | Out-of-Range | Mean Px Err | Median TTFT | Median Total | Peak RSS | Peak Metal | Swap Delta |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for s in summaries:
        if s.get("error"):
            lines.append(
                f"| `{s['model']}` | `{s['backend']}` | `{s['mode']}` | **ERROR** | — | — | — | — | — | — | — | — |"
            )
            continue
        num_present = s.get("num_present", s["num_cases"])
        acc = f"{s['hitbox_accuracy_pct']:.1f}% ({s['hits']}/{num_present})"
        num_absent = s.get("num_absent", 0)
        if num_absent and s.get("abstention_accuracy_pct") is not None:
            abst = f"{s['abstention_accuracy_pct']:.1f}% ({s['abstentions_correct']}/{num_absent})"
        else:
            abst = "—"
        oor = str(s.get("out_of_range_count", 0))
        px = f"{s['mean_pixel_error_px']:.1f} px" if s["mean_pixel_error_px"] is not None else "—"
        med_ttft = s.get("median_ttft_ms", s.get("mean_ttft_ms"))
        med_tot = s.get("median_total_ms", s.get("mean_total_ms"))
        ttft = f"{med_ttft:.1f} ms" if med_ttft is not None else "—"
        tot = f"{med_tot:.1f} ms" if med_tot is not None else "—"
        rss = f"{s['peak_rss_gb']:.2f} GB"
        metal = f"{s['peak_metal_gb']:.2f} GB" if s.get("peak_metal_gb") is not None else "—"
        swp = f"{s['swap_delta_mb']:+.1f} MB" if s["swap_delta_mb"] is not None else "N/A"
        lines.append(
            f"| `{s['model']}` | `{s['backend']}` | `{s['mode']}` | **{acc}** | {abst} | {oor} | {px} | {ttft} | {tot} | {rss} | {metal} | {swp} |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="5-model local + remote VLM GUI grounding benchmark.")
    parser.add_argument(
        "--suite",
        type=Path,
        default=DEFAULT_SUITE_JSON,
        help="Path to suite/suite.json manifest.",
    )
    parser.add_argument(
        "--models",
        default="all",
        help=f"Comma-separated local model keys or 'all' or 'none'. Available: {', '.join(MODEL_REGISTRY.keys())}",
    )
    parser.add_argument(
        "--backend",
        choices=["mlx-direct", "mlx", "ollama"],
        default="mlx-direct",
        help="Local inference backend (default: mlx-direct, isolated subprocess per model).",
    )
    parser.add_argument(
        "--_mlx-worker",
        default="",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--_worker-out",
        type=Path,
        default=None,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--mlx-base-url",
        default="http://127.0.0.1:8080/v1",
        help="OpenAI-compatible base URL for mlx_vlm.server.",
    )
    parser.add_argument(
        "--auto-start-mlx",
        action="store_true",
        help="Automatically launch mlx_vlm.server for each MLX model and terminate afterwards.",
    )
    parser.add_argument(
        "--ollama-base-url",
        default="http://127.0.0.1:11434",
        help="Ollama server base URL.",
    )
    parser.add_argument(
        "--remote",
        default="",
        help="Optional comma-separated remote VLMs as provider:model (e.g. gemini:gemini-2.5-flash,anthropic:claude-sonnet-5-5).",
    )
    parser.add_argument(
        "--modes",
        default="full,crop",
        help="Evaluation modes: full, crop, or full,crop (default: full,crop).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Verify suite loading, coordinate parser, crop translation, and scoring without downloading weights.",
    )
    parser.add_argument(
        "--cleanup-after",
        action="store_true",
        help="Purge cached model weights from HuggingFace hub / Ollama after each model finishes.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help=f"Directory to write benchmark_results.json and leaderboard.md (default: {DEFAULT_RESULTS_DIR}).",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="Explicit path to write JSON results (overrides --out-dir).",
    )
    parser.add_argument(
        "--output-md",
        type=Path,
        default=None,
        help="Explicit path to write Markdown leaderboard (overrides --out-dir).",
    )
    args = parser.parse_args()

    out_dir = args.out_dir or DEFAULT_RESULTS_DIR
    if args.output_json is None:
        args.output_json = out_dir / "benchmark_results.json"
    if args.output_md is None:
        args.output_md = out_dir / "leaderboard.md"

    verify_scoring_math()

    if not args.suite.exists():
        sys.exit(f"Suite manifest not found at {args.suite}. Run `uv run generate_suite.py` first.")

    manifest = json.loads(args.suite.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = manifest["cases"]
    suite_root = args.suite.parent.parent  # paths in suite.json are relative to spikes/local-vlm-and-voice/
    modes = [m.strip() for m in args.modes.split(",") if m.strip() in ("full", "crop")]
    if not modes:
        sys.exit("--modes must include 'full' and/or 'crop'.")

    # Isolated MLX worker subprocess entrypoint (100% clean RSS & swap per model)
    if args._mlx_worker:
        spec = MODEL_REGISTRY[args._mlx_worker]
        summaries = run_mlx_direct_worker(
            label=spec.key,
            model_id=spec.hf_repo,
            coord_mode=spec.coord_mode,
            cases=cases,
            suite_root=suite_root,
            modes=modes,
        )
        assert args._worker_out is not None
        args._worker_out.write_text(json.dumps(summaries, indent=2), encoding="utf-8")
        return

    def save_outputs(current_summaries: list[dict[str, Any]]) -> str:
        md_text = render_markdown_leaderboard(current_summaries, dry_run=args.dry_run)
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(
            json.dumps(
                {
                    "suite": manifest["name"],
                    "version": manifest["version"],
                    "dry_run": args.dry_run,
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "summaries": current_summaries,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(md_text, encoding="utf-8")
        return md_text

    # Resolve local models
    if args.models.lower() == "all":
        local_keys = list(MODEL_REGISTRY.keys())
    elif args.models.lower() == "none":
        local_keys = []
    else:
        local_keys = [k.strip() for k in args.models.split(",") if k.strip()]
        for k in local_keys:
            if k not in MODEL_REGISTRY:
                sys.exit(f"Unknown model key '{k}'. Valid keys: {', '.join(MODEL_REGISTRY.keys())}")

    all_summaries: list[dict[str, Any]] = []

    for key in local_keys:
        spec = MODEL_REGISTRY[key]
        if args.backend == "ollama":
            if not spec.ollama_tag:
                print(f"[SKIP] {key}: no official Ollama tag (use --backend mlx-direct for {spec.hf_repo})")
                continue
            model_id = spec.ollama_tag
        else:
            model_id = spec.hf_repo

        server_proc: subprocess.Popen[str] | None = None
        try:
            if not args.dry_run and args.backend == "mlx-direct":
                worker_out = args.output_json.parent / f".worker_{key}.json"
                worker_out.parent.mkdir(parents=True, exist_ok=True)
                if worker_out.exists():
                    worker_out.unlink()
                cmd = [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--suite",
                    str(args.suite),
                    "--modes",
                    ",".join(modes),
                    "--_mlx-worker",
                    key,
                    "--_worker-out",
                    str(worker_out),
                ]
                print(f"\n=== [{key}] Launching isolated MLX worker ({spec.hf_repo}) ===", flush=True)
                proc = subprocess.run(cmd, check=False)
                if proc.returncode == 0 and worker_out.exists():
                    summaries = json.loads(worker_out.read_text(encoding="utf-8"))
                    all_summaries.extend(summaries)
                    worker_out.unlink(missing_ok=True)
                else:
                    err_msg = f"MLX worker exited with code {proc.returncode}"
                    print(f"[ERROR] {key}: {err_msg}", flush=True)
                    for m in modes:
                        all_summaries.append(
                            {
                                "model": key,
                                "backend": "mlx-direct",
                                "model_id": spec.hf_repo,
                                "mode": m,
                                "dry_run": False,
                                "error": err_msg,
                            }
                        )
            else:
                if not args.dry_run and args.backend == "mlx" and args.auto_start_mlx:
                    port = int(re.search(r":(\d+)", args.mlx_base_url).group(1)) if re.search(r":(\d+)", args.mlx_base_url) else 8080
                    print(f"[MLX] Starting mlx_vlm.server on port {port} for {model_id}...")
                    server_proc = start_mlx_server(port)

                summaries = run_model_benchmark(
                    label=key,
                    backend=args.backend,
                    model_id=model_id,
                    coord_mode=spec.coord_mode,
                    cases=cases,
                    suite_root=suite_root,
                    modes=modes,
                    mlx_base_url=args.mlx_base_url,
                    ollama_base_url=args.ollama_base_url,
                    dry_run=args.dry_run,
                    server_pid=server_proc.pid if server_proc else None,
                )
                all_summaries.extend(summaries)
        except Exception as e:
            print(f"[ERROR] {key}: {e}", flush=True)
            for m in modes:
                all_summaries.append(
                    {
                        "model": key,
                        "backend": args.backend,
                        "model_id": model_id,
                        "mode": m,
                        "dry_run": args.dry_run,
                        "error": str(e),
                    }
                )
        finally:
            if server_proc is not None:
                server_proc.terminate()
                try:
                    server_proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server_proc.kill()
            if args.cleanup_after and not args.dry_run:
                note = cleanup_model_cache(spec, args.backend)
                print(f"[CLEANUP] {key}: {note}", flush=True)
            save_outputs(all_summaries)

    # Resolve optional remote models
    remote_specs = [r.strip() for r in args.remote.split(",") if r.strip()]
    for rspec in remote_specs:
        if ":" not in rspec:
            sys.exit(f"Invalid --remote spec '{rspec}'. Expected provider:model (e.g. gemini:gemini-2.5-flash).")
        provider, rmodel = rspec.split(":", 1)
        summaries = run_model_benchmark(
            label=f"{provider}/{rmodel}",
            backend=provider.lower(),
            model_id=rmodel,
            coord_mode="auto",
            cases=cases,
            suite_root=suite_root,
            modes=modes,
            mlx_base_url=args.mlx_base_url,
            ollama_base_url=args.ollama_base_url,
            dry_run=args.dry_run,
        )
        all_summaries.extend(summaries)

    md = save_outputs(all_summaries)
    print("\n" + md)
    print(f"Saved JSON results -> {args.output_json}")
    print(f"Saved Markdown leaderboard -> {args.output_md}")


if __name__ == "__main__":
    main()
