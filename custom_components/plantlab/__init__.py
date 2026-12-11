import logging
from datetime import timedelta

import voluptuous as vol
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_change, async_track_time_interval
from homeassistant.helpers.translation import async_get_translations

from .api import (
    PlantLabApiClient,
    PlantLabAuthError,
    PlantLabBusyError,
    PlantLabConnectionError,
    PlantLabFeedbackError,
    PlantLabInstallationCapError,
    PlantLabInstallationTierError,
    PlantLabRateLimitError,
)
from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_CORRECT_CONDITION,
    ATTR_CORRECT_HEALTH,
    ATTR_CORRECT_PLANT_TYPE,
    ATTR_ENTITY_ID,
    ATTR_IMAGE_PATH,
    ATTR_IS_ACCURATE,
    ATTR_PLANT_INDEX,
    ATTR_REQUEST_ID,
    ATTR_WRONG_CONDITION,
    ATTR_WRONG_HEALTH,
    ATTR_WRONG_PARTS,
    ATTR_WRONG_PLANT_TYPE,
    CONF_API_KEY,
    CONF_CAMERA_ENTITY,
    CONF_CAMERA_SECONDARY,
    CONF_DAILY_TIME,
    CONF_FIRST_RUN_NOTIFIED,
    CONF_HOST,
    CONF_INSTALLATION_ID,
    CONF_INTERVAL_MINUTES,
    DEFAULT_HOST,
    DOMAIN,
    ISSUE_INSTALLATION_CAP,
    OPTIONS_URL,
    SERVICE_DIAGNOSE,
    SERVICE_FEEDBACK,
    new_installation_id,
)
from .coordinator import HistoryCoordinator
from .imagefit import FALLBACK_BODY_LIMIT, fit_images, share_per_image
from .sensor import diagnosis_signal
from .smoothing import SmoothingConfig

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor", "binary_sensor", "button"]

ENTRY_KEY_CLIENT = "client"
ENTRY_KEY_HISTORY_COORDINATOR = "history_coordinator"
ENTRY_KEY_UNSUB_SCHEDULE = "unsub_schedule"
ENTRY_KEY_LAST_REQUEST_ID = "last_request_id"
ENTRY_KEY_BODY_LIMIT = "body_limit"
ENTRY_KEY_ENTRY_ID = "entry_id"
ENTRY_KEY_INSTALLATION_ID = "installation_id"

