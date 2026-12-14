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
