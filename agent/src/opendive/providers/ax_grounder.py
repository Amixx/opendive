"""System 1 ultra-fast (<1ms) local macOS Accessibility (AX) tree grounder."""

from __future__ import annotations

import re
import time
from collections.abc import Iterable

from opendive.providers.base import GrounderProvider, GroundingResult, PlanResult
from opendive.schema import (
    Action,
    AXElement,
    AXSnapshot,
    CircleAction,
    ClickAction,
    DoubleClickAction,
    FrameCapture,
    HotkeyAction,
    TypeTextAction,
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")

_FILLER_TOKENS = frozenset(
    {
        "the",
        "a",
        "an",
        "on",
        "in",
        "at",
        "to",
        "of",
        "for",
        "my",
        "this",
        "that",
        "please",
    }
)

_ROLE_HINTS: dict[str, frozenset[str]] = {
    "button": frozenset({"AXButton", "AXPopUpButton", "AXMenuButton", "AXRadioButton"}),
    "btn": frozenset({"AXButton", "AXPopUpButton", "AXMenuButton"}),
    "link": frozenset({"AXLink"}),
    "tab": frozenset({"AXTab", "AXRadioButton"}),
    "menu": frozenset({"AXMenuItem", "AXMenuBarItem", "AXMenuButton", "AXPopUpButton"}),
    "field": frozenset({"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}),
    "input": frozenset({"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}),
    "search": frozenset({"AXSearchField", "AXTextField", "AXButton"}),
    "checkbox": frozenset({"AXCheckBox"}),
    "toggle": frozenset({"AXCheckBox", "AXSwitch"}),
    "switch": frozenset({"AXSwitch", "AXCheckBox"}),
    "slider": frozenset({"AXSlider"}),
    "icon": frozenset({"AXButton", "AXImage", "AXMenuBarItem"}),
}

_INTERACTIVE_ROLES = frozenset(
    {
        "AXButton",
        "AXMenuItem",
        "AXMenuBarItem",
        "AXPopUpButton",
        "AXMenuButton",
        "AXTextField",
        "AXTextArea",
        "AXSearchField",
        "AXLink",
        "AXTab",
        "AXCheckBox",
        "AXRadioButton",
        "AXSwitch",
        "AXRow",
        "AXCell",
        "AXComboBox",
    }
)

_LEADING_VERB_RE = re.compile(
    r"^(?:please\s+)?"
    r"(?P<verb>double[\s-]+click|right[\s-]+click|click|tap|press|select|open|circle|highlight|point\s+to|focus)"
    r"(?:\s+on)?\s+(?P<target>.+)$",
    re.IGNORECASE,
)

_TYPE_CMD_RE = re.compile(
    r"^(?:please\s+)?type\s+[\"']?(?P<text>.+?)[\"']?(?P<submit>\s+and\s+(?:press\s+)?(?:enter|return|submit))?$",
    re.IGNORECASE,
)

_HOTKEY_CMD_RE = re.compile(
    r"^(?:please\s+)?(?:press|hit|hotkey)\s+(?P<keys>(?:(?:cmd|command|ctrl|control|alt|opt|option|shift)\+)+[a-z0-9]+)$",
    re.IGNORECASE,
)

_TRAILING_ROLE_RE = re.compile(
    r"\s+(?:button|btn|icon|link|tab|menu\s+item|menu|field|input|checkbox|toggle|switch)$",
    re.IGNORECASE,
)


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _normalize_query(raw: str) -> tuple[str, list[str], set[str]]:
    """Return (cleaned_phrase, meaningful_tokens, expected_roles)."""
    cleaned = raw.strip().strip("\"'")
    expected_roles: set[str] = set()

    # Check if query ends with a role hint like "Save button"
    tokens_all = _tokenize(cleaned)
    for tok in tokens_all:
        if tok in _ROLE_HINTS:
            expected_roles.update(_ROLE_HINTS[tok])

    # Strip trailing generic role word for exact/substring matching against title
    stripped_role = _TRAILING_ROLE_RE.sub("", cleaned).strip()
    phrase = (stripped_role or cleaned).lower()
    # Strip leading articles
    phrase = re.sub(r"^(?:the|a|an)\s+", "", phrase)

    meaningful = [t for t in _tokenize(phrase) if t not in _FILLER_TOKENS]
    if not meaningful:
        meaningful = tokens_all
    return phrase, meaningful, expected_roles


def _score_field(
    query_phrase: str, query_tokens: list[str], field_value: str | None
) -> float:
    if not field_value:
        return 0.0
    text = field_value.strip().lower()
    if not text:
        return 0.0

    # Exact match
    if text == query_phrase:
        return 1.0

    # Prefix match
    if text.startswith(query_phrase) and len(query_phrase) >= 2:
        ratio = len(query_phrase) / len(text)
        return 0.86 + 0.10 * ratio

    # Substring match (either direction)
    if query_phrase in text and len(query_phrase) >= 2:
        ratio = len(query_phrase) / len(text)
        return 0.78 + 0.12 * ratio
    if text in query_phrase and len(text) >= 3:
        ratio = len(text) / len(query_phrase)
        return 0.70 + 0.14 * ratio

    # Token overlap (recall-weighted F1)
    field_tokens = _tokenize(text)
    if not field_tokens or not query_tokens:
        return 0.0
    q_set = set(query_tokens)
    f_set = set(field_tokens)
    overlap = len(q_set & f_set)
    if overlap == 0:
        # Check prefix overlap on tokens (e.g. "sett" -> "settings")
        prefix_hits = sum(
            1 for qt in q_set if len(qt) >= 3 and any(ft.startswith(qt) for ft in f_set)
        )
        if prefix_hits == 0:
            return 0.0
        return 0.45 * (prefix_hits / len(q_set))

    recall = overlap / len(q_set)
    precision = overlap / len(f_set)
    # Weight recall higher so "Save" matches "Save Changes" strongly
    f_score = (1.5 * recall * precision) / (0.5 * precision + recall)
    return 0.72 * f_score


class AXGrounder(GrounderProvider):
    """System 1 local AX-tree grounder targeting sub-millisecond latency."""

    name = "ax_grounder"
    grounding_source = "ax"

    def score_element(
        self,
        element: AXElement,
        query_phrase: str,
        query_tokens: list[str],
        expected_roles: Iterable[str],
    ) -> float:
        if not element.enabled or element.frame.area <= 0:
            return 0.0

        title_score = _score_field(query_phrase, query_tokens, element.title)
        desc_score = (
            _score_field(query_phrase, query_tokens, element.description) * 0.96
        )
        val_score = _score_field(query_phrase, query_tokens, element.value) * 0.88

        # Also check role name directly if user queried something like "search field"
        role_text = element.role.removeprefix("AX").lower()
        role_match = _score_field(query_phrase, query_tokens, role_text) * 0.65

        base = max(title_score, desc_score, val_score, role_match)
        if base <= 0.0:
            return 0.0

        bonus = 0.0
        if expected_roles and element.role in expected_roles:
            bonus += 0.08
        elif element.role in _INTERACTIVE_ROLES:
            bonus += 0.03

        if element.focused:
            bonus += 0.01

        return min(1.0, base + bonus)

    def ground_sync(
        self,
        target: str,
        snapshot: AXSnapshot | None,
    ) -> GroundingResult | None:
        t0 = time.perf_counter()
        if snapshot is None or not snapshot.elements or not target.strip():
            return None

        query_phrase, query_tokens, expected_roles = _normalize_query(target)
        if not query_phrase:
            return None

        best_el: AXElement | None = None
        best_score = 0.0

        for el in snapshot.elements:
            score = self.score_element(el, query_phrase, query_tokens, expected_roles)
            if score > best_score:
                best_score = score
                best_el = el
            elif score == best_score and best_el is not None and score > 0:
                # Prefer smaller (more specific) element on exact ties
                if el.frame.area < best_el.frame.area:
                    best_el = el

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if best_el is None or best_score <= 0.0:
            return None

        return GroundingResult(
            point=best_el.frame.center,
            confidence=round(best_score, 4),
            element=best_el,
            provider=self.name,
            grounding_source="ax",
            latency_ms=elapsed_ms,
        )

    async def ground(
        self,
        target: str,
        snapshot: AXSnapshot | None = None,
        frame: FrameCapture | None = None,
    ) -> GroundingResult | None:
        return self.ground_sync(target, snapshot)

    def plan_direct_action(
        self,
        instruction: str,
        snapshot: AXSnapshot | None,
        min_confidence: float = 0.65,
    ) -> PlanResult | None:
        """Attempt to resolve a direct single-step UI command purely in System 1."""
        t0 = time.perf_counter()
        text = instruction.strip()
        if not text:
            return None

        # Multi-step conjunctions ("and then", "after that") should escalate to System 2
        if re.search(r"\b(?:and\s+then|then|after\s+that)\b", text, re.IGNORECASE):
            return None

        # 1. Direct hotkey command: "press cmd+k"
        hotkey_m = _HOTKEY_CMD_RE.match(text)
        if hotkey_m:
            keys = [
                k.strip().lower()
                for k in hotkey_m.group("keys").split("+")
                if k.strip()
            ]
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return PlanResult(
                action=HotkeyAction(keys=keys, reason=f"Direct hotkey: {text}"),
                confidence=0.95,
                provider=self.name,
                grounding_source="ax",
                latency_ms=elapsed_ms,
            )

        # 0. Reject negated, prohibitive, or stop/control utterances — never ground them as actions
        if re.match(
            r"^\s*(?:do\s+not|don['’]?t|never|stop|cancel|wait|hold\s+on|abort|no\b)",
            text,
            re.IGNORECASE,
        ):
            return None

        # 2. Direct type command: "type hello world"
        type_m = _TYPE_CMD_RE.match(text)
        if type_m:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return PlanResult(
                action=TypeTextAction(
                    text=type_m.group("text"),
                    submit=bool(type_m.group("submit")),
                    reason=f"Direct type: {text}",
                ),
                confidence=0.92,
                provider=self.name,
                grounding_source="ax",
                latency_ms=elapsed_ms,
            )

        # 3. Direct spatial verb command: "click Settings", "double click Report.pdf", "circle Save"
        verb_m = _LEADING_VERB_RE.match(text)
        if verb_m:
            verb = verb_m.group("verb").lower().replace("-", " ")
            target = verb_m.group("target").strip()
        else:
            verb = "click"
            target = text

        res = self.ground_sync(target, snapshot)
        if res is None or res.confidence < min_confidence:
            return None

        label = res.element.label_text if res.element else target
        action: Action
        if verb == "double click":
            action = DoubleClickAction(
                x=res.point.x,
                y=res.point.y,
                target_label=label,
                reason=f"AX matched {label!r} ({res.confidence:.2f})",
            )
        elif verb == "right click":
            action = ClickAction(
                x=res.point.x,
                y=res.point.y,
                button="right",
                target_label=label,
                reason=f"AX matched {label!r} ({res.confidence:.2f})",
            )
        elif verb in {"circle", "highlight", "point to"}:
            action = CircleAction(
                x=res.point.x,
                y=res.point.y,
                label=label,
                reason=f"AX matched {label!r} ({res.confidence:.2f})",
            )
        else:
            action = ClickAction(
                x=res.point.x,
                y=res.point.y,
                target_label=label,
                reason=f"AX matched {label!r} ({res.confidence:.2f})",
            )

        return PlanResult(
            action=action,
            confidence=res.confidence,
            provider=self.name,
            grounding_source="ax",
            latency_ms=res.latency_ms,
        )
