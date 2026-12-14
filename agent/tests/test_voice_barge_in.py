"""Tests for VoiceSession AX context biasing and two-stage voice barge-in."""

from __future__ import annotations

import pytest

from opendive.host_client import MockHostClient
from opendive.loop import AgentLoop, LoopConfig
from opendive.schema import AXElement, AXSnapshot, Rect
from opendive.voice import VoiceSession, extract_ax_context_strings


def _sample_snapshot() -> AXSnapshot:
    return AXSnapshot(
        app_name="Figma",
        window_title="Landing Page",
        screen_width=1440.0,
        screen_height=900.0,
        elements=[
            AXElement(
                id="btn_export",
                role="AXButton",
                title="Export",
                frame=Rect(x=1200, y=40, width=80, height=30),
            ),
            AXElement(
                id="btn_share",
                role="AXButton",
                title="Share",
                frame=Rect(x=1100, y=40, width=70, height=30),
            ),
        ],
    )


def test_extract_ax_context_strings_deduplicates() -> None:
    snap = _sample_snapshot()
    labels = extract_ax_context_strings(snap)
    assert labels == ["Figma", "Landing Page", "Export", "Share"]


@pytest.mark.asyncio
async def test_two_stage_barge_in_soft_pause_then_abort() -> None:
    host = MockHostClient(snapshot=_sample_snapshot())
    host.barge_in_sequence = ["soft_paused", "aborted"]

    loop = AgentLoop(
        host,
        config=LoopConfig(
            mode="ax",
            check_voice_barge_in=True,
            barge_in_poll_interval_s=0.001,
            barge_in_soft_pause_timeout_s=0.05,
        ),
    )
    res = await loop.run("click Export")
    assert res.completed is False
    assert res.aborted_reason == "voice_barge_in:aborted"
    assert res.actions_executed == []
    assert any(m == "overlay_clear" for m, _ in host.calls)


@pytest.mark.asyncio
async def test_two_stage_barge_in_soft_pause_then_resume() -> None:
    host = MockHostClient(snapshot=_sample_snapshot())
    host.barge_in_sequence = ["soft_paused", "none"]

    loop = AgentLoop(
        host,
        config=LoopConfig(
            mode="ax",
            check_voice_barge_in=True,
            barge_in_poll_interval_s=0.001,
            barge_in_soft_pause_timeout_s=0.05,
        ),
    )
    res = await loop.run("click Export")
    assert res.completed is True
    assert len(res.actions_executed) == 1
    assert any(m == "click" for m, _ in host.calls)


@pytest.mark.asyncio
async def test_voice_session_syncs_ax_context_and_dispatches_utterance() -> None:
    host = MockHostClient(snapshot=_sample_snapshot())
    loop = AgentLoop(host, config=LoopConfig(mode="ax", check_voice_barge_in=True))
    dispatched: list[str] = []
    session = VoiceSession(
        host,
        loop,
        on_utterance=lambda text: dispatched.append(text),
    )

    labels = await session.sync_ax_context()
    assert "Export" in labels
    assert host.context_strings == labels

    # No utterance yet
    assert await session.poll_once() is None

    # Simulate finalized spoken command
    host.final_transcript = "click Export"
    host.final_utterance_id = 1
    host.last_transcript_ms = 1000.0
    result = await session.poll_once()
    assert result is not None
    assert result.completed is True
    assert dispatched == ["click Export"]

    # Same utterance ID does not re-fire even if partial "stop" bumps lastTranscriptMs and aborts
    host.partial_transcript = "stop"
    host.last_transcript_ms = 2000.0
    host.barge_in_state = "aborted"
    assert await session.poll_once() is None
    assert len([c for c in host.calls if c[0] == "click"]) == 1
    assert host.barge_in_state == "aborted"


@pytest.mark.asyncio
async def test_host_rejection_stops_loop_and_does_not_record_executed() -> None:
    host = MockHostClient(snapshot=_sample_snapshot())
    host.reject_actions_reason = "barge_in_aborted"
    loop = AgentLoop(host, config=LoopConfig(mode="ax"))
    res = await loop.run("click Export")
    assert res.completed is False
    assert res.aborted_reason == "host_rejected:barge_in_aborted"
    assert res.actions_executed == []


@pytest.mark.asyncio
async def test_negated_utterance_never_executes_click() -> None:
    host = MockHostClient(snapshot=_sample_snapshot())
    loop = AgentLoop(host, config=LoopConfig(mode="ax"))
    res = await loop.run("do not click Export")
    assert res.completed is False
    assert res.actions_executed == []
    assert not any(m == "click" for m, _ in host.calls)
