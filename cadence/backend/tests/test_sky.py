from datetime import UTC, datetime, timedelta

import pytest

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


def test_a_first_reading_at_dawn_arms_the_slide_bands_as_night_does():
    k = mk(**quick)
    assert k.update(t(0), 20, 0, 5, True).state == "dark"  # under the cloudy band's middle
    assert k.update(t(1), 26, 0, 12, True).state == "dark"  # daytime now
    assert k.update(t(2), 31, 0, 12, True).state == "cloudy"  # crossed at 30, not at 90


def test_a_first_reading_at_dawn_arms_only_the_bands_above_its_level():
    k = mk(**quick)
    assert k.update(t(0), 50, 0, 5, True).state == "cloudy"
    assert k.armed == set()  # sunny steps; cloudy is reached already
    assert k.update(t(1), 9, 0, 12, True).state == "dark"
    assert k.update(t(2), 31, 0, 12, True).state == "dark"  # up again needs > 90


def test_a_first_reading_at_night_is_not_a_move():
    k = mk(**quick)
    assert k.update(t(0), 0, 0, -6, True).state == "dark"
    assert k.last_move is None


def test_no_word_on_the_sun_s_direction_is_dusk_only_after_day_or_dusk():
    assert mk().update(t(0), 100, 0, 5, None).mode == "dawn"  # a first reading
    k = mk()
    k.update(t(0), 0, 0, -6, None)
    assert k.update(t(1), 0, 0, 5, None).mode == "dawn"  # after night
    k = mk()
    k.update(t(0), 600, 0, 40, None)
    assert k.update(t(1), 600, 0, 5, None).mode == "dusk"  # after day
    assert k.update(t(2), 600, 0, 4, None).mode == "dusk"  # after dusk


def test_dusk_clears_the_armed_bands():
    k = mk(**quick)
    k.update(t(0), 0, 0, -6, True)
    k.update(t(1), 20, 0, 5, True)
    assert k.armed == {1}
    k.update(t(2), 20, 0, 5, False)
    assert k.armed == set()
    assert k.update(t(3), 31, 0, 12, None).state == "dark"  # daytime again: up needs > 90


def test_the_minimum_stay_holds_an_armed_crossing_in_daylight():
    k = mk(smooth_minutes=0)
    k.update(t(0), 600, 0, 40, True)  # sunny, a first pick
    k.update(t(1), 0, 0, -6, True)  # night: dark, a move
    k.update(t(2), 20, 0, 5, True)  # dawn arms cloudy
    r = k.update(t(3), 31, 0, 12, True)
    assert r.state == "dark" and "staying" in r.reason
    assert k.update(t(31), 31, 0, 12, True).state == "cloudy"  # still armed: crossed at the middle


def test_a_change_made_by_the_sun_alone_is_a_move():
    k = mk(**quick)
    k.update(t(0), None, None, 40, None)  # cloudy on the sun alone: a first pick
    assert k.last_move is None
    assert k.update(t(1), None, None, -1, False).state == "dark"
    assert k.last_move == t(1)


def test_dump_and_load_keep_the_armed_bands_and_the_offline_flag():
    a = mk(**quick)
    a.update(t(0), 0, 0, -6, True)
    a.update(t(1), None, None, -1, True)  # dawn arms cloudy; the sun alone is not yet past the middle of its span
    b = mk(**quick)
    b.load(a.dump())
    assert (b.armed, b.seen_offline) == ({1}, True)


def _levels(*keys_and_bands):
    out = [{"key": "dark", "name": "Dark"}]
    for key, low, high, slide in keys_and_bands:
        out.append({"key": key, "name": key.title(), "low": low, "high": high, "slide": slide})
    return out


def test_the_level_is_held_by_key_when_a_level_is_inserted_below_it():
    k = mk(**quick)
    k.update(t(0), 600, 0, 40, None)  # sunny, index 2
    k.cfg = SkyConfig(**quick, levels=_levels(("dim", 2, 8, False), ("cloudy", 10, 90, True), ("sunny", 300, 500, False)))
    assert (k.state, k.level) == ("sunny", 3)
    assert k.update(t(1), 600, 0, 40, None).state == "sunny"


