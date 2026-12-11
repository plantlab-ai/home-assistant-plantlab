import io
import os
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.exceptions import HomeAssistantError
from PIL import Image

from custom_components.plantlab.const import DOMAIN
from custom_components.plantlab.imagefit import (
    FALLBACK_BODY_LIMIT,
    MULTIPART_RESERVE,
    fit_image,
    fit_images,
    share_per_image,
)

from .test_streams import _history, _setup


def _jpeg(width: int, height: int, noise: bool = False, pad: int = 0) -> bytes:
    image = (
        Image.frombytes("RGB", (width, height), os.urandom(width * height * 3))
        if noise
        else Image.new("RGB", (width, height), (30, 120, 40))
    )
    out = io.BytesIO()
    image.save(out, "JPEG", quality=95)
    return out.getvalue() + b"\0" * pad


def _frame(size: int = 5_400_000) -> bytes:
    data = _jpeg(640, 480, pad=size)
    assert size < len(data) < size + 200_000
    return data


def test_a_frame_under_its_share_is_returned_unchanged():
    data = _jpeg(640, 480)
    assert fit_image(data, "a.jpg", share_per_image(2)) == (data, "a.jpg")
    big = _frame()
    assert fit_images([(big, "a.jpg")]) == [(big, "a.jpg")]


def test_two_plantcam_frames_are_sent_unchanged():
    frames = [(_frame(), "above.jpg"), (_frame(), "below.jpg")]
    assert fit_images(frames) == frames


def test_two_17_mb_frames_are_fitted_under_their_share():
    frames = [(_frame(17_000_000), "above.jpg"), (_frame(17_000_000), "below.jpg")]
    fitted = fit_images(frames)
    assert all(len(data) <= share_per_image(2) for data, _ in fitted)
    assert sum(len(data) for data, _ in fitted) + MULTIPART_RESERVE <= FALLBACK_BODY_LIMIT
    for data, _ in fitted:
        assert Image.open(io.BytesIO(data)).size == (640, 480)


def test_a_single_frame_over_the_whole_budget_is_fitted():
    data = _frame(34_000_000)
    assert len(data) > share_per_image(1)
    fitted, name = fit_images([(data, "big.jpg")])[0]
    assert len(fitted) <= share_per_image(1)
    assert name == "big.jpg"


def test_a_single_31_mb_frame_fits_the_budget_and_is_sent_unchanged():
    data = _frame(31_000_000)
    assert fit_images([(data, "big.jpg")]) == [(data, "big.jpg")]


def test_a_noisy_frame_is_shrunk_by_quality_then_size():
    data = _jpeg(900, 900, noise=True)
    share = len(data) // 4
    fitted, name = fit_image(data, "n.png", share)
    assert len(fitted) <= share
    assert name == "n.jpg"
    assert Image.open(io.BytesIO(fitted)).format == "JPEG"


def test_an_unreadable_oversize_frame_fails_loudly():
    with pytest.raises(HomeAssistantError):
        fit_image(b"x" * 100, "bad.jpg", 10)


async def test_the_sent_pair_of_17_mb_frames_fits_the_body(hass: HomeAssistant, mock_config_entry, mock_api_client):
    await async_process_ha_core_config(hass, {"media_dirs": {"local": "/media"}})
    _history(mock_api_client, [0] * 6)
    await _setup(hass, mock_config_entry, mock_api_client)

    with patch("custom_components.plantlab._read_image_file", side_effect=[_frame(17_000_000), _frame(17_000_000)]):
        await hass.services.async_call(
            DOMAIN,
            "diagnose",
            {"image_path": "/media/a.jpg", "image_path_secondary": "/media/b.jpg"},
            blocking=True,
            return_response=True,
        )

    call = mock_api_client.async_diagnose.await_args
    assert len(call.args[0]) + len(call.kwargs["secondary"]) + MULTIPART_RESERVE <= FALLBACK_BODY_LIMIT


def test_one_4_mb_frame_passes_unchanged_alone_and_in_a_pair():
    data = _jpeg(640, 480, pad=4_000_000)
    assert 3_900_000 < len(data) < 4_200_000
    assert fit_images([(data, "a.jpg")]) == [(data, "a.jpg")]
    assert fit_images([(data, "a.jpg"), (data, "b.jpg")]) == [(data, "a.jpg"), (data, "b.jpg")]


def test_fitting_applies_the_exif_orientation_before_re_encoding():
    image = Image.new("RGB", (100, 50), (200, 30, 30))
    exif = Image.Exif()
    exif[0x0112] = 6
    out = io.BytesIO()
    image.save(out, "JPEG", exif=exif)
    data = out.getvalue() + b"\0" * 20_000
    assert Image.open(io.BytesIO(data)).getexif()[0x0112] == 6

    fitted, _ = fit_image(data, "tilted.jpg", 10_000)

    result = Image.open(io.BytesIO(fitted))
    assert result.size == (50, 100)
    assert result.getexif().get(0x0112) in (None, 1)


async def test_the_budget_comes_from_info_and_covers_the_whole_request(hass, mock_config_entry, mock_api_client):
    await async_process_ha_core_config(hass, {"media_dirs": {"local": "/media"}})
    mock_api_client.async_get_body_limit = AsyncMock(return_value=16 * 1024 * 1024)
    _history(mock_api_client, [0] * 6)
    await _setup(hass, mock_config_entry, mock_api_client)

    with patch("custom_components.plantlab._read_image_file", side_effect=[_frame(9 * 1024 * 1024)] * 2):
        await hass.services.async_call(
            DOMAIN,
            "diagnose",
            {"image_path": "/media/a.jpg", "image_path_secondary": "/media/b.jpg"},
            blocking=True,
            return_response=True,
        )

    call = mock_api_client.async_diagnose.await_args
    sent = len(call.args[0]) + len(call.kwargs["secondary"])
    assert sent + MULTIPART_RESERVE <= 16 * 1024 * 1024
