#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "httpx>=0.27.0",
#   "numpy>=1.26.0",
#   "pillow>=10.4.0",
# ]
# ///
"""
OpenDive Local VLM + Streaming Voice Benchmark Harness
======================================================

Benchmarks the three latency-critical paths on Apple Silicon (16 GB M1 Pro):
  1. Native macOS audio capture + 32 ms frame VAD latency (via ffmpeg AVFoundation
     — zero PortAudio dependency — plus deterministic synthetic VAD mode).
  2. Local VLM (Ollama / MLX-VLM / llama-server OpenAI-compatible endpoint)
     streaming TTFT, tokens/sec, and GUI grounding coordinate accuracy on a
     synthetic macOS-style UI test image with known ground-truth hitboxes.
  3. Remote VLM (Gemini / OpenAI / Anthropic) streaming TTFT & grounding accuracy
     on the exact same test image, with optional dirty-rect crop comparison.

Examples:
  uv run bench_voice_and_vlm.py env
  uv run bench_voice_and_vlm.py audio-vad --synthetic
  uv run bench_voice_and_vlm.py audio-vad --live --seconds 3
  uv run bench_voice_and_vlm.py vlm-local --provider ollama --model qwen3-vl:4b
  uv run bench_voice_and_vlm.py vlm-local --provider openai-compat --base-url http://127.0.0.1:8080/v1 --model mlx-community/Qwen3-VL-4B-Instruct-4bit
  uv run bench_voice_and_vlm.py vlm-remote --provider gemini --model gemini-2.5-flash --crop
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------------------
# Synthetic GUI Grounding Test Fixture
# ---------------------------------------------------------------------------

@dataclass
class UITarget:
    name: str
    prompt: str
    bbox: tuple[int, int, int, int]  # (x1, y1, x2, y2) in pixels

    @property
    def center(self) -> tuple[float, float]:
        x1, y1, x2, y2 = self.bbox
        return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)


TEST_IMAGE_SIZE = (1280, 800)

DEFAULT_TARGETS: dict[str, UITarget] = {
    "export": UITarget(
        name="export",
        prompt='Locate the "Export PDF" button.',
        bbox=(980, 74, 1130, 114),
    ),
    "search": UITarget(
        name="search",
        prompt='Locate the "Search documents..." text input field.',
        bbox=(320, 74, 680, 114),
    ),
    "delete": UITarget(
        name="delete",
        prompt='Locate the red "Delete Project" button.',
        bbox=(1040, 710, 1220, 752),
    ),
    "sidebar_settings": UITarget(
        name="sidebar_settings",
        prompt='Locate the "Settings" item in the left sidebar.',
        bbox=(28, 320, 212, 360),
    ),
}


def generate_test_ui_image(output_path: Path | None = None) -> tuple[Image.Image, dict[str, UITarget]]:
    """Generate a clean, deterministic 1280x800 macOS-like app window for grounding tests."""
    w, h = TEST_IMAGE_SIZE
    img = Image.new("RGB", (w, h), (28, 30, 36))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()

    # Top macOS-like toolbar
    draw.rectangle([0, 0, w, 52], fill=(38, 41, 49))
    for i, color in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        cx = 24 + i * 22
        draw.ellipse([cx - 6, 20, cx + 6, 32], fill=color)
    draw.text((110, 20), "OpenDive Grounding Benchmark — Workspace", fill=(215, 220, 230), font=font)

    # Left sidebar
    draw.rectangle([0, 52, 240, h], fill=(33, 36, 44))
    sidebar_items = [
        ("Overview", 120),
        ("Projects", 170),
        ("Assets", 220),
        ("Automations", 270),
        ("Settings", 320),
    ]
    for label, y in sidebar_items:
        fill = (52, 58, 72) if label == "Settings" else (40, 44, 54)
        draw.rounded_rectangle([28, y, 212, y + 40], radius=8, fill=fill, outline=(70, 76, 92))
        draw.text((48, y + 14), label, fill=(235, 240, 248), font=font)

    # Action bar
    # Search field
    sx1, sy1, sx2, sy2 = DEFAULT_TARGETS["search"].bbox
    draw.rounded_rectangle([sx1, sy1, sx2, sy2], radius=8, fill=(22, 24, 29), outline=(90, 98, 118))
    draw.text((sx1 + 14, sy1 + 14), "Search documents...", fill=(150, 158, 175), font=font)

    # Export PDF button
    ex1, ey1, ex2, ey2 = DEFAULT_TARGETS["export"].bbox
    draw.rounded_rectangle([ex1, ey1, ex2, ey2], radius=8, fill=(46, 125, 246), outline=(100, 165, 255))
    draw.text((ex1 + 32, ey1 + 14), "Export PDF", fill=(255, 255, 255), font=font)

    # Main content cards (visual clutter so grounding isn't trivial)
    for row in range(2):
        for col in range(3):
            x1 = 276 + col * 320
            y1 = 156 + row * 240
            draw.rounded_rectangle([x1, y1, x1 + 292, y1 + 210], radius=10, fill=(39, 43, 53), outline=(62, 68, 84))
            draw.text((x1 + 18, y1 + 18), f"Document Card #{row * 3 + col + 1}", fill=(220, 226, 236), font=font)
            draw.text((x1 + 18, y1 + 48), "Modified 2m ago  |  14.2 MB", fill=(140, 148, 165), font=font)
            draw.rounded_rectangle([x1 + 18, y1 + 156, x1 + 118, y1 + 188], radius=6, fill=(56, 62, 76))
            draw.text((x1 + 44, y1 + 166), "Open", fill=(230, 235, 245), font=font)

    # Destructive Delete Project button
    dx1, dy1, dx2, dy2 = DEFAULT_TARGETS["delete"].bbox
    draw.rounded_rectangle([dx1, dy1, dx2, dy2], radius=8, fill=(204, 48, 56), outline=(240, 96, 104))
    draw.text((dx1 + 34, dy1 + 15), "Delete Project", fill=(255, 255, 255), font=font)

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(output_path, format="PNG")

    return img, DEFAULT_TARGETS


def image_to_base64_png(img: Image.Image) -> tuple[str, int]:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    raw = buf.getvalue()
    return base64.b64encode(raw).decode("ascii"), len(raw)


def crop_dirty_rect(img: Image.Image, target: UITarget, pad: int = 120) -> tuple[Image.Image, tuple[int, int]]:
    """Simulate OpenDive's ScreenCaptureKit dirty-rect crop around an active region."""
    x1, y1, x2, y2 = target.bbox
    cx1 = max(0, x1 - pad)
    cy1 = max(0, y1 - pad)
    cx2 = min(img.width, x2 + pad)
    cy2 = min(img.height, y2 + pad)
    return img.crop((cx1, cy1, cx2, cy2)), (cx1, cy1)


