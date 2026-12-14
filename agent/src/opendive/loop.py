"""Hybrid System 1 (AX) + System 2 (Local/Remote VLM) agent orchestrator loop."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal

from opendive.host_client import HostClient
from opendive.providers.ax_grounder import AXGrounder
from opendive.providers.base import PlannerProvider, PlanResult
from opendive.safety import SafetyGate
from opendive.schema import (
    Action,
    AXSnapshot,
    CircleAction,
    ClickAction,
    DoneAction,
    DoubleClickAction,
    FrameCapture,
    HotkeyAction,
    SafetyVerdict,
    ScrollAction,
    StepTelemetry,
    TypeTextAction,
    WaitAction,
    action_point,
)
from opendive.verifier import OutcomeVerifier

AgentMode = Literal["ax", "local", "remote", "hybrid", "auto"]
ConfirmCallback = Callable[[Action, SafetyVerdict], bool | Awaitable[bool]]
TelemetryCallback = Callable[[StepTelemetry, Action], None]


@dataclass
class LoopConfig:
    """Configuration for `AgentLoop`."""

    mode: AgentMode = "hybrid"
    max_steps: int = 8
    ax_confidence_threshold: float = 0.65
    dry_run: bool = False
    highlight_color: str = "#22d3ee"
    warning_color: str = "#f59e0b"
    block_color: str = "#ef4444"
    highlight_duration_ms: int = 1200
    check_voice_barge_in: bool = False
    barge_in_soft_pause_timeout_s: float = 0.35
    barge_in_poll_interval_s: float = 0.04
    verify_actions: bool = True


@dataclass
class LoopResult:
    """Outcome of running an instruction through `AgentLoop`."""

    completed: bool
    aborted_reason: str | None = None
    steps: list[StepTelemetry] = field(default_factory=list)
    actions_executed: list[Action] = field(default_factory=list)
    final_summary: str | None = None


class AgentLoop:
    """Hybrid System 1 + System 2 macOS GUI agent loop with physical-mouse override & safety gate."""

    def __init__(
        self,
        host_client: HostClient,
        *,
        ax_grounder: AXGrounder | None = None,
        local_vlm: PlannerProvider | None = None,
        remote_vlm: PlannerProvider | None = None,
        safety_gate: SafetyGate | None = None,
        verifier: OutcomeVerifier | None = None,
        config: LoopConfig | None = None,
        confirm_callback: ConfirmCallback | None = None,
        on_step: TelemetryCallback | None = None,
    ) -> None:
        self.host = host_client
        self.ax_grounder = ax_grounder or AXGrounder()
        self.local_vlm = local_vlm
        self.remote_vlm = remote_vlm
        self.safety_gate = safety_gate or SafetyGate()
        self.verifier = verifier or OutcomeVerifier()
        self.config = config or LoopConfig()
        self.confirm_callback = confirm_callback
        self.on_step = on_step

    async def _override_snapshot(self) -> tuple[bool, str | None, int | None]:
        status = await self.host.override_status()
        overridden = bool(status.get("overridden", False))
        reason = status.get("reason")
        gen_raw = status.get("cancelGeneration")
        gen = int(gen_raw) if isinstance(gen_raw, int) else None
        return overridden, str(reason) if reason else None, gen

    async def _check_voice_barge_in(self) -> str | None:
        """Honor two-stage voice barge-in: soft-pause on VAD onset, abort on stop keyword."""
        if not self.config.check_voice_barge_in:
            return None
        waited = 0.0
        while True:
            status = await self.host.voice_status()
            state = str(status.get("bargeInState") or "none")
            if state == "aborted":
                return "voice_barge_in:aborted"
            if state != "soft_paused":
                return None
            if waited >= self.config.barge_in_soft_pause_timeout_s:
                return "voice_barge_in:soft_pause_timeout"
            await asyncio.sleep(self.config.barge_in_poll_interval_s)
            waited += self.config.barge_in_poll_interval_s

    async def _ask_confirmation(self, action: Action, verdict: SafetyVerdict) -> bool:
        if self.confirm_callback is None:
            return False
        res = self.confirm_callback(action, verdict)
        if inspect.isawaitable(res):
            return bool(await res)
        return bool(res)

    async def _plan_next(
        self,
        instruction: str,
        snapshot: AXSnapshot,
        history: list[Action],
    ) -> tuple[PlanResult | None, bool, str | None]:
        """Return (plan_result, is_single_step_ax, abort_reason)."""
        mode = self.config.mode

        # 1. System 1 AX-first path for unambiguous direct UI commands
        if mode in ("ax", "hybrid", "auto"):
            ax_plan = self.ax_grounder.plan_direct_action(
                instruction,
                snapshot,
                min_confidence=self.config.ax_confidence_threshold,
            )
            if ax_plan is not None:
                return ax_plan, True, None
            if mode == "ax":
                return None, False, "ax_low_confidence"

        # 2. System 2 VLM escalation — capture frame
        frame: FrameCapture = await self.host.capture_frame()

        if mode == "local":
            if self.local_vlm is None:
                return None, False, "no_local_vlm_configured"
            plan = await self.local_vlm.plan_step(instruction, snapshot, frame, history)
            return plan, False, None

        if mode == "remote":
            if self.remote_vlm is None:
                return None, False, "no_remote_vlm_configured"
            plan = await self.remote_vlm.plan_step(
                instruction, snapshot, frame, history
            )
            return plan, False, None

        # hybrid / auto: try local VLM first, then escalate to remote VLM
        if self.local_vlm is not None:
            try:
                plan = await self.local_vlm.plan_step(
                    instruction, snapshot, frame, history
                )
                if (
                    plan.confidence >= self.config.ax_confidence_threshold
                    or self.remote_vlm is None
                ):
                    return plan, False, None
            except Exception:
                if self.remote_vlm is None:
                    raise

        if self.remote_vlm is not None:
            plan = await self.remote_vlm.plan_step(
                instruction, snapshot, frame, history
            )
            return plan, False, None

        return None, False, "no_vlm_configured"

    async def _draw_overlay_for_action(
        self,
        action: Action,
        snapshot: AXSnapshot,
        color: str,
        label_override: str | None = None,
    ) -> None:
        pt = action_point(action)
        if pt is None:
            if label_override is None:
                return
            x = snapshot.screen_width / 2.0
            y = snapshot.screen_height / 2.0
            radius = 36.0
        else:
            x = pt.x
            y = pt.y
            radius = action.radius if isinstance(action, CircleAction) else 26.0

        label = label_override
        if label is None:
            if isinstance(action, CircleAction):
                label = action.label
            elif isinstance(action, (ClickAction, DoubleClickAction)):
                label = action.target_label

        await self.host.overlay_draw(
            shape="circle",
            x=x,
            y=y,
            radius=radius,
            color=color,
            label=label,
            duration_ms=self.config.highlight_duration_ms,
        )

    async def _execute_action(
        self,
        action: Action,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, object]:
        if isinstance(action, ClickAction):
            return await self.host.click(
                action.x,
                action.y,
                button=action.button,
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            )
        if isinstance(action, DoubleClickAction):
            return await self.host.double_click(
                action.x,
                action.y,
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            )
        if isinstance(action, TypeTextAction):
            res = await self.host.type_text(
                action.text,
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            )
            if res.get("ok") is False:
                return res
            if action.submit:
                return await self.host.hotkey(
                    ["return"],
                    command_id=command_id,
                    expected_cancel_generation=expected_cancel_generation,
                    expected_bundle_id=expected_bundle_id,
                )
            return res
        if isinstance(action, HotkeyAction):
            return await self.host.hotkey(
                action.keys,
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            )
        if isinstance(action, ScrollAction):
            return await self.host.scroll(
                action.x,
                action.y,
                dx=action.dx,
                dy=action.dy,
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            )
        if isinstance(action, CircleAction):
            # Circle overlay was already drawn; no input event needed
            return {"ok": True}
        if isinstance(action, WaitAction):
            await asyncio.sleep(action.seconds)
            return {"ok": True}
        return {"ok": True}

    async def run(self, instruction: str) -> LoopResult:
        steps: list[StepTelemetry] = []
        executed: list[Action] = []

        for step_idx in range(1, self.config.max_steps + 1):
            # 1. Physical mouse override check + capture cancelGeneration before every step
            overridden, reason, step_cancel_gen = await self._override_snapshot()
            if overridden:
                await self.host.overlay_clear()
                return LoopResult(
                    completed=False,
                    aborted_reason=f"human_override:{reason or 'physical_mouse_moved'}",
                    steps=steps,
                    actions_executed=executed,
                )

            # 2. Grab AX snapshot
            snapshot = await self.host.ax_snapshot()

            # 3. Plan next step (System 1 AX -> System 2 Local/Remote VLM)
            plan, is_single_step_ax, abort_reason = await self._plan_next(
                instruction, snapshot, executed
            )
            if plan is None:
                return LoopResult(
                    completed=False,
                    aborted_reason=abort_reason or "planning_failed",
                    steps=steps,
                    actions_executed=executed,
                )

            action = plan.action

            # 4. Safety gate evaluation
            verdict = self.safety_gate.evaluate(action, snapshot)
            telemetry = StepTelemetry(
                step=step_idx,
                provider=plan.provider,
                latency_ms=plan.latency_ms,
                input_tokens=plan.input_tokens,
                output_tokens=plan.output_tokens,
                grounding_source=plan.grounding_source,
                action_type=action.type,
                safety_decision=verdict.decision,
                confidence=plan.confidence,
            )
            steps.append(telemetry)
            if self.on_step is not None:
                self.on_step(telemetry, action)

            if verdict.decision == "block":
                await self._draw_overlay_for_action(
                    action,
                    snapshot,
                    color=self.config.block_color,
                    label_override=f"BLOCKED: {verdict.rule or verdict.reason}",
                )
                return LoopResult(
                    completed=False,
                    aborted_reason=f"safety_blocked:{verdict.reason}",
                    steps=steps,
                    actions_executed=executed,
                )

            if verdict.decision == "confirm":
                await self._draw_overlay_for_action(
                    action,
                    snapshot,
                    color=self.config.warning_color,
                    label_override=f"CONFIRM: {verdict.rule or 'sensitive action'}",
                )
                approved = await self._ask_confirmation(action, verdict)
                if not approved:
                    await self.host.overlay_clear()
                    return LoopResult(
                        completed=False,
                        aborted_reason=f"safety_denied:{verdict.reason}",
                        steps=steps,
                        actions_executed=executed,
                    )

            # 5. Handle DoneAction
            if isinstance(action, DoneAction):
                await self.host.overlay_clear()
                return LoopResult(
                    completed=True,
                    steps=steps,
                    actions_executed=executed,
                    final_summary=action.summary or action.reason or "Done",
                )

            # 6. Draw live highlight/circle overlay on target coordinates
            color = (
                action.color
                if isinstance(action, CircleAction)
                else self.config.highlight_color
            )
            await self._draw_overlay_for_action(action, snapshot, color=color)

            # 7. Final override + two-stage voice barge-in check immediately before execution
            overridden, reason, latest_cancel_gen = await self._override_snapshot()
            if overridden:
                await self.host.overlay_clear()
                return LoopResult(
                    completed=False,
                    aborted_reason=f"human_override:{reason or 'physical_mouse_moved'}",
                    steps=steps,
                    actions_executed=executed,
                )
            if (
                step_cancel_gen is not None
                and latest_cancel_gen is not None
                and latest_cancel_gen != step_cancel_gen
            ):
                await self.host.overlay_clear()
                return LoopResult(
                    completed=False,
                    aborted_reason="host_rejected:stale_generation",
                    steps=steps,
                    actions_executed=executed,
                )

            barge_in_abort = await self._check_voice_barge_in()
            if barge_in_abort is not None:
                await self.host.overlay_clear()
                return LoopResult(
                    completed=False,
                    aborted_reason=barge_in_abort,
                    steps=steps,
                    actions_executed=executed,
                )

            # 8. Execute action unless dry_run; bind Swift-authoritative command guard
            if not self.config.dry_run:
                ack = await self._execute_action(
                    action,
                    command_id=f"step-{step_idx}",
                    expected_cancel_generation=step_cancel_gen,
                    expected_bundle_id=snapshot.bundle_id,
                )
                if ack.get("ok") is False:
                    detail = str(ack.get("detail") or "rejected")
                    await self.host.overlay_clear()
                    return LoopResult(
                        completed=False,
                        aborted_reason=f"host_rejected:{detail}",
                        steps=steps,
                        actions_executed=executed,
                    )
                if self.config.verify_actions:
                    after_snapshot = await self.host.ax_snapshot()
                    ver = self.verifier.verify(action, snapshot, after_snapshot)
                    telemetry.verification_outcome = ver.outcome
                    telemetry.verification_evidence = ver.evidence
            executed.append(action)

            # Single-step System 1 direct command completes after 1 execution
            if is_single_step_ax:
                return LoopResult(
                    completed=True,
                    steps=steps,
                    actions_executed=executed,
                    final_summary=f"Executed System 1 {action.type}",
                )

        return LoopResult(
            completed=False,
            aborted_reason="max_steps_reached",
            steps=steps,
            actions_executed=executed,
        )
