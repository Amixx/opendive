"""Unit tests for the hybrid AgentLoop using MockHostClient."""

from __future__ import annotations

import pytest

from opendive.host_client import MockHostClient
from opendive.loop import AgentLoop, LoopConfig
from opendive.providers.base import PlannerProvider, PlanResult
from opendive.schema import (
    Action,
    AXElement,
    AXSnapshot,
    ClickAction,
    DoneAction,
    FrameCapture,
    GroundingSource,
    Rect,
    SafetyVerdict,
    TypeTextAction,
)


class _StubPlanner(PlannerProvider):
    def __init__(
        self,
        name: str,
        source: GroundingSource,
        actions: list[Action],
        *,
        fail: bool = False,
    ) -> None:
        self.name = name
        self.grounding_source = source
        self._actions = list(actions)
        self._fail = fail
        self.calls = 0

    async def plan_step(
        self,
        instruction: str,
        snapshot: AXSnapshot | None = None,
        frame: FrameCapture | None = None,
        history: list[Action] | None = None,
    ) -> PlanResult:
        self.calls += 1
        if self._fail:
            raise RuntimeError("Simulated VLM failure")
        action = (
            self._actions.pop(0) if self._actions else DoneAction(summary="Finished")
        )
        return PlanResult(
            action=action,
            confidence=0.9,
            provider=self.name,
            grounding_source=self.grounding_source,
            latency_ms=12.5,
            input_tokens=100,
            output_tokens=20,
        )


def _snapshot() -> AXSnapshot:
    return AXSnapshot(
        app_name="Notes",
        window_title="Scratchpad",
        screen_width=1440.0,
        screen_height=900.0,
        elements=[
            AXElement(
                id="btn_settings",
                role="AXButton",
                title="Settings",
                frame=Rect(x=100, y=200, width=100, height=30),
            ),
            AXElement(
                id="btn_delete",
                role="AXButton",
                title="Delete Note",
                frame=Rect(x=300, y=200, width=120, height=30),
            ),
        ],
    )


async def test_system1_ax_direct_click_and_overlay() -> None:
    host = MockHostClient(snapshot=_snapshot())
    remote = _StubPlanner("remote_stub", "remote_vlm", [])
    loop = AgentLoop(host, remote_vlm=remote, config=LoopConfig(mode="hybrid"))

    result = await loop.run("click Settings")

    assert result.completed is True
    assert remote.calls == 0  # Never escalated to VLM!
    assert len(result.steps) == 1
    assert result.steps[0].grounding_source == "ax"
    assert result.steps[0].safety_decision == "allow"

    methods = [m for m, _ in host.calls]
    assert "overlay_draw" in methods
    assert "click" in methods
    click_params = next(p for m, p in host.calls if m == "click")
    assert click_params["x"] == pytest.approx(150.0)
    assert click_params["y"] == pytest.approx(215.0)


async def test_hybrid_escalation_local_fallback_to_remote() -> None:
    host = MockHostClient(snapshot=_snapshot())
    local = _StubPlanner("local_stub", "local_vlm", [], fail=True)
    remote = _StubPlanner(
        "remote_stub",
        "remote_vlm",
        [
            ClickAction(x=500, y=400, target_label="Custom Canvas"),
            DoneAction(summary="Clicked canvas"),
        ],
    )
    loop = AgentLoop(
        host, local_vlm=local, remote_vlm=remote, config=LoopConfig(mode="hybrid")
    )

    result = await loop.run("click the blue icon on the canvas")

    assert result.completed is True
    assert local.calls >= 1
    assert remote.calls == 2
    assert result.steps[0].grounding_source == "remote_vlm"
    assert result.steps[1].action_type == "done"


async def test_mouse_override_aborts_cleanly_before_action() -> None:
    host = MockHostClient(snapshot=_snapshot(), overridden=True)
    loop = AgentLoop(host, config=LoopConfig(mode="ax"))

    result = await loop.run("click Settings")

    assert result.completed is False
    assert result.aborted_reason is not None
    assert result.aborted_reason.startswith("human_override:")
    methods = [m for m, _ in host.calls]
    assert "click" not in methods
    assert "overlay_clear" in methods


async def test_mouse_override_mid_step_aborts_before_click() -> None:
    # First override_status() check passes, second (right before click) trips override
    host = MockHostClient(snapshot=_snapshot(), override_after_checks=2)
    loop = AgentLoop(host, config=LoopConfig(mode="ax"))

    result = await loop.run("click Settings")

    assert result.completed is False
    assert result.aborted_reason is not None
    assert result.aborted_reason.startswith("human_override:")
    assert not any(m == "click" for m, _ in host.calls)


async def test_safety_confirm_denied_draws_amber_and_aborts() -> None:
    host = MockHostClient(snapshot=_snapshot())
    seen_verdicts: list[SafetyVerdict] = []

    def deny_cb(action: Action, verdict: SafetyVerdict) -> bool:
        seen_verdicts.append(verdict)
        return False

    loop = AgentLoop(host, config=LoopConfig(mode="ax"), confirm_callback=deny_cb)
    result = await loop.run("click Delete Note")

    assert result.completed is False
    assert result.aborted_reason is not None
    assert result.aborted_reason.startswith("safety_denied:")
    assert len(seen_verdicts) == 1
    assert seen_verdicts[0].decision == "confirm"
    # Verify amber warning overlay was drawn and no click executed
    overlays = [p for m, p in host.calls if m == "overlay_draw"]
    assert any(o["color"] == "#f59e0b" for o in overlays)
    assert not any(m == "click" for m, _ in host.calls)


async def test_safety_confirm_approved_executes_action() -> None:
    host = MockHostClient(snapshot=_snapshot())

    async def approve_cb(action: Action, verdict: SafetyVerdict) -> bool:
        return True

    loop = AgentLoop(host, config=LoopConfig(mode="ax"), confirm_callback=approve_cb)
    result = await loop.run("click Delete Note")

    assert result.completed is True
    assert any(m == "click" for m, _ in host.calls)


async def test_safety_block_aborts_immediately() -> None:
    host = MockHostClient(snapshot=_snapshot())
    remote = _StubPlanner(
        "remote_stub",
        "remote_vlm",
        [TypeTextAction(text="rm -rf /", submit=True)],
    )
    loop = AgentLoop(host, remote_vlm=remote, config=LoopConfig(mode="remote"))

    result = await loop.run("clean disk")

    assert result.completed is False
    assert result.aborted_reason is not None
    assert result.aborted_reason.startswith("safety_blocked:")
    assert not any(m == "type_text" for m, _ in host.calls)


async def test_dry_run_draws_overlay_without_clicking() -> None:
    host = MockHostClient(snapshot=_snapshot())
    loop = AgentLoop(host, config=LoopConfig(mode="ax", dry_run=True))

    result = await loop.run("click Settings")

    assert result.completed is True
    assert any(m == "overlay_draw" for m, _ in host.calls)
    assert not any(m == "click" for m, _ in host.calls)
