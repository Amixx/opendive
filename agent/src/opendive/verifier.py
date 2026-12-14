"""Independent post-action outcome verification (separating dispatched from verified).

Compares before/after `AXSnapshot` state (and optional `FrameCapture` dirty-tile signals)
without relying on the planner model that proposed the action.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from opendive.schema import (
    Action,
    AXElement,
    AXSnapshot,
    CircleAction,
    ClickAction,
    DoneAction,
    DoubleClickAction,
    FrameCapture,
    HotkeyAction,
    Point,
    ScrollAction,
    TypeTextAction,
    WaitAction,
    action_point,
)

VerificationOutcome = Literal["verified", "unchanged", "uncertain", "not_applicable"]


class VerificationResult(BaseModel):
    """Result of independently verifying whether a dispatched action had an observable effect."""

    outcome: VerificationOutcome
    evidence: str
    ax_added: int = 0
    ax_removed: int = 0
    ax_changed: int = 0
    visual_changed_tiles: int | None = None


def _element_key(el: AXElement) -> str:
    if el.id:
        return el.id
    return f"{el.role}:{el.title or ''}:{int(el.frame.x)}:{int(el.frame.y)}"


def _element_sig(el: AXElement) -> tuple[object, ...]:
    return (
        el.role,
        el.title,
        el.value,
        el.description,
        el.enabled,
        el.focused,
        round(el.frame.x, 1),
        round(el.frame.y, 1),
        round(el.frame.width, 1),
        round(el.frame.height, 1),
    )


def diff_ax_snapshots(before: AXSnapshot, after: AXSnapshot) -> tuple[int, int, int]:
    """Return (added, removed, changed) counts between two AX snapshots."""
    b_map = {_element_key(el): _element_sig(el) for el in before.elements}
    a_map = {_element_key(el): _element_sig(el) for el in after.elements}

    b_keys = set(b_map)
    a_keys = set(a_map)
    added = len(a_keys - b_keys)
    removed = len(b_keys - a_keys)
    changed = sum(1 for k in (b_keys & a_keys) if b_map[k] != a_map[k])
    return added, removed, changed


class OutcomeVerifier:
    """Checks whether a dispatched action produced an observable UI/AX state change."""

    def verify(
        self,
        action: Action,
        before: AXSnapshot,
        after: AXSnapshot,
        *,
        after_frame: FrameCapture | None = None,
    ) -> VerificationResult:
        if isinstance(action, (CircleAction, WaitAction, DoneAction)):
            return VerificationResult(
                outcome="not_applicable",
                evidence=f"{action.type} is non-mutating",
            )

        added, removed, changed = diff_ax_snapshots(before, after)
        visual_tiles = after_frame.changed_tiles if after_frame is not None else None

        # App or window switch is a strong observable transition
        if (
            before.app_name != after.app_name
            or before.window_title != after.window_title
        ):
            return VerificationResult(
                outcome="verified",
                evidence=(
                    f"window changed: {before.app_name!r}/{before.window_title!r} -> "
                    f"{after.app_name!r}/{after.window_title!r}"
                ),
                ax_added=added,
                ax_removed=removed,
                ax_changed=changed,
                visual_changed_tiles=visual_tiles,
            )

        # For type_text, verify the typed text appears in some focused/updated AX value
        if isinstance(action, TypeTextAction):
            needle = action.text.strip()
            if needle:
                for el in after.elements:
                    if el.value and needle in el.value:
                        return VerificationResult(
                            outcome="verified",
                            evidence=f"typed text observed in {el.role} ({el.label_text!r})",
                            ax_added=added,
                            ax_removed=removed,
                            ax_changed=changed,
                            visual_changed_tiles=visual_tiles,
                        )
            if added or removed or changed:
                return VerificationResult(
                    outcome="uncertain",
                    evidence=f"AX changed (+{added}/-{removed}/~{changed}) but typed string not directly readable",
                    ax_added=added,
                    ax_removed=removed,
                    ax_changed=changed,
                    visual_changed_tiles=visual_tiles,
                )

        # For pointer actions, check target element state transition first
        pt: Point | None = action_point(action)
        if pt is not None and isinstance(
            action, (ClickAction, DoubleClickAction, ScrollAction)
        ):
            before_el = before.element_at(pt)
            after_el = after.element_at(pt)
            if before_el is not None and after_el is None:
                return VerificationResult(
                    outcome="verified",
                    evidence=f"target {before_el.role} ({before_el.label_text!r}) dismissed/replaced",
                    ax_added=added,
                    ax_removed=removed,
                    ax_changed=changed,
                    visual_changed_tiles=visual_tiles,
                )
            if (
                before_el is not None
                and after_el is not None
                and _element_sig(before_el) != _element_sig(after_el)
            ):
                return VerificationResult(
                    outcome="verified",
                    evidence=f"target {before_el.role} ({before_el.label_text!r}) state updated",
                    ax_added=added,
                    ax_removed=removed,
                    ax_changed=changed,
                    visual_changed_tiles=visual_tiles,
                )

        # General AX tree change (e.g., menu opened, dialog spawned, hotkey triggered)
        if added or removed or changed:
            return VerificationResult(
                outcome="verified" if isinstance(action, HotkeyAction) else "uncertain",
                evidence=f"AX tree delta (+{added}/-{removed}/~{changed})",
                ax_added=added,
                ax_removed=removed,
                ax_changed=changed,
                visual_changed_tiles=visual_tiles,
            )

        # Visual fallback when AX tree is static (e.g., canvas / custom-rendered UI)
        if visual_tiles is not None and visual_tiles > 0:
            return VerificationResult(
                outcome="uncertain",
                evidence=f"AX static, but {visual_tiles} visual tiles changed",
                visual_changed_tiles=visual_tiles,
            )

        return VerificationResult(
            outcome="unchanged",
            evidence="no AX or visual state change observed after dispatch",
            visual_changed_tiles=visual_tiles,
        )
