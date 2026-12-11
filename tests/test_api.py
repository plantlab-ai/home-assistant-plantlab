import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

import custom_components.plantlab
from custom_components.plantlab.api import (
    PlantLabApiClient,
    PlantLabAuthError,
    PlantLabBusyError,
    PlantLabConnectionError,
    PlantLabFeedbackError,
    PlantLabInstallationCapError,
    PlantLabInstallationTierError,
    PlantLabRateLimitError,
)
from custom_components.plantlab.const import USER_AGENT

from .conftest import DIAGNOSE_RESPONSE_HEALTHY, MOCK_API_KEY, MOCK_HOST


@pytest.fixture
def mock_session():
    return MagicMock(spec=aiohttp.ClientSession)


def _make_response(status: int, json_data: dict | None = None):
    resp = AsyncMock()
    resp.status = status
    resp.json = AsyncMock(return_value=json_data or {})
    resp.raise_for_status = MagicMock()
    if status >= 400:
        resp.raise_for_status.side_effect = aiohttp.ClientResponseError(
            request_info=MagicMock(),
            history=(),
            status=status,
        )
    return resp


async def test_validate_success(mock_session):
    mock_session.get = AsyncMock(return_value=_make_response(200, {"version": "1.0.0"}))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    result = await client.async_validate()
    assert result is True
    mock_session.get.assert_called_once()
    call_kwargs = mock_session.get.call_args
    assert call_kwargs[1]["headers"]["X-API-Key"] == MOCK_API_KEY


async def test_validate_invalid_key(mock_session):
    mock_session.get = AsyncMock(return_value=_make_response(401))
    client = PlantLabApiClient(mock_session, "bad_key", MOCK_HOST)
    with pytest.raises(PlantLabAuthError):
        await client.async_validate()


async def test_validate_connection_error(mock_session):
    mock_session.get = AsyncMock(side_effect=aiohttp.ClientError("Connection refused"))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    with pytest.raises(PlantLabConnectionError):
        await client.async_validate()


async def test_diagnose_success(mock_session):
    mock_session.post = AsyncMock(return_value=_make_response(200, DIAGNOSE_RESPONSE_HEALTHY))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    result = await client.async_diagnose(b"fake_image_bytes", "test.jpg")
    assert result["success"] is True
    assert result["species"] == "cannabis"


async def test_diagnose_auth_error(mock_session):
    mock_session.post = AsyncMock(return_value=_make_response(401))
    client = PlantLabApiClient(mock_session, "bad_key", MOCK_HOST)
    with pytest.raises(PlantLabAuthError):
        await client.async_diagnose(b"fake_image_bytes")


async def test_diagnose_rate_limit(mock_session):
    response = _make_response(429, {"code": "RATE_LIMIT_EXCEEDED"})
    response.headers = {"Retry-After": "60"}
    mock_session.post = AsyncMock(return_value=response)
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    with pytest.raises(PlantLabRateLimitError, match=re.escape("Too many requests. Try again in about 1 minute.")):
        await client.async_diagnose(b"image-bytes")


async def test_diagnose_daily_limit_reports_limit_and_wait(mock_session):
    body = {"code": "DAILY_LIMIT_EXCEEDED", "limit": 3, "used": 3, "retryAfter": 5400}
    response = _make_response(429, body)
    response.headers = {}
    mock_session.post = AsyncMock(return_value=response)
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    with pytest.raises(
        PlantLabRateLimitError, match=re.escape("Daily limit of 3 diagnoses reached. Try again in about 90 minutes")
    ):
        await client.async_diagnose(b"image-bytes")


async def test_diagnose_monthly_limit_says_monthly_not_daily(mock_session):
    body = {"code": "MONTHLY_LIMIT_EXCEEDED", "limit": 90, "retryAfter": 7200 * 24}
    response = _make_response(429, body)
    response.headers = {}
    mock_session.post = AsyncMock(return_value=response)
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    with pytest.raises(
        PlantLabRateLimitError, match=re.escape("Monthly limit of 90 diagnoses reached. Try again in about 48 hours")
    ):
        await client.async_diagnose(b"image-bytes")


async def test_diagnose_429_without_json_body_still_raises(mock_session):
    response = _make_response(429)
    response.json = AsyncMock(side_effect=ValueError("no json"))
    response.headers = {}
    mock_session.post = AsyncMock(return_value=response)
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    with pytest.raises(PlantLabRateLimitError, match=re.escape("Too many requests. Try again later.")):
        await client.async_diagnose(b"image-bytes")