def test_the_armed_bands_are_held_by_key():
    k = mk(**quick)
    k.update(t(0), 0, 0, -6, True)
    k.update(t(1), 5, 0, 5, True)  # dawn arms cloudy (index 1)
    k.cfg = SkyConfig(**quick, levels=_levels(("dim", 2, 8, False), ("cloudy", 10, 90, True), ("sunny", 300, 500, False)))
    assert k.armed == {2}
    assert k.update(t(2), 9, 0, 12, True).state == "dim"  # dim steps: > 8
    assert k.update(t(3), 31, 0, 12, True).state == "cloudy"  # cloudy still armed: crossed at 30


def test_a_level_whose_key_is_gone_is_picked_again_from_the_reading():
    k = mk(**quick)
    k.update(t(0), 100, 0, 40, None)  # cloudy
    k.cfg = SkyConfig(**quick, no_sensor_level="overcast", levels=_levels(("overcast", 10, 90, True), ("sunny", 300, 500, False)))
    assert k.level is None
    r = k.update(t(1), 400, 0, 40, None)
    assert r.state == "sunny" and k.last_move is None  # by the band middles, as a first pick


def test_a_level_list_edited_down_leaves_a_valid_level():
    k = mk(**quick)
    k.update(t(0), 600, 0, 40, None)  # sunny
    k.cfg = SkyConfig(**quick, levels=_levels(("cloudy", 10, 90, True)))
    r = k.update(t(1), 600, 0, 40, None)
    assert (r.state, r.level) == ("cloudy", 1)


# ---- a restart, a dropout, a gap in readings ---------------------------------------------------------------------


def test_the_offline_flag_clears_once_the_sensor_has_been_back_a_whole_window():
    k = mk()
    k.update(t(0), None, None, 40, None)
    for m in range(1, 16):
        k.update(t(m), 200, 0, 40, None)
    assert k.seen_offline is True  # back, but not yet for 15 minutes
    k.update(t(16), 200, 0, 40, None)
    assert k.seen_offline is False


def test_a_restart_long_after_the_sensor_came_back_changes_nothing():
    a = mk()
    a.update(t(0), None, None, 12, True)  # one offline moment, long ago: cloudy on the sun alone, as a first pick
    for m in range(1, 120):
        r = a.update(t(m), 5, 0, 12, True)  # two dark hours of a live sensor
    assert r.state == "dark"
    b = mk()
    b.load(a.dump())
    r = b.update(t(121), 5, 0, 12, True)
    assert r.state == "dark" and "restart" in r.reason


def test_a_restart_at_dawn_long_after_the_sensor_came_back_changes_nothing():
    a = mk()
    a.update(t(0), None, None, -6, True)  # offline once, at night
    for m in range(1, 60):
        a.update(t(m), 0, 0, -6, True)
    for m in range(60, 100):
        r = a.update(t(m), 8, 0, 5, True)  # a heavy dawn
    assert r.state == "dark"
    b = mk()
    b.load(a.dump())
    assert b.update(t(101), 8, 0, 5, True).state == "dark"


def test_a_short_dropout_keeps_the_level_and_a_long_one_follows_the_sun():
    k = mk()
    for m in range(0, 40):
        k.update(t(m), 5, 0, 12, True)  # dark in daylight
    r = k.update(t(41), None, None, 12, True)
    assert (r.state, r.sensor, r.reason) == ("dark", "waiting", "sensor offline; waiting 15 min")
    r = k.update(t(55), None, None, 12, True)
    assert (r.state, r.sensor) == ("dark", "waiting")
    r = k.update(t(56), None, None, 12, True)
    assert (r.state, r.sensor) == ("cloudy", "offline")  # offline 15 minutes: the sun leads, and the sensor is said offline


def test_a_one_tick_dropout_at_dawn_does_not_move_the_level():
    k = mk()
    for m in range(0, 20):
        k.update(t(m), 8, 0, 5, True)  # a gloomy dawn
    assert k.update(t(20), None, None, 5, True).state == "dark"
    for m in range(21, 60):
        r = k.update(t(m), 8, 0, 5, True)
        assert r.state == "dark", (m, r.reason)


