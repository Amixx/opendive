"""Tests for opt-in sanitized TraceRecorder."""

from __future__ import annotations

from pathlib import Path

from opendive.loop import LoopResult
from opendive.schema import ClickAction, StepTelemetry, TypeTextAction
from opendive.traces import TraceRecorder, summarize_traces


def test_trace_recorder_redacts_typed_text_and_tracks_overrides(tmp_path: Path) -> None:
    recorder = TraceRecorder(base_dir=tmp_path, session_id="test-session")

    t1 = StepTelemetry(
        step=1,
        provider="ax_grounder",
        latency_ms=0.25,
        grounding_source="ax",
        action_type="type_text",
        safety_decision="allow",
        confidence=0.92,
    )
    secret_action = TypeTextAction(text="super-secret-password-123", submit=False)
    res1 = LoopResult(
        completed=True,
        steps=[t1],
        actions_executed=[secret_action],
        final_summary="Typed",
    )
    rec1 = recorder.record_run(
        "type my password",
        res1,
        elapsed_ms=12.4,
        step_actions=[(t1, secret_action)],
    )
    assert rec1.completed is True
    assert rec1.steps[0].redacted_text_len == len("super-secret-password-123")

    # Verify raw secret text never appears on disk
    raw_disk = recorder.path.read_text(encoding="utf-8")
    assert "super-secret-password-123" not in raw_disk

    t2 = StepTelemetry(
        step=1,
        provider="ax_grounder",
        latency_ms=0.30,
        grounding_source="ax",
        action_type="click",
        safety_decision="allow",
        confidence=0.88,
    )
    click_action = ClickAction(x=100, y=200, target_label="Export")
    res2 = LoopResult(
        completed=False,
        aborted_reason="human_override:physical_mouse_moved",
        steps=[t2],
        actions_executed=[],
    )
    rec2 = recorder.record_run(
        "click Export",
        res2,
        elapsed_ms=18.2,
        step_actions=[(t2, click_action)],
    )
    assert rec2.human_override is True
    assert rec2.voice_barge_in is False

    summary = summarize_traces(recorder.path)
    assert summary["total_runs"] == 2
    assert summary["completed"] == 1
    assert summary["human_overrides"] == 1
    assert summary["voice_barge_ins"] == 0
    assert summary["host_rejections"] == 0