ATTR_ENTITY_ID_SECONDARY = "entity_id_secondary"
ATTR_IMAGE_PATH_SECONDARY = "image_path_secondary"
DIAGNOSE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
        vol.Optional(ATTR_IMAGE_PATH): cv.string,
        vol.Optional(ATTR_ENTITY_ID_SECONDARY): cv.entity_id,
        vol.Optional(ATTR_IMAGE_PATH_SECONDARY): cv.string,
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
    }
)
FEEDBACK_NOT_SURE = "not_sure"
FEEDBACK_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_IS_ACCURATE): cv.boolean,
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_REQUEST_ID): cv.string,
        vol.Optional(ATTR_PLANT_INDEX): vol.All(vol.Coerce(int), vol.Range(min=0, max=11)),
        vol.Optional(ATTR_WRONG_PLANT_TYPE): cv.boolean,
        vol.Optional(ATTR_CORRECT_PLANT_TYPE): cv.string,
        vol.Optional(ATTR_WRONG_HEALTH): cv.boolean,
        vol.Optional(ATTR_CORRECT_HEALTH): vol.In(["healthy", "sick", FEEDBACK_NOT_SURE]),
        vol.Optional(ATTR_WRONG_CONDITION): cv.boolean,
        vol.Optional(ATTR_CORRECT_CONDITION): cv.string,
        vol.Optional(ATTR_WRONG_PARTS): [dict],
    }
)
_PART_FIELDS = (
    ("plant_type", ATTR_WRONG_PLANT_TYPE, ATTR_CORRECT_PLANT_TYPE),
    ("health", ATTR_WRONG_HEALTH, ATTR_CORRECT_HEALTH),
    ("condition", ATTR_WRONG_CONDITION, ATTR_CORRECT_CONDITION),
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    client = PlantLabApiClient(
        session=async_get_clientsession(hass),
        api_key=entry.data[CONF_API_KEY],
        host=entry.data.get(CONF_HOST, DEFAULT_HOST),
    )
    installation_id = entry.data.get(CONF_INSTALLATION_ID)
    if not installation_id:
        installation_id = new_installation_id()
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_INSTALLATION_ID: installation_id})
    history_coordinator = HistoryCoordinator(
        hass, entry, client, installation_id, SmoothingConfig.from_options(entry.options)
    )
    await history_coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})
    entry_data = {
        ENTRY_KEY_CLIENT: client,
        ENTRY_KEY_HISTORY_COORDINATOR: history_coordinator,
        ENTRY_KEY_UNSUB_SCHEDULE: None,
        ENTRY_KEY_LAST_REQUEST_ID: None,
        ENTRY_KEY_ENTRY_ID: entry.entry_id,
        ENTRY_KEY_BODY_LIMIT: await client.async_get_body_limit() or FALLBACK_BODY_LIMIT,
        ENTRY_KEY_INSTALLATION_ID: installation_id,
    }
    hass.data[DOMAIN][entry.entry_id] = entry_data

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def handle_diagnose(call: ServiceCall) -> ServiceResponse:
        entity_id = call.data.get(ATTR_ENTITY_ID)
        image_path = call.data.get(ATTR_IMAGE_PATH)

        if not entity_id and not image_path:
            raise ServiceValidationError("Must provide either entity_id (camera) or image_path")

        target, in_stream = _diagnose_target(hass, call.data.get(ATTR_CONFIG_ENTRY_ID), entity_id)
        secondary_entity = call.data.get(ATTR_ENTITY_ID_SECONDARY)
        secondary_path = call.data.get(ATTR_IMAGE_PATH_SECONDARY)
        if in_stream and not secondary_entity and not secondary_path:
            options = _entry_options(hass, target[ENTRY_KEY_ENTRY_ID])
            secondary_entity = options.get(CONF_CAMERA_SECONDARY)
            if secondary_entity and entity_id == secondary_entity:
                entity_id = options.get(CONF_CAMERA_ENTITY)

        image_bytes, filename = await _get_image(hass, entity_id, image_path)
        secondary = None
        secondary_filename = "snapshot.jpg"
        if secondary_entity or secondary_path:
            secondary, secondary_filename = await _get_image(hass, secondary_entity, secondary_path)

        return await async_run_diagnosis(
            hass, target, image_bytes, filename, secondary, secondary_filename, in_stream=in_stream
        )

    if not hass.services.has_service(DOMAIN, SERVICE_DIAGNOSE):
        hass.services.async_register(
            DOMAIN,
            SERVICE_DIAGNOSE,
            handle_diagnose,
            schema=DIAGNOSE_SCHEMA,
            supports_response=SupportsResponse.ONLY,
        )

    async def handle_feedback(call: ServiceCall) -> None:
        await _async_handle_feedback(hass, call)

    if not hass.services.has_service(DOMAIN, SERVICE_FEEDBACK):
        hass.services.async_register(DOMAIN, SERVICE_FEEDBACK, handle_feedback, schema=FEEDBACK_SCHEMA)

    _setup_schedules(hass, entry, entry_data)
    await _notify_first_run(hass, entry)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _stream_installation_id(entry_data: dict) -> str | None:
    if not entry_data[ENTRY_KEY_HISTORY_COORDINATOR].has_history:
        return None
    return entry_data[ENTRY_KEY_INSTALLATION_ID]


def _stream_issue_id(entry_data: dict) -> str:
    return f"{ISSUE_INSTALLATION_CAP}_{entry_data[ENTRY_KEY_INSTALLATION_ID]}"


async def async_run_diagnosis(
    hass: HomeAssistant,
    entry_data: dict,
    image_bytes: bytes,
    filename: str,
    secondary: bytes | None = None,
    secondary_filename: str = "snapshot.jpg",
    in_stream: bool = True,
) -> dict:
    """Send the image or image pair to PlantLab and update the sensors. Shared by the service, the button, and the schedule.

    An ad hoc diagnosis (in_stream False) carries no installation_id, so it stays out of the stream's history."""
    client = entry_data[ENTRY_KEY_CLIENT]
    images = [(image_bytes, filename)]
    if secondary is not None:
        images.append((secondary, secondary_filename))
    body_limit = entry_data[ENTRY_KEY_BODY_LIMIT]
    if any(len(data) > share_per_image(len(images), body_limit) for data, _ in images):
        images = await hass.async_add_executor_job(fit_images, images, body_limit)
    image_bytes, filename = images[0]
    kwargs: dict = {"filename": filename}
    if secondary is not None:
        secondary, secondary_filename = images[1]
        kwargs["secondary"] = secondary
        kwargs["secondary_filename"] = secondary_filename
    installation_id = _stream_installation_id(entry_data) if in_stream else None
    if installation_id:
        kwargs["installation_id"] = installation_id
    try:
        try:
            _ensure_current(hass, entry_data)
            result = await client.async_diagnose(image_bytes, **kwargs)
        except PlantLabInstallationTierError:
            entry_data[ENTRY_KEY_HISTORY_COORDINATOR].mark_installation_refused()
            kwargs.pop("installation_id", None)
            _ensure_current(hass, entry_data)
            result = await client.async_diagnose(image_bytes, **kwargs)
    except PlantLabInstallationCapError as err:
        ir.async_create_issue(
            hass,
            DOMAIN,
            _stream_issue_id(entry_data),
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_INSTALLATION_CAP,
        )
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="installation_cap_reached") from err
    except PlantLabAuthError as err:
        raise HomeAssistantError(f"Authentication failed: {err}") from err
    except PlantLabRateLimitError as err:
        raise HomeAssistantError(str(err)) from err
    except PlantLabBusyError as err:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="server_busy") from err
    except PlantLabConnectionError as err:
        raise HomeAssistantError(f"PlantLab API error: {err}") from err

    _ensure_current(hass, entry_data)
    if "installation_id" in kwargs:
        ir.async_delete_issue(hass, DOMAIN, _stream_issue_id(entry_data))
    entry_data[ENTRY_KEY_LAST_REQUEST_ID] = result.get("request_id")
    async_dispatcher_send(hass, diagnosis_signal(entry_data[ENTRY_KEY_ENTRY_ID]), result)
    return result


