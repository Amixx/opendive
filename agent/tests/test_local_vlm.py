"""Unit tests for LocalVLMProvider coordinate scaling, parsing, and transports."""

from __future__ import annotations

import json

import httpx
import pytest

from opendive.providers.local_vlm import (
    LocalVLMProvider,
    MLXNotAvailableError,
    is_mlx_vlm_available,
    parse_local_action,
    scale_coordinates,
)
from opendive.schema import AXSnapshot, ClickAction, FrameCapture, Rect


def test_scale_coordinates_norm_1000_full_screen() -> None:
    pt = scale_coordinates(500, 250, 1440.0, 900.0, coord_space="norm_1000")
    assert pt.x == pytest.approx(720.0)
    assert pt.y == pytest.approx(225.0)


def test_scale_coordinates_norm_1000_with_crop_rect() -> None:
    crop = Rect(x=200.0, y=100.0, width=400.0, height=300.0)
    pt = scale_coordinates(
        500, 500, 1440.0, 900.0, crop_rect=crop, coord_space="norm_1000"
    )
    assert pt.x == pytest.approx(400.0)
    assert pt.y == pytest.approx(250.0)


def test_scale_coordinates_norm_1_and_pixels() -> None:
    pt_norm1 = scale_coordinates(0.25, 0.5, 1000.0, 800.0, coord_space="norm_1")
    assert pt_norm1.x == pytest.approx(250.0)
    assert pt_norm1.y == pytest.approx(400.0)

    pt_px = scale_coordinates(123.0, 456.0, 1000.0, 800.0, coord_space="pixels")
    assert pt_px.x == pytest.approx(123.0)
    assert pt_px.y == pytest.approx(456.0)


def test_parse_local_action_json_and_point_tag() -> None:
    act_json = parse_local_action(
        '{"type": "click", "x": 500, "y": 500, "target_label": "OK"}',
        1440.0,
        900.0,
    )
    assert isinstance(act_json, ClickAction)
    assert act_json.x == pytest.approx(720.0)
    assert act_json.y == pytest.approx(450.0)

    act_pt = parse_local_action(
        "The button is located at <point>250 750</point>.",
        1440.0,
        900.0,
        default_target="Submit",
    )
    assert isinstance(act_pt, ClickAction)
    assert act_pt.x == pytest.approx(360.0)
    assert act_pt.y == pytest.approx(675.0)
    assert act_pt.target_label == "Submit"


async def test_local_openai_server_provider_roundtrip() -> None:
    captured_req: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_req["url"] = str(request.url)
        captured_req["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "type": "click",
                                    "x": 500,
                                    "y": 200,
                                    "target_label": "Compose",
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 24},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = LocalVLMProvider(
        transport="openai_server",
        model="Qwen2.5-VL-7B",
        base_url="http://localhost:8080/v1",
        http_client=client,
    )
    snap = AXSnapshot(app_name="Mail", screen_width=1440.0, screen_height=900.0)
    frame = FrameCapture(
        image_b64="AAAA", width=1440, height=900, mime_type="image/jpeg"
    )

    plan = await provider.plan_step("Click Compose", snapshot=snap, frame=frame)
    await client.aclose()

    assert captured_req["url"] == "http://localhost:8080/v1/chat/completions"
    assert isinstance(plan.action, ClickAction)
    assert plan.action.x == pytest.approx(720.0)
    assert plan.action.y == pytest.approx(180.0)
    assert plan.grounding_source == "local_vlm"
    assert plan.input_tokens == 120
    assert plan.output_tokens == 24


async def test_mlx_transport_reports_clearly_when_not_installed() -> None:
    if is_mlx_vlm_available():
        pytest.skip("mlx_vlm is installed in this environment")
    provider = LocalVLMProvider(
        transport="mlx_vlm", model="mlx-community/Qwen2.5-VL-7B-Instruct-4bit"
    )
    with pytest.raises(MLXNotAvailableError, match="mlx-vlm"):
        await provider.plan_step("Click OK")