def parse_predicted_point(
    text: str,
    img_w: int,
    img_h: int,
    coord_mode: str = "auto",
) -> tuple[float, float] | None:
    """
    Parse (x, y) or [x1, y1, x2, y2] from model JSON or raw text output.
    Handles pixel coordinates and 0..1000 normalized coordinates (Qwen-VL / UI-TARS).
    """
    # Try JSON first
    json_match = re.search(r"\{[^{}]*\}", text, re.DOTALL)
    if json_match:
        try:
            obj = json.loads(json_match.group(0))
            if "x" in obj and "y" in obj:
                x, y = float(obj["x"]), float(obj["y"])
                return _normalize_point(x, y, img_w, img_h, coord_mode)
            for key in ("point", "center", "click"):
                if key in obj and isinstance(obj[key], list) and len(obj[key]) == 2:
                    return _normalize_point(float(obj[key][0]), float(obj[key][1]), img_w, img_h, coord_mode)
            for key in ("bbox", "bbox_2d", "box"):
                if key in obj and isinstance(obj[key], list) and len(obj[key]) == 4:
                    x1, y1, x2, y2 = [float(v) for v in obj[key]]
                    return _normalize_point((x1 + x2) / 2.0, (y1 + y2) / 2.0, img_w, img_h, coord_mode)
        except Exception:
            pass

    # Try 4-number bbox pattern [x1, y1, x2, y2]
    m4 = re.search(r"[\[(]\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*[\])]", text)
    if m4:
        x1, y1, x2, y2 = [float(m4.group(i)) for i in range(1, 5)]
        return _normalize_point((x1 + x2) / 2.0, (y1 + y2) / 2.0, img_w, img_h, coord_mode)

    # Try 2-number point pattern (x, y)
    m2 = re.search(r"[\[(]\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*[\])]", text)
    if m2:
        return _normalize_point(float(m2.group(1)), float(m2.group(2)), img_w, img_h, coord_mode)

    return None


