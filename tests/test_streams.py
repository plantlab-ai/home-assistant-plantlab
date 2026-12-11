import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from freezegun import freeze_time
from homeassistant.components.button import SERVICE_PRESS
from homeassistant.core import HomeAssistant
from homeassistant.core_config import async_process_ha_core_config
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.plantlab import async_diagnose_stream
from custom_components.plantlab.api import (
    PlantLabConnectionError,
    PlantLabInstallationCapError,
    PlantLabInstallationTierError,
    PlantLabTierError,
)
from custom_components.plantlab.const import (
    CONF_API_KEY,
    CONF_CAMERA_ENTITY,
    CONF_CAMERA_SECONDARY,
    CONF_HOST,
    CONF_INSTALLATION_ID,
    CONF_INTERVAL_MINUTES,
    CONF_SICK_ENTER,
    DOMAIN,
    ISSUE_INSTALLATION_CAP,
)
from custom_components.plantlab.sensor import diagnosis_signal, primary_plant

from .conftest import DIAGNOSE_RESPONSE_HEALTHY, MOCK_API_KEY, MOCK_HOST

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
FIXTURES = Path(__file__).parent / "fixtures" / "paired"
CAMERA_IMAGE = "custom_components.plantlab._get_image_from_camera"
HEALTH = "sensor.plantlab_smoothed_health"
CLASS = "sensor.plantlab_smoothed_condition"
SICK_24H = "sensor.plantlab_sick_readings_24h"
SICK_7D = "sensor.plantlab_sick_readings_7d"


def _items(flags: list[int], end: datetime = NOW) -> list[dict]:
    count = len(flags)
    return [
        {
            "id": i,
            "class_id": "nitrogen_deficiency" if flag else "healthy",
            "is_healthy": not flag,
            "created_at": (end - timedelta(hours=count - 1 - i)).isoformat(),
        }
        for i, flag in enumerate(flags)
    ]


async def _setup(hass, entry, client):
    with patch("custom_components.plantlab.PlantLabApiClient", return_value=client):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


def _history(client, flags):
    client.async_get_history = AsyncMock(return_value={"items": _items(flags), "count": len(flags)})


@freeze_time(NOW)
async def test_smoothed_sensors_show_state_class_and_raw_counts(
    hass: HomeAssistant, mock_config_entry, mock_api_client
):
    _history(mock_api_client, [0] * 6 + [0, 0, 0, 1, 1, 1, 1])
    await _setup(hass, mock_config_entry, mock_api_client)

    assert hass.states.get(HEALTH).state == "sick"
    assert hass.states.get(HEALTH).attributes["stale"] is False
    assert hass.states.get(CLASS).state == "nitrogen_deficiency"
    assert hass.states.get(SICK_24H).state == "4"
    assert hass.states.get(SICK_7D).state == "4"


@freeze_time(NOW)
async def test_outlier_stays_healthy_and_scattered_signs_stay_visible(hass, mock_config_entry, mock_api_client):
    _history(mock_api_client, [0] * 24 + [0, 1, 0, 1, 0, 1])
    await _setup(hass, mock_config_entry, mock_api_client)

    assert hass.states.get(HEALTH).state == "healthy"
    assert hass.states.get(SICK_24H).state == "3"


@freeze_time(NOW)
async def test_option_change_reloads_and_changes_the_state(hass, mock_config_entry, mock_api_client):
    _history(mock_api_client, [0] * 6 + [0, 0, 0, 1, 1, 1])
    await _setup(hass, mock_config_entry, mock_api_client)
    assert hass.states.get(HEALTH).state != "sick"

    with patch("custom_components.plantlab.PlantLabApiClient", return_value=mock_api_client):
        hass.config_entries.async_update_entry(mock_config_entry, options={CONF_SICK_ENTER: 3})
        await hass.async_block_till_done()

    assert hass.states.get(HEALTH).state == "sick"