async def test_diagnose_server_error(mock_session):
    mock_session.post = AsyncMock(return_value=_make_response(500))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    with pytest.raises(PlantLabConnectionError):
        await client.async_diagnose(b"fake_image_bytes")


async def test_diagnose_timeout(mock_session):
    mock_session.post = AsyncMock(side_effect=TimeoutError)
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST, timeout=1)
    with pytest.raises(PlantLabConnectionError):
        await client.async_diagnose(b"fake_image_bytes")


async def test_host_trailing_slash_stripped(mock_session):
    mock_session.get = AsyncMock(return_value=_make_response(200, {}))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, "https://api.plantlab.ai/")
    await client.async_validate()
    url = mock_session.get.call_args[0][0]
    assert not url.startswith("https://api.plantlab.ai//")


def test_user_agent_names_the_integration_and_matches_the_manifest():
    manifest = json.loads((Path(custom_components.plantlab.__file__).parent / "manifest.json").read_text())
    assert f"PlantLab-HA/{manifest['version']}" == USER_AGENT


async def test_every_request_sends_the_user_agent(mock_session):
    mock_session.get = AsyncMock(return_value=_make_response(200, {"records": []}))
    mock_session.post = AsyncMock(return_value=_make_response(200, DIAGNOSE_RESPONSE_HEALTHY))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)

    await client.async_validate()
    await client.async_diagnose(b"image-bytes")
    await client.async_get_history("2026-10-01T00:00:00Z")

    sent = [call.kwargs["headers"] for call in (*mock_session.get.call_args_list, *mock_session.post.call_args_list)]
    assert len(sent) == 3
    assert all(headers["User-Agent"] == USER_AGENT for headers in sent)
    assert all(headers["X-API-Key"] == MOCK_API_KEY for headers in sent)


def _busy_response(retry_after: str | None = "5"):
    response = _make_response(503, {"code": "SERVER_BUSY"})
    response.headers = {} if retry_after is None else {"Retry-After": retry_after}
    return response


@pytest.fixture
def sleeps(monkeypatch):
    waited: list[float] = []

    async def fake_sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr("custom_components.plantlab.api.asyncio.sleep", fake_sleep)
    return waited


async def test_diagnose_busy_then_success(mock_session, sleeps, caplog):
    caplog.set_level("INFO", logger="custom_components.plantlab.api")
    mock_session.post = AsyncMock(side_effect=[_busy_response("7"), _make_response(200, DIAGNOSE_RESPONSE_HEALTHY)])
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    result = await client.async_diagnose(b"image-bytes")
    assert result["success"] is True
    assert sleeps == [7]
    assert mock_session.post.call_count == 2
    assert "busy" in caplog.text


async def test_diagnose_busy_three_times_raises_busy(mock_session, sleeps):
    mock_session.post = AsyncMock(side_effect=[_busy_response(), _busy_response(), _busy_response()])
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    with pytest.raises(PlantLabBusyError):
        await client.async_diagnose(b"image-bytes")
    assert mock_session.post.call_count == 3
    assert sleeps == [5, 5]


@pytest.mark.parametrize("header", [None, "soon", ""])
async def test_diagnose_busy_without_usable_retry_after_waits_five(mock_session, sleeps, header):
    mock_session.post = AsyncMock(side_effect=[_busy_response(header), _make_response(200, DIAGNOSE_RESPONSE_HEALTHY)])
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    await client.async_diagnose(b"image-bytes")
    assert sleeps == [5]


async def test_diagnose_busy_wait_is_capped_at_thirty(mock_session, sleeps):
    mock_session.post = AsyncMock(side_effect=[_busy_response("600"), _make_response(200, DIAGNOSE_RESPONSE_HEALTHY)])
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    await client.async_diagnose(b"image-bytes")
    assert sleeps == [30]


async def test_diagnose_503_without_busy_code_is_not_retried(mock_session, sleeps):
    response = _make_response(503, {"code": "SERVICE_UNAVAILABLE"})
    response.headers = {"Retry-After": "5"}
    mock_session.post = AsyncMock(return_value=response)
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    with pytest.raises(PlantLabConnectionError):
        await client.async_diagnose(b"image-bytes")
    assert mock_session.post.call_count == 1
    assert sleeps == []


