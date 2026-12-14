"""Unit tests for System 1 AXGrounder."""

from __future__ import annotations

import pytest

from opendive.providers.ax_grounder import AXGrounder
from opendive.schema import (
    AXElement,
    AXSnapshot,
    CircleAction,
    ClickAction,
    DoubleClickAction,
    HotkeyAction,
    Rect,
    TypeTextAction,
)


def _sample_snapshot() -> AXSnapshot:
    return AXSnapshot(
        app_name="Finder",
        window_title="Documents",
        screen_width=1440.0,
        screen_height=900.0,
        elements=[
            AXElement(
                id="save_btn",
                role="AXButton",
                title="Save",
                description="Save current document",
                frame=Rect(x=1200, y=100, width=80, height=30),
            ),
            AXElement(
                id="save_as_btn",
                role="AXButton",
                title="Save As...",
                frame=Rect(x=1100, y=100, width=90, height=30),
            ),
            AXElement(
                id="search_field",
                role="AXSearchField",
                title="Search",
                description="Filter files by name",
                frame=Rect(x=500, y=50, width=300, height=28),
            ),
            AXElement(
                id="disabled_btn",
                role="AXButton",
                title="Hidden Action",
                frame=Rect(x=100, y=100, width=80, height=30),
                enabled=False,
            ),
            AXElement(
                id="report_row",
                role="AXRow",
                title="Q4 Financial Report.pdf",
                frame=Rect(x=200, y=300, width=400, height=24),
            ),
        ],
    )


def test_exact_match_and_center_point() -> None:
    grounder = AXGrounder()
    res = grounder.ground_sync("Save", _sample_snapshot())
    assert res is not None
    assert res.element is not None
    assert res.element.id == "save_btn"
    assert res.confidence >= 0.95
    assert res.point.x == pytest.approx(1240.0)
    assert res.point.y == pytest.approx(115.0)
    assert res.grounding_source == "ax"
    assert res.latency_ms < 5.0


def test_substring_and_token_overlap() -> None:
    grounder = AXGrounder()
    res = grounder.ground_sync("Financial Report", _sample_snapshot())
    assert res is not None
    assert res.element is not None
    assert res.element.id == "report_row"
    assert res.confidence >= 0.75


def test_role_hint_and_description_match() -> None:
    grounder = AXGrounder()
    res = grounder.ground_sync("Search field", _sample_snapshot())
    assert res is not None
    assert res.element is not None
    assert res.element.id == "search_field"
    assert res.confidence >= 0.95


def test_skips_disabled_elements() -> None:
    grounder = AXGrounder()
    res = grounder.ground_sync("Hidden Action", _sample_snapshot())
    assert res is None


def test_plan_direct_actions() -> None:
    grounder = AXGrounder()
    snap = _sample_snapshot()

    p_click = grounder.plan_direct_action("click the Save button", snap)
    assert p_click is not None
    assert isinstance(p_click.action, ClickAction)
    assert p_click.action.x == pytest.approx(1240.0)

    p_dbl = grounder.plan_direct_action("double click Q4 Financial Report.pdf", snap)
    assert p_dbl is not None
    assert isinstance(p_dbl.action, DoubleClickAction)

    p_circle = grounder.plan_direct_action("circle the Search field", snap)
    assert p_circle is not None
    assert isinstance(p_circle.action, CircleAction)

    p_type = grounder.plan_direct_action("type hello world and press enter", snap)
    assert p_type is not None
    assert isinstance(p_type.action, TypeTextAction)
    assert p_type.action.text == "hello world"
    assert p_type.action.submit is True

    p_hotkey = grounder.plan_direct_action("press cmd+k", snap)
    assert p_hotkey is not None
    assert isinstance(p_hotkey.action, HotkeyAction)
    assert p_hotkey.action.keys == ["cmd", "k"]


def test_multi_step_instruction_escalates_out_of_system1() -> None:
    grounder = AXGrounder()
    snap = _sample_snapshot()
    assert (
        grounder.plan_direct_action("click Save and then close the window", snap)
        is None
    )
