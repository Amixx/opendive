"""Live voice session driver connecting `opendive-host` VoiceEngine to `AgentLoop`."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from opendive.host_client import HostClient
from opendive.loop import AgentLoop, LoopResult
from opendive.schema import AXSnapshot


def extract_ax_context_strings(snapshot: AXSnapshot, limit: int = 120) -> list[str]:
    """Extract deduplicated human-readable UI labels from an AX snapshot for speech biasing."""
    seen: set[str] = set()
    labels: list[str] = []
    for candidate in (snapshot.app_name, snapshot.window_title):
        text = candidate.strip()
        if text and text.lower() not in seen:
            seen.add(text.lower())
            labels.append(text)

    for el in snapshot.elements:
        label = el.label_text
        if not label or len(label) > 64:
            continue
        key = label.lower()
        if key not in seen:
            seen.add(key)
            labels.append(label)
            if len(labels) >= limit:
                break
    return labels


@dataclass(slots=True)
class VoiceSessionConfig:
    poll_interval_s: float = 0.06
    context_refresh_s: float = 2.0
    min_utterance_chars: int = 2


class VoiceSession:
    """Streams on-device voice transcripts from `opendive-host` into `AgentLoop`."""

    def __init__(
        self,
        host: HostClient,
        loop: AgentLoop,
        config: VoiceSessionConfig | None = None,
        on_partial: Callable[[str], None] | None = None,
        on_utterance: Callable[[str], None] | None = None,
        on_result: Callable[[str, LoopResult], None] | None = None,
    ) -> None:
        self.host = host
        self.loop = loop
        self.config = config or VoiceSessionConfig()
        self.on_partial = on_partial
        self.on_utterance = on_utterance
        self.on_result = on_result
        self._last_final_id: int = 0
        self._last_partial: str = ""
        self._last_context_app: str = ""

    async def sync_ax_context(self) -> list[str]:
        """Push the frontmost app's AX labels to `VoiceEngine` contextualStrings."""
        snapshot = await self.host.ax_snapshot()
        labels = extract_ax_context_strings(snapshot)
        if labels and (
            snapshot.app_name != self._last_context_app or not self._last_context_app
        ):
            self._last_context_app = snapshot.app_name
            await self.host.voice_set_context(labels)
        return labels

    async def poll_once(self) -> LoopResult | None:
        """Poll `voice_status` once and execute a newly finalized utterance if present.

        Only a strictly newer `finalUtteranceId` authorizes new work; partials,
        timestamp bumps, and active `aborted` barge-in states never replay an old final.
        """
        status = await self.host.voice_status()
        barge_in_state = str(status.get("bargeInState") or "none")
        partial = str(status.get("partialTranscript") or "").strip()
        if partial and partial != self._last_partial:
            self._last_partial = partial
            if self.on_partial is not None:
                self.on_partial(partial)

        if barge_in_state == "aborted":
            return None

        utterance_id = int(status.get("finalUtteranceId") or 0)
        final_text = str(status.get("finalTranscript") or "").strip()
        if (
            utterance_id <= self._last_final_id
            or len(final_text) < self.config.min_utterance_chars
        ):
            return None

        self._last_final_id = utterance_id
        self._last_partial = ""

        if self.on_utterance is not None:
            self.on_utterance(final_text)

        await self.host.voice_clear_barge_in()
        result = await self.loop.run(final_text)
        if self.on_result is not None:
            self.on_result(final_text, result)
        return result

    async def run_forever(self, stop_event: asyncio.Event | None = None) -> None:
        """Start host voice capture and continuously process spoken commands."""
        await self.host.voice_start()
        try:
            await self.sync_ax_context()
            elapsed = 0.0
            while stop_event is None or not stop_event.is_set():
                await self.poll_once()
                await asyncio.sleep(self.config.poll_interval_s)
                elapsed += self.config.poll_interval_s
                if elapsed >= self.config.context_refresh_s:
                    await self.sync_ax_context()
                    elapsed = 0.0
        finally:
            await self.host.voice_stop()