def test_a_sensor_back_from_a_short_dropout_keeps_the_level_while_it_settles():
    k = mk()
    for m in range(0, 20):
        k.update(t(m), 5, 0, 12, True)
    k.update(t(20), None, None, 12, True)
    r = k.update(t(21), 5, 0, 12, True)
    assert (r.state, r.reason) == ("dark", "sensor back; waiting 15 min")


def test_a_restart_with_the_sensor_offline_keeps_the_loaded_level_for_the_wait():
    a = mk()
    for m in range(0, 20):
        a.update(t(m), 5, 0, 12, True)
    b = mk()
    b.load(a.dump())
    assert b.update(t(30), None, None, 12, True).state == "dark"
    assert b.update(t(44), None, None, 12, True).state == "dark"
    assert b.update(t(45), None, None, 12, True).state == "cloudy"


def test_with_no_sensor_set_the_sun_leads_at_once():
    k = mk()
    k.update(t(0), None, None, -6, True, configured=False)
    assert k.update(t(1), None, None, 1, True, configured=False).state == "cloudy"


def test_night_forces_the_first_level_at_once_with_the_sensor_offline():
    k = mk()
    k.update(t(0), 600, 0, 40, False)
    assert k.update(t(1), None, None, -6, False).state == "dark"


def test_night_straight_to_day_arms_the_slide_bands():
    k = mk(**quick)
    k.update(t(0), 0, 0, -6, True)
    assert k.update(t(200), 40, 0, 12, True).state == "cloudy"  # dawn went by unseen: crossed at 30, not at 90


def test_a_restart_in_the_dawn_window_keeps_the_saved_mode_and_armed_bands():
    a = mk(**quick)
    a.update(t(0), 0, 0, -6, True)
    a.update(t(1), 9, 0, 5, True)  # dawn arms cloudy
    b = mk(**quick)
    b.load(a.dump())
    assert (b.mode, b.armed) == ("dawn", {1})
    b.update(t(2), 9, 0, 6, True)
    assert b.armed == {1}
    assert b.update(t(3), 31, 0, 12, True).state == "cloudy"  # crossed at 30


@pytest.mark.parametrize("evening", [(5, False), (40, None)], ids=["saved-at-dusk", "saved-in-the-day"])
def test_a_restart_at_dawn_after_a_night_unseen_arms(evening):
    """Cadence down from the evening until the next dawn: the saved mode is stale, and dawn is still a morning begun."""
    a = mk(**quick)
    a.update(t(0), 600, 0, 40, None)
    a.update(t(1), 5, 0, *evening)  # dark, at dusk or in the day
    assert a.state == "dark"
    b = mk(**quick)
    b.load(a.dump())
    b.update(t(900), 9, 0, 5, True)  # the next dawn
    assert b.armed == {1}
    assert b.update(t(901), 40, 0, 12, True).state == "cloudy"  # crossed at 30, not at 90


def test_after_home_assistant_was_not_answering_the_readings_start_afresh():
    k = mk(min_stay_minutes=0)
    for m in range(0, 20):
        k.update(t(m), 600, 0, 40, None)  # sunny
    for _ in range(20, 60):  # Home Assistant not answering for forty minutes
        assert k.held("waiting for Home Assistant").state == "sunny"
    r = k.update(t(60), 100, 0, 40, None)
    assert r.state == "sunny" and "waiting" in r.reason  # one reading is no median
    for m in range(61, 75):
        assert k.update(t(m), 100, 0, 40, None).state == "sunny"
    assert k.update(t(75), 100, 0, 40, None).state == "cloudy"


def test_after_home_assistant_was_not_answering_night_still_forces_the_first_level():
    k = mk()
    for m in range(0, 20):
        k.update(t(m), 600, 0, 40, None)
    k.held("waiting for Home Assistant")
    assert k.update(t(60), 0, 0, -6, False).state == "dark"


