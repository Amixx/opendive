"""Local VLM provider supporting OpenAI-compatible local servers (Ollama, vLLM, llama.cpp, mlx_vlm.server) and direct mlx_vlm."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import io
import json
import os
import re
import time
from typing import Any, Literal

import httpx

from opendive.providers.base import (
    GrounderProvider,
    GroundingResult,
    PlannerProvider,
    PlanResult,
    format_ax_summary,
    parse_action_json,
)
from opendive.schema import (
    Action,
    AXSnapshot,
    CircleAction,
    ClickAction,
    DoubleClickAction,
    FrameCapture,
    Point,
    Rect,
    ScrollAction,
)

LocalTransport = Literal["openai_server", "mlx_vlm"]
CoordSpace = Literal["norm_1000", "norm_1", "pixels"]

DEFAULT_LOCAL_BASE_URL = os.environ.get(
    "OPENDIVE_LOCAL_VLM_URL", "http://localhost:8080/v1"
)
DEFAULT_LOCAL_MODEL = os.environ.get(
    "OPENDIVE_LOCAL_VLM_MODEL", "Qwen/Qwen2.5-VL-7B-Instruct"
)

_LOCAL_GUI_SYSTEM_PROMPT = """\
You are a fast local macOS GUI grounding model.
Given a screenshot and instruction, return ONLY a JSON Action object.
IMPORTANT: Express all spatial coordinates (x, y) in normalized 0..1000 coordinates where \
(0, 0) is the top-left of the image and (1000, 1000) is the bottom-right (UI-TARS / Qwen-VL convention).

Allowed JSON schemas:
- {"type": "click", "x": <0..1000>, "y": <0..1000>, "button": "left", "target_label": "<label>"}
- {"type": "double_click", "x": <0..1000>, "y": <0..1000>, "target_label": "<label>"}
- {"type": "type_text", "text": "<string>", "submit": false}
- {"type": "hotkey", "keys": ["cmd", "k"]}
- {"type": "scroll", "x": <0..1000>, "y": <0..1000>, "dx": 0, "dy": -3}
- {"type": "circle", "x": <0..1000>, "y": <0..1000>, "radius": 28, "label": "<label>"}
- {"type": "wait", "seconds": 0.5}
- {"type": "done", "summary": "<summary>"}
"""

_POINT_TAG_RE = re.compile(
    r"(?:<point>\s*|point\s*\(\s*|\(\s*)(?P<x>\d+(?:\.\d+)?)\s*[,\s]\s*(?P<y>\d+(?:\.\d+)?)\s*(?:</point>|\))",
    re.IGNORECASE,
)


class MLXNotAvailableError(RuntimeError):
    """Raised when `transport='mlx_vlm'` is used without `mlx-vlm` installed."""


def is_mlx_vlm_available() -> bool:
    """Return True if the optional `mlx_vlm` package is importable."""
    return importlib.util.find_spec("mlx_vlm") is not None


def scale_coordinates(
    x: float,
    y: float,
    screen_width: float,
    screen_height: float,
    *,
    crop_rect: Rect | None = None,
    coord_space: CoordSpace = "norm_1000",
) -> Point:
    """Scale model-space coordinates into global macOS screen pixels.

    - `norm_1000`: 0..1000 normalized (UI-TARS / Qwen-VL) -> image pixels (+ crop_rect origin)
    - `norm_1`: 0..1 normalized -> image pixels (+ crop_rect origin)
    - `pixels`: already in image pixels (+ crop_rect origin)
    """
    target_w = crop_rect.width if crop_rect is not None else screen_width
    target_h = crop_rect.height if crop_rect is not None else screen_height
    origin_x = crop_rect.x if crop_rect is not None else 0.0
    origin_y = crop_rect.y if crop_rect is not None else 0.0

    if coord_space == "norm_1000":
        px = (max(0.0, min(1000.0, x)) / 1000.0) * target_w
        py = (max(0.0, min(1000.0, y)) / 1000.0) * target_h
    elif coord_space == "norm_1":
        px = max(0.0, min(1.0, x)) * target_w
        py = max(0.0, min(1.0, y)) * target_h
    else:
        px = x
        py = y

    return Point(x=round(origin_x + px, 2), y=round(origin_y + py, 2))


def scale_action_coordinates(
    action: Action,
    screen_width: float,
    screen_height: float,
    *,
    crop_rect: Rect | None = None,
    coord_space: CoordSpace = "norm_1000",
) -> Action:
    """Scale any spatial Action's (x, y) from model coordinate space to screen pixels."""
    if isinstance(action, (ClickAction, DoubleClickAction, ScrollAction, CircleAction)):
        pt = scale_coordinates(
            action.x,
            action.y,
            screen_width,
            screen_height,
            crop_rect=crop_rect,
            coord_space=coord_space,
        )
        return action.model_copy(update={"x": pt.x, "y": pt.y})
    return action


