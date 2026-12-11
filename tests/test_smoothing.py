import random
import secrets
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.plantlab.smoothing import (
    STATE_HEALTHY,
    STATE_SICK,
    STATE_UNKNOWN,
    STATE_WARNING,
    Reading,
    SmoothingConfig,
    smooth,
)

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def _hourly(flags: list[int], classes: list[str] | None = None, end: datetime = NOW) -> list[Reading]:
    count = len(flags)
    return [
        Reading(
            at=end - timedelta(hours=count - 1 - i),
            sick=bool(flag),
            class_id=(classes[i] if classes else ("nitrogen_deficiency" if flag else "healthy")),
        )
        for i, flag in enumerate(flags)
    ]


def _states(flags: list[int], config: SmoothingConfig | None = None) -> list[str]:
    config = config or SmoothingConfig()
    readings = _hourly(flags)
    return [smooth(readings[: i + 1], readings[i].at, config).state for i in range(len(readings))]


def _reference_smooth(
    readings, sick_in=4, sick_out=1, window=6, warn_count=3, warn_share=1 / 3, warn_leave=1 / 4, day=24
):
    """The index-based rule of experiments/paired_photo_2026-12-11/smoothing_sim.py in the PlantLab repo."""
    state, out = "healthy", []
    for i in range(len(readings)):
        last = readings[max(0, i - window + 1) : i + 1]
        last_day = readings[max(0, i - day + 1) : i + 1]
        flagged, flagged_day = sum(last), sum(last_day)
        if state != "sick" and len(last) == window and flagged >= sick_in:
            state = "sick"
        elif state == "sick" and len(last) == window and flagged <= sick_out:
            state = "healthy"
        if state != "sick" and len(last_day) >= 3:
            share = flagged_day / len(last_day)
            if flagged_day >= warn_count and share >= warn_share:
                state = "warning"
            elif state == "warning" and (flagged_day < warn_count or share < warn_leave):
                state = "healthy"
        out.append(state)
    return out


def test_defaults_are_the_planned_values():
    config = SmoothingConfig()
    assert (config.sick_enter, config.sick_window, config.sick_span_hours, config.sick_leave) == (4, 6, 48, 1)
    assert (config.warn_enter_count, config.warn_window_hours, config.min_readings) == (3, 24, 3)
    assert config.warn_enter_share == pytest.approx(1 / 3)
    assert config.warn_leave_share == pytest.approx(1 / 4)


def test_one_outlier_in_a_healthy_day_stays_healthy():
    states = _states([0] * 6 + [0, 0, 0, 1, 0, 0, 0])
    assert set(states[6:]) == {STATE_HEALTHY}


def test_a_trend_turns_sick_at_the_fourth_sick_reading():
    states = _states([0] * 6 + [0, 0, 0, 1, 1, 1, 1])[6:]
    assert states == [STATE_HEALTHY] * 6 + [STATE_SICK]


def test_scattered_sick_readings_after_a_healthy_day_stay_healthy_but_show_their_counts():
    readings = _hourly([0] * 24 + [0, 1, 0, 1, 0, 1])
    result = smooth(readings, NOW, SmoothingConfig())
    assert result.state == STATE_HEALTHY
    assert (result.sick_24h, result.sick_7d) == (3, 3)


def test_sick_leaves_at_one_of_six():
    states = _states([0] * 6 + [1, 1, 1, 1] + [0] * 6)
    assert states[9] == STATE_SICK
    assert states[13] == STATE_SICK
    assert states[14] == STATE_HEALTHY


def test_warning_needs_three_sick_readings_and_a_third_of_the_day():
    states = _states([0] * 3 + [1, 0, 1, 0, 1])
    assert states[-1] == STATE_WARNING


def test_warning_ends_below_a_quarter():
    states = _states([1, 0, 1, 0, 1] + [0] * 20)
    assert STATE_WARNING in states
    assert states[-1] == STATE_HEALTHY