def _normalize_point(x: float, y: float, img_w: int, img_h: int, coord_mode: str) -> tuple[float, float]:
    if coord_mode == "norm1000":
        return (x / 1000.0 * img_w, y / 1000.0 * img_h)
    if coord_mode == "norm1":
        return (x * img_w, y * img_h)
    if coord_mode == "pixels":
        return (x, y)
    # Auto heuristic
    if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
        return (x * img_w, y * img_h)
    return (x, y)


def evaluate_grounding(
    pred_xy: tuple[float, float] | None,
    target: UITarget,
    crop_offset: tuple[int, int] = (0, 0),
) -> dict[str, Any]:
    if pred_xy is None:
        return {"parsed": False, "hit": False, "pixel_error": None, "pred_xy": None}
    px = pred_xy[0] + crop_offset[0]
    py = pred_xy[1] + crop_offset[1]
    x1, y1, x2, y2 = target.bbox
    hit = (x1 <= px <= x2) and (y1 <= py <= y2)
    cx, cy = target.center
    err = math.hypot(px - cx, py - cy)
    return {
        "parsed": True,
        "hit": hit,
        "pixel_error": round(err, 1),
        "pred_xy": [round(px, 1), round(py, 1)],
        "target_center": [round(cx, 1), round(cy, 1)],
    }


def grounding_prompt(target: UITarget, img_w: int, img_h: int) -> str:
    return (
        f"You are a GUI grounding model. The image resolution is {img_w}x{img_h} pixels.\n"
        f"{target.prompt}\n"
        'Respond ONLY with a JSON object containing exact pixel coordinates of the center: {"x": <int>, "y": <int>}.'
    )


# ---------------------------------------------------------------------------
# 1. Environment Probe
# ---------------------------------------------------------------------------

def cmd_env(_args: argparse.Namespace) -> dict[str, Any]:
    info: dict[str, Any] = {}

    def _run(cmd: list[str]) -> str:
        try:
            out = subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True, timeout=5)
            return out.strip()
        except Exception as e:
            return f"error: {e}"

    info["macos_version"] = _run(["sw_vers", "-productVersion"])
    info["cpu"] = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
    mem_bytes = _run(["sysctl", "-n", "hw.memsize"])
    info["ram_gb"] = round(int(mem_bytes) / (1024**3), 1) if mem_bytes.isdigit() else mem_bytes

    tools = ["ollama", "llama-server", "whisper-cli", "ffmpeg", "swift", "uv"]
    info["tools"] = {t: shutil.which(t) for t in tools}

    # Check Ollama models
    try:
        r = httpx.get("http://127.0.0.1:11434/api/tags", timeout=1.5)
        if r.status_code == 200:
            info["ollama_running"] = True
            info["ollama_models"] = [m.get("name") for m in r.json().get("models", [])]
        else:
            info["ollama_running"] = False
            info["ollama_models"] = []
    except Exception:
        info["ollama_running"] = False
        info["ollama_models"] = []

    # Check API keys present (boolean only — never print secrets)
    info["remote_keys_present"] = {
        "OPENAI_API_KEY": bool(os.environ.get("OPENAI_API_KEY")),
        "GEMINI_API_KEY": bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")),
        "ANTHROPIC_API_KEY": bool(os.environ.get("ANTHROPIC_API_KEY")),
    }

    print(json.dumps(info, indent=2))
    return info


# ---------------------------------------------------------------------------
# 2. Audio + VAD Latency Benchmark
# ---------------------------------------------------------------------------

class FastEnergyZCRVAD:
    """
    Zero-dependency 32 ms frame VAD (RMS energy + Zero-Crossing Rate) used as
    a baseline reflex detector alongside Silero VAD benchmarks.
    """

    def __init__(self, energy_thresh: float = 0.015, zcr_low: float = 0.01, zcr_high: float = 0.35, min_speech_frames: int = 3):
        self.energy_thresh = energy_thresh
        self.zcr_low = zcr_low
        self.zcr_high = zcr_high
        self.min_speech_frames = min_speech_frames
        self._consecutive = 0

    def process_frame(self, pcm_f32: np.ndarray) -> tuple[bool, bool]:
        rms = float(np.sqrt(np.mean(pcm_f32 * pcm_f32) + 1e-12))
        zcr = float(np.mean(np.abs(np.diff(np.signbit(pcm_f32)))))
        is_speech = rms >= self.energy_thresh and self.zcr_low <= zcr <= self.zcr_high
        if is_speech:
            self._consecutive += 1
        else:
            self._consecutive = 0
        barge_in = self._consecutive >= self.min_speech_frames
        return is_speech, barge_in


