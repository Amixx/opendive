"""Unit tests for RemoteVLMProvider across OpenAI, Anthropic, and Gemini backends."""

from __future__ import annotations

import json

import httpx
import pytest

from opendive.providers.remote_vlm import RemoteVLMProvider
from opendive.schema import AXSnapshot, ClickAction, FrameCapture, Rect


async def test_openai_request_and_response_with_crop_offset() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"type": "click", "x": 50, "y": 40, "target_label": "Apply"}'
                        }
                    }
                ],
                "usage": {"prompt_tokens": 310, "completion_tokens": 18},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = RemoteVLMProvider(
        backend="openai",
        api_key="sk-test",
        model="gpt-4o-mini",
        base_url="https://api.example.com/v1",
        http_client=client,
    )
    frame = FrameCapture(
        image_b64="AAAA",
        width=200,
        height=100,
        mime_type="image/jpeg",
        crop_rect=Rect(x=300, y=200, width=200, height=100),
    )
    res = await provider.plan_step(
        "Click Apply", snapshot=AXSnapshot(app_name="Prefs"), frame=frame
    )
    await client.aclose()

    assert seen["url"] == "https://api.example.com/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-test"
    assert seen["body"]["model"] == "gpt-4o-mini"
    assert isinstance(res.action, ClickAction)
    # 50 + 300 = 350, 40 + 200 = 240
    assert res.action.x == pytest.approx(350.0)
    assert res.action.y == pytest.approx(240.0)
    assert res.input_tokens == 310
    assert res.output_tokens == 18
    assert res.grounding_source == "remote_vlm"


async def test_anthropic_request_and_response() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["api_key"] = request.headers.get("x-api-key")
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "content": [
                    {
                        "type": "text",
                        "text": '```json\n{"type": "click", "x": 412, "y": 298, "target_label": "Export"}\n```',
                    }
                ],
                "usage": {"input_tokens": 420, "output_tokens": 30},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = RemoteVLMProvider(
        backend="anthropic",
        api_key="sk-ant-test",
        model="claude-sonnet-4-20250514",
        http_client=client,
    )
    frame = FrameCapture(
        image_b64="BBBB", width=1440, height=900, mime_type="image/png"
    )
    res = await provider.plan_step("Click Export", frame=frame)
    await client.aclose()

    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["api_key"] == "sk-ant-test"
    assert isinstance(res.action, ClickAction)
    assert res.action.x == pytest.approx(412.0)
    assert res.action.y == pytest.approx(298.0)
    assert res.input_tokens == 420
    assert res.output_tokens == 30


async def test_gemini_request_and_response() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": '{"type": "click", "x": 640, "y": 360, "target_label": "Continue"}'
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {"promptTokenCount": 512, "candidatesTokenCount": 22},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = RemoteVLMProvider(
        backend="gemini",
        api_key="gem-test-key",
        model="gemini-2.5-flash",
        http_client=client,
    )
    frame = FrameCapture(
        image_b64="CCCC", width=1280, height=720, mime_type="image/jpeg"
    )
    res = await provider.plan_step("Click Continue", frame=frame)
    await client.aclose()

    assert "models/gemini-2.5-flash:generateContent?key=gem-test-key" in seen["url"]
    assert isinstance(res.action, ClickAction)
    assert res.action.x == pytest.approx(640.0)
    assert res.action.y == pytest.approx(360.0)
    assert res.input_tokens == 512
    assert res.output_tokens == 22


def test_remote_vlm_full_frame_resize_and_out_of_range() -> None:
    from opendive.providers.remote_vlm import _apply_crop_offset

    # Downscaled full frame: 1280x827 image captured from 1728x1117 display
    frame = FrameCapture(
        image_b64="AAAA",
        width=1280,
        height=827,
        display_width=1728,
        display_height=1117,
    )
    scaled = _apply_crop_offset(ClickAction(x=640.0, y=413.5), frame)
    assert isinstance(scaled, ClickAction)
    assert scaled.x == pytest.approx(864.0, abs=0.5)
    assert scaled.y == pytest.approx(558.5, abs=0.5)

    # Resized dirty-rect crop
    crop_frame = FrameCapture(
        image_b64="AAAA",
        width=250,
        height=140,
        crop_rect=Rect(x=390, y=240, width=500, height=280),
    )
    mapped = _apply_crop_offset(ClickAction(x=100.0, y=50.0), crop_frame)
    assert isinstance(mapped, ClickAction)
    assert mapped.x == pytest.approx(590.0)
    assert mapped.y == pytest.approx(340.0)

    # Out-of-range coordinate must be rejected
    with pytest.raises(ValueError, match="out of range"):
        _apply_crop_offset(ClickAction(x=999.0, y=50.0), crop_frame)