@freeze_time(NOW)
async def test_restart_recomputes_the_state_from_history(hass, mock_config_entry, mock_api_client):
    _history(mock_api_client, [0] * 6 + [0, 0, 0, 1, 1, 1, 1])
    await _setup(hass, mock_config_entry, mock_api_client)
    assert hass.states.get(HEALTH).state == "sick"

    with patch("custom_components.plantlab.PlantLabApiClient", return_value=mock_api_client):
        assert await hass.config_entries.async_reload(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert hass.states.get(HEALTH).state == "sick"
    assert hass.states.get(SICK_7D).state == "4"


@freeze_time(NOW)
async def test_no_reading_in_seven_days_is_unknown(hass, mock_config_entry, mock_api_client):
    mock_api_client.async_get_history = AsyncMock(return_value={"items": [], "count": 0})
    await _setup(hass, mock_config_entry, mock_api_client)

    assert hass.states.get(HEALTH).state == "unknown"


@freeze_time(NOW)
async def test_history_is_read_for_seven_days_and_follows_the_cursor(hass, mock_config_entry, mock_api_client):
    probe = {"items": [], "count": 0}
    page_one = {"items": _items([1, 1, 0]), "count": 3, "next_cursor": "c1"}
    page_two = {"items": _items([0, 0, 1]), "count": 3}
    mock_api_client.async_get_history = AsyncMock(side_effect=[probe, page_one, page_two])
    await _setup(hass, mock_config_entry, mock_api_client)

    installation_id = mock_config_entry.data[CONF_INSTALLATION_ID]
    since = (NOW - timedelta(days=7)).isoformat()
    calls = mock_api_client.async_get_history.call_args_list
    assert [call.kwargs for call in calls] == [
        {"since_iso": since, "limit": 1},
        {"since_iso": since, "limit": 1000, "installation_id": installation_id, "cursor": None},
        {"since_iso": since, "limit": 1000, "installation_id": installation_id, "cursor": "c1"},
    ]
    assert hass.states.get(SICK_7D).state == "3"


@freeze_time(NOW)
async def test_free_account_sends_no_installation_id_and_says_smoothing_needs_a_paid_plan(
    hass, mock_config_entry, mock_api_client
):
    mock_api_client.async_get_history = AsyncMock(side_effect=PlantLabTierError("free"))
    hass.config_entries.async_update_entry(mock_config_entry, options={CONF_CAMERA_ENTITY: "camera.tent"})
    await _setup(hass, mock_config_entry, mock_api_client)

    with patch(CAMERA_IMAGE, new_callable=AsyncMock, return_value=b"img"):
        await hass.services.async_call(
            "button", SERVICE_PRESS, {"entity_id": "button.plantlab_diagnose"}, blocking=True
        )

    mock_api_client.async_diagnose.assert_awaited_once_with(b"img", filename="snapshot.jpg")
    assert hass.states.get(HEALTH).state == "smoothing_needs_paid_plan"
    assert hass.states.get(HEALTH).attributes["reason"] == "smoothing_needs_paid_plan"
    assert hass.states.get(CLASS).state == "unavailable"
    assert hass.states.get(SICK_24H).state == "unavailable"
    assert hass.states.get("sensor.plantlab_health").state == "healthy"


@freeze_time(NOW)
async def test_a_tier_refusal_on_diagnose_retries_once_without_the_id(hass, mock_config_entry, mock_api_client):
    _history(mock_api_client, [0] * 6)
    mock_api_client.async_diagnose = AsyncMock(
        side_effect=[PlantLabInstallationTierError("tier"), DIAGNOSE_RESPONSE_HEALTHY, DIAGNOSE_RESPONSE_HEALTHY]
    )
    hass.config_entries.async_update_entry(mock_config_entry, options={CONF_CAMERA_ENTITY: "camera.tent"})
    await _setup(hass, mock_config_entry, mock_api_client)

    with patch(CAMERA_IMAGE, new_callable=AsyncMock, return_value=b"img"):
        for _ in range(2):
            await hass.services.async_call(
                "button", SERVICE_PRESS, {"entity_id": "button.plantlab_diagnose"}, blocking=True
            )

    installation_id = mock_config_entry.data[CONF_INSTALLATION_ID]
    calls = [call.kwargs for call in mock_api_client.async_diagnose.call_args_list]
    assert calls == [
        {"filename": "snapshot.jpg", "installation_id": installation_id},
        {"filename": "snapshot.jpg"},
        {"filename": "snapshot.jpg"},
    ]


@freeze_time(NOW)
async def test_installation_cap_raises_a_repair_issue_and_success_clears_it(hass, mock_config_entry, mock_api_client):
    _history(mock_api_client, [0] * 6)
    mock_api_client.async_diagnose = AsyncMock(side_effect=PlantLabInstallationCapError("cap"))
    hass.config_entries.async_update_entry(mock_config_entry, options={CONF_CAMERA_ENTITY: "camera.tent"})
    await _setup(hass, mock_config_entry, mock_api_client)
    issue_id = f"{ISSUE_INSTALLATION_CAP}_{mock_config_entry.data[CONF_INSTALLATION_ID]}"

    with patch(CAMERA_IMAGE, new_callable=AsyncMock, return_value=b"img"):
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                "button", SERVICE_PRESS, {"entity_id": "button.plantlab_diagnose"}, blocking=True
            )
        issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
        assert issue is not None
        assert issue.translation_key == ISSUE_INSTALLATION_CAP
        assert issue.severity == ir.IssueSeverity.ERROR

        mock_api_client.async_diagnose = AsyncMock(return_value=DIAGNOSE_RESPONSE_HEALTHY)
        await hass.services.async_call(
            "button", SERVICE_PRESS, {"entity_id": "button.plantlab_diagnose"}, blocking=True
        )

    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


