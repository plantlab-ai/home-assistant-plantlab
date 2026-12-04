from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.plantlab.api import PlantLabFeedbackError
from custom_components.plantlab.const import CONF_API_KEY, CONF_HOST, DOMAIN, SERVICE_FEEDBACK

from .conftest import DIAGNOSE_RESPONSE_HEALTHY, MOCK_API_KEY, MOCK_HOST
from .test_diagnose_service import _setup_integration

DIAGNOSIS = {**DIAGNOSE_RESPONSE_HEALTHY, "request_id": "550e8400-e29b-41d4-a716-446655440000"}


async def _diagnose(hass):
    with patch("custom_components.plantlab._read_image_file", return_value=b"fake_image"):
        await hass.services.async_call(
            DOMAIN, "diagnose", {"image_path": "/media/a.jpg"}, blocking=True, return_response=True
        )


async def _feedback(hass, data):
    await hass.services.async_call(DOMAIN, SERVICE_FEEDBACK, data, blocking=True)


@pytest.fixture
def client(mock_api_client):
    mock_api_client.async_diagnose = AsyncMock(return_value=DIAGNOSIS)
    mock_api_client.async_send_feedback = AsyncMock(return_value=None)
    return mock_api_client


async def test_two_plant_correction_sends_exact_parts(hass: HomeAssistant, mock_config_entry, client):
    await _setup_integration(hass, mock_config_entry, client)
    await _feedback(
        hass,
        {
            "request_id": "req-9",
            "is_accurate": False,
            "plant_index": 1,
            "wrong_plant_type": True,
            "correct_plant_type": "tomato",
            "correct_health": "not_sure",
            "wrong_condition": True,
            "wrong_parts": [{"plant_index": 0, "part": "condition", "correct": "nitrogen_deficiency"}],
        },
    )
    client.async_send_feedback.assert_awaited_once_with(
        "req-9",
        False,
        [
            {"plant_index": 0, "part": "condition", "correct": "nitrogen_deficiency"},
            {"plant_index": 1, "part": "plant_type", "correct": "tomato"},
            {"plant_index": 1, "part": "health", "correct": "not_sure"},
            {"plant_index": 1, "part": "condition"},
        ],
    )


async def test_right_verdict_with_wrong_parts_is_refused(hass: HomeAssistant, mock_config_entry, client):
    await _setup_integration(hass, mock_config_entry, client)
    with pytest.raises(ServiceValidationError) as info:
        await _feedback(hass, {"request_id": "req-9", "is_accurate": True, "correct_plant_type": "tomato"})
    assert info.value.translation_key == "parts_need_wrong_verdict"
    client.async_send_feedback.assert_not_awaited()


async def test_accurate_verdict_sends_no_parts(hass: HomeAssistant, mock_config_entry, client):
    await _setup_integration(hass, mock_config_entry, client)
    await _feedback(hass, {"request_id": "req-9", "is_accurate": True})
    client.async_send_feedback.assert_awaited_once_with("req-9", True, [])


async def test_missing_request_id_uses_last_diagnosis(hass: HomeAssistant, mock_config_entry, client):
    await _setup_integration(hass, mock_config_entry, client)
    await _diagnose(hass)
    await _feedback(hass, {"is_accurate": True})
    client.async_send_feedback.assert_awaited_once_with(DIAGNOSIS["request_id"], True, [])


async def test_no_last_diagnosis_is_a_validation_error(hass: HomeAssistant, mock_config_entry, client):
    await _setup_integration(hass, mock_config_entry, client)
    with pytest.raises(ServiceValidationError) as info:
        await _feedback(hass, {"is_accurate": True})
    assert info.value.translation_key == "no_last_diagnosis"
    client.async_send_feedback.assert_not_awaited()


async def test_invalid_feedback_shows_as_validation_error(hass: HomeAssistant, mock_config_entry, client):
    client.async_send_feedback = AsyncMock(side_effect=PlantLabFeedbackError("INVALID_FEEDBACK", "part is wrong"))
    await _setup_integration(hass, mock_config_entry, client)
    with pytest.raises(ServiceValidationError, match="part is wrong") as info:
        await _feedback(hass, {"request_id": "req-9", "is_accurate": False, "wrong_health": True})
    assert info.value.translation_key == "invalid_feedback"


async def test_connection_error_is_a_home_assistant_error(hass: HomeAssistant, mock_config_entry, client):
    from custom_components.plantlab.api import PlantLabConnectionError

    client.async_send_feedback = AsyncMock(side_effect=PlantLabConnectionError("down"))
    await _setup_integration(hass, mock_config_entry, client)
    with pytest.raises(HomeAssistantError, match="down"):
        await _feedback(hass, {"request_id": "req-9", "is_accurate": True})


async def test_several_entries_need_a_choice(hass: HomeAssistant, mock_config_entry, client):
    second = MockConfigEntry(
        domain=DOMAIN, title="PlantLab 2", data={CONF_API_KEY: MOCK_API_KEY, CONF_HOST: MOCK_HOST}, unique_id="two"
    )
    second.add_to_hass(hass)
    await _setup_integration(hass, mock_config_entry, client)
    assert second.state is ConfigEntryState.LOADED
    with pytest.raises(ServiceValidationError) as info:
        await _feedback(hass, {"request_id": "req-9", "is_accurate": True})
    assert info.value.translation_key == "choose_entry"
