"""Tests for independent post-action OutcomeVerifier."""

from __future__ import annotations

from opendive.schema import (
    AXElement,
    AXSnapshot,
    ClickAction,
    FrameCapture,
    Rect,
    TypeTextAction,
)
from opendive.verifier import OutcomeVerifier


def _snap(
    *,
    app_name: str = "DemoApp",
    window_title: str = "Main",
    elements: list[AXElement] | None = None,
) -> AXSnapshot:
    return AXSnapshot(
        app_name=app_name,
        window_title=window_title,
        elements=elements or [],
    )


def test_verifier_detects_target_state_change() -> None:
    btn_before = AXElement(
        id="chk_1",
        role="AXCheckBox",
        title="Dark Mode",
        value="0",
        frame=Rect(x=100, y=100, width=20, height=20),
    )
    btn_after = btn_before.model_copy(update={"value": "1"})
    res = OutcomeVerifier().verify(
        ClickAction(x=110, y=110, target_label="Dark Mode"),
        _snap(elements=[btn_before]),
        _snap(elements=[btn_after]),
    )
    assert res.outcome == "verified"
    assert res.ax_changed == 1


def test_verifier_detects_unchanged_click() -> None:
    btn = AXElement(
        id="btn_save",
        role="AXButton",
        title="Save",
        frame=Rect(x=200, y=200, width=80, height=30),
    )
    res = OutcomeVerifier().verify(
        ClickAction(x=240, y=215, target_label="Save"),
        _snap(elements=[btn]),
        _snap(elements=[btn]),
    )
    assert res.outcome == "unchanged"


def test_verifier_verifies_typed_text_in_field() -> None:
    field_before = AXElement(
        id="search",
        role="AXTextField",
        title="Search",
        value="",
        focused=True,
        frame=Rect(x=50, y=50, width=200, height=28),
    )
    field_after = field_before.model_copy(update={"value": "door schedule"})
    res = OutcomeVerifier().verify(
        TypeTextAction(text="door schedule"),
        _snap(elements=[field_before]),
        _snap(elements=[field_after]),
    )
    assert res.outcome == "verified"


def test_verifier_reports_uncertain_on_visual_only_canvas_change() -> None:
    snap = _snap(elements=[])
    after_frame = FrameCapture(
        image_b64="AAAA",
        width=1280,
        height=800,
        changed_tiles=4,
        total_tiles=144,
    )
    res = OutcomeVerifier().verify(
        ClickAction(x=500, y=400),
        snap,
        snap,
        after_frame=after_frame,
    )
    assert res.outcome == "uncertain"
    assert res.visual_changed_tiles == 4


async def test_agent_loop_runs_post_action_verification() -> None:
    from opendive.host_client import MockHostClient
    from opendive.loop import AgentLoop, LoopConfig

    btn_before = AXElement(
        id="btn_toggle",
        role="AXCheckBox",
        title="Grid Snap",
        value="0",
        frame=Rect(x=100, y=100, width=40, height=24),
    )
    host = MockHostClient(snapshot=_snap(elements=[btn_before]))

    orig_click = host.click

    async def _click_and_mutate(*args: object, **kwargs: object) -> dict[str, object]:
        res = await orig_click(*args, **kwargs)  # type: ignore[arg-type]
        host.snapshot = _snap(elements=[btn_before.model_copy(update={"value": "1"})])
        return res

    host.click = _click_and_mutate  # type: ignore[method-assign]
    loop = AgentLoop(host, config=LoopConfig(mode="ax", dry_run=False))
    result = await loop.run("click Grid Snap")
    assert result.completed is True
    assert len(result.steps) == 1
    assert result.steps[0].verification_outcome == "verified"
    assert result.steps[0].verification_evidence is not None