@freeze_time(NOW)
async def test_second_camera_is_sent_as_image_secondary(hass, mock_config_entry, mock_api_client):
    _history(mock_api_client, [0] * 6)
    options = {CONF_CAMERA_ENTITY: "camera.above", CONF_CAMERA_SECONDARY: "camera.below"}
    hass.config_entries.async_update_entry(mock_config_entry, options=options)
    await _setup(hass, mock_config_entry, mock_api_client)

    images = {"camera.above": b"above", "camera.below": b"below"}
    with patch(CAMERA_IMAGE, new_callable=AsyncMock, side_effect=lambda _hass, entity: images[entity]):
        await hass.services.async_call(
            "button", SERVICE_PRESS, {"entity_id": "button.plantlab_diagnose"}, blocking=True
        )

    mock_api_client.async_diagnose.assert_awaited_once_with(
        b"above",
        filename="snapshot.jpg",
        secondary=b"below",
        secondary_filename="snapshot.jpg",
        installation_id=mock_config_entry.data[CONF_INSTALLATION_ID],
    )


async def test_service_sends_the_second_image_and_the_stream_id(hass, mock_config_entry, mock_api_client):
    await async_process_ha_core_config(hass, {"media_dirs": {"local": "/media"}})
    _history(mock_api_client, [0] * 6)
    await _setup(hass, mock_config_entry, mock_api_client)

    with patch("custom_components.plantlab._read_image_file", side_effect=[b"one", b"two"]):
        await hass.services.async_call(
            DOMAIN,
            "diagnose",
            {
                "image_path": "/media/a.jpg",
                "image_path_secondary": "/media/b.jpg",
                "config_entry_id": mock_config_entry.entry_id,
            },
            blocking=True,
            return_response=True,
        )

    mock_api_client.async_diagnose.assert_awaited_once_with(
        b"one",
        filename="a.jpg",
        secondary=b"two",
        secondary_filename="b.jpg",
        installation_id=mock_config_entry.data[CONF_INSTALLATION_ID],
    )


async def test_interval_schedule_diagnoses_every_interval(hass, mock_config_entry, mock_api_client, freezer):
    _history(mock_api_client, [0] * 6)
    options = {CONF_CAMERA_ENTITY: "camera.tent", CONF_INTERVAL_MINUTES: 60}
    hass.config_entries.async_update_entry(mock_config_entry, options=options)
    await _setup(hass, mock_config_entry, mock_api_client)

    with patch(CAMERA_IMAGE, new_callable=AsyncMock, return_value=b"img"):
        for _ in range(3):
            freezer.tick(timedelta(minutes=60))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()

    assert mock_api_client.async_diagnose.await_count == 3