async def test_feedback_posts_exact_json(mock_session):
    mock_session.post = AsyncMock(return_value=_make_response(201, {"success": True}))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    parts = [{"plant_index": 0, "part": "plant_type", "correct": "tomato"}, {"plant_index": 1, "part": "health"}]
    await client.async_send_feedback("req-1", False, parts)
    assert mock_session.post.call_args.args == (f"{MOCK_HOST}/feedback",)
    assert mock_session.post.call_args.kwargs["json"] == {
        "request_id": "req-1",
        "is_accurate": False,
        "wrong_parts": parts,
    }


async def test_feedback_accurate_sends_no_wrong_parts(mock_session):
    mock_session.post = AsyncMock(return_value=_make_response(201, {"success": True}))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    await client.async_send_feedback("req-1", True, [])
    assert mock_session.post.call_args.kwargs["json"] == {"request_id": "req-1", "is_accurate": True}


async def test_feedback_invalid_feedback_raises_with_api_message(mock_session):
    body = {"code": "INVALID_FEEDBACK", "error": 'correct value "x" is not valid for part "condition"'}
    mock_session.post = AsyncMock(return_value=_make_response(400, body))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)
    with pytest.raises(PlantLabFeedbackError, match="not valid for part") as info:
        await client.async_send_feedback("req-1", False, [])
    assert info.value.code == "INVALID_FEEDBACK"


def _field_names(call) -> list[str]:
    return [options["name"] for options, _headers, _value in call.kwargs["data"]._fields]


async def test_diagnose_sends_the_second_image_and_the_installation_id(mock_session):
    mock_session.post = AsyncMock(return_value=_make_response(200, DIAGNOSE_RESPONSE_HEALTHY))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)

    await client.async_diagnose(
        b"above", "a.jpg", secondary=b"below", secondary_filename="b.png", installation_id="ha-stream"
    )

    call = mock_session.post.call_args
    assert _field_names(call) == ["image", "image_secondary", "installation_id"]
    values = {options["name"]: (headers, value) for options, headers, value in call.kwargs["data"]._fields}
    assert values["image_secondary"][1] == b"below"
    assert values["image_secondary"][0]["Content-Type"] == "image/png"
    assert values["installation_id"][1] == "ha-stream"


async def test_diagnose_without_extras_sends_only_the_image(mock_session):
    mock_session.post = AsyncMock(return_value=_make_response(200, DIAGNOSE_RESPONSE_HEALTHY))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)

    await client.async_diagnose(b"image")

    assert _field_names(mock_session.post.call_args) == ["image"]


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("INSTALLATION_ID_TIER_REQUIRED", PlantLabInstallationTierError),
        ("INSTALLATION_ID_CAP_REACHED", PlantLabInstallationCapError),
    ],
)
async def test_diagnose_tells_the_two_installation_refusals_apart(mock_session, code, error):
    mock_session.post = AsyncMock(return_value=_make_response(403, {"code": code}))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)

    with pytest.raises(error):
        await client.async_diagnose(b"image", installation_id="ha-stream")


async def test_diagnose_other_403_is_a_connection_error(mock_session):
    mock_session.post = AsyncMock(return_value=_make_response(403, {"code": "OTHER"}))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)

    with pytest.raises(PlantLabConnectionError):
        await client.async_diagnose(b"image")


async def test_history_sends_the_installation_id_since_and_cursor(mock_session):
    mock_session.get = AsyncMock(return_value=_make_response(200, {"items": []}))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)

    await client.async_get_history("2026-12-04T00:00:00Z", installation_id="ha-stream", cursor="c1")

    assert mock_session.get.call_args.kwargs["params"] == {
        "since": "2026-12-04T00:00:00Z",
        "limit": "1000",
        "installation_id": "ha-stream",
        "cursor": "c1",
    }


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"capabilities": {"max_file_size_mb": 16}}, 16 * 1024 * 1024),
        ({"capabilities": {}}, None),
        ({"capabilities": {"max_file_size_mb": "big"}}, None),
        ({"capabilities": {"max_file_size_mb": 0}}, None),
        ({}, None),
    ],
)
async def test_body_limit_comes_from_info_capabilities(mock_session, payload, expected):
    mock_session.get = AsyncMock(return_value=_make_response(200, payload))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)

    assert await client.async_get_body_limit() == expected


async def test_body_limit_is_none_when_info_is_unreadable(mock_session):
    mock_session.get = AsyncMock(side_effect=aiohttp.ClientError("down"))
    client = PlantLabApiClient(mock_session, MOCK_API_KEY, MOCK_HOST)

    assert await client.async_get_body_limit() is None
