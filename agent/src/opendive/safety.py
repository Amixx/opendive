"""Fast (<1ms) local safety policy gate for classifying GUI actions before execution."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from opendive.schema import (
    Action,
    AXSnapshot,
    ClickAction,
    DoubleClickAction,
    HotkeyAction,
    Point,
    SafetyVerdict,
    TypeTextAction,
)

DEFAULT_DESTRUCTIVE_KEYWORDS: tuple[str, ...] = (
    "delete",
    "remove",
    "trash",
    "format",
    "drop",
    "erase",
    "destroy",
    "purge",
    "uninstall",
    "empty trash",
    "wipe",
    "revoke",
    "terminate",
)

DEFAULT_EXTERNAL_SEND_KEYWORDS: tuple[str, ...] = (
    "send",
    "post",
    "publish",
    "submit",
    "pay",
    "purchase",
    "checkout",
    "buy now",
    "place order",
    "confirm order",
    "transfer",
    "wire",
    "tweet",
    "reply",
    "share publicly",
)

DEFAULT_DANGEROUS_HOTKEYS: frozenset[frozenset[str]] = frozenset(
    {
        frozenset({"cmd", "backspace"}),
        frozenset({"cmd", "delete"}),
        frozenset({"cmd", "shift", "backspace"}),
        frozenset({"cmd", "shift", "delete"}),
        frozenset({"cmd", "q"}),
        frozenset({"cmd", "option", "esc"}),
        frozenset({"ctrl", "alt", "delete"}),
    }
)

DEFAULT_TERMINAL_APPS: frozenset[str] = frozenset(
    {
        "terminal",
        "iterm",
        "iterm2",
        "warp",
        "ghostty",
        "alacritty",
        "kitty",
        "wezterm",
        "hyper",
    }
)

DEFAULT_BLOCKED_COMMAND_PATTERNS: tuple[str, ...] = (
    r"\brm\s+-[a-z]*r[a-z]*f[a-z]*\s+(?:/|~|\$HOME|\*)",
    r"\brm\s+-[a-z]*f[a-z]*r[a-z]*\s+(?:/|~|\$HOME|\*)",
    r"\bsudo\s+rm\s+-rf\b",
    r"\bmkfs(?:\.[a-z0-9]+)?\b",
    r"\bdd\s+if=",
    r":\(\)\s*\{\s*:\|:\s*&\s*\}\s*;\s*:",
    r"\bchmod\s+-R\s+777\s+/",
)

_KEY_ALIASES: dict[str, str] = {
    "command": "cmd",
    "super": "cmd",
    "meta": "cmd",
    "control": "ctrl",
    "opt": "option",
    "alt": "option",
    "escape": "esc",
    "del": "delete",
    "enter": "return",
}


def _normalize_key(key: str) -> str:
    k = key.strip().lower()
    return _KEY_ALIASES.get(k, k)


def _compile_word_pattern(words: tuple[str, ...]) -> re.Pattern[str]:
    escaped = [re.escape(w) for w in words if w.strip()]
    if not escaped:
        return re.compile(r"(?!x)x")
    return re.compile(r"\b(?:" + "|".join(escaped) + r")\b", re.IGNORECASE)


@dataclass
class SafetyPolicy:
    """Configurable local safety policy."""

    destructive_keywords: tuple[str, ...] = DEFAULT_DESTRUCTIVE_KEYWORDS
    external_send_keywords: tuple[str, ...] = DEFAULT_EXTERNAL_SEND_KEYWORDS
    dangerous_hotkeys: frozenset[frozenset[str]] = DEFAULT_DANGEROUS_HOTKEYS
    blocked_hotkeys: frozenset[frozenset[str]] = field(default_factory=frozenset)
    terminal_apps: frozenset[str] = DEFAULT_TERMINAL_APPS
    blocked_command_patterns: tuple[str, ...] = DEFAULT_BLOCKED_COMMAND_PATTERNS
    confirm_terminal_execution: bool = True


class SafetyGate:
    """Sub-millisecond local rule evaluator classifying Actions into allow / confirm / block."""

    def __init__(self, policy: SafetyPolicy | None = None) -> None:
        self.policy = policy or SafetyPolicy()
        self._destructive_re = _compile_word_pattern(self.policy.destructive_keywords)
        self._external_re = _compile_word_pattern(self.policy.external_send_keywords)
        self._blocked_cmd_res = tuple(
            re.compile(pat, re.IGNORECASE)
            for pat in self.policy.blocked_command_patterns
        )
        self._dangerous_hotkeys = frozenset(
            frozenset(_normalize_key(k) for k in combo)
            for combo in self.policy.dangerous_hotkeys
        )
        self._blocked_hotkeys = frozenset(
            frozenset(_normalize_key(k) for k in combo)
            for combo in self.policy.blocked_hotkeys
        )

    def _is_terminal_app(self, snapshot: AXSnapshot | None) -> bool:
        if snapshot is None:
            return False
        app = (snapshot.app_name or "").strip().lower()
        bundle = (snapshot.bundle_id or "").strip().lower()
        if app in self.policy.terminal_apps:
            return True
        return any(term in bundle for term in self.policy.terminal_apps)

    def _collect_click_labels(
        self,
        action: ClickAction | DoubleClickAction,
        snapshot: AXSnapshot | None,
    ) -> list[str]:
        labels: list[str] = []
        if action.target_label:
            labels.append(action.target_label)
        if snapshot is not None:
            el = snapshot.element_at(Point(x=action.x, y=action.y))
            if el is not None:
                for field_val in (el.title, el.description, el.value):
                    if field_val and field_val.strip():
                        labels.append(field_val.strip())
        return labels

    def evaluate(
        self,
        action: Action,
        snapshot: AXSnapshot | None = None,
    ) -> SafetyVerdict:
        # 1. Click / DoubleClick checks
        if isinstance(action, (ClickAction, DoubleClickAction)):
            labels = self._collect_click_labels(action, snapshot)
            combined = " | ".join(labels)
            if combined:
                m_dest = self._destructive_re.search(combined)
                if m_dest:
                    return SafetyVerdict(
                        decision="confirm",
                        reason=f"Destructive click target matched '{m_dest.group(0)}' ({combined})",
                        rule="destructive_click",
                    )
                m_ext = self._external_re.search(combined)
                if m_ext:
                    return SafetyVerdict(
                        decision="confirm",
                        reason=f"External/irreversible action target matched '{m_ext.group(0)}' ({combined})",
                        rule="external_send_click",
                    )
            return SafetyVerdict(decision="allow", reason="Benign click action")

        # 2. Hotkey checks
        if isinstance(action, HotkeyAction):
            normalized = frozenset(_normalize_key(k) for k in action.keys)
            combo_str = "+".join(action.keys)
            if normalized in self._blocked_hotkeys:
                return SafetyVerdict(
                    decision="block",
                    reason=f"Blocked hotkey combination: {combo_str}",
                    rule="blocked_hotkey",
                )
            if normalized in self._dangerous_hotkeys:
                return SafetyVerdict(
                    decision="confirm",
                    reason=f"Dangerous hotkey combination: {combo_str}",
                    rule="dangerous_hotkey",
                )
            if (
                self.policy.confirm_terminal_execution
                and self._is_terminal_app(snapshot)
                and normalized == frozenset({"return"})
            ):
                return SafetyVerdict(
                    decision="confirm",
                    reason=f"Pressing Return in terminal app ({snapshot.app_name if snapshot else 'terminal'})",
                    rule="terminal_execution",
                )
            return SafetyVerdict(decision="allow", reason="Benign hotkey")

        # 3. TypeText checks (catastrophic commands + terminal execution)
        if isinstance(action, TypeTextAction):
            for pat in self._blocked_cmd_res:
                if pat.search(action.text):
                    return SafetyVerdict(
                        decision="block",
                        reason=f"Blocked catastrophic shell command pattern in typed text: {action.text!r}",
                        rule="catastrophic_command",
                    )
            if self.policy.confirm_terminal_execution and self._is_terminal_app(
                snapshot
            ):
                if action.submit or "\n" in action.text or "\r" in action.text:
                    return SafetyVerdict(
                        decision="confirm",
                        reason=f"Executing command in terminal ({snapshot.app_name if snapshot else 'terminal'}): {action.text.strip()!r}",
                        rule="terminal_execution",
                    )
            return SafetyVerdict(decision="allow", reason="Benign text entry")

        # 4. Scroll, Circle, Wait, Done are non-destructive
        return SafetyVerdict(
            decision="allow", reason=f"Non-destructive action: {action.type}"
        )