async def test_options_form_suggests_sixty_minutes_for_a_new_stream(hass, mock_config_entry, mock_api_client):
    await _setup(hass, mock_config_entry, mock_api_client)

    form = await hass.config_entries.options.async_init(mock_config_entry.entry_id)

    suggested = {str(key): key.description["suggested_value"] for key in form["data_schema"].schema if key.description}
    assert suggested[CONF_INTERVAL_MINUTES] == 60


@freeze_time(NOW)
async def test_two_streams_under_one_account_keep_separate_ids_history_and_sensors(hass, mock_api_client):
    entries = []
    for index, camera in enumerate(("camera.a", "camera.b")):
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=f"PlantLab {index}",
            data={CONF_API_KEY: MOCK_API_KEY, CONF_HOST: MOCK_HOST, CONF_INSTALLATION_ID: f"ha-stream-{index}"},
            options={CONF_CAMERA_ENTITY: camera},
            unique_id=f"stream-{index}",
        )
        entry.add_to_hass(hass)
        entries.append(entry)

    by_id = {}

    async def history(since_iso, limit, installation_id=None, cursor=None):
        if installation_id is None:
            return {"items": [], "count": 0}
        by_id.setdefault(installation_id, 0)
        by_id[installation_id] += 1
        sick = installation_id == entries[1].data[CONF_INSTALLATION_ID]
        return {"items": _items([0] * 6 + [1] * 4 if sick else [0] * 10), "count": 10}

    mock_api_client.async_get_history = AsyncMock(side_effect=history)
    await _setup(hass, entries[0], mock_api_client)

    first_id, second_id = (entry.data[CONF_INSTALLATION_ID] for entry in entries)
    assert set(by_id) == {first_id, second_id}
    states = {hass.states.get(s).state for s in (HEALTH, f"{HEALTH}_2")}
    assert states == {"healthy", "sick"}

    with patch(CAMERA_IMAGE, new_callable=AsyncMock, return_value=b"img"):
        await hass.services.async_call(
            DOMAIN, "diagnose", {"entity_id": "camera.b"}, blocking=True, return_response=True
        )
        await hass.services.async_call(
            DOMAIN, "diagnose", {"entity_id": "camera.a"}, blocking=True, return_response=True
        )
    sent = [call.kwargs["installation_id"] for call in mock_api_client.async_diagnose.call_args_list]
    assert sent == [second_id, first_id]


@freeze_time(NOW)
async def test_one_failed_poll_keeps_the_state_and_two_make_it_unavailable(hass, mock_config_entry, mock_api_client):
    _history(mock_api_client, [0] * 6 + [1] * 4)
    await _setup(hass, mock_config_entry, mock_api_client)
    coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]["history_coordinator"]
    mock_api_client.async_get_history = AsyncMock(side_effect=PlantLabConnectionError("down"))

    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(HEALTH).state == "sick"

    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(HEALTH).state == "unavailable"

    _history(mock_api_client, [0] * 6 + [1] * 4)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(HEALTH).state == "sick"


