"""Core Pydantic schemas for OpenDive host IPC, grounding, actions, safety, and telemetry."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, TypeAdapter


class Point(BaseModel):
    """2D point in screen pixel coordinates."""

    x: float
    y: float


class PointerSample(BaseModel):
    """Single timestamped cursor sample from `opendive-host` 30 Hz ring buffer."""

    model_config = ConfigDict(populate_by_name=True)

    x: float
    y: float
    timestamp_ms: int = Field(
        validation_alias=AliasChoices("timestamp_ms", "timestampMs")
    )


class PointerHistory(BaseModel):
    """Recent physical pointer trajectory and dwell time."""

    model_config = ConfigDict(populate_by_name=True)

    samples: list[PointerSample] = Field(default_factory=list)
    current: Point
    dwell_ms: int = Field(
        default=0, validation_alias=AliasChoices("dwell_ms", "dwellMs")
    )


class Rect(BaseModel):
    """Axis-aligned bounding box in screen pixel coordinates."""

    model_config = ConfigDict(populate_by_name=True)

    x: float
    y: float
    width: float = Field(ge=0.0, validation_alias=AliasChoices("width", "w"))
    height: float = Field(ge=0.0, validation_alias=AliasChoices("height", "h"))

    @property
    def center(self) -> Point:
        return Point(x=self.x + self.width / 2.0, y=self.y + self.height / 2.0)

    @property
    def area(self) -> float:
        return self.width * self.height

    def contains(self, point: Point) -> bool:
        return (
            self.x <= point.x <= self.x + self.width
            and self.y <= point.y <= self.y + self.height
        )


class AXElement(BaseModel):
    """Single accessibility node captured from macOS AXUIElement."""

    id: str = ""
    role: str
    subrole: str | None = None
    title: str | None = None
    description: str | None = None
    value: str | None = None
    frame: Rect
    enabled: bool = True
    focused: bool = False

    @property
    def label_text(self) -> str:
        """Primary human-readable label for display and matching."""
        for candidate in (self.title, self.description, self.value):
            if candidate and candidate.strip():
                return candidate.strip()
        return ""


class AXSnapshot(BaseModel):
    """Accessibility snapshot of the frontmost macOS application window."""

    model_config = ConfigDict(populate_by_name=True)

    app_name: str = Field(
        default="", validation_alias=AliasChoices("app_name", "appName")
    )
    bundle_id: str | None = Field(
        default=None, validation_alias=AliasChoices("bundle_id", "appBundleId")
    )
    window_title: str = Field(
        default="", validation_alias=AliasChoices("window_title", "windowTitle")
    )
    screen_width: float = Field(
        default=1440.0, validation_alias=AliasChoices("screen_width", "screenWidth")
    )
    screen_height: float = Field(
        default=900.0, validation_alias=AliasChoices("screen_height", "screenHeight")
    )
    elements: list[AXElement] = Field(default_factory=list)
    timestamp_ms: float = Field(
        default=0.0, validation_alias=AliasChoices("timestamp_ms", "timestampMs")
    )
    elapsed_ms: float = Field(
        default=0.0, validation_alias=AliasChoices("elapsed_ms", "elapsedMs")
    )
    permitted: bool = True

    def element_at(self, point: Point) -> AXElement | None:
        """Return the smallest enabled element whose frame contains `point`."""
        matches = [
            el
            for el in self.elements
            if el.enabled and el.frame.area > 0 and el.frame.contains(point)
        ]
        if not matches:
            return None
        return min(matches, key=lambda el: el.frame.area)


class FrameCapture(BaseModel):
    """Captured screen frame or dirty-rect crop encoded as base64."""

    model_config = ConfigDict(populate_by_name=True)

    image_b64: str = Field(
        default="", validation_alias=AliasChoices("image_b64", "jpegBase64")
    )
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    display_width: int | None = Field(
        default=None, validation_alias=AliasChoices("display_width", "displayWidth")
    )
    display_height: int | None = Field(
        default=None, validation_alias=AliasChoices("display_height", "displayHeight")
    )
    mime_type: str = "image/jpeg"
    crop_rect: Rect | None = Field(
        default=None, validation_alias=AliasChoices("crop_rect", "dirtyRect")
    )
    timestamp_ms: float = Field(
        default=0.0, validation_alias=AliasChoices("timestamp_ms", "timestampMs")
    )
    elapsed_ms: float = Field(
        default=0.0, validation_alias=AliasChoices("elapsed_ms", "elapsedMs")
    )
    changed_tiles: int = Field(
        default=0, validation_alias=AliasChoices("changed_tiles", "changedTiles")
    )
    total_tiles: int = Field(
        default=0, validation_alias=AliasChoices("total_tiles", "totalTiles")
    )


class ClickAction(BaseModel):
    type: Literal["click"] = "click"
    x: float
    y: float
    button: Literal["left", "right", "middle"] = "left"
    target_label: str | None = None
    reason: str | None = None


class DoubleClickAction(BaseModel):
    type: Literal["double_click"] = "double_click"
    x: float
    y: float
    target_label: str | None = None
    reason: str | None = None


class TypeTextAction(BaseModel):
    type: Literal["type_text"] = "type_text"
    text: str
    submit: bool = False
    reason: str | None = None


class HotkeyAction(BaseModel):
    type: Literal["hotkey"] = "hotkey"
    keys: list[str] = Field(min_length=1)
    reason: str | None = None


class ScrollAction(BaseModel):
    type: Literal["scroll"] = "scroll"
    x: float
    y: float
    dx: float = 0.0
    dy: float = 0.0
    reason: str | None = None


class CircleAction(BaseModel):
    type: Literal["circle"] = "circle"
    x: float
    y: float
    radius: float = Field(default=28.0, gt=0.0)
    label: str | None = None
    color: str = "#22d3ee"
    reason: str | None = None


class WaitAction(BaseModel):
    type: Literal["wait"] = "wait"
    seconds: float = Field(default=0.5, ge=0.0)
    reason: str | None = None


class DoneAction(BaseModel):
    type: Literal["done"] = "done"
    summary: str = ""
    reason: str | None = None


Action = Annotated[
    ClickAction
    | DoubleClickAction
    | TypeTextAction
    | HotkeyAction
    | ScrollAction
    | CircleAction
    | WaitAction
    | DoneAction,
    Field(discriminator="type"),
]

ACTION_ADAPTER: TypeAdapter[Action] = TypeAdapter(Action)


def action_point(action: Action) -> Point | None:
    """Return the target Point for spatial actions, else None."""
    if isinstance(action, (ClickAction, DoubleClickAction, ScrollAction, CircleAction)):
        return Point(x=action.x, y=action.y)
    return None


class SafetyVerdict(BaseModel):
    """Decision returned by the local SafetyGate before executing an action."""

    decision: Literal["allow", "confirm", "block"]
    reason: str
    rule: str | None = None


GroundingSource = Literal["ax", "local_vlm", "remote_vlm"]


class StepTelemetry(BaseModel):
    """Per-step observability record emitted by the agent loop."""

    step: int
    provider: str
    latency_ms: float = Field(ge=0.0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    grounding_source: GroundingSource
    action_type: str | None = None
    safety_decision: Literal["allow", "confirm", "block"] | None = None
    confidence: float | None = None
    verification_outcome: (
        Literal["verified", "unchanged", "uncertain", "not_applicable"] | None
    ) = None
    verification_evidence: str | None = None