def test_option_change_moves_the_sick_threshold():
    flags = [0] * 6 + [0, 0, 0, 1, 1, 1]
    assert _states(flags)[-1] != STATE_SICK
    assert _states(flags, SmoothingConfig(sick_enter=3))[-1] == STATE_SICK
    assert _states(flags, SmoothingConfig(sick_enter=3, sick_window=4))[-1] == STATE_SICK
    assert _states(flags, SmoothingConfig(sick_enter=5))[-1] != STATE_SICK


def test_sparse_readings_keep_a_sick_state_and_mark_it_stale():
    sick = _hourly([1, 1, 1, 1, 1, 1], end=NOW - timedelta(hours=40))
    result = smooth(sick, NOW, SmoothingConfig())
    assert result.state == STATE_SICK
    assert result.stale is True
    assert result.readings_24h == 0


def test_six_readings_spread_over_more_than_48_hours_do_not_decide_sick_or_leave_sick():
    spread = [Reading(NOW - timedelta(hours=100 - 20 * i), True, "a") for i in range(6)]
    assert smooth(spread, NOW, SmoothingConfig()).state == STATE_HEALTHY
    latched = _hourly([1, 1, 1, 1, 1, 1], end=NOW - timedelta(hours=100))
    sparse_healthy = [Reading(NOW - timedelta(hours=100 - 20 * i - 1), False, "healthy") for i in range(5)]
    assert smooth(latched + sparse_healthy, NOW, SmoothingConfig()).state == STATE_SICK


def test_no_reading_in_seven_days_is_unknown():
    old = _hourly([1, 1, 1, 1, 1, 1], end=NOW - timedelta(days=8))
    assert smooth(old, NOW, SmoothingConfig()).state == STATE_UNKNOWN
    assert smooth([], NOW, SmoothingConfig()).state == STATE_UNKNOWN


def test_recompute_from_history_gives_the_same_answer_as_the_running_state():
    flags = [0] * 6 + [0, 0, 0, 1, 1, 1, 1]
    result = smooth(_hourly(flags), NOW, SmoothingConfig())
    assert result.state == _states(flags)[-1] == STATE_SICK


def test_class_is_the_most_voted_class_over_sick_readings_of_the_last_day():
    classes = ["healthy", "a", "b", "b", "a", "b", "a", "a"]
    flags = [0, 1, 1, 1, 1, 1, 1, 1]
    result = smooth(_hourly(flags, classes), NOW, SmoothingConfig())
    assert result.state == STATE_SICK
    assert result.class_id == "a"


def test_class_tie_goes_to_the_most_recent():
    classes = ["a", "a", "b", "b", "a", "b", "healthy", "healthy"]
    flags = [1, 1, 1, 1, 1, 1, 0, 0]
    result = smooth(_hourly(flags, classes), NOW, SmoothingConfig())
    assert result.class_id == "b"


def test_class_ignores_sick_readings_older_than_a_day():
    old = _hourly([1] * 6, ["old"] * 6, end=NOW - timedelta(hours=30))
    recent = _hourly([1, 1, 1], ["new"] * 3)
    assert smooth(old + recent, NOW, SmoothingConfig()).class_id == "new"


def _aged(*pairs: tuple[float, bool]) -> list[Reading]:
    return [
        Reading(NOW - timedelta(hours=age), sick, "nitrogen_deficiency" if sick else "healthy") for age, sick in pairs
    ]


def test_a_warning_clears_when_its_readings_age_out_of_the_window():
    readings = _aged((25, True), (23, True), (22, True), (21, False))
    result = smooth(readings, NOW, SmoothingConfig())
    assert result.state == STATE_HEALTHY
    assert result.stale is False


def test_sick_does_not_recover_on_sparse_data():
    latched = _aged(*[(a, True) for a in (165, 164, 163, 162, 161, 160)])
    healthy = _aged(*[(a, False) for a in (120, 100, 80, 60, 30, 0)])
    result = smooth(latched + healthy, NOW, SmoothingConfig())
    assert result.state == STATE_SICK
    assert result.stale is True


