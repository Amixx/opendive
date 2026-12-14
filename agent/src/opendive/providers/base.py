"""Abstract interfaces and shared utilities for OpenDive grounding and planning providers."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field

from opendive.schema import (
    ACTION_ADAPTER,
    Action,
    AXElement,
    AXSnapshot,
    FrameCapture,
    GroundingSource,
    Point,
)


class GroundingResult(BaseModel):
    """Result of grounding a natural-language UI target to a screen point."""

    point: Point
    confidence: float = Field(ge=0.0, le=1.0)
    element: AXElement | None = None
    provider: str
    grounding_source: GroundingSource
    latency_ms: float = Field(ge=0.0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    raw_response: str | None = None


class PlanResult(BaseModel):
    """Result of planning the next GUI Action."""

    action: Action
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    provider: str
    grounding_source: GroundingSource
    latency_ms: float = Field(ge=0.0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    raw_response: str | None = None


class GrounderProvider(ABC):
    """Abstract interface for locating UI targets (AX tree, local VLM, or remote VLM)."""

    name: str
    grounding_source: GroundingSource

    @abstractmethod
    async def ground(
        self,
        target: str,
        snapshot: AXSnapshot | None = None,
        frame: FrameCapture | None = None,
    ) -> GroundingResult | None: ...


class PlannerProvider(ABC):
    """Abstract interface for deciding the next GUI Action."""

    name: str
    grounding_source: GroundingSource

    @abstractmethod
    async def plan_step(
        self,
        instruction: str,
        snapshot: AXSnapshot | None = None,
        frame: FrameCapture | None = None,
        history: list[Action] | None = None,
    ) -> PlanResult: ...


def format_ax_summary(snapshot: AXSnapshot | None, max_elements: int = 60) -> str:
    """Format a compact, token-efficient summary of visible interactive AX elements."""
    if snapshot is None:
        return "No AX snapshot available."
    lines = [
        f"App: {snapshot.app_name or 'unknown'} | Window: {snapshot.window_title or 'untitled'} "
        f"| Screen: {int(snapshot.screen_width)}x{int(snapshot.screen_height)}"
    ]
    shown = 0
    for el in snapshot.elements:
        if not el.enabled or el.frame.area <= 0:
            continue
        label = el.label_text
        if not label and el.role not in {"AXTextField", "AXTextArea", "AXSearchField"}:
            continue
        c = el.frame.center
        lines.append(
            f"- [{el.role}] {label!r} @ ({int(c.x)}, {int(c.y)}) "
            f"[{int(el.frame.width)}x{int(el.frame.height)}]"
        )
        shown += 1
        if shown >= max_elements:
            break
    if shown == 0:
        lines.append("(no labeled AX elements)")
    return "\n".join(lines)


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def extract_json_object(text: str) -> dict[str, Any]:
    """Extract and parse the first JSON object from model output (handles markdown fences)."""
    stripped = text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        return json.loads(stripped)

    fence_match = _JSON_FENCE_RE.search(stripped)
    if fence_match:
        return json.loads(fence_match.group(1))

    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        return json.loads(stripped[start : end + 1])

    raise ValueError(f"No JSON object found in model output: {text[:200]!r}")


def parse_action_json(text: str) -> Action:
    """Parse structured JSON text into a validated `Action` discriminated union."""
    data = extract_json_object(text)
    if "action" in data and isinstance(data["action"], dict) and "type" not in data:
        data = data["action"]
    return ACTION_ADAPTER.validate_python(data)