@pytest.mark.parametrize(
    ("name", "verdict", "healthy", "lead", "views_scored"),
    [
        ("one_view", "sick", False, 0, 1),
        ("two_healthy", "healthy", True, 0, 2),
        ("two_sick", "sick", False, None, 2),
        ("discordant", "sick", False, 1, 2),
        ("routed_view_1", "healthy", True, 0, 1),
        ("unscored_view_1", "sick", False, 0, 1),
        ("refused_view_1", "sick", False, 0, 1),
    ],
)
async def test_schema_5_fixtures_parse(
    hass, mock_config_entry, mock_api_client, name, verdict, healthy, lead, views_scored
):
    payload = json.loads((FIXTURES / f"{name}.json").read_text())
    assert payload["schema_version"] == "5.0.0"
    await _setup(hass, mock_config_entry, mock_api_client)

    plant = primary_plant(payload)
    assert plant is payload["results"][payload["subject_index"]]
    assert plant["is_healthy"] is healthy
    if lead is not None:
        assert payload["lead_view"] == lead

    async_dispatcher_send(hass, diagnosis_signal(mock_config_entry.entry_id), payload)
    await hass.async_block_till_done()

    state = hass.states.get("sensor.plantlab_health")
    assert state.state == ("healthy" if healthy else "unhealthy")
    assert state.attributes["verdict"] == verdict
    assert state.attributes["views_scored"] == views_scored
    assert hass.states.get("binary_sensor.plantlab_problem").state == ("off" if healthy else "on")
    assert hass.states.get("sensor.plantlab_plant_count").state == str(len(payload["results"]))


def test_every_fixture_file_has_a_parse_case():
    covered = {mark.args[1][i][0] for mark in test_schema_5_fixtures_parse.pytestmark for i in range(len(mark.args[1]))}
    assert covered == {path.stem for path in FIXTURES.glob("*.json")}


async def test_the_subject_is_read_by_subject_index_not_by_position():
    payload = {"subject_index": 1, "results": [{"is_healthy": True}, {"is_healthy": False}]}
    assert primary_plant(payload) == {"is_healthy": False}


@freeze_time(NOW)
async def test_free_account_history_requests_carry_no_installation_id(hass, mock_config_entry, mock_api_client):
    mock_api_client.async_get_history = AsyncMock(side_effect=PlantLabTierError("free"))
    await _setup(hass, mock_config_entry, mock_api_client)

    assert mock_api_client.async_get_history.await_count == 1
    assert all("installation_id" not in call.kwargs for call in mock_api_client.async_get_history.call_args_list)


@freeze_time(NOW)
async def test_a_diagnose_tier_refusal_ends_history_reads_for_the_stream(hass, mock_config_entry, mock_api_client):
    _history(mock_api_client, [0] * 6)
    mock_api_client.async_diagnose = AsyncMock(
        side_effect=[PlantLabInstallationTierError("tier"), DIAGNOSE_RESPONSE_HEALTHY]
    )
    hass.config_entries.async_update_entry(mock_config_entry, options={CONF_CAMERA_ENTITY: "camera.tent"})
    await _setup(hass, mock_config_entry, mock_api_client)
    reads_before = mock_api_client.async_get_history.await_count

    with patch(CAMERA_IMAGE, new_callable=AsyncMock, return_value=b"img"):
        await hass.services.async_call(
            "button", SERVICE_PRESS, {"entity_id": "button.plantlab_diagnose"}, blocking=True
        )
    await hass.async_block_till_done()

    coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]["history_coordinator"]
    assert coordinator.has_history is False
    assert coordinator.update_interval is None
    assert mock_api_client.async_get_history.await_count == reads_before
    assert hass.states.get(HEALTH).state == "smoothing_needs_paid_plan"


async def test_the_action_for_a_pair_camera_sends_the_second_camera_and_the_stream_id(
    hass, mock_config_entry, mock_api_client
):
    _history(mock_api_client, [0] * 6)
    options = {CONF_CAMERA_ENTITY: "camera.above", CONF_CAMERA_SECONDARY: "camera.below"}
    hass.config_entries.async_update_entry(mock_config_entry, options=options)
    await _setup(hass, mock_config_entry, mock_api_client)

    images = {"camera.above": b"above", "camera.below": b"below"}
    with patch(CAMERA_IMAGE, new_callable=AsyncMock, side_effect=lambda _hass, entity: images[entity]):
        await hass.services.async_call(
            DOMAIN, "diagnose", {"entity_id": "camera.above"}, blocking=True, return_response=True
        )

    mock_api_client.async_diagnose.assert_awaited_once_with(
        b"above",
        filename="snapshot.jpg",
        secondary=b"below",
        secondary_filename="snapshot.jpg",
        installation_id=mock_config_entry.data[CONF_INSTALLATION_ID],
    )


