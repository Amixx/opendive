"""Async Unix-socket JSON-RPC client for `opendive-host` plus an in-memory MockHostClient."""

from __future__ import annotations

import asyncio
import json
import os
from abc import ABC, abstractmethod
from typing import Any

from opendive.schema import (
    AXSnapshot,
    FrameCapture,
    Point,
    PointerHistory,
    PointerSample,
    Rect,
)

DEFAULT_SOCKET_PATH = os.environ.get("OPENDIVE_HOST_SOCKET", "/tmp/opendive-host.sock")


class HostClientError(RuntimeError):
    """Raised when IPC with `opendive-host` fails or returns a JSON-RPC error."""

    def __init__(self, message: str, code: int | None = None, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


def _with_guard(
    params: dict[str, Any],
    *,
    command_id: str | None = None,
    expected_cancel_generation: int | None = None,
    expected_bundle_id: str | None = None,
) -> dict[str, Any]:
    if command_id is not None:
        params["commandId"] = command_id
    if expected_cancel_generation is not None:
        params["expectedCancelGeneration"] = expected_cancel_generation
    if expected_bundle_id is not None:
        params["expectedBundleId"] = expected_bundle_id
    return params


class HostClient(ABC):
    """Abstract interface matching the `opendive-host` JSON-RPC protocol."""

    @abstractmethod
    async def ping(self) -> dict[str, Any]: ...

    @abstractmethod
    async def permissions(self) -> dict[str, Any]: ...

    @abstractmethod
    async def ax_snapshot(self) -> AXSnapshot: ...

    @abstractmethod
    async def capture_frame(
        self,
        crop_rect: Rect | None = None,
        quality: int = 75,
    ) -> FrameCapture: ...

    @abstractmethod
    async def click(
        self,
        x: float,
        y: float,
        button: str = "left",
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]: ...

    @abstractmethod
    async def double_click(
        self,
        x: float,
        y: float,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]: ...

    @abstractmethod
    async def move(
        self,
        x: float,
        y: float,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]: ...

    @abstractmethod
    async def type_text(
        self,
        text: str,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]: ...

    @abstractmethod
    async def hotkey(
        self,
        keys: list[str],
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]: ...

    @abstractmethod
    async def scroll(
        self,
        x: float,
        y: float,
        dx: float = 0.0,
        dy: float = 0.0,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]: ...

    @abstractmethod
    async def overlay_draw(
        self,
        shape: str,
        x: float,
        y: float,
        radius: float = 28.0,
        width: float = 0.0,
        height: float = 0.0,
        color: str = "#22d3ee",
        label: str | None = None,
        duration_ms: int = 1500,
    ) -> dict[str, Any]: ...

    @abstractmethod
    async def overlay_clear(self) -> dict[str, Any]: ...

    @abstractmethod
    async def override_status(self) -> dict[str, Any]: ...

    @abstractmethod
    async def reset_override(self) -> dict[str, Any]: ...

    @abstractmethod
    async def voice_start(self) -> dict[str, Any]: ...

    @abstractmethod
    async def voice_stop(self) -> dict[str, Any]: ...

    @abstractmethod
    async def voice_status(self) -> dict[str, Any]: ...

    @abstractmethod
    async def voice_set_context(self, strings: list[str]) -> dict[str, Any]: ...

    @abstractmethod
    async def voice_clear_barge_in(self) -> dict[str, Any]: ...

    @abstractmethod
    async def pointer_history(self, window_ms: int = 3000) -> PointerHistory: ...

    async def close(self) -> None:  # noqa: B027
        """Close any underlying transport resources."""


class UnixSocketHostClient(HostClient):
    """Newline-delimited JSON-RPC 2.0 client over a local Unix domain socket."""

    def __init__(
        self,
        socket_path: str = DEFAULT_SOCKET_PATH,
        timeout: float = 10.0,
    ) -> None:
        self.socket_path = socket_path
        self.timeout = timeout
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()
        self._req_id = 0

    async def _ensure_connected(
        self,
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if (
            self._reader is not None
            and self._writer is not None
            and not self._writer.is_closing()
        ):
            return self._reader, self._writer
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(self.socket_path, limit=16 * 1024 * 1024),
                timeout=self.timeout,
            )
        except OSError as exc:
            raise HostClientError(
                f"Failed to connect to opendive-host socket at {self.socket_path}: {exc}"
            ) from exc
        self._reader = reader
        self._writer = writer
        return reader, writer

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        async with self._lock:
            reader, writer = await self._ensure_connected()
            self._req_id += 1
            req_id = self._req_id
            payload: dict[str, Any] = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            }
            wire = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
            try:
                writer.write(wire)
                await asyncio.wait_for(writer.drain(), timeout=self.timeout)
                raw_line = await asyncio.wait_for(
                    reader.readline(), timeout=self.timeout
                )
            except (TimeoutError, OSError) as exc:
                await self._reset_connection()
                raise HostClientError(f"IPC error during '{method}': {exc}") from exc

            if not raw_line:
                await self._reset_connection()
                raise HostClientError(
                    f"opendive-host closed connection during '{method}'"
                )

            try:
                resp = json.loads(raw_line.decode("utf-8"))
            except json.JSONDecodeError as exc:
                raise HostClientError(
                    f"Malformed JSON-RPC response for '{method}': {exc}"
                ) from exc

            if "error" in resp and resp["error"] is not None:
                err = resp["error"]
                raise HostClientError(
                    err.get("message", f"RPC error in '{method}'"),
                    code=err.get("code"),
                    data=err.get("data"),
                )
            return resp.get("result")

    async def _reset_connection(self) -> None:
        if self._writer is not None:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except OSError:
                pass
        self._reader = None
        self._writer = None

    async def close(self) -> None:
        await self._reset_connection()

    async def ping(self) -> dict[str, Any]:
        return await self.call("ping")

    async def permissions(self) -> dict[str, Any]:
        return await self.call("permissions")

    async def ax_snapshot(self) -> AXSnapshot:
        res = await self.call("ax_snapshot")
        return AXSnapshot.model_validate(res)

    async def capture_frame(
        self,
        crop_rect: Rect | None = None,
        quality: int = 75,
    ) -> FrameCapture:
        params: dict[str, Any] = {"quality": quality}
        if crop_rect is not None:
            params["crop_rect"] = crop_rect.model_dump()
        res = await self.call("capture_frame", params)
        return FrameCapture.model_validate(res)

    async def click(
        self,
        x: float,
        y: float,
        button: str = "left",
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "click",
            _with_guard(
                {"x": x, "y": y, "button": button},
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            ),
        )

    async def double_click(
        self,
        x: float,
        y: float,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "double_click",
            _with_guard(
                {"x": x, "y": y},
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            ),
        )

    async def move(
        self,
        x: float,
        y: float,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "move",
            _with_guard(
                {"x": x, "y": y},
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            ),
        )

    async def type_text(
        self,
        text: str,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "type_text",
            _with_guard(
                {"text": text},
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            ),
        )

    async def hotkey(
        self,
        keys: list[str],
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "hotkey",
            _with_guard(
                {"keys": keys},
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            ),
        )

    async def scroll(
        self,
        x: float,
        y: float,
        dx: float = 0.0,
        dy: float = 0.0,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        return await self.call(
            "scroll",
            _with_guard(
                {"x": x, "y": y, "dx": dx, "dy": dy},
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            ),
        )

    async def overlay_draw(
        self,
        shape: str,
        x: float,
        y: float,
        radius: float = 28.0,
        width: float = 0.0,
        height: float = 0.0,
        color: str = "#22d3ee",
        label: str | None = None,
        duration_ms: int = 1500,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "type": shape,
            "x": x,
            "y": y,
            "radius": radius,
            "w": width,
            "h": height,
            "color": color,
            "duration_ms": duration_ms,
        }
        if label is not None:
            params["text"] = label
        return await self.call("overlay_draw", params)

    async def overlay_clear(self) -> dict[str, Any]:
        return await self.call("overlay_clear")

    async def override_status(self) -> dict[str, Any]:
        return await self.call("override_status")

    async def reset_override(self) -> dict[str, Any]:
        return await self.call("reset_override")

    async def voice_start(self) -> dict[str, Any]:
        return await self.call("voice_start")

    async def voice_stop(self) -> dict[str, Any]:
        return await self.call("voice_stop")

    async def voice_status(self) -> dict[str, Any]:
        return await self.call("voice_status")

    async def voice_set_context(self, strings: list[str]) -> dict[str, Any]:
        return await self.call("voice_set_context", {"strings": strings})

    async def voice_clear_barge_in(self) -> dict[str, Any]:
        return await self.call("voice_clear_barge_in")

    async def pointer_history(self, window_ms: int = 3000) -> PointerHistory:
        res = await self.call("pointer_history", {"windowMs": window_ms})
        return PointerHistory.model_validate(res)


class MockHostClient(HostClient):
    """Deterministic in-memory host client for unit tests and offline benchmarks."""

    # 1x1 transparent PNG base64
    DEFAULT_FRAME_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="

    def __init__(
        self,
        snapshot: AXSnapshot | None = None,
        frame: FrameCapture | None = None,
        overridden: bool = False,
        override_after_checks: int | None = None,
    ) -> None:
        self.snapshot = snapshot or AXSnapshot(
            app_name="MockApp",
            window_title="Main Window",
            screen_width=1440.0,
            screen_height=900.0,
            elements=[],
        )
        self.frame = frame or FrameCapture(
            image_b64=self.DEFAULT_FRAME_B64,
            width=1440,
            height=900,
            mime_type="image/png",
        )
        self.overridden = overridden
        self.override_after_checks = override_after_checks
        self._override_checks = 0
        self.voice_running = False
        self.barge_in_state = "none"
        self.barge_in_sequence: list[str] = []
        self.partial_transcript = ""
        self.final_transcript = ""
        self.final_utterance_id = 0
        self.barge_in_generation = 0
        self.last_transcript_ms = 0.0
        self.reject_actions_reason: str | None = None
        self.context_strings: list[str] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def _record(
        self, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.calls.append((method, params or {}))
        if self.reject_actions_reason and method in {
            "click",
            "double_click",
            "move",
            "type_text",
            "hotkey",
            "scroll",
        }:
            return {"ok": False, "detail": self.reject_actions_reason}
        return {"ok": True}

    async def ping(self) -> dict[str, Any]:
        self._record("ping")
        return {"ok": True, "version": "mock-0.1.0"}

    async def permissions(self) -> dict[str, Any]:
        self._record("permissions")
        return {
            "accessibility": True,
            "screen_recording": True,
            "input_monitoring": True,
        }

    async def ax_snapshot(self) -> AXSnapshot:
        self._record("ax_snapshot")
        return self.snapshot

    async def capture_frame(
        self,
        crop_rect: Rect | None = None,
        quality: int = 75,
    ) -> FrameCapture:
        self._record(
            "capture_frame",
            {
                "crop_rect": crop_rect.model_dump() if crop_rect else None,
                "quality": quality,
            },
        )
        if crop_rect is not None:
            return self.frame.model_copy(update={"crop_rect": crop_rect})
        return self.frame

    async def click(
        self,
        x: float,
        y: float,
        button: str = "left",
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        return self._record(
            "click",
            _with_guard(
                {"x": x, "y": y, "button": button},
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            ),
        )

    async def double_click(
        self,
        x: float,
        y: float,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        return self._record(
            "double_click",
            _with_guard(
                {"x": x, "y": y},
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            ),
        )

    async def move(
        self,
        x: float,
        y: float,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        return self._record(
            "move",
            _with_guard(
                {"x": x, "y": y},
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            ),
        )

    async def type_text(
        self,
        text: str,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        return self._record(
            "type_text",
            _with_guard(
                {"text": text},
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            ),
        )

    async def hotkey(
        self,
        keys: list[str],
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        return self._record(
            "hotkey",
            _with_guard(
                {"keys": keys},
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            ),
        )

    async def scroll(
        self,
        x: float,
        y: float,
        dx: float = 0.0,
        dy: float = 0.0,
        *,
        command_id: str | None = None,
        expected_cancel_generation: int | None = None,
        expected_bundle_id: str | None = None,
    ) -> dict[str, Any]:
        return self._record(
            "scroll",
            _with_guard(
                {"x": x, "y": y, "dx": dx, "dy": dy},
                command_id=command_id,
                expected_cancel_generation=expected_cancel_generation,
                expected_bundle_id=expected_bundle_id,
            ),
        )

    async def overlay_draw(
        self,
        shape: str,
        x: float,
        y: float,
        radius: float = 28.0,
        width: float = 0.0,
        height: float = 0.0,
        color: str = "#22d3ee",
        label: str | None = None,
        duration_ms: int = 1500,
    ) -> dict[str, Any]:
        return self._record(
            "overlay_draw",
            {
                "shape": shape,
                "x": x,
                "y": y,
                "radius": radius,
                "width": width,
                "height": height,
                "color": color,
                "label": label,
                "duration_ms": duration_ms,
            },
        )

    async def overlay_clear(self) -> dict[str, Any]:
        return self._record("overlay_clear")

    async def override_status(self) -> dict[str, Any]:
        self._override_checks += 1
        if (
            self.override_after_checks is not None
            and self._override_checks >= self.override_after_checks
        ):
            self.overridden = True
        self._record("override_status")
        return {
            "overridden": self.overridden,
            "reason": "physical_mouse_moved" if self.overridden else None,
        }

    async def reset_override(self) -> dict[str, Any]:
        self.overridden = False
        self._override_checks = 0
        return self._record("reset_override")

    async def voice_start(self) -> dict[str, Any]:
        self.voice_running = True
        return self._record("voice_start")

    async def voice_stop(self) -> dict[str, Any]:
        self.voice_running = False
        return self._record("voice_stop")

    async def voice_status(self) -> dict[str, Any]:
        if self.barge_in_sequence:
            self.barge_in_state = self.barge_in_sequence.pop(0)
        self._record("voice_status")
        return {
            "running": self.voice_running,
            "vadActive": self.barge_in_state == "soft_paused",
            "bargeInState": self.barge_in_state,
            "partialTranscript": self.partial_transcript,
            "finalTranscript": self.final_transcript,
            "finalUtteranceId": self.final_utterance_id,
            "bargeInGeneration": self.barge_in_generation,
            "lastTranscriptMs": self.last_transcript_ms,
        }

    async def voice_set_context(self, strings: list[str]) -> dict[str, Any]:
        self.context_strings = list(strings)
        return self._record("voice_set_context", {"strings": list(strings)})

    async def voice_clear_barge_in(self) -> dict[str, Any]:
        self.barge_in_state = "none"
        return self._record("voice_clear_barge_in")

    async def pointer_history(self, window_ms: int = 3000) -> PointerHistory:
        self._record("pointer_history", {"windowMs": window_ms})
        return PointerHistory(
            samples=[PointerSample(x=100.0, y=100.0, timestamp_ms=1000)],
            current=Point(x=100.0, y=100.0),
            dwell_ms=120,
        )