def _ensure_current(hass: HomeAssistant, entry_data: dict) -> None:
    if hass.data.get(DOMAIN, {}).get(entry_data[ENTRY_KEY_ENTRY_ID]) is not entry_data:
        raise HomeAssistantError("The PlantLab entry was reloaded during the diagnosis, so the photos were dropped")


def _diagnose_target(hass: HomeAssistant, entry_id: str | None, camera_entity_id: str | None) -> tuple[dict, bool]:
    """Return the entry to diagnose with and whether the diagnosis belongs to one of its streams."""
    entries = hass.data.get(DOMAIN, {})
    if entry_id:
        return _feedback_entry_data(hass, entry_id), True
    matches = [
        entry_data
        for config_entry_id, entry_data in entries.items()
        if camera_entity_id
        and camera_entity_id
        in (
            _entry_options(hass, config_entry_id).get(CONF_CAMERA_ENTITY),
            _entry_options(hass, config_entry_id).get(CONF_CAMERA_SECONDARY),
        )
    ]
    if len(matches) == 1:
        return matches[0], True
    if not matches and len(entries) == 1:
        return next(iter(entries.values())), False
    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="choose_entry")


def _entry_options(hass: HomeAssistant, entry_id: str) -> dict:
    entry = hass.config_entries.async_get_entry(entry_id)
    return entry.options if entry else {}


def _feedback_entry_data(hass: HomeAssistant, entry_id: str | None) -> dict:
    entries = hass.data.get(DOMAIN, {})
    if entry_id:
        if entry_id not in entries:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_entry")
        return entries[entry_id]
    if len(entries) != 1:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="choose_entry")
    return next(iter(entries.values()))


def _wrong_parts(data: dict) -> list[dict]:
    parts: list[dict] = list(data.get(ATTR_WRONG_PARTS) or [])
    plant_index = int(data.get(ATTR_PLANT_INDEX, 0))
    for part, wrong_key, correct_key in _PART_FIELDS:
        correct = data.get(correct_key)
        if not data.get(wrong_key) and not correct:
            continue
        entry = {"plant_index": plant_index, "part": part}
        if correct:
            entry["correct"] = correct
        parts.append(entry)
    return parts


async def _async_handle_feedback(hass: HomeAssistant, call: ServiceCall) -> None:
    entry_data = _feedback_entry_data(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
    request_id = call.data.get(ATTR_REQUEST_ID) or entry_data[ENTRY_KEY_LAST_REQUEST_ID]
    if not request_id:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_last_diagnosis")
    is_accurate = call.data[ATTR_IS_ACCURATE]
    wrong_parts = _wrong_parts(call.data)
    if is_accurate and wrong_parts:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="parts_need_wrong_verdict")
    try:
        await entry_data[ENTRY_KEY_CLIENT].async_send_feedback(request_id, is_accurate, wrong_parts)
    except PlantLabAuthError as err:
        raise HomeAssistantError(f"Authentication failed: {err}") from err
    except PlantLabRateLimitError as err:
        raise HomeAssistantError(str(err)) from err
    except PlantLabFeedbackError as err:
        key = "feedback_request_not_found" if err.code == "REQUEST_NOT_FOUND" else "invalid_feedback"
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=key, translation_placeholders={"reason": str(err)}
        ) from err
    except PlantLabConnectionError as err:
        raise HomeAssistantError(f"PlantLab API error: {err}") from err


