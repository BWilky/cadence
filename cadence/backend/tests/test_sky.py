from datetime import UTC, datetime, timedelta

from cadence.engine.sky import SkyTracker
from cadence.models import SkyConfig

T0 = datetime(2026, 9, 22, 12, 0, tzinfo=UTC)


def t(m):
    return T0 + timedelta(minutes=m)


def mk(**kw):
    return SkyTracker(SkyConfig(**kw))


quick = dict(smooth_minutes=0, min_stay_minutes=0)


def test_first_reading_picks_the_level_by_band_middles():
    for lux, key in [(5, "dark"), (29, "dark"), (31, "cloudy"), (380, "cloudy"), (400, "sunny")]:
        assert mk().update(t(0), lux, 0, 40, None).state == key


def test_night_is_dark_whatever_the_sensor_says():
    r = mk().update(t(0), 5000, 0, -6, False)
    assert (r.state, r.mode) == ("dark", "night") and "sun" in r.reason


def test_daytime_uses_the_band_as_hysteresis():
    k = mk(**quick)
    k.update(t(0), 400, 0, 40, None)  # sunny
    assert k.update(t(1), 320, 0, 40, None).state == "sunny"  # inside 300-500: stays
    assert k.update(t(2), 290, 0, 40, None).state == "cloudy"
    assert k.update(t(3), 480, 0, 40, None).state == "cloudy"
    assert k.update(t(4), 510, 0, 40, None).state == "sunny"


def test_a_blip_is_ignored_and_a_change_that_lasts_is_followed():
    k = mk(min_stay_minutes=0)
    k.update(t(0), 600, 0, 40, None)
    for m in range(1, 6):
        k.update(t(m), 600, 0, 40, None)
    assert k.update(t(6), 100, 0, 40, None).state == "sunny"  # one low reading among many
    for m in range(7, 21):
        r = k.update(t(m), 100, 0, 40, None)
    assert r.state == "cloudy"


def test_minimum_stay_between_daytime_moves():
    k = mk(smooth_minutes=0)
    k.update(t(0), 600, 0, 40, None)
    assert k.update(t(1), 100, 0, 40, None).state == "cloudy"  # the first pick was not a move
    r = k.update(t(10), 600, 0, 40, None)
    assert r.state == "cloudy" and "staying" in r.reason
    assert k.update(t(31), 600, 0, 40, None).state == "sunny"


def test_dawn_moves_up_only_and_steps_at_the_middle_of_a_slide_band():
    k = mk(**quick)
    k.update(t(0), 0, 0, -6, True)
    assert k.update(t(1), 29, 0, 2, True).state == "dark"
    assert k.update(t(2), 31, 0, 2, True).state == "cloudy"
    assert k.update(t(3), 5, 0, 2, True).state == "cloudy"  # never back at dawn
    assert k.update(t(4), 450, 0, 2, True).state == "cloudy"  # the sunny band steps: needs > 500
    assert k.update(t(5), 510, 0, 2, True).state == "sunny"


def test_a_heavy_morning_stays_armed_after_the_window_closes():
    k = mk(**quick)
    k.update(t(0), 0, 0, -6, True)
    k.update(t(1), 20, 0, 5, True)
    assert k.update(t(2), 26, 0, 12, True).state == "dark"  # daytime now, still under the middle
    assert k.update(t(3), 31, 0, 12, True).state == "cloudy"  # crossed at 30, not at 90
    assert k.update(t(40), 20, 0, 12, True).state == "cloudy"  # disarmed: down needs < 10
    assert k.update(t(41), 9, 0, 12, True).state == "dark"
    assert k.update(t(80), 31, 0, 12, True).state == "dark"  # and up now needs > 90


def test_dusk_moves_down_only():
    k = mk(**quick)
    k.update(t(0), 600, 0, 40, False)
    assert k.update(t(1), 310, 0, 8, False).state == "sunny"
    assert k.update(t(2), 290, 0, 8, False).state == "cloudy"
    assert k.update(t(3), 900, 0, 8, False).state == "cloudy"  # never back at dusk
    assert k.update(t(4), 31, 0, 2, False).state == "cloudy"
    assert k.update(t(5), 29, 0, 2, False).state == "dark"


def test_sensor_offline_follows_the_sun_without_a_jump():
    k = mk(**quick)
    k.update(t(0), 600, 0, 40, None)  # sunny
    r = k.update(t(1), None, None, 40, None)
    assert (r.state, r.sensor, r.lux) == ("sunny", "offline", None)  # held, not dropped to cloudy
    assert k.update(t(2), None, None, 1, False).state == "sunny"  # dusk, sun still above 0°
    assert k.update(t(3), None, None, -1, False).state == "dark"


def test_sun_alone_never_reaches_the_brightest_level():
    k = mk(**quick)
    k.update(t(0), None, None, -6, True)
    assert k.update(t(1), None, None, -1, True).state == "dark"
    assert k.update(t(2), None, None, 1, True).state == "cloudy"
    assert k.update(t(3), None, None, 60, True).state == "cloudy"


def test_a_returning_sensor_waits_a_smoothing_period():
    k = mk(min_stay_minutes=0)
    k.update(t(0), None, None, 40, None)  # cloudy on the sun alone
    assert k.update(t(1), 900, 0, 40, None).state == "cloudy"
    for m in range(2, 16):
        r = k.update(t(m), 900, 0, 40, None)
    assert r.state == "cloudy"
    assert k.update(t(17), 900, 0, 40, None).state == "sunny"


def test_an_unchanged_reading_is_live_before_sunrise_and_stale_in_daylight():
    k = mk(**quick)
    assert k.update(t(0), 0.0, 15 * 3600, 1, True).sensor == "live"
    assert k.update(t(1), 0.0, 15 * 3600, 20, True).sensor == "offline"


def test_no_sun_data_uses_daytime_rules():
    r = mk(**quick).update(t(0), 200, 0, None, None)
    assert (r.state, r.mode) == ("cloudy", "day")


def test_no_sensor_set_and_no_sun_is_the_no_sensor_level():
    r = mk().update(t(0), None, None, None, None, configured=False)
    assert (r.state, r.sensor) == ("cloudy", "none")


def test_a_loaded_tracker_waits_for_its_own_readings():
    a = mk(min_stay_minutes=0)
    a.update(t(0), 600, 0, 40, None)
    b = mk(min_stay_minutes=0)
    b.load(a.dump())
    assert b.update(t(1), 100, 0, 40, None).state == "sunny"  # one reading since the restart
    for m in range(2, 17):
        r = b.update(t(m), 100, 0, 40, None)
    assert r.state == "cloudy"


def test_dump_and_load_keep_the_level_and_the_last_move():
    a = mk(smooth_minutes=0)
    a.update(t(0), 600, 0, 40, None)
    a.update(t(1), 100, 0, 40, None)
    b = mk(smooth_minutes=0)
    b.load(a.dump())
    r = b.update(t(5), 600, 0, 40, None)
    assert r.state == "cloudy" and "staying" in r.reason
