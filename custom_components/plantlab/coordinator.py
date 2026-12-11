from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

from .api import PlantLabApiClient, PlantLabAuthError, PlantLabConnectionError, PlantLabTierError
from .smoothing import HISTORY_DAYS, STATE_UNKNOWN, Smoothed, SmoothingConfig, parse_readings, smooth

_LOGGER = logging.getLogger(__name__)

HISTORY_POLL_INTERVAL = timedelta(minutes=30)
_HISTORY_FETCH_WINDOW = timedelta(days=HISTORY_DAYS)
_HISTORY_FETCH_LIMIT = 1000


_FAILED_POLLS_BEFORE_UNAVAILABLE = 2
_MAX_HISTORY_PAGES = 100


class HistoryData:
    """Counts and the smoothed state computed from the /history rows of one stream."""

    __slots__ = (
        "count_7d",
        "count_24h",
        "healthy_count_24h",
        "last_diagnosed_at",
        "smoothed",
        "tier_unavailable",
        "unhealthy_count_24h",
    )

    def __init__(
        self,
        *,
        count_24h: int,
        healthy_count_24h: int,
        unhealthy_count_24h: int,
        count_7d: int,
        last_diagnosed_at: str | None,
        tier_unavailable: bool,
        smoothed: Smoothed | None = None,
    ) -> None:
        self.count_24h = count_24h
        self.healthy_count_24h = healthy_count_24h
        self.unhealthy_count_24h = unhealthy_count_24h
        self.count_7d = count_7d
        self.last_diagnosed_at = last_diagnosed_at
        self.tier_unavailable = tier_unavailable
        self.smoothed = smoothed or Smoothed(STATE_UNKNOWN, None, False, 0, 0, 0)

    @classmethod
    def unavailable(cls) -> HistoryData:
        return cls(
            count_24h=0,
            healthy_count_24h=0,
            unhealthy_count_24h=0,
            count_7d=0,
            last_diagnosed_at=None,
            tier_unavailable=True,
        )

    @classmethod
    def empty(cls) -> HistoryData:
        return cls(
            count_24h=0,
            healthy_count_24h=0,
            unhealthy_count_24h=0,
            count_7d=0,
            last_diagnosed_at=None,
            tier_unavailable=False,
        )


def _compute_history_data(items: list[dict], config: SmoothingConfig | None = None) -> HistoryData:
    now = datetime.now(tz=UTC)
    readings = parse_readings(items)
    smoothed = smooth(readings, now, config or SmoothingConfig())
    cutoff_24h = now - timedelta(hours=24)
    last_day = [reading for reading in readings if reading.at >= cutoff_24h]
    last_at = max((reading.at for reading in readings), default=None)
    return HistoryData(
        count_24h=len(last_day),
        healthy_count_24h=sum(not reading.sick for reading in last_day),
        unhealthy_count_24h=sum(reading.sick for reading in last_day),
        count_7d=len(readings),
        last_diagnosed_at=last_at.isoformat() if last_at else None,
        tier_unavailable=False,
        smoothed=smoothed,
    )


class HistoryCoordinator(DataUpdateCoordinator[HistoryData]):
    """Polls /history for one stream every 30 minutes, smooths it, and stops on a tier denial."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: PlantLabApiClient,
        installation_id: str | None = None,
        config: SmoothingConfig | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="PlantLab history",
            config_entry=entry,
            update_interval=HISTORY_POLL_INTERVAL,
        )
        self._client = client
        self._installation_id = installation_id
        self._config = config or SmoothingConfig()
        self._tier_unavailable_logged = False
        self._failed_polls = 0
        self._history_confirmed = False

    @property
    def has_history(self) -> bool:
        return self.data is not None and not self.data.tier_unavailable

    def mark_installation_refused(self) -> None:
        """/diagnose refused installation_id: the stream has no history, so read none and send no ID."""
        self.update_interval = None
        self._history_confirmed = False
        self.async_set_updated_data(HistoryData.unavailable())

    async def _fetch_items(self, since: str) -> list[dict]:
        if not self._history_confirmed:
            await self._client.async_get_history(since_iso=since, limit=1)
            self._history_confirmed = True
        items: list[dict] = []
        cursor: str | None = None
        for _ in range(_MAX_HISTORY_PAGES):
            payload = await self._client.async_get_history(
                since_iso=since,
                limit=_HISTORY_FETCH_LIMIT,
                installation_id=self._installation_id,
                cursor=cursor,
            )
            items.extend(payload.get("items", []))
            cursor = payload.get("next_cursor")
            if not cursor:
                break
        return items

    async def _async_update_data(self) -> HistoryData:
        since = (datetime.now(tz=UTC) - _HISTORY_FETCH_WINDOW).isoformat()
        try:
            items = await self._fetch_items(since)
        except PlantLabAuthError as err:
            raise ConfigEntryAuthFailed("PlantLab API key is invalid") from err
        except PlantLabTierError:
            self.update_interval = None
            self._history_confirmed = False
            self._failed_polls = 0
            if not self._tier_unavailable_logged:
                _LOGGER.info(
                    "PlantLab history not available (free tier or training opt-in disabled). "
                    "Sensor will report tier_unavailable=true. Polling stops until the integration reloads."
                )
                self._tier_unavailable_logged = True
            return HistoryData.unavailable()
        except PlantLabConnectionError as err:
            self._failed_polls += 1
            if self.data is not None and self._failed_polls < _FAILED_POLLS_BEFORE_UNAVAILABLE:
                _LOGGER.warning("PlantLab history poll failed, keeping the last state: %s", err)
                return self.data
            raise UpdateFailed(f"Error fetching PlantLab history: {err}") from err

        self._failed_polls = 0
        self.update_interval = HISTORY_POLL_INTERVAL
        self._tier_unavailable_logged = False
        return await self.hass.async_add_executor_job(_compute_history_data, items, self._config)
