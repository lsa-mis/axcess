"""Unit tests for OllamaProvider.

All tests use respx to stub the Ollama HTTP API; no live daemon is required.
"""

from __future__ import annotations

import base64
import io
import json

import httpx
import pytest
import respx

from audit.analyzer.vlm.base import ClassifyContext, VlmLabel
from audit.analyzer.vlm.ollama import (
    OllamaProvider,
    VlmError,
    _parse_model_output,
    load_prompt,
    prompt_version,
)


@pytest.fixture(autouse=True)
def _no_remote_models(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests mock only /api/generate; the model runs on this computer.

    The /api/tags read that refuses a cloud model is tested in
    tests/unit/test_ollama_cloud_models.py.
    """

    async def local(*_args: object) -> None:
        return None

    monkeypatch.setattr("audit.analyzer.ollama_base.why_not_local", local)


BASE = "http://ollama-test.local"
MODEL = "qwen3-vl:2b-instruct"


def _ctx(ocr: str = "BUY NOW TODAY") -> ClassifyContext:
    return ClassifyContext(
        alt_text="Banner",
        figcaption=None,
        context_snippet="A banner ad",
        ocr_text=ocr,
    )


def _model_reply(label: str, rationale: str = "plain text in the image") -> dict[str, object]:
    return {"response": json.dumps({"label": label, "rationale": rationale})}


def test_load_prompt_has_placeholders() -> None:
    text = load_prompt()
    for placeholder in ("{alt}", "{figcaption}", "{snippet}", "{ocr}"):
        assert placeholder in text


def test_prompt_version_is_deterministic() -> None:
    assert prompt_version("hello") == prompt_version("hello")
    assert prompt_version("hello") != prompt_version("bye")
    assert prompt_version("hello").startswith("v1-")


def test_parse_model_output_valid() -> None:
    label, rationale = _parse_model_output('{"label": "essential", "rationale": "it is text"}')
    assert label is VlmLabel.ESSENTIAL
    assert rationale == "it is text"


def test_parse_model_output_unknown_label_raises() -> None:
    with pytest.raises(VlmError, match="unknown label"):
        _parse_model_output('{"label": "mystery", "rationale": "x"}')


def test_parse_model_output_non_json_raises() -> None:
    with pytest.raises(VlmError, match="valid JSON"):
        _parse_model_output("definitely not json")


def test_parse_model_output_missing_label_raises() -> None:
    with pytest.raises(VlmError, match="missing string"):
        _parse_model_output('{"rationale": "x"}')


@pytest.mark.asyncio
@respx.mock
async def test_classify_happy_path_sends_base64_and_uses_json_format() -> None:
    route = respx.post(f"{BASE}/api/generate").mock(
        return_value=httpx.Response(200, json=_model_reply("logo"))
    )
    async with httpx.AsyncClient() as client:
        provider = OllamaProvider(client, model=MODEL, base_url=BASE)
        result = await provider.classify(b"\x89PNG\r\nfake", "image/png", _ctx())

    assert result.label is VlmLabel.LOGO
    assert result.model_version == MODEL
    assert result.prompt_version.startswith("v1-")

    assert route.call_count == 1
    sent = json.loads(route.calls[0].request.content)
    assert sent["model"] == MODEL
    assert sent["format"] == "json"
    assert sent["stream"] is False
    assert sent["images"] == [base64.b64encode(b"\x89PNG\r\nfake").decode("ascii")]
    # Context fields made it into the prompt.
    assert "Banner" in sent["prompt"]
    assert "BUY NOW TODAY" in sent["prompt"]


@pytest.mark.asyncio
@respx.mock
async def test_classify_retries_on_5xx_then_succeeds() -> None:
    route = respx.post(f"{BASE}/api/generate").mock(
        side_effect=[
            httpx.Response(503, text="busy"),
            httpx.Response(200, json=_model_reply("decorative")),
        ]
    )
    async with httpx.AsyncClient() as client:
        provider = OllamaProvider(client, model=MODEL, base_url=BASE, max_attempts=3)
        result = await provider.classify(b"x", "image/png", _ctx(""))

    assert result.label is VlmLabel.DECORATIVE
    assert route.call_count == 2


@pytest.mark.asyncio
@respx.mock
async def test_classify_4xx_other_than_throttle_raises_immediately() -> None:
    route = respx.post(f"{BASE}/api/generate").mock(
        return_value=httpx.Response(400, text="bad req")
    )
    async with httpx.AsyncClient() as client:
        provider = OllamaProvider(client, model=MODEL, base_url=BASE, max_attempts=3)
        with pytest.raises(VlmError, match="HTTP 400"):
            await provider.classify(b"x", "image/png", _ctx(""))
    assert route.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_classify_exhausted_retries_raises() -> None:
    respx.post(f"{BASE}/api/generate").mock(
        return_value=httpx.Response(503, text="busy"),
    )
    async with httpx.AsyncClient() as client:
        provider = OllamaProvider(client, model=MODEL, base_url=BASE, max_attempts=2)
        with pytest.raises(VlmError, match="exhausted retries"):
            await provider.classify(b"x", "image/png", _ctx(""))


@pytest.mark.asyncio
@respx.mock
async def test_healthy_returns_true_when_model_listed() -> None:
    respx.get(f"{BASE}/api/tags").mock(
        return_value=httpx.Response(200, json={"models": [{"name": MODEL}, {"name": "other"}]})
    )
    async with httpx.AsyncClient() as client:
        assert await OllamaProvider(client, model=MODEL, base_url=BASE).healthy()


@pytest.mark.asyncio
@respx.mock
async def test_healthy_returns_false_when_model_missing() -> None:
    respx.get(f"{BASE}/api/tags").mock(
        return_value=httpx.Response(200, json={"models": [{"name": "other"}]})
    )
    async with httpx.AsyncClient() as client:
        assert not await OllamaProvider(client, model=MODEL, base_url=BASE).healthy()


@pytest.mark.asyncio
@respx.mock
async def test_healthy_returns_false_when_daemon_unreachable() -> None:
    respx.get(f"{BASE}/api/tags").mock(side_effect=httpx.ConnectError("down"))
    async with httpx.AsyncClient() as client:
        assert not await OllamaProvider(client, model=MODEL, base_url=BASE).healthy()


def _image(kind: str, size: tuple[int, int]) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", size, "white").save(out, format=kind)
    return out.getvalue()


@pytest.mark.asyncio
@respx.mock
async def test_classify_sends_a_webp_image_as_a_jpeg_of_the_same_size() -> None:
    """The app's own model service (llama.cpp b12284) cannot open WebP or
    AVIF files (HTTP 400, "Failed to load image or audio file", 2026-12-08).
    A scan's image check has always sent the whole image, so the file is
    re-encoded at its own size, not scaled down."""
    from PIL import Image

    route = respx.post(f"{BASE}/api/generate").mock(
        return_value=httpx.Response(200, json=_model_reply("logo"))
    )
    async with httpx.AsyncClient() as client:
        provider = OllamaProvider(client, model=MODEL, base_url=BASE)
        await provider.classify(_image("WEBP", (1500, 1000)), "image/webp", _ctx())

    sent = json.loads(route.calls[0].request.content)
    with Image.open(io.BytesIO(base64.b64decode(sent["images"][0]))) as im:
        assert (im.format, im.size) == ("JPEG", (1500, 1000))


@pytest.mark.asyncio
@respx.mock
async def test_classify_tells_llama_cpp_the_type_it_sends() -> None:
    answer = json.dumps({"label": "logo", "rationale": "x"})
    route = respx.post(f"{BASE}/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={"choices": [{"index": 0, "message": {"role": "assistant", "content": answer}}]},
        )
    )
    async with httpx.AsyncClient() as client:
        provider = OllamaProvider(client, model=MODEL, base_url=BASE, backend="llama_cpp")
        result = await provider.classify(_image("WEBP", (300, 200)), "image/webp", _ctx())

    assert result.label is VlmLabel.LOGO
    sent = json.loads(route.calls[0].request.content)
    image_part = sent["messages"][0]["content"][0]
    assert image_part["image_url"]["url"].startswith("data:image/jpeg;base64,")


@pytest.mark.asyncio
@respx.mock
async def test_classify_sends_a_jpeg_or_png_image_with_the_same_bytes() -> None:
    """At any size: a scan's answers for the files it could always send do
    not change."""
    route = respx.post(f"{BASE}/api/generate").mock(
        return_value=httpx.Response(200, json=_model_reply("logo"))
    )
    png, jpeg = _image("PNG", (2000, 1000)), _image("JPEG", (2000, 1000))
    async with httpx.AsyncClient() as client:
        provider = OllamaProvider(client, model=MODEL, base_url=BASE)
        await provider.classify(png, "image/png", _ctx())
        await provider.classify(jpeg, "image/jpeg", _ctx())

    sent = [json.loads(call.request.content)["images"][0] for call in route.calls]
    assert sent == [base64.b64encode(png).decode("ascii"), base64.b64encode(jpeg).decode("ascii")]


@pytest.mark.asyncio
@respx.mock
async def test_classify_does_not_send_a_picture_too_large_to_read() -> None:
    """12,000 x 12,000 pixels in a file of 17 KB. Axcess does not unpack it
    (audit.image_decode), so the model service is not asked to either."""
    from PIL import Image

    huge = io.BytesIO()
    Image.new("1", (12_000, 12_000)).save(huge, format="PNG")
    async with httpx.AsyncClient() as client:
        provider = OllamaProvider(client, model=MODEL, base_url=BASE)
        with (
            pytest.warns(Image.DecompressionBombWarning),
            pytest.raises(VlmError, match="12000 x 12000 pixels"),
        ):
            await provider.classify(huge.getvalue(), "image/png", _ctx())
    assert not respx.calls
