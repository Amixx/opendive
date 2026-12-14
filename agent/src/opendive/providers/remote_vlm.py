"""Remote VLM provider supporting OpenAI-compatible, Anthropic Messages, and Google Gemini Vision APIs."""

from __future__ import annotations

import json
import os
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
    ScrollAction,
)

RemoteBackend = Literal["openai", "anthropic", "gemini"]

DEFAULT_MODELS: dict[RemoteBackend, str] = {
    "openai": "gpt-4o-mini",
    "anthropic": "claude-sonnet-4-20250514",
    "gemini": "gemini-2.5-flash",
}

_SYSTEM_PROMPT = """\
You are OpenDive, a precise macOS GUI agent.
Given the user's instruction, the current Accessibility (AX) element summary, and optionally a screenshot, \
output ONLY a single JSON object representing the next Action to execute.

Allowed JSON action schemas:
- {"type": "click", "x": <number>, "y": <number>, "button": "left"|"right"|"middle", "target_label": "<label>", "reason": "<short>"}
- {"type": "double_click", "x": <number>, "y": <number>, "target_label": "<label>", "reason": "<short>"}
- {"type": "type_text", "text": "<string>", "submit": false, "reason": "<short>"}
- {"type": "hotkey", "keys": ["cmd", "k"], "reason": "<short>"}
- {"type": "scroll", "x": <number>, "y": <number>, "dx": 0, "dy": -3, "reason": "<short>"}
- {"type": "circle", "x": <number>, "y": <number>, "radius": 28, "label": "<label>", "reason": "<short>"}
- {"type": "wait", "seconds": 0.5, "reason": "<short>"}
- {"type": "done", "summary": "<what was accomplished>", "reason": "<short>"}

Rules:
1. Coordinates (x, y) MUST be in pixels relative to the provided image (or screen if no image).
2. Prefer exact coordinates from the AX element summary when a matching element exists.
3. Return ONLY valid JSON with no extra commentary.
"""


def _apply_crop_offset(action: Action, frame: FrameCapture | None) -> Action:
    """Translate image-local coordinates to global display points, compensating for resize and crop origin."""
    if frame is None or not isinstance(
        action, (ClickAction, DoubleClickAction, ScrollAction, CircleAction)
    ):
        return action

    x, y = action.x, action.y
    if x < 0.0 or y < 0.0 or x > float(frame.width) or y > float(frame.height):
        raise ValueError(
            f"Predicted coordinate ({x}, {y}) is out of range for {frame.width}x{frame.height} image"
        )

    if frame.crop_rect is not None:
        sx = frame.crop_rect.width / float(frame.width)
        sy = frame.crop_rect.height / float(frame.height)
        gx = frame.crop_rect.x + x * sx
        gy = frame.crop_rect.y + y * sy
        return action.model_copy(update={"x": round(gx, 2), "y": round(gy, 2)})

    if (
        frame.display_width is not None
        and frame.display_height is not None
        and (frame.display_width != frame.width or frame.display_height != frame.height)
    ):
        sx = float(frame.display_width) / float(frame.width)
        sy = float(frame.display_height) / float(frame.height)
        return action.model_copy(update={"x": round(x * sx, 2), "y": round(y * sy, 2)})

    return action


def _build_user_prompt(
    instruction: str,
    snapshot: AXSnapshot | None,
    frame: FrameCapture | None,
    history: list[Action] | None,
) -> str:
    parts = [f"Instruction: {instruction}"]
    if frame is not None:
        if frame.crop_rect is not None:
            parts.append(
                f"Image: cropped region {frame.width}x{frame.height} "
                f"(origin at screen x={int(frame.crop_rect.x)}, y={int(frame.crop_rect.y)}). "
                "Output coordinates relative to this cropped image."
            )
        else:
            parts.append(f"Image: full frame {frame.width}x{frame.height} pixels.")
    parts.append("AX Elements:\n" + format_ax_summary(snapshot))
    if history:
        recent = [a.model_dump(exclude_none=True) for a in history[-5:]]
        parts.append("Recent actions:\n" + json.dumps(recent))
    return "\n\n".join(parts)