def cmd_audio_vad(args: argparse.Namespace) -> dict[str, Any]:
    sample_rate = 16000
    frame_samples = 512  # 32 ms @ 16 kHz (matches Silero VAD native window)
    frame_ms = frame_samples / sample_rate * 1000.0
    vad = FastEnergyZCRVAD()

    if args.synthetic or not args.live:
        # 2 seconds silence + 1 second 220Hz+440Hz speech-like burst + 1 second silence
        rng = np.random.default_rng(42)
        n_frames = int((args.seconds * sample_rate) // frame_samples)
        speech_start_frame = max(5, n_frames // 3)
        speech_end_frame = min(n_frames - 5, speech_start_frame + int(1000 / frame_ms))

        vad_us: list[float] = []
        trigger_frame: int | None = None
        t_axis = np.arange(frame_samples) / sample_rate

        for i in range(n_frames):
            if speech_start_frame <= i < speech_end_frame:
                sig = 0.12 * np.sin(2 * np.pi * 220 * t_axis) + 0.06 * np.sin(2 * np.pi * 440 * t_axis)
                frame = (sig + rng.normal(0, 0.005, frame_samples)).astype(np.float32)
            else:
                frame = rng.normal(0, 0.001, frame_samples).astype(np.float32)

            t0 = time.perf_counter_ns()
            _, barge_in = vad.process_frame(frame)
            t1 = time.perf_counter_ns()
            vad_us.append((t1 - t0) / 1000.0)
            if barge_in and trigger_frame is None:
                trigger_frame = i

        barge_in_ms = (
            round((trigger_frame - speech_start_frame + 1) * frame_ms, 2)
            if trigger_frame is not None
            else None
        )
        result = {
            "mode": "synthetic",
            "sample_rate_hz": sample_rate,
            "frame_ms": frame_ms,
            "frames_processed": n_frames,
            "vad_compute_p50_us": round(float(np.percentile(vad_us, 50)), 2),
            "vad_compute_p95_us": round(float(np.percentile(vad_us, 95)), 2),
            "vad_compute_p99_us": round(float(np.percentile(vad_us, 99)), 2),
            "barge_in_onset_to_trigger_ms": barge_in_ms,
            "note": "3 consecutive 32 ms frames = 96 ms algorithmic floor before STT keyword check.",
        }
        print(json.dumps(result, indent=2))
        return result

    # Live macOS microphone capture via ffmpeg AVFoundation (no PortAudio needed)
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not found; install via `brew install ffmpeg` or run with --synthetic")

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "avfoundation",
        "-i",
        f":{args.device}",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "f32le",
        "-",
    ]
    bytes_per_frame = frame_samples * 4
    t_start = time.perf_counter()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout is not None

    first_frame_ms: float | None = None
    inter_frame_ms: list[float] = []
    vad_us: list[float] = []
    speech_frames = 0
    barge_in_events = 0
    prev_t: float | None = None
    target_frames = int((args.seconds * sample_rate) // frame_samples)

    try:
        for _ in range(target_frames):
            buf = proc.stdout.read(bytes_per_frame)
            if len(buf) < bytes_per_frame:
                break
            now = time.perf_counter()
            if first_frame_ms is None:
                first_frame_ms = (now - t_start) * 1000.0
            elif prev_t is not None:
                inter_frame_ms.append((now - prev_t) * 1000.0)
            prev_t = now

            pcm = np.frombuffer(buf, dtype=np.float32)
            t0 = time.perf_counter_ns()
            is_speech, barge_in = vad.process_frame(pcm)
            t1 = time.perf_counter_ns()
            vad_us.append((t1 - t0) / 1000.0)
            if is_speech:
                speech_frames += 1
            if barge_in:
                barge_in_events += 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()

    if not vad_us:
        err = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        raise RuntimeError(
            f"Captured 0 audio frames (check macOS Microphone permission for terminal). stderr: {err.strip()}"
        )

    result = {
        "mode": "live_avfoundation",
        "device": f":{args.device}",
        "sample_rate_hz": sample_rate,
        "frame_ms": frame_ms,
        "frames_captured": len(vad_us),
        "startup_to_first_frame_ms": round(first_frame_ms or 0.0, 2),
        "inter_frame_p50_ms": round(float(np.percentile(inter_frame_ms, 50)), 2) if inter_frame_ms else None,
        "inter_frame_p95_ms": round(float(np.percentile(inter_frame_ms, 95)), 2) if inter_frame_ms else None,
        "vad_compute_p50_us": round(float(np.percentile(vad_us, 50)), 2),
        "vad_compute_p95_us": round(float(np.percentile(vad_us, 95)), 2),
        "speech_frames": speech_frames,
        "barge_in_frames": barge_in_events,
    }
    print(json.dumps(result, indent=2))
    return result


# ---------------------------------------------------------------------------
# 3. Local VLM Benchmark (Ollama / MLX-VLM / llama-server OpenAI-compat)
# ---------------------------------------------------------------------------

def _bench_ollama_stream(base_url: str, model: str, prompt: str, b64_img: str, timeout: float) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}/api/chat"
    payload = {
        "model": model,
        "stream": True,
        "options": {"temperature": 0.0, "num_predict": 64},
        "messages": [{"role": "user", "content": prompt, "images": [b64_img]}],
    }
    t0 = time.perf_counter()
    ttft_ms: float | None = None
    chunks: list[str] = []
    eval_count: int | None = None
    eval_duration_ns: int | None = None

    with httpx.stream("POST", url, json=payload, timeout=timeout) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line:
                continue
            data = json.loads(line)
            piece = data.get("message", {}).get("content", "")
            if piece and ttft_ms is None:
                ttft_ms = (time.perf_counter() - t0) * 1000.0
            if piece:
                chunks.append(piece)
            if data.get("done"):
                eval_count = data.get("eval_count")
                eval_duration_ns = data.get("eval_duration")

    total_ms = (time.perf_counter() - t0) * 1000.0
    tps = (eval_count / (eval_duration_ns / 1e9)) if (eval_count and eval_duration_ns) else None
    return {
        "ttft_ms": round(ttft_ms or total_ms, 1),
        "total_ms": round(total_ms, 1),
        "tokens_per_sec": round(tps, 1) if tps else None,
        "raw_text": "".join(chunks).strip(),
    }


def _bench_openai_compat_stream(
    base_url: str,
    model: str,
    prompt: str,
    b64_img: str,
    api_key: str | None,
    timeout: float,
) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "stream": True,
        "temperature": 0.0,
        "max_tokens": 64,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_img}"}},
                ],
            }
        ],
    }
    t0 = time.perf_counter()
    ttft_ms: float | None = None
    chunks: list[str] = []
    chunk_count = 0

    with httpx.stream("POST", url, headers=headers, json=payload, timeout=timeout) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line or not line.startswith("data:"):
                continue
            body = line[len("data:") :].strip()
            if body == "[DONE]":
                break
            data = json.loads(body)
            delta = data.get("choices", [{}])[0].get("delta", {}).get("content")
            if delta:
                if ttft_ms is None:
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                chunks.append(delta)
                chunk_count += 1

    total_ms = (time.perf_counter() - t0) * 1000.0
    gen_s = max((total_ms - (ttft_ms or total_ms)) / 1000.0, 1e-6)
    tps = round(chunk_count / gen_s, 1) if chunk_count > 1 else None
    return {
        "ttft_ms": round(ttft_ms or total_ms, 1),
        "total_ms": round(total_ms, 1),
        "tokens_per_sec": tps,
        "raw_text": "".join(chunks).strip(),
    }