async def async_diagnose_stream(hass: HomeAssistant, entry: ConfigEntry) -> dict:
    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if entry_data is None:
        raise HomeAssistantError("The PlantLab entry is not loaded")
    camera_entity_id = entry.options[CONF_CAMERA_ENTITY]
    secondary_entity_id = entry.options.get(CONF_CAMERA_SECONDARY)

    image_bytes = await _get_image_from_camera(hass, camera_entity_id)
    secondary = await _get_image_from_camera(hass, secondary_entity_id) if secondary_entity_id else None
    return await async_run_diagnosis(hass, entry_data, image_bytes, "snapshot.jpg", secondary, "snapshot.jpg")


def _setup_schedules(hass: HomeAssistant, entry: ConfigEntry, entry_data: dict) -> None:
    camera_entity_id = entry.options.get(CONF_CAMERA_ENTITY)
    daily_time = entry.options.get(CONF_DAILY_TIME)
    interval_minutes = entry.options.get(CONF_INTERVAL_MINUTES)
    if not camera_entity_id or not (daily_time or interval_minutes):
        return

    async def run_scheduled_diagnosis(_now) -> None:
        try:
            await async_diagnose_stream(hass, entry)
        except HomeAssistantError as err:
            _LOGGER.warning("Scheduled PlantLab diagnosis failed: %s", err)

    unsubs = []
    if daily_time:
        hour, minute, second = (int(part) for part in daily_time.split(":"))
        unsubs.append(async_track_time_change(hass, run_scheduled_diagnosis, hour=hour, minute=minute, second=second))
    if interval_minutes:
        unsubs.append(
            async_track_time_interval(hass, run_scheduled_diagnosis, timedelta(minutes=int(interval_minutes)))
        )

    def unsubscribe() -> None:
        for unsub in unsubs:
            unsub()

    entry_data[ENTRY_KEY_UNSUB_SCHEDULE] = unsubscribe


async def _notify_first_run(hass: HomeAssistant, entry: ConfigEntry) -> None:
    notification_id = f"{DOMAIN}_first_diagnosis_{entry.entry_id}"
    if entry.options.get(CONF_CAMERA_ENTITY) and (
        entry.options.get(CONF_DAILY_TIME) or entry.options.get(CONF_INTERVAL_MINUTES)
    ):
        persistent_notification.async_dismiss(hass, notification_id)
        return
    if entry.data.get(CONF_FIRST_RUN_NOTIFIED):
        return

    texts = await async_get_translations(hass, hass.config.language, "exceptions", integrations={DOMAIN})
    prefix = f"component.{DOMAIN}.exceptions."
    persistent_notification.async_create(
        hass,
        texts[f"{prefix}first_diagnosis_body.message"].replace("{options_url}", OPTIONS_URL),
        title=texts[f"{prefix}first_diagnosis_title.message"],
        notification_id=notification_id,
    )
    hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_FIRST_RUN_NOTIFIED: True})


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok and DOMAIN in hass.data:
        entry_data = hass.data[DOMAIN].pop(entry.entry_id, None)
        if entry_data and entry_data[ENTRY_KEY_UNSUB_SCHEDULE]:
            entry_data[ENTRY_KEY_UNSUB_SCHEDULE]()
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, SERVICE_DIAGNOSE)
            hass.services.async_remove(DOMAIN, SERVICE_FEEDBACK)
            hass.data.pop(DOMAIN)
    return unload_ok


async def _get_image(hass: HomeAssistant, entity_id: str | None, image_path: str | None) -> tuple[bytes, str]:
    if entity_id:
        return await _get_image_from_camera(hass, entity_id), "snapshot.jpg"
    image_bytes = await hass.async_add_executor_job(_read_allowed_image_file, hass, image_path)
    return image_bytes, image_path.rsplit("/", 1)[-1] if "/" in image_path else image_path


def _read_allowed_image_file(hass: HomeAssistant, path: str) -> bytes:
    if not hass.config.is_allowed_path(path):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="path_not_allowed",
            translation_placeholders={"path": path},
        )
    return _read_image_file(path)


async def _get_image_from_camera(hass: HomeAssistant, entity_id: str) -> bytes:
    from homeassistant.components.camera import async_get_image

    try:
        image = await async_get_image(hass, entity_id)
        return image.content
    except HomeAssistantError:
        raise
    except Exception as err:
        raise HomeAssistantError(f"Failed to get image from camera {entity_id}: {err}") from err


def _read_image_file(path: str) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError as err:
        raise HomeAssistantError(f"Image file not found: {path}") from err
    except OSError as err:
        raise HomeAssistantError(f"Error reading image file {path}: {err}") from err