class RemoteVLMProvider(PlannerProvider, GrounderProvider):
    """Remote Vision-Language Model provider supporting OpenAI, Anthropic, and Gemini."""

    grounding_source = "remote_vlm"

    def __init__(
        self,
        backend: RemoteBackend | None = None,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        resolved_backend = backend or self._detect_backend()
        self.backend: RemoteBackend = resolved_backend
        self.api_key = api_key or self._env_api_key(resolved_backend)
        self.model = (
            model
            or self._env_model(resolved_backend)
            or DEFAULT_MODELS[resolved_backend]
        )
        self.base_url = (base_url or self._default_base_url(resolved_backend)).rstrip(
            "/"
        )
        self.timeout = timeout
        self._client = http_client
        self.name = f"remote_{self.backend}:{self.model}"

    @staticmethod
    def _detect_backend() -> RemoteBackend:
        if os.environ.get("OPENAI_API_KEY"):
            return "openai"
        if os.environ.get("ANTHROPIC_API_KEY"):
            return "anthropic"
        if os.environ.get("GEMINI_API_KEY"):
            return "gemini"
        return "openai"

    @staticmethod
    def _env_api_key(backend: RemoteBackend) -> str:
        env_map = {
            "openai": "OPENAI_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
            "gemini": "GEMINI_API_KEY",
        }
        return os.environ.get(env_map[backend], "")

    @staticmethod
    def _env_model(backend: RemoteBackend) -> str | None:
        env_map = {
            "openai": "OPENDIVE_OPENAI_MODEL",
            "anthropic": "OPENDIVE_ANTHROPIC_MODEL",
            "gemini": "OPENDIVE_GEMINI_MODEL",
        }
        return os.environ.get(env_map[backend])

    @staticmethod
    def _default_base_url(backend: RemoteBackend) -> str:
        if backend == "openai":
            return os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        if backend == "anthropic":
            return os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
        return os.environ.get(
            "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"
        )

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def build_request(
        self,
        user_prompt: str,
        frame: FrameCapture | None = None,
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        """Construct (url, headers, json_payload) for the active backend."""
        if self.backend == "openai":
            url = f"{self.base_url}/chat/completions"
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            content: list[dict[str, Any]] = [{"type": "text", "text": user_prompt}]
            if frame is not None and frame.image_b64:
                content.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{frame.mime_type};base64,{frame.image_b64}",
                            "detail": "high",
                        },
                    }
                )
            payload: dict[str, Any] = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": content},
                ],
                "temperature": 0.0,
                "response_format": {"type": "json_object"},
            }
            return url, headers, payload

        if self.backend == "anthropic":
            url = f"{self.base_url}/v1/messages"
            headers = {
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            }
            blocks: list[dict[str, Any]] = []
            if frame is not None and frame.image_b64:
                blocks.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": frame.mime_type,
                            "data": frame.image_b64,
                        },
                    }
                )
            blocks.append({"type": "text", "text": user_prompt})
            payload = {
                "model": self.model,
                "max_tokens": 512,
                "temperature": 0.0,
                "system": _SYSTEM_PROMPT,
                "messages": [{"role": "user", "content": blocks}],
            }
            return url, headers, payload

        # Gemini generateContent
        url = f"{self.base_url}/models/{self.model}:generateContent?key={self.api_key}"
        headers = {"Content-Type": "application/json"}
        parts: list[dict[str, Any]] = [{"text": user_prompt}]
        if frame is not None and frame.image_b64:
            parts.append(
                {
                    "inline_data": {
                        "mime_type": frame.mime_type,
                        "data": frame.image_b64,
                    }
                }
            )
        payload = {
            "system_instruction": {"parts": [{"text": _SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
            },
        }
        return url, headers, payload

    def parse_response(self, data: dict[str, Any]) -> tuple[str, int, int]:
        """Extract (text_content, input_tokens, output_tokens) from backend JSON response."""
        if self.backend == "openai":
            choices = data.get("choices") or []
            if not choices:
                raise ValueError(f"OpenAI response missing choices: {data}")
            text = choices[0]["message"]["content"]
            usage = data.get("usage") or {}
            return (
                text,
                int(usage.get("prompt_tokens", 0)),
                int(usage.get("completion_tokens", 0)),
            )

        if self.backend == "anthropic":
            content = data.get("content") or []
            text_parts = [b.get("text", "") for b in content if b.get("type") == "text"]
            text = "\n".join(text_parts).strip()
            if not text:
                raise ValueError(f"Anthropic response missing text content: {data}")
            usage = data.get("usage") or {}
            return (
                text,
                int(usage.get("input_tokens", 0)),
                int(usage.get("output_tokens", 0)),
            )

        # Gemini
        candidates = data.get("candidates") or []
        if not candidates:
            raise ValueError(f"Gemini response missing candidates: {data}")
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "\n".join(p.get("text", "") for p in parts if "text" in p).strip()
        usage = data.get("usageMetadata") or {}
        return (
            text,
            int(usage.get("promptTokenCount", 0)),
            int(usage.get("candidatesTokenCount", 0)),
        )

    async def _invoke(
        self,
        user_prompt: str,
        frame: FrameCapture | None = None,
    ) -> tuple[str, int, int, float]:
        if not self.api_key:
            raise RuntimeError(
                f"RemoteVLMProvider ({self.backend}) requires an API key in environment or constructor."
            )
        url, headers, payload = self.build_request(user_prompt, frame)
        t0 = time.perf_counter()
        if self._client is not None:
            resp = await self._client.post(
                url, headers=headers, json=payload, timeout=self.timeout
            )
            resp.raise_for_status()
            data = resp.json()
        else:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
        latency_ms = (time.perf_counter() - t0) * 1000.0
        text, in_tok, out_tok = self.parse_response(data)
        return text, in_tok, out_tok, latency_ms

    async def plan_step(
        self,
        instruction: str,
        snapshot: AXSnapshot | None = None,
        frame: FrameCapture | None = None,
        history: list[Action] | None = None,
    ) -> PlanResult:
        user_prompt = _build_user_prompt(instruction, snapshot, frame, history)
        raw_text, in_tok, out_tok, latency_ms = await self._invoke(user_prompt, frame)
        action = parse_action_json(raw_text)
        action = _apply_crop_offset(action, frame)
        return PlanResult(
            action=action,
            confidence=0.9,
            provider=self.name,
            grounding_source="remote_vlm",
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
            instruction=f"Locate and click the UI element: {target}",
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
                grounding_source="remote_vlm",
                latency_ms=plan.latency_ms,
                input_tokens=plan.input_tokens,
                output_tokens=plan.output_tokens,
                raw_response=plan.raw_response,
            )
        return None