def _bench_gemini_stream(model: str, prompt: str, b64_img: str, api_key: str, timeout: float) -> dict[str, Any]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse&key={api_key}"
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "image/png", "data": b64_img}},
                ]
            }
        ],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 64},
    }
    t0 = time.perf_counter()
    ttft_ms: float | None = None
    chunks: list[str] = []

    with httpx.stream("POST", url, json=payload, timeout=timeout) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line or not line.startswith("data:"):
                continue
            body = line[len("data:") :].strip()
            if not body:
                continue
            data = json.loads(body)
            for cand in data.get("candidates", []):
                for part in cand.get("content", {}).get("parts", []):
                    text = part.get("text", "")
                    if text:
                        if ttft_ms is None:
                            ttft_ms = (time.perf_counter() - t0) * 1000.0
                        chunks.append(text)

    total_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "ttft_ms": round(ttft_ms or total_ms, 1),
        "total_ms": round(total_ms, 1),
        "raw_text": "".join(chunks).strip(),
    }


def _bench_anthropic_stream(model: str, prompt: str, b64_img: str, api_key: str, timeout: float) -> dict[str, Any]:
    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": model,
        "max_tokens": 64,
        "temperature": 0.0,
        "stream": True,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/png", "data": b64_img},
                    },
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }
    t0 = time.perf_counter()
    ttft_ms: float | None = None
    chunks: list[str] = []

    with httpx.stream("POST", url, headers=headers, json=payload, timeout=timeout) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line or not line.startswith("data:"):
                continue
            data = json.loads(line[len("data:") :].strip())
            if data.get("type") == "content_block_delta":
                text = data.get("delta", {}).get("text", "")
                if text:
                    if ttft_ms is None:
                        ttft_ms = (time.perf_counter() - t0) * 1000.0
                    chunks.append(text)

    total_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "ttft_ms": round(ttft_ms or total_ms, 1),
        "total_ms": round(total_ms, 1),
        "raw_text": "".join(chunks).strip(),
    }


