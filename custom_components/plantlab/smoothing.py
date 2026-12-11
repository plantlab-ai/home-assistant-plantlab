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


def _step(state: str, readings: list[Reading], i: int, config: SmoothingConfig) -> str:
    now = readings[i].at
    last = readings[max(0, i - config.sick_window + 1) : i + 1]
    day_start = now - timedelta(hours=config.warn_window_hours)
    start = i
    while start > 0 and readings[start - 1].at > day_start:
        start -= 1
    last_day = readings[start : i + 1]
    flagged = sum(r.sick for r in last)
    flagged_day = sum(r.sick for r in last_day)
    sick_window_full = len(last) == config.sick_window and now - last[0].at <= timedelta(hours=config.sick_span_hours)

    if state != STATE_SICK and sick_window_full and flagged >= config.sick_enter:
        state = STATE_SICK
    elif state == STATE_SICK and sick_window_full and flagged <= config.sick_leave:
        state = STATE_HEALTHY

    if state != STATE_SICK and len(last_day) >= config.min_readings:
        share = flagged_day / len(last_day)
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
    history_start = now - timedelta(days=HISTORY_DAYS)
    readings = [r for r in readings if r.at > history_start]
    day_start = now - timedelta(hours=24)
    last_day = [r for r in readings if r.at > day_start]
    sick_day = [r for r in last_day if r.sick]
    sick_7d = sum(r.sick for r in readings)
    if not readings:
        return Smoothed(STATE_UNKNOWN, None, False, 0, 0, 0)

    state = STATE_HEALTHY
    for i in range(len(readings)):
        state = _step(state, readings, i, config)
    voted = _vote_class(sick_day) if state in (STATE_SICK, STATE_WARNING) else None
    return Smoothed(
        state=state,
        class_id=voted,
        stale=len(last_day) < config.min_readings,
        readings_24h=len(last_day),
        sick_24h=len(sick_day),
        sick_7d=sick_7d,
    )