def test_a_recovery_stands_when_the_window_was_dense_at_the_time_it_happened():
    latched = _aged(*[(a, True) for a in (100, 99, 98, 97, 96, 95)])
    healthy = _aged(*[(a, False) for a in (48, 47, 40, 33, 26, 0)])
    result = smooth(latched + healthy, NOW, SmoothingConfig())
    assert result.state == STATE_HEALTHY
    assert result.stale is True


def test_sick_recovers_on_the_last_six_once_three_readings_lie_in_the_last_day():
    latched = _aged(*[(a, True) for a in (130, 129, 128, 127, 126, 125)])
    healthy = _aged(*[(a, False) for a in (62, 52, 42, 19, 8, 0)])
    result = smooth(latched + healthy, NOW, SmoothingConfig())
    assert result.state == STATE_HEALTHY
    assert result.stale is False


def test_the_48_hour_span_applies_to_entering_sick_only():
    spread = _aged(*[(a, True) for a in (100, 80, 60, 40, 20, 0)])
    assert smooth(spread, NOW, SmoothingConfig()).state != STATE_SICK
    latched = _aged(*[(a, True) for a in (200, 199, 198, 197, 196, 195)])
    slow_recovery = _aged(*[(a, False) for a in (140, 100, 60, 20, 10, 0)])
    assert smooth(latched + slow_recovery, NOW, SmoothingConfig()).state == STATE_HEALTHY


def test_scattered_sick_readings_still_vote_for_a_class():
    flags = [0] * 24
    for i in (3, 10, 17):
        flags[i] = 1
    result = smooth(_hourly(flags), NOW, SmoothingConfig())
    assert result.state == STATE_HEALTHY
    assert result.class_id == "nitrogen_deficiency"


def test_a_longer_warning_window_uses_one_minimum_for_state_and_stale():
    config = SmoothingConfig(warn_window_hours=48)
    result = smooth(_aged((30, True), (29, True), (28, True)), NOW, config)
    assert (result.state, result.stale, result.sick_24h) == (STATE_WARNING, False, 0)
    result = smooth(_aged((30, True), (29, True)), NOW, config)
    assert (result.state, result.stale) == (STATE_HEALTHY, True)


def test_healthy_state_has_no_class():
    assert smooth(_hourly([0] * 10), NOW, SmoothingConfig()).class_id is None


@pytest.mark.parametrize("draw", range(25))
def test_hourly_input_gives_the_same_states_as_the_reference_rule(draw):
    seed = secrets.randbits(32)
    rng = random.Random(seed)
    noise = rng.choice([0.05, 0.15, 0.3, 0.5])
    flags = [int(rng.random() < noise) for _ in range(rng.randint(1, 120))]
    assert _states(flags) == _reference_smooth(flags), f"seed {seed} noise {noise} flags {flags}"


def test_a_warning_that_cleared_between_readings_stays_cleared_on_later_polls():
    base = datetime(2026, 12, 1, tzinfo=UTC)
    readings = [
        Reading(base + timedelta(hours=hour), sick, "nitrogen_deficiency" if sick else "healthy")
        for hour, sick in ((0, True), (5, True), (9, True), (21, False), (24, True))
    ]
    config = SmoothingConfig()
    assert smooth(readings, base + timedelta(hours=24), config).state == STATE_WARNING
    assert smooth(readings, base + timedelta(hours=29), config).state == STATE_HEALTHY
    later = smooth(readings, base + timedelta(hours=33), config)
    assert later.state == STATE_HEALTHY
    assert later.stale is True


def test_five_thousand_readings_over_a_168_hour_window_finish_fast():
    import time

    now = NOW
    flags = [int(i % 7 == 0) for i in range(5000)]
    readings = [
        Reading(now - timedelta(minutes=5000 - i), bool(flag), "a" if flag else "healthy")
        for i, flag in enumerate(flags)
    ]
    config = SmoothingConfig(warn_window_hours=168)
    started = time.perf_counter()
    result = smooth(readings, now, config)
    elapsed = time.perf_counter() - started
    print(f"smooth over 5000 readings: {elapsed * 1000:.1f} ms")
    assert result.sick_7d == sum(flags)
    assert elapsed < 0.5