def _prepare_image_and_target(args: argparse.Namespace) -> tuple[Image.Image, UITarget, tuple[int, int]]:
    img, targets = generate_test_ui_image(Path(args.save_image) if getattr(args, "save_image", None) else None)
    target = targets[args.target]
    crop_offset = (0, 0)
    if getattr(args, "crop", False):
        img, crop_offset = crop_dirty_rect(img, target, pad=120)
    return img, target, crop_offset


def cmd_vlm_local(args: argparse.Namespace) -> dict[str, Any]:
    img, target, crop_offset = _prepare_image_and_target(args)
    b64_img, png_bytes = image_to_base64_png(img)
    prompt = grounding_prompt(target, img.width, img.height)

    runs: list[dict[str, Any]] = []
    for i in range(args.runs):
        if args.provider == "ollama":
            res = _bench_ollama_stream(args.base_url, args.model, prompt, b64_img, args.timeout)
        else:
            res = _bench_openai_compat_stream(args.base_url, args.model, prompt, b64_img, None, args.timeout)

        pred = parse_predicted_point(res["raw_text"], img.width, img.height, args.coord_mode)
        eval_res = evaluate_grounding(pred, target, crop_offset)
        runs.append({"run": i + 1, **res, **eval_res})

    summary = {
        "kind": "vlm-local",
        "provider": args.provider,
        "base_url": args.base_url,
        "model": args.model,
        "target": target.name,
        "cropped": args.crop,
        "image_size": [img.width, img.height],
        "png_kb": round(png_bytes / 1024.0, 1),
        "median_ttft_ms": round(float(np.median([r["ttft_ms"] for r in runs])), 1),
        "median_total_ms": round(float(np.median([r["total_ms"] for r in runs])), 1),
        "hit_rate": round(sum(1 for r in runs if r["hit"]) / len(runs), 2),
        "runs": runs,
    }
    print(json.dumps(summary, indent=2))
    return summary