def parse_local_action(
    raw_text: str,
    screen_width: float,
    screen_height: float,
    *,
    crop_rect: Rect | None = None,
    coord_space: CoordSpace = "norm_1000",
    default_target: str | None = None,
) -> Action:
    """Parse either structured JSON Action or `<point>x y</point>` grounding output."""
    try:
        action = parse_action_json(raw_text)
        return scale_action_coordinates(
            action,
            screen_width,
            screen_height,
            crop_rect=crop_rect,
            coord_space=coord_space,
        )
    except (ValueError, json.JSONDecodeError):
        m = _POINT_TAG_RE.search(raw_text)
        if not m:
            raise
        raw_x = float(m.group("x"))
        raw_y = float(m.group("y"))
        pt = scale_coordinates(
            raw_x,
            raw_y,
            screen_width,
            screen_height,
            crop_rect=crop_rect,
            coord_space=coord_space,
        )
        return ClickAction(
            x=pt.x,
            y=pt.y,
            target_label=default_target,
            reason=f"Local VLM point grounding ({raw_x:.0f}, {raw_y:.0f})",
        )


class LocalVLMProvider(PlannerProvider, GrounderProvider):
    """Local VLM provider for Apple Silicon (mlx_vlm / mlx_vlm.server / Ollama / vLLM / llama.cpp)."""

    grounding_source = "local_vlm"

    def __init__(
        self,
        transport: LocalTransport = "openai_server",
        model: str = DEFAULT_LOCAL_MODEL,
        base_url: str = DEFAULT_LOCAL_BASE_URL,
        coord_space: CoordSpace = "norm_1000",
        timeout: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.transport: LocalTransport = transport
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.coord_space: CoordSpace = coord_space
        self.timeout = timeout
        self._client = http_client
        self._mlx_loaded: tuple[Any, Any, Any] | None = None
        self.name = f"local_{transport}:{model}"

    def _screen_dims(
        self,
        snapshot: AXSnapshot | None,
        frame: FrameCapture | None,
    ) -> tuple[float, float, Rect | None]:
        crop_rect = frame.crop_rect if frame is not None else None
        if snapshot is not None:
            return snapshot.screen_width, snapshot.screen_height, crop_rect
        if frame is not None:
            return float(frame.width), float(frame.height), crop_rect
        return 1440.0, 900.0, crop_rect

    async def _call_openai_server(
        self,
        prompt: str,
        frame: FrameCapture | None,
    ) -> tuple[str, int, int, float]:
        url = f"{self.base_url}/chat/completions"
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        if frame is not None and frame.image_b64:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{frame.mime_type};base64,{frame.image_b64}"
                    },
                }
            )
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": _LOCAL_GUI_SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ],
            "temperature": 0.0,
        }
        t0 = time.perf_counter()
        if self._client is not None:
            resp = await self._client.post(url, json=payload, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
        else:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
        latency_ms = (time.perf_counter() - t0) * 1000.0
        text = data["choices"][0]["message"]["content"]
        usage = data.get("usage") or {}
        return (
            text,
            int(usage.get("prompt_tokens", 0)),
            int(usage.get("completion_tokens", 0)),
            latency_ms,
        )

    def _call_mlx_sync(
        self, prompt: str, frame: FrameCapture | None
    ) -> tuple[str, float]:
        if not is_mlx_vlm_available():
            raise MLXNotAvailableError(
                "Optional dependency `mlx-vlm` is not installed. "
                "Install it with `uv sync --extra mlx` or use transport='openai_server' "
                "(e.g. Ollama at http://localhost:11434/v1 or mlx_vlm.server at http://localhost:8080/v1)."
            )
        import mlx_vlm  # type: ignore[import-not-found]
        from PIL import Image

        if self._mlx_loaded is None:
            model, processor = mlx_vlm.load(self.model)
            config = getattr(model, "config", None)
            self._mlx_loaded = (model, processor, config)
        model, processor, config = self._mlx_loaded

        images = []
        if frame is not None and frame.image_b64:
            raw = base64.b64decode(frame.image_b64)
            images.append(Image.open(io.BytesIO(raw)).convert("RGB"))

        formatted_prompt = f"{_LOCAL_GUI_SYSTEM_PROMPT}\n\n{prompt}"
        t0 = time.perf_counter()
        output = mlx_vlm.generate(
            model,
            processor,
            formatted_prompt,
            image=images[0] if images else None,
            max_tokens=256,
            temp=0.0,
        )
        latency_ms = (time.perf_counter() - t0) * 1000.0
        text = (
            output if isinstance(output, str) else getattr(output, "text", str(output))
        )
        return text, latency_ms

    async def _invoke(
        self,
        prompt: str,
        frame: FrameCapture | None,
    ) -> tuple[str, int, int, float]:
        if self.transport == "mlx_vlm":
            text, latency_ms = await asyncio.to_thread(
                self._call_mlx_sync, prompt, frame
            )
            return text, 0, 0, latency_ms
        return await self._call_openai_server(prompt, frame)

    async def plan_step(
        self,
        instruction: str,
        snapshot: AXSnapshot | None = None,
        frame: FrameCapture | None = None,
        history: list[Action] | None = None,
    ) -> PlanResult:
        prompt_parts = [
            f"Instruction: {instruction}",
            "AX Elements:\n" + format_ax_summary(snapshot),
        ]
        if history:
            recent = [a.model_dump(exclude_none=True) for a in history[-4:]]
            prompt_parts.append("Recent actions:\n" + json.dumps(recent))
        prompt = "\n\n".join(prompt_parts)

        raw_text, in_tok, out_tok, latency_ms = await self._invoke(prompt, frame)
        screen_w, screen_h, crop_rect = self._screen_dims(snapshot, frame)
        action = parse_local_action(
            raw_text,
            screen_w,
            screen_h,
            crop_rect=crop_rect,
            coord_space=self.coord_space,
            default_target=instruction,
        )
        return PlanResult(
            action=action,
            confidence=0.85,
            provider=self.name,
            grounding_source="local_vlm",
            latency_ms=latency_ms,
            input_tokens=in_tok,
            output_tokens=out_tok,
            raw_response=raw_text,
        )

    async def ground(
        self,
        target: str,
        snapshot: AXSnapshot | None = None,
        frame: FrameCapture | None = None,
    ) -> GroundingResult | None:
        plan = await self.plan_step(
            instruction=f"Click on: {target}",
            snapshot=snapshot,
            frame=frame,
        )
        if isinstance(
            plan.action, (ClickAction, DoubleClickAction, CircleAction, ScrollAction)
        ):
            return GroundingResult(
                point=Point(x=plan.action.x, y=plan.action.y),
                confidence=plan.confidence,
                provider=self.name,
                grounding_source="local_vlm",
                latency_ms=plan.latency_ms,
                input_tokens=plan.input_tokens,
                output_tokens=plan.output_tokens,
                raw_response=plan.raw_response,
            )
        return None