def test_the_sensor_is_said_offline_at_once_where_there_is_no_wait():
    assert mk().update(t(0), None, None, 40, None).sensor == "offline"  # no level yet: the sun's first pick
    k = mk(**quick)
    k.update(t(0), 600, 0, 40, None)
    assert k.update(t(1), None, None, 40, None).sensor == "offline"  # smooth_minutes 0
    assert mk().update(t(0), None, None, 40, None, configured=False).sensor == "none"


def test_a_sensor_back_and_settling_is_live():
    k = mk()
    for m in range(0, 20):
        k.update(t(m), 5, 0, 12, True)
    assert k.update(t(20), None, None, 12, True).sensor == "waiting"
    assert k.update(t(21), 5, 0, 12, True).sensor == "live"


# ---- what the reading says about itself (for a start by light) --------------------------------------------------------


def test_usable_is_what_update_computes():
    k = mk()  # smoothing 15 minutes
    r = k.update(t(0), 600, 0, 40, None)
    assert r.usable is True  # live from the start, and never seen offline
    assert k.update(t(1), None, None, 40, None).usable is False  # not live
    for m in range(2, 17):  # back: live again, but not for a whole window (15 min since t(2))
        assert k.update(t(m), 600, 0, 40, None).usable is False
    assert k.update(t(17), 600, 0, 40, None).usable is True  # a whole window live since
    # a tracker loaded from a save that had seen the sensor offline is not usable until a whole window of its own readings
    b = mk()
    b.load({**k.dump(), "seen_offline": True})
    assert b.update(t(30), 600, 0, 40, None).usable is False
    assert b.update(t(44), 600, 0, 40, None).usable is False
    assert b.update(t(45), 600, 0, 40, None).usable is True
    # one with smoothing off is usable at once, even after an outage
    q = mk(**quick)
    q.update(t(0), None, None, 40, None)
    assert q.update(t(1), 600, 0, 40, None).usable is True


def test_fresh_has_no_allowance_for_a_low_sun():
    k = mk()  # stale after 30 minutes
    r = k.update(t(0), 0, 3 * 3600, -5, None)
    assert r.sensor == "live" and r.lux == 0  # the sky takes a reading of any age with the sun this low
    assert r.fresh is False
    assert k.update(t(1), 0, 15 * 60, -5, None).fresh is True  # exactly the smoothing time
    assert k.update(t(2), 0, 15 * 60 + 1, -5, None).fresh is False
    assert k.update(t(3), 500, 10, 40, None).fresh is True
    assert k.update(t(4), 500, 3 * 3600, 40, None).fresh is False  # high sun: stale and not live either
    assert k.update(t(5), None, None, 40, None).fresh is False  # no reading
    assert k.update(t(6), 500, None, 40, None).fresh is False  # a reading with no age is not known to be fresh


def test_a_reading_live_only_by_the_low_sun_can_be_steady_and_not_fresh():
    """The pair a start by light relies on: readings live only because the sun is low (hours old, past the stale time) are
    steady after a whole smoothing time of them, yet not fresh, so a start by light does not trust them."""
    k = mk()  # smoothing 15 minutes, stale after 30
    k.update(t(0), 0, 3 * 3600, -5, None)
    r = k.update(t(15), 0, 3 * 3600 + 15 * 60, -5, None)
    assert (r.sensor, r.steady, r.fresh) == ("live", True, False)


def test_fresh_is_a_report_within_the_smoothing_time():
    """A start by light trusts only a sensor that reported within the time it smooths over: the smoothing time, the stale time
    when smoothing is off, and never longer than the stale time. Nothing else the tracker decides changes."""
    k = mk()  # smoothing 15 minutes, stale after 30
    r = k.update(t(0), 20, 20 * 60, 40, None)
    assert r.sensor == "live" and r.lux == 20 and r.fresh is False  # live (inside the stale time), but not fresh
    assert k.update(t(1), 20, 15 * 60, 40, None).fresh is True
    off = mk(smooth_minutes=0)  # smoothing off: the stale time
    assert off.update(t(0), 20, 30 * 60, 40, None).fresh is True
    assert off.update(t(1), 20, 30 * 60 + 1, -5, None).fresh is False
    long = mk(smooth_minutes=45)  # smoothing longer than the stale time: the stale time
    assert long.update(t(0), 20, 30 * 60, 40, None).fresh is True
    assert long.update(t(1), 20, 30 * 60 + 1, -5, None).fresh is False


