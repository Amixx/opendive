"""Opt-in sanitized JSONL trace recorder for local evaluation and correction replays.

Never persists raw desktop screenshots or typed text payloads by default.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from opendive.loop import LoopResult
from opendive.schema import Action, StepTelemetry, TypeTextAction

DEFAULT_TRACES_DIR = Path.home() / ".opendive" / "traces"


class SanitizedStepTrace(BaseModel):
    """Single step record stripped of raw pixels and typed text secrets."""

    step: int
    provider: str
    grounding_source: str
    action_type: str
    latency_ms: float
    input_tokens: int = 0
    output_tokens: int = 0
    safety_decision: str
    confidence: float = 0.0
    target_label: str | None = None
    redacted_text_len: int | None = None


class RunTraceRecord(BaseModel):
    """Sanitized summary of one `AgentLoop.run()` execution."""

    timestamp_utc: str
    session_id: str
    instruction: str
    completed: bool
    aborted_reason: str | None = None
    human_override: bool = False
    voice_barge_in: bool = False
    host_rejected: bool = False
    total_elapsed_ms: float = 0.0
    steps: list[SanitizedStepTrace] = Field(default_factory=list)


def sanitize_action_for_trace(
    telemetry: StepTelemetry, action: Action
) -> SanitizedStepTrace:
    """Build a sanitized step record without storing raw typed text."""
    target_label = getattr(action, "target_label", None) or getattr(
        action, "label", None
    )
    redacted_len = len(action.text) if isinstance(action, TypeTextAction) else None
    return SanitizedStepTrace(
        step=telemetry.step,
        provider=telemetry.provider,
        grounding_source=telemetry.grounding_source,
        action_type=telemetry.action_type or "unknown",
        latency_ms=round(telemetry.latency_ms, 3),
        input_tokens=telemetry.input_tokens,
        output_tokens=telemetry.output_tokens,
        safety_decision=telemetry.safety_decision or "allow",
        confidence=round(telemetry.confidence or 0.0, 4),
        target_label=str(target_label) if target_label is not None else None,
        redacted_text_len=redacted_len,
    )


class TraceRecorder:
    """Append-only JSONL writer for sanitized OpenDive run traces."""

    def __init__(
        self,
        base_dir: Path = DEFAULT_TRACES_DIR,
        session_id: str | None = None,
    ) -> None:
        now = datetime.now(UTC)
        self.session_id = session_id or now.strftime("%Y%m%dT%H%M%SZ")
        day_dir = base_dir / now.strftime("%Y-%m-%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        self.path = day_dir / f"{self.session_id}.jsonl"

    def record_run(
        self,
        instruction: str,
        result: LoopResult,
        *,
        elapsed_ms: float = 0.0,
        step_actions: list[tuple[StepTelemetry, Action]] | None = None,
    ) -> RunTraceRecord:
        reason = result.aborted_reason or ""
        steps: list[SanitizedStepTrace] = []
        if step_actions is not None:
            steps = [sanitize_action_for_trace(tel, act) for tel, act in step_actions]
        else:
            steps = [
                SanitizedStepTrace(
                    step=t.step,
                    provider=t.provider,
                    grounding_source=t.grounding_source,
                    action_type=t.action_type or "unknown",
                    latency_ms=round(t.latency_ms, 3),
                    input_tokens=t.input_tokens,
                    output_tokens=t.output_tokens,
                    safety_decision=t.safety_decision or "allow",
                    confidence=round(t.confidence or 0.0, 4),
                )
                for t in result.steps
            ]

        rec = RunTraceRecord(
            timestamp_utc=datetime.now(UTC).isoformat(),
            session_id=self.session_id,
            instruction=instruction,
            completed=result.completed,
            aborted_reason=result.aborted_reason,
            human_override=reason.startswith("human_override:"),
            voice_barge_in=reason.startswith("voice_barge_in:"),
            host_rejected=reason.startswith("host_rejected:"),
            total_elapsed_ms=round(elapsed_ms, 3),
            steps=steps,
        )
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec.model_dump(), separators=(",", ":")) + "\n")
        return rec


def summarize_traces(path: Path) -> dict[str, Any]:
    """Compute basic reliability metrics from a JSONL trace file."""
    total = 0
    completed = 0
    human_overrides = 0
    voice_barge_ins = 0
    host_rejections = 0
    latencies: list[float] = []

    if not path.exists():
        return {
            "total_runs": 0,
            "completed": 0,
            "human_overrides": 0,
            "voice_barge_ins": 0,
            "host_rejections": 0,
            "median_elapsed_ms": 0.0,
        }

    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        data = json.loads(line)
        total += 1
        if data.get("completed"):
            completed += 1
        if data.get("human_override"):
            human_overrides += 1
        if data.get("voice_barge_in"):
            voice_barge_ins += 1
        if data.get("host_rejected"):
            host_rejections += 1
        latencies.append(float(data.get("total_elapsed_ms") or 0.0))

    latencies.sort()
    median = latencies[len(latencies) // 2] if latencies else 0.0
    return {
        "total_runs": total,
        "completed": completed,
        "human_overrides": human_overrides,
        "voice_barge_ins": voice_barge_ins,
        "host_rejections": host_rejections,
        "median_elapsed_ms": round(median, 2),
        "wall_clock_s": round(time.time(), 2),
    }
