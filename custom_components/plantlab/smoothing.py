from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from .const import (
    CONF_MIN_READINGS,
    CONF_SICK_ENTER,
    CONF_SICK_LEAVE,
    CONF_SICK_SPAN_HOURS,
    CONF_SICK_WINDOW,
    CONF_WARN_ENTER_COUNT,
    CONF_WARN_ENTER_SHARE,
    CONF_WARN_LEAVE_SHARE,
    CONF_WARN_WINDOW_HOURS,
)

STATE_HEALTHY = "healthy"
STATE_WARNING = "warning"
STATE_SICK = "sick"
STATE_UNKNOWN = "unknown"

_SHARE_EPSILON = 1e-9
HISTORY_DAYS = 7


@dataclass(frozen=True)
class SmoothingConfig:
    sick_enter: int = 4
    sick_window: int = 6
    sick_span_hours: float = 48
    sick_leave: int = 1
    warn_enter_count: int = 3
    warn_enter_share: float = 1 / 3
    warn_leave_share: float = 1 / 4
    warn_window_hours: float = 24
    min_readings: int = 3

    @classmethod
    def from_options(cls, options: dict[str, Any]) -> SmoothingConfig:
        defaults = cls()
        return cls(
            sick_enter=int(options.get(CONF_SICK_ENTER, defaults.sick_enter)),
            sick_window=int(options.get(CONF_SICK_WINDOW, defaults.sick_window)),
            sick_span_hours=float(options.get(CONF_SICK_SPAN_HOURS, defaults.sick_span_hours)),
            sick_leave=int(options.get(CONF_SICK_LEAVE, defaults.sick_leave)),
            warn_enter_count=int(options.get(CONF_WARN_ENTER_COUNT, defaults.warn_enter_count)),
            warn_enter_share=float(options.get(CONF_WARN_ENTER_SHARE, defaults.warn_enter_share)),
            warn_leave_share=float(options.get(CONF_WARN_LEAVE_SHARE, defaults.warn_leave_share)),
            warn_window_hours=float(options.get(CONF_WARN_WINDOW_HOURS, defaults.warn_window_hours)),
            min_readings=int(options.get(CONF_MIN_READINGS, defaults.min_readings)),
        )


@dataclass(frozen=True)
class Reading:
    at: datetime
    sick: bool
    class_id: str | None


@dataclass(frozen=True)
class Smoothed:
    state: str
    class_id: str | None
    stale: bool
    readings_24h: int
    sick_24h: int
    sick_7d: int


def parse_readings(items: list[dict]) -> list[Reading]:
    readings = []
    for item in items:
        is_healthy = item.get("is_healthy")
        if not isinstance(is_healthy, bool):
            continue
        try:
            at = datetime.fromisoformat(str(item.get("created_at", "")))
        except ValueError:
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        readings.append(Reading(at=at, sick=not is_healthy, class_id=item.get("class_id")))
    readings.sort(key=lambda reading: reading.at)
    return readings


def _evaluate(
    state: str,
    config: SmoothingConfig,
    readings: list[Reading],
    sick_prefix: list[int],
    hi: int,
    lo: int,
    at: datetime,
) -> str:
    """Apply the rule at time `at`. Readings lo..hi lie in the warning window, and 0..hi have arrived."""
    if hi - lo + 1 < config.min_readings:
        return state
    last_start = max(0, hi - config.sick_window + 1)
    flagged = sick_prefix[hi + 1] - sick_prefix[last_start]
    flagged_day = sick_prefix[hi + 1] - sick_prefix[lo]
    window_full = hi - last_start + 1 == config.sick_window
    within_span = at - readings[last_start].at <= timedelta(hours=config.sick_span_hours)

    if state != STATE_SICK and window_full and within_span and flagged >= config.sick_enter:
        state = STATE_SICK
    elif state == STATE_SICK and window_full and flagged <= config.sick_leave:
        state = STATE_HEALTHY

    if state != STATE_SICK:
        share = flagged_day / (hi - lo + 1)
        if flagged_day >= config.warn_enter_count and share >= config.warn_enter_share - _SHARE_EPSILON:
            state = STATE_WARNING
        elif state == STATE_WARNING and (
            flagged_day < config.warn_enter_count or share < config.warn_leave_share - _SHARE_EPSILON
        ):
            state = STATE_HEALTHY
    return state


def _vote_class(sick_day: list[Reading]) -> str | None:
    votes = Counter(r.class_id for r in sick_day if r.class_id)
    if not votes:
        return None
    best = max(votes.values())
    for reading in reversed(sick_day):
        if reading.class_id and votes[reading.class_id] == best:
            return reading.class_id
    return None


def smooth(readings: list[Reading], now: datetime, config: SmoothingConfig) -> Smoothed:
    """Replay the last 7 days at every reading and at every moment a reading leaves the warning window, then at `now`."""
    history_start = now - timedelta(days=HISTORY_DAYS)
    readings = [r for r in readings if history_start < r.at <= now]
    if not readings:
        return Smoothed(STATE_UNKNOWN, None, False, 0, 0, 0)

    window = timedelta(hours=config.warn_window_hours)
    sick_prefix = [0]
    for reading in readings:
        sick_prefix.append(sick_prefix[-1] + reading.sick)
    moments = {r.at for r in readings} | {r.at + window for r in readings if r.at + window <= now} | {now}

    state = STATE_HEALTHY
    hi, lo = -1, 0
    for moment in sorted(moments):
        while hi + 1 < len(readings) and readings[hi + 1].at <= moment:
            hi += 1
        while lo <= hi and readings[lo].at <= moment - window:
            lo += 1
        state = _evaluate(state, config, readings, sick_prefix, hi, lo, moment)

    day_start = now - timedelta(hours=24)
    sick_day = [r for r in readings if r.sick and r.at > day_start]
    return Smoothed(
        state=state,
        class_id=_vote_class(sick_day),
        stale=hi - lo + 1 < config.min_readings,
        readings_24h=sum(r.at > day_start for r in readings),
        sick_24h=len(sick_day),
        sick_7d=sick_prefix[-1],
    )