def test_held_is_neither_usable_nor_fresh():
    k = mk()
    r = k.update(t(0), 600, 0, 40, None)
    assert r.usable and r.fresh
    h = k.held("waiting for Home Assistant")
    assert h is not None and h.usable is False and h.fresh is False


_OLD_FIELDS = ("state", "level", "name", "lux", "smoothed", "lux_age_s", "elevation", "reason", "mode", "sensor", "changed_at")


@pytest.mark.parametrize(
    "inputs",
    [
        (600, 0, 40, None),
        (0, 3 * 3600, -5, None),
        (0, 3 * 3600, 5, False),
        (100, 40 * 60, 40, None),
        (None, None, 40, None),
        (200, 0, 8, True),
        (50, 0, None, None),
        (300, 0, 1, False),
    ],
)
def test_the_other_fields_are_as_before(inputs):
    """What `update` gives for the fields that were there is what the tracker's own state says it should be, and is the same
    however the new fields are read: nothing the sky decides depends on them."""
    k = mk(min_stay_minutes=0)
    k2 = mk(min_stay_minutes=0)
    first = k.update(t(0), *inputs)
    twin = k2.update(t(0), *inputs)
    assert [getattr(first, f) for f in _OLD_FIELDS] == [getattr(twin, f) for f in _OLD_FIELDS]
    lux, age, el, rising = inputs
    assert first.lux_age_s == age and first.elevation == el
    assert first.state == k.state and first.level == k.level and first.changed_at == k.changed_at
    assert first.lux == (lux if first.sensor == "live" else None)
    assert k.dump() == k2.dump()  # nothing new is saved
    assert set(k.dump()) == {"level", "changed_at", "last_move", "armed", "seen_offline", "mode", "sun_leads"}


def test_steady_is_a_whole_smoothing_time_of_live_readings():
    k = mk()  # smoothing 15 minutes
    assert k.update(t(0), 600, 0, 40, None).steady is False  # a single live reading is never steady
    assert k.update(t(14), 600, 0, 40, None).steady is False
    assert k.update(t(15), 600, 0, 40, None).steady is True
    assert k.update(t(16), None, None, 40, None).steady is False  # one reading that is not live resets it
    assert k.update(t(17), 600, 0, 40, None).steady is False
    assert k.update(t(31), 600, 0, 40, None).steady is False  # 14 minutes since t(17)
    assert k.update(t(32), 600, 0, 40, None).steady is True


def test_steady_waits_again_after_a_stale_reading_and_after_held():
    k = mk()
    for m in range(0, 20):
        r = k.update(t(m), 600, 0, 40, None)
    assert r.steady is True
    assert k.update(t(20), 600, 40 * 60, 40, None).steady is False  # stale in daylight: not live
    k.update(t(21), 600, 0, 40, None)
    assert k.held("waiting for Home Assistant").steady is False
    assert k.update(t(22), 600, 0, 40, None).steady is False  # back after held: one reading
    assert k.update(t(36), 600, 0, 40, None).steady is False
    assert k.update(t(37), 600, 0, 40, None).steady is True


def test_steady_is_false_after_a_load_until_a_whole_window():
    a = mk()
    for m in range(0, 20):
        r = a.update(t(m), 600, 0, 40, None)
    assert r.steady is True
    b = mk()
    b.load(a.dump())
    assert b.update(t(30), 600, 0, 40, None).steady is False
    assert b.update(t(44), 600, 0, 40, None).steady is False
    assert b.update(t(45), 600, 0, 40, None).steady is True


def test_steady_with_no_smoothing_is_true_on_the_first_live_reading():
    k = mk(**quick)  # a window of no length: the first live reading fills it
    assert k.update(t(0), 600, 0, 40, None).steady is True
    assert k.update(t(1), None, None, 40, None).steady is False
    assert k.update(t(2), 600, 0, 40, None).steady is True