def cmd_vlm_remote(args: argparse.Namespace) -> dict[str, Any]:
    img, target, crop_offset = _prepare_image_and_target(args)
    b64_img, png_bytes = image_to_base64_png(img)
    prompt = grounding_prompt(target, img.width, img.height)

    runs: list[dict[str, Any]] = []
    for i in range(args.runs):
        if args.provider == "gemini":
            key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
            if not key:
                raise RuntimeError("Set GEMINI_API_KEY (or GOOGLE_API_KEY) to benchmark Gemini.")
            res = _bench_gemini_stream(args.model, prompt, b64_img, key, args.timeout)
        elif args.provider == "openai":
            key = os.environ.get("OPENAI_API_KEY")
            if not key:
                raise RuntimeError("Set OPENAI_API_KEY to benchmark OpenAI.")
            res = _bench_openai_compat_stream("https://api.openai.com/v1", args.model, prompt, b64_img, key, args.timeout)
        elif args.provider == "anthropic":
            key = os.environ.get("ANTHROPIC_API_KEY")
            if not key:
                raise RuntimeError("Set ANTHROPIC_API_KEY to benchmark Anthropic.")
            res = _bench_anthropic_stream(args.model, prompt, b64_img, key, args.timeout)
        else:
            raise ValueError(f"Unsupported remote provider: {args.provider}")

        pred = parse_predicted_point(res["raw_text"], img.width, img.height, args.coord_mode)
        eval_res = evaluate_grounding(pred, target, crop_offset)
        runs.append({"run": i + 1, **res, **eval_res})

    summary = {
        "kind": "vlm-remote",
        "provider": args.provider,
        "model": args.model,
        "target": target.name,
        "cropped": args.crop,
        "image_size": [img.width, img.height],
        "png_kb": round(png_bytes / 1024.0, 1),
        "median_ttft_ms": round(float(np.median([r["ttft_ms"] for r in runs])), 1),
        "median_total_ms": round(float(np.median([r["total_ms"] for r in runs])), 1),
        "hit_rate": round(sum(1 for r in runs if r["hit"]) / len(runs), 2),
        "runs": runs,
    }
    print(json.dumps(summary, indent=2))
    return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="OpenDive local VLM + streaming voice benchmark harness")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("env", help="Inspect hardware, installed local runtimes, and API keys")

    p_vad = sub.add_parser("audio-vad", help="Benchmark audio capture + 32 ms frame VAD latency")
    p_vad.add_argument("--synthetic", action="store_true", help="Run deterministic synthetic audio stream (default)")
    p_vad.add_argument("--live", action="store_true", help="Capture live microphone via ffmpeg AVFoundation")
    p_vad.add_argument("--device", default="0", help="AVFoundation audio device index (default: 0)")
    p_vad.add_argument("--seconds", type=float, default=3.0, help="Capture/simulation duration in seconds")

    p_loc = sub.add_parser("vlm-local", help="Benchmark local Ollama or MLX/llama-server VLM TTFT & grounding")
    p_loc.add_argument("--provider", choices=["ollama", "openai-compat"], default="ollama")
    p_loc.add_argument("--base-url", default="http://127.0.0.1:11434", help="Server base URL")
    p_loc.add_argument("--model", required=True, help="Local model name/repo")
    p_loc.add_argument("--target", choices=list(DEFAULT_TARGETS.keys()), default="export")
    p_loc.add_argument("--crop", action="store_true", help="Send dirty-rect crop around target instead of full 1280x800")
    p_loc.add_argument("--coord-mode", choices=["auto", "pixels", "norm1000", "norm1"], default="auto")
    p_loc.add_argument("--runs", type=int, default=3)
    p_loc.add_argument("--timeout", type=float, default=60.0)
    p_loc.add_argument("--save-image", default=None, help="Optional path to save generated test UI PNG")

    p_rem = sub.add_parser("vlm-remote", help="Benchmark remote Gemini / OpenAI / Anthropic VLM TTFT & grounding")
    p_rem.add_argument("--provider", choices=["gemini", "openai", "anthropic"], required=True)
    p_rem.add_argument("--model", required=True, help="Remote model ID")
    p_rem.add_argument("--target", choices=list(DEFAULT_TARGETS.keys()), default="export")
    p_rem.add_argument("--crop", action="store_true", help="Send dirty-rect crop around target instead of full 1280x800")
    p_rem.add_argument("--coord-mode", choices=["auto", "pixels", "norm1000", "norm1"], default="auto")
    p_rem.add_argument("--runs", type=int, default=3)
    p_rem.add_argument("--timeout", type=float, default=60.0)
    p_rem.add_argument("--save-image", default=None, help="Optional path to save generated test UI PNG")

    p_img = sub.add_parser("gen-test-image", help="Generate the synthetic 1280x800 GUI grounding test image")
    p_img.add_argument("--out", default="test_ui.png", help="Output PNG path")

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.cmd == "env":
        cmd_env(args)
    elif args.cmd == "audio-vad":
        cmd_audio_vad(args)
    elif args.cmd == "vlm-local":
        cmd_vlm_local(args)
    elif args.cmd == "vlm-remote":
        cmd_vlm_remote(args)
    elif args.cmd == "gen-test-image":
        out = Path(args.out)
        img, targets = generate_test_ui_image(out)
        full_b64, full_bytes = image_to_base64_png(img)
        cropped, _ = crop_dirty_rect(img, targets["export"])
        _, crop_bytes = image_to_base64_png(cropped)
        print(
            json.dumps(
                {
                    "saved": str(out.resolve()),
                    "full_size": [img.width, img.height],
                    "full_png_kb": round(full_bytes / 1024.0, 1),
                    "crop_size": [cropped.width, cropped.height],
                    "crop_png_kb": round(crop_bytes / 1024.0, 1),
                    "targets": {k: asdict(v) for k, v in targets.items()},
                },
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
