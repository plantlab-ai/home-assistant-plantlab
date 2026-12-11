import voluptuous as vol
from homeassistant import config_entries, data_entry_flow
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import PlantLabApiClient, PlantLabAuthError, PlantLabConnectionError
from .const import (
    CONF_API_KEY,
    CONF_CAMERA_ENTITY,
    CONF_CAMERA_SECONDARY,
    CONF_DAILY_TIME,
    CONF_HOST,
    CONF_INSTALLATION_ID,
    CONF_INTERVAL_MINUTES,
    CONF_MIN_READINGS,
    CONF_SICK_ENTER,
    CONF_SICK_LEAVE,
    CONF_SICK_SPAN_HOURS,
    CONF_SICK_WINDOW,
    CONF_WARN_ENTER_COUNT,
    CONF_WARN_ENTER_SHARE,
    CONF_WARN_LEAVE_SHARE,
    CONF_WARN_WINDOW_HOURS,
    DEFAULT_HOST,
    DEFAULT_INTERVAL_MINUTES,
    DOMAIN,
    new_installation_id,
)
from .smoothing import SmoothingConfig

SMOOTHING_SECTION = "smoothing"
_DEFAULTS = SmoothingConfig()


class PlantLabConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return PlantLabOptionsFlow()

    async def async_step_reauth(self, entry_data):
        """Ask the user to replace an invalid API key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Validate and save a replacement API key."""
        entry = self._get_reauth_entry()

        errors = {}
        if user_input is not None:
            client = PlantLabApiClient(
                session=async_get_clientsession(self.hass),
                api_key=user_input[CONF_API_KEY],
                host=entry.data.get(CONF_HOST, DEFAULT_HOST),
            )
            try:
                await client.async_validate()
            except PlantLabAuthError:
                errors["base"] = "invalid_auth"
            except PlantLabConnectionError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={CONF_API_KEY: user_input[CONF_API_KEY]},
                    reason="reauth_successful",
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_KEY): str}),
            errors=errors,
        )

    async def async_step_user(self, user_input=None):
        errors = {}

        if user_input is not None:
            installation_id = new_installation_id()
            await self.async_set_unique_id(installation_id)

            client = PlantLabApiClient(
                session=async_get_clientsession(self.hass),
                api_key=user_input[CONF_API_KEY],
                host=user_input.get(CONF_HOST, DEFAULT_HOST),
            )
            try:
                await client.async_validate()
            except PlantLabAuthError:
                errors["base"] = "invalid_auth"
            except PlantLabConnectionError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title="PlantLab",
                    data={**user_input, CONF_INSTALLATION_ID: installation_id},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_API_KEY): str,
                    vol.Optional(CONF_HOST, default=DEFAULT_HOST): str,
                }
            ),
            errors=errors,
        )


def _number(minimum: float, maximum: float, step: float = 1) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(min=minimum, max=maximum, step=step, mode=selector.NumberSelectorMode.BOX)
    )


_SMOOTHING_FIELDS = {
    CONF_SICK_ENTER: (_DEFAULTS.sick_enter, _number(1, 100)),
    CONF_SICK_WINDOW: (_DEFAULTS.sick_window, _number(1, 100)),
    CONF_SICK_SPAN_HOURS: (_DEFAULTS.sick_span_hours, _number(1, 168)),
    CONF_SICK_LEAVE: (_DEFAULTS.sick_leave, _number(0, 100)),
    CONF_WARN_ENTER_COUNT: (_DEFAULTS.warn_enter_count, _number(1, 1000)),
    CONF_WARN_ENTER_SHARE: (_DEFAULTS.warn_enter_share, _number(0, 1, 0.01)),
    CONF_WARN_LEAVE_SHARE: (_DEFAULTS.warn_leave_share, _number(0, 1, 0.01)),
    CONF_WARN_WINDOW_HOURS: (_DEFAULTS.warn_window_hours, _number(1, 168)),
    CONF_MIN_READINGS: (_DEFAULTS.min_readings, _number(1, 1000)),
}
_INT_FIELDS = {
    CONF_SICK_ENTER,
    CONF_SICK_WINDOW,
    CONF_SICK_LEAVE,
    CONF_WARN_ENTER_COUNT,
    CONF_MIN_READINGS,
}


class PlantLabOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        options = self.config_entry.options
        if user_input is not None:
            smoothing = user_input.pop(SMOOTHING_SECTION, {})
            for key, value in smoothing.items():
                user_input[key] = int(value) if key in _INT_FIELDS else float(value)
            if CONF_INTERVAL_MINUTES in user_input:
                user_input[CONF_INTERVAL_MINUTES] = int(user_input[CONF_INTERVAL_MINUTES])
            return self.async_create_entry(data=user_input)

        suggested = dict(options)
        if not options.get(CONF_CAMERA_ENTITY):
            suggested.setdefault(CONF_INTERVAL_MINUTES, DEFAULT_INTERVAL_MINUTES)
        for key, (default, _) in _SMOOTHING_FIELDS.items():
            suggested.setdefault(key, default)
        schema = vol.Schema(
            {
                vol.Optional(CONF_CAMERA_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="camera")
                ),
                vol.Optional(CONF_CAMERA_SECONDARY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="camera")
                ),
                vol.Optional(CONF_DAILY_TIME): selector.TimeSelector(),
                vol.Optional(CONF_INTERVAL_MINUTES): _number(1, 1440),
                vol.Optional(SMOOTHING_SECTION, default={}): data_entry_flow.section(
                    vol.Schema({vol.Optional(key): number for key, (_, number) in _SMOOTHING_FIELDS.items()}),
                    {"collapsed": True},
                ),
            }
        )
        suggested[SMOOTHING_SECTION] = {key: suggested[key] for key in _SMOOTHING_FIELDS}
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
        )