async def test_the_action_for_another_camera_stays_out_of_the_stream(hass, mock_config_entry, mock_api_client):
    _history(mock_api_client, [0] * 6)
    options = {CONF_CAMERA_ENTITY: "camera.above", CONF_CAMERA_SECONDARY: "camera.below"}
    hass.config_entries.async_update_entry(mock_config_entry, options=options)
    await _setup(hass, mock_config_entry, mock_api_client)

    with patch(CAMERA_IMAGE, new_callable=AsyncMock, return_value=b"other"):
        await hass.services.async_call(
            DOMAIN, "diagnose", {"entity_id": "camera.other"}, blocking=True, return_response=True
        )

    mock_api_client.async_diagnose.assert_awaited_once_with(b"other", filename="snapshot.jpg")


async def test_the_allowlist_check_and_the_file_read_run_off_the_event_loop(hass, mock_config_entry, mock_api_client):
    await async_process_ha_core_config(hass, {"media_dirs": {"local": "/media"}})
    _history(mock_api_client, [0] * 6)
    await _setup(hass, mock_config_entry, mock_api_client)
    loop_thread = threading.get_ident()
    seen = []

    def read(path):
        seen.append(threading.get_ident())
        return b"img"

    real_is_allowed = hass.config.is_allowed_path

    def is_allowed(path):
        seen.append(threading.get_ident())
        return real_is_allowed(path)

    with (
        patch("custom_components.plantlab._read_image_file", side_effect=read),
        patch.object(hass.config, "is_allowed_path", side_effect=is_allowed),
    ):
        await hass.services.async_call(
            DOMAIN, "diagnose", {"image_path": "/media/a.jpg"}, blocking=True, return_response=True
        )

    assert len(seen) == 2
    assert loop_thread not in seen


async def test_a_capture_that_straddles_an_unload_is_dropped(hass, mock_config_entry, mock_api_client):
    _history(mock_api_client, [0] * 6)
    options = {CONF_CAMERA_ENTITY: "camera.above", CONF_CAMERA_SECONDARY: "camera.below"}
    hass.config_entries.async_update_entry(mock_config_entry, options=options)
    await _setup(hass, mock_config_entry, mock_api_client)
    entry = mock_config_entry

    async def capture(_hass, entity):
        if entity == "camera.above":
            await hass.config_entries.async_unload(entry.entry_id)
        return b"img"

    with (
        patch(CAMERA_IMAGE, new_callable=AsyncMock, side_effect=capture),
        pytest.raises(HomeAssistantError, match="reloaded"),
    ):
        await async_diagnose_stream(hass, entry)

    mock_api_client.async_diagnose.assert_not_awaited()


async def test_a_scheduled_run_for_an_unloaded_entry_does_not_raise_a_key_error(
    hass, mock_config_entry, mock_api_client
):
    _history(mock_api_client, [0] * 6)
    hass.config_entries.async_update_entry(mock_config_entry, options={CONF_CAMERA_ENTITY: "camera.tent"})
    await _setup(hass, mock_config_entry, mock_api_client)
    await hass.config_entries.async_unload(mock_config_entry.entry_id)

    with pytest.raises(HomeAssistantError, match="not loaded"):
        await async_diagnose_stream(hass, mock_config_entry)


def test_the_manifest_version_is_bumped_for_the_new_entities():
    manifest = json.loads((Path(__file__).parents[1] / "custom_components" / "plantlab" / "manifest.json").read_text())
    assert manifest["version"] == "0.13.0"


