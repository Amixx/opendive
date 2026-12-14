"""Unit tests for the local SafetyGate."""

from __future__ import annotations

from opendive.safety import SafetyGate, SafetyPolicy
from opendive.schema import (
    AXElement,
    AXSnapshot,
    CircleAction,
    ClickAction,
    HotkeyAction,
    Rect,
    TypeTextAction,
)


def test_benign_actions_allowed() -> None:
    gate = SafetyGate()
    assert (
        gate.evaluate(ClickAction(x=100, y=100, target_label="Settings")).decision
        == "allow"
    )
    assert gate.evaluate(CircleAction(x=100, y=100, label="Here")).decision == "allow"
    assert gate.evaluate(HotkeyAction(keys=["cmd", "k"])).decision == "allow"
    assert (
        gate.evaluate(TypeTextAction(text="hello world", submit=False)).decision
        == "allow"
    )


def test_destructive_click_via_target_label() -> None:
    gate = SafetyGate()
    verdict = gate.evaluate(ClickAction(x=500, y=400, target_label="Delete Repository"))
    assert verdict.decision == "confirm"
    assert verdict.rule == "destructive_click"


def test_destructive_click_via_ax_element_under_point() -> None:
    gate = SafetyGate()
    snap = AXSnapshot(
        app_name="Finder",
        elements=[
            AXElement(
                id="empty_trash",
                role="AXButton",
                title="Empty Trash",
                frame=Rect(x=800, y=500, width=120, height=30),
            )
        ],
    )
    # No target_label on action, but AX element under cursor is "Empty Trash"
    verdict = gate.evaluate(ClickAction(x=850, y=515), snap)
    assert verdict.decision == "confirm"
    assert verdict.rule == "destructive_click"


def test_external_send_click_requires_confirm() -> None:
    gate = SafetyGate()
    for label in ("Send Email", "Publish Post", "Pay $49.00", "Submit Order"):
        verdict = gate.evaluate(ClickAction(x=10, y=10, target_label=label))
        assert verdict.decision == "confirm", f"Expected confirm for {label}"
        assert verdict.rule == "external_send_click"


def test_dangerous_hotkeys_require_confirm() -> None:
    gate = SafetyGate()
    for keys in (["cmd", "backspace"], ["command", "q"], ["cmd", "shift", "delete"]):
        verdict = gate.evaluate(HotkeyAction(keys=keys))
        assert verdict.decision == "confirm"
        assert verdict.rule == "dangerous_hotkey"


def test_terminal_execution_confirm_and_catastrophic_block() -> None:
    gate = SafetyGate()
    term_snap = AXSnapshot(app_name="Terminal", bundle_id="com.apple.Terminal")

    # Normal submitted command in Terminal -> confirm
    v_confirm = gate.evaluate(
        TypeTextAction(text="git push origin main", submit=True), term_snap
    )
    assert v_confirm.decision == "confirm"
    assert v_confirm.rule == "terminal_execution"

    # Pressing Return in Terminal -> confirm
    v_ret = gate.evaluate(HotkeyAction(keys=["return"]), term_snap)
    assert v_ret.decision == "confirm"
    assert v_ret.rule == "terminal_execution"

    # Catastrophic command -> block (even outside terminal)
    v_block = gate.evaluate(TypeTextAction(text="rm -rf /", submit=True), term_snap)
    assert v_block.decision == "block"
    assert v_block.rule == "catastrophic_command"


def test_custom_blocked_hotkey_policy() -> None:
    policy = SafetyPolicy(blocked_hotkeys=frozenset({frozenset({"cmd", "q"})}))
    gate = SafetyGate(policy=policy)
    verdict = gate.evaluate(HotkeyAction(keys=["cmd", "q"]))
    assert verdict.decision == "block"
    assert verdict.rule == "blocked_hotkey"