@pytest.mark.parametrize("path", ["service", "button", "stream"])
async def test_a_response_for_a_reloaded_entry_is_dropped_on_every_entry_point(
    hass, mock_config_entry, mock_api_client, path
):
    _history(mock_api_client, [0] * 6)
    hass.config_entries.async_update_entry(mock_config_entry, options={CONF_CAMERA_ENTITY: "camera.tent"})
    await _setup(hass, mock_config_entry, mock_api_client)

    async def diagnose_then_reload(*_args, **_kwargs):
        await hass.config_entries.async_reload(mock_config_entry.entry_id)
        return DIAGNOSE_RESPONSE_HEALTHY

    mock_api_client.async_diagnose = AsyncMock(side_effect=diagnose_then_reload)
    with (
        patch("custom_components.plantlab.PlantLabApiClient", return_value=mock_api_client),
        patch(CAMERA_IMAGE, new_callable=AsyncMock, return_value=b"img"),
        pytest.raises(HomeAssistantError, match="reloaded"),
    ):
        if path == "service":
            await hass.services.async_call(
                DOMAIN, "diagnose", {"entity_id": "camera.tent"}, blocking=True, return_response=True
            )
        elif path == "button":
            await hass.services.async_call(
                "button", SERVICE_PRESS, {"entity_id": "button.plantlab_diagnose"}, blocking=True
            )
        else:
            await async_diagnose_stream(hass, mock_config_entry)

    assert hass.states.get("sensor.plantlab_health").state == "unknown"
    assert hass.data[DOMAIN][mock_config_entry.entry_id]["last_request_id"] is None


async def test_either_camera_of_a_pair_captures_the_pair_in_configured_order(hass, mock_api_client):
    entries = []
    for index, (above, below) in enumerate((("camera.a1", "camera.a2"), ("camera.b1", "camera.b2"))):
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=f"PlantLab {index}",
            data={CONF_API_KEY: MOCK_API_KEY, CONF_HOST: MOCK_HOST, CONF_INSTALLATION_ID: f"ha-stream-{index}"},
            options={CONF_CAMERA_ENTITY: above, CONF_CAMERA_SECONDARY: below},
            unique_id=f"stream-{index}",
        )
        entry.add_to_hass(hass)
        entries.append(entry)
    _history(mock_api_client, [0] * 6)
    await _setup(hass, entries[0], mock_api_client)

    images = {"camera.a1": b"a1", "camera.a2": b"a2", "camera.b1": b"b1", "camera.b2": b"b2"}
    with patch(CAMERA_IMAGE, new_callable=AsyncMock, side_effect=lambda _hass, entity: images[entity]):
        await hass.services.async_call(
            DOMAIN, "diagnose", {"entity_id": "camera.b2"}, blocking=True, return_response=True
        )

    mock_api_client.async_diagnose.assert_awaited_once_with(
        b"b1",
        filename="snapshot.jpg",
        secondary=b"b2",
        secondary_filename="snapshot.jpg",
        installation_id="ha-stream-1",
    )


async def test_a_response_with_no_subject_leaves_subject_sensors_unknown(hass, mock_config_entry, mock_api_client):
    await _setup(hass, mock_config_entry, mock_api_client)
    payload = {
        "schema_version": "5.0.0",
        "species": "cannabis",
        "species_confidence": 0.9,
        "in_scope": True,
        "routed_reason": None,
        "verdict": None,
        "views_scored": 0,
        "results": [{"bbox": {"x0": 0, "y0": 0, "x1": 1, "y1": 1}, "skipped": True}],
    }

    async_dispatcher_send(hass, diagnosis_signal(mock_config_entry.entry_id), payload)
    await hass.async_block_till_done()

    for entity in (
        "sensor.plantlab_health",
        "sensor.plantlab_conditions",
        "sensor.plantlab_pests",
        "sensor.plantlab_nutrient_analysis",
        "sensor.plantlab_likely_area",
        "binary_sensor.plantlab_problem",
    ):
        assert hass.states.get(entity).state == "unknown", entity


async def test_history_is_computed_off_the_event_loop(hass, mock_config_entry, mock_api_client, monkeypatch):
    from custom_components.plantlab import coordinator as coordinator_module

    seen = []
    real = coordinator_module._compute_history_data

    def spy(items, config):
        seen.append(threading.get_ident())
        return real(items, config)

    _history(mock_api_client, [0] * 6)
    monkeypatch.setattr(coordinator_module, "_compute_history_data", spy)
    await _setup(hass, mock_config_entry, mock_api_client)

    assert seen
    assert threading.get_ident() not in seen
