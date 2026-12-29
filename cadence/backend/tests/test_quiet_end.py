"""A night that follows people. Whether a sensor, or a Cadence sensor group, sees someone, and since when not, has one
reader (`Engine._seen`). What an end "when the building is quiet" does at a moment is one pure rule (`quiet_step`)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cadence.engine.engine import KIND_PLAN, Seen
from cadence.engine.quiet import MAX_QUIET_MINUTES, quiet_for, quiet_step
from cadence.engine.schedule import resolve_day
from cadence.models import ChapterStart, DayPlan, SensorGroup, Settings, Template, Variant, VariantCondition
from cadence.seed import load_seed

from .conftest import make_engine
from .test_away import _setup as _away_setup
from .test_chapter_ends import CLOUDY, SUNNY, _ch, _chapter, _template, _tick, clock
from .test_chapter_ends import at as on_the_day
from .test_default_chapter import _def, _tmpl
from .test_engine import _configure
from .test_presence import _setup as _presence_setup

ZONE = ZoneInfo("Etc/GMT+7")
HALL, LOUNGE = "binary_sensor.hall", "binary_sensor.lounge"
IN_USE = "group:in_use"
NO_OPINION = Seen(None, None)
LOOKS = [
    Variant(key="busy", label="Busy", when=VariantCondition(motion=True), scene_ids=["day_sunny"]),
    Variant(key="quiet", label="Quiet", scene_ids=["day_cloudy"]),
]


def at(hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 9, 22, h, m, tzinfo=ZONE)


def _group(engine, mode: str = "any", entities: tuple[str, ...] = (HALL, LOUNGE)):
    """The sensor group `group:in_use`, saved. Returns the settings."""
    s = engine.settings()
    s.sensor_groups = [SensorGroup(id="in_use", name="In use", entities=list(entities), mode=mode)]
    engine.save_settings(s)
    return engine.settings()


def _since(ha, eid: str, state: str, hhmm: str) -> None:
    """The sensor has been in `state` since that time of the day."""
    ha.set(eid, state)
    ha.states[eid]["last_changed"] = at(hhmm).isoformat()


# ------------------------------------------------------------------------------------- one reader of a sensor reference


def test_an_entity_that_is_on_off_or_gone(engine, fake_ha):
    s = engine.settings()
    fake_ha.set(HALL, "on")
    assert engine._seen(HALL, s) == Seen(True, None)
    fake_ha.set(HALL, "off")
    seen = engine._seen(HALL, s)
    assert seen.on is False and seen.since == datetime.fromisoformat(fake_ha.states[HALL]["last_changed"])
    for state in ("unavailable", "unknown"):
        fake_ha.set(HALL, state)
        assert engine._seen(HALL, s) == NO_OPINION
    assert engine._seen("binary_sensor.never_heard_of", s) == NO_OPINION
    assert engine._seen(None, s) == engine._seen("group:gone", s) == NO_OPINION


def test_quiet_is_counted_from_the_latest_change_of_any_member(engine, fake_ha):
    s = _group(engine)
    _since(fake_ha, HALL, "off", "21:00")
    _since(fake_ha, LOUNGE, "off", "21:40")
    assert engine._seen(IN_USE, s) == Seen(False, at("21:40"))
    _since(fake_ha, LOUNGE, "unavailable", "21:50")
    assert engine._seen(IN_USE, s) == Seen(False, at("21:00"))  # from the member that can be read
    _since(fake_ha, LOUNGE, "on", "21:55")
    assert engine._seen(IN_USE, s) == Seen(True, None)


def test_a_group_of_mode_all_is_off_when_one_member_is(engine, fake_ha):
    s = _group(engine, mode="all")
    _since(fake_ha, HALL, "on", "21:00")
    _since(fake_ha, LOUNGE, "off", "21:40")
    assert engine._seen(IN_USE, s) == Seen(False, at("21:40"))
    _since(fake_ha, LOUNGE, "on", "21:50")
    assert engine._seen(IN_USE, s) == Seen(True, None)


def test_a_group_with_nothing_to_read_has_no_opinion(engine, fake_ha):
    s = _group(engine)
    fake_ha.set(HALL, "unavailable")
    fake_ha.set(LOUNGE, "unknown")
    assert engine._seen(IN_USE, s) == NO_OPINION
    assert engine._seen(IN_USE, _group(engine, entities=())) == NO_OPINION


def test_home_assistant_not_connected_has_no_opinion(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.connected.clear()
    engine = make_engine(store, fake_ha, tmp_path, connect=False)
    s = _group(engine)
    fake_ha.set(LOUNGE, "off")
    for state in ("on", "off"):  # the states kept from before the connection went say nothing of now
        fake_ha.set(HALL, state)
        assert engine._seen(HALL, s) == engine._seen(IN_USE, s) == NO_OPINION


def test_the_presence_cause_is_worded_as_before(engine, fake_ha):
    s = _group(engine)
    fake_ha.set(HALL, "off", friendly_name="Hall motion")
    fake_ha.set(LOUNGE, "on", friendly_name="Lounge motion")
    assert engine._seen_by(IN_USE, s) == engine._seen_by(LOUNGE, s) == "Lounge motion"
    fake_ha.set(HALL, "on", friendly_name="Hall motion")
    assert engine._seen_by(IN_USE, s) == "Hall motion"  # the first by id, of two
    fake_ha.set(HALL, "on")
    assert engine._seen_by(HALL, s) == HALL  # one with no name of its own
    fake_ha.set(HALL, "off", friendly_name="Hall motion")
    fake_ha.set(LOUNGE, "off", friendly_name="Lounge motion")
    assert engine._seen_by(IN_USE, s) == "In use (group)"
    assert engine._seen_by(HALL, s) == HALL
    assert engine._seen_by(None, s) == "sensor"


# ---------------------------------------------------------------------------------- a chapter's motion sensor is a group


def _follows_the_group(engine, fake_ha, mode: str = "any") -> None:
    """A chapter from 08:00 whose looks follow motion on `group:in_use`, for five minutes after it clears."""
    _configure(engine, fake_ha)
    _group(engine, mode)
    _template(engine, _ch("day", clock("08:00"), variants=LOOKS, motion_entity=IN_USE, motion_hold_minutes=5))
    fake_ha.set(HALL, "off", _age_s=3600)
    fake_ha.set(LOUNGE, "off", _age_s=3600)


async def test_a_chapter_whose_motion_sensor_is_a_group_sees_motion(engine, fake_ha):
    _follows_the_group(engine, fake_ha)
    assert CLOUDY in await _tick(engine, on_the_day(9, 0))
    fake_ha.set(LOUNGE, "on")
    assert SUNNY in await _tick(engine, on_the_day(9, 1))
    assert (engine.last_status.motion["active"], engine.last_status.motion["entity"]) == (True, IN_USE)
    fake_ha.set(LOUNGE, "off")
    assert await _tick(engine, on_the_day(9, 2)) == []  # its hold: five minutes from when it was last on
    assert engine.last_status.motion["active"] is True
    engine.motion_last_on[IN_USE] -= 5 * 60  # (the motion memory is on the real clock)
    assert CLOUDY in await _tick(engine, on_the_day(9, 7))
    assert engine.last_status.motion["active"] is False


async def test_with_nothing_remembered_a_groups_hold_counts_from_its_last_change(engine, fake_ha):
    """After a restart: the lounge cleared four minutes ago, the hall an hour ago."""
    _follows_the_group(engine, fake_ha)
    fake_ha.set(LOUNGE, "off", _age_s=4 * 60)
    assert SUNNY in await _tick(engine, on_the_day(9, 0))
    fake_ha.set(LOUNGE, "off", _age_s=6 * 60)
    assert CLOUDY in await _tick(engine, on_the_day(9, 2))


async def test_someone_seen_by_a_group_between_two_ticks_wakes_the_tick_and_is_remembered(engine, fake_ha):
    _follows_the_group(engine, fake_ha)
    await _tick(engine, on_the_day(9, 0))
    engine.motion_last_on[IN_USE] = 0.0  # seen long ago, so the hold does not count from the last change
    engine._wake.clear()
    await fake_ha.fire(LOUNGE, "on")
    assert engine._wake.is_set()
    await fake_ha.fire(LOUNGE, "off")
    assert SUNNY in await _tick(engine, on_the_day(9, 1))


async def test_one_member_of_a_group_of_mode_all_is_not_motion(engine, fake_ha):
    _follows_the_group(engine, fake_ha, mode="all")
    await _tick(engine, on_the_day(9, 0))
    await fake_ha.fire(LOUNGE, "on")
    assert IN_USE not in engine.motion_last_on
    await fake_ha.fire(HALL, "on")
    assert IN_USE in engine.motion_last_on


async def test_someone_seen_between_two_ticks_under_yesterdays_chapter_is_remembered(engine, fake_ha):
    """The evening runs on past midnight into a day none of whose chapters names its sensor."""
    _configure(engine, fake_ha)
    _group(engine)
    _template(engine, _ch("evening", clock("18:00"), variants=LOOKS, motion_entity=IN_USE, motion_hold_minutes=5))
    engine.store.put(KIND_PLAN, "2026-09-23", DayPlan(date="2026-09-23", chapters=[_ch("morning", clock("07:00"))]).model_dump())
    fake_ha.set(HALL, "off", _age_s=3600)
    fake_ha.set(LOUNGE, "off", _age_s=3600)
    assert CLOUDY in await _tick(engine, on_the_day(20, 0))
    assert await _tick(engine, on_the_day(0, 30, day=23)) == [] and _chapter(engine) == "evening"
    engine.motion_last_on[IN_USE] = 0.0  # seen long ago, so the hold does not count from the last change
    await fake_ha.fire(LOUNGE, "on")
    await fake_ha.fire(LOUNGE, "off")
    assert SUNNY in await _tick(engine, on_the_day(0, 31, day=23))


async def test_a_motion_sensor_that_is_the_buildings_presence_sensor_too_is_remembered(engine, fake_ha):
    _presence_setup(engine, fake_ha)
    sensor = engine.settings().motion_entity
    await engine.tick()
    assert sensor in engine._presence_members and sensor not in engine.motion_last_on
    await fake_ha.fire(sensor, "on")
    assert sensor in engine.motion_last_on


async def test_a_motion_sensor_that_is_the_away_sensor_too_is_remembered(engine, fake_ha):
    _away_setup(engine, fake_ha)
    s = engine.settings()
    s.motion_entity = s.away.sensor
    engine.save_settings(s)
    await engine.tick()
    assert s.away.sensor in engine._away_members and s.away.sensor not in engine.motion_last_on
    await fake_ha.fire(s.away.sensor, "on")
    assert s.away.sensor in engine.motion_last_on


async def test_what_a_sensor_says_while_home_assistant_is_not_connected_is_not_remembered(engine, fake_ha):
    _follows_the_group(engine, fake_ha)
    fake_ha.connected.clear()
    await fake_ha.fire(LOUNGE, "on")
    assert IN_USE not in engine.motion_last_on


async def test_a_default_whose_motion_sensor_is_a_group_sees_motion(engine, fake_ha):
    _configure(engine, fake_ha)
    _group(engine)
    _def(engine, variants=LOOKS, motion_entity=IN_USE, motion_hold_minutes=0)
    _tmpl(engine, _ch("day", clock("08:00"), "evening_dark", end=clock("12:00")))
    fake_ha.set(HALL, "off", _age_s=3600)
    fake_ha.set(LOUNGE, "off", _age_s=3600)
    assert CLOUDY in await _tick(engine, on_the_day(12, 5))
    engine._wake.clear()
    await fake_ha.fire(HALL, "on")
    assert engine._wake.is_set()  # a member wakes the tick, as a single sensor does
    assert SUNNY in await _tick(engine, on_the_day(12, 10))
    assert _chapter(engine) == "default:night"


# ------------------------------------------------------------------------------------------ motion that cannot be read


async def test_a_motion_sensor_that_has_just_gone_unavailable_has_no_opinion(engine, fake_ha):
    """Going unavailable is a change of the sensor, but nobody was seen: with nothing remembered it is not motion."""
    _follows_the_group(engine, fake_ha)
    fake_ha.set(HALL, "unavailable")
    fake_ha.set(LOUNGE, "unavailable")
    assert CLOUDY in await _tick(engine, on_the_day(9, 0))
    assert engine.last_status.motion["active"] is None


async def test_an_end_on_motion_waits_while_home_assistant_is_not_connected(engine, fake_ha):
    _configure(engine, fake_ha)
    fake_ha.set(HALL, "on")
    quiet = ChapterStart(kind="motion")
    day = _ch("day", clock("08:00"), end=quiet, motion_entity=HALL, motion_hold_minutes=0)
    _template(engine, day, _ch("evening", clock("18:00"), "evening_dark"))
    await _tick(engine, on_the_day(9, 0))
    fake_ha.set(HALL, "off")
    fake_ha.connected.clear()
    await _tick(engine, on_the_day(9, 1))
    assert _chapter(engine) == "day" and engine.ended == {}
    fake_ha.connected.set()
    await _tick(engine, on_the_day(9, 2))
    assert _chapter(engine) is None and engine.ended == {"2026-09-22|day": on_the_day(9, 2).isoformat()}


# --------------------------------------------------------------------- the end "when the building is quiet": what it does


Q, F = timedelta(minutes=15), timedelta(minutes=10)  # quiet for this long; what the fade-out takes


@pytest.mark.parametrize(
    "now, on, since, closing, act",
    [
        ("20:59", False, "20:00", None, "stay"),  # before "no sooner than"
        ("21:00", False, "20:00", None, "close"),  # a lull from before it counts once it has come
        ("22:00", True, None, None, "stay"),
        ("22:00", None, None, None, "stay"),  # no opinion
        ("22:00", False, None, None, "stay"),  # off, since when not known
        ("22:14", False, "22:00", None, "stay"),
        ("22:15", False, "22:00", None, "close"),
        ("22:20", False, "22:00", ("22:15", "22:25"), "stay"),
        ("22:20", True, None, ("22:15", "22:25"), "reopen"),
        ("22:20", None, None, ("22:15", "22:25"), "stay"),
        ("22:25", True, None, ("22:15", "22:25"), "end"),  # the fade is over: it has ended
    ],
)
def test_what_a_quiet_end_does(now, on, since, closing, act):
    fading = closing and (at(closing[0]), at(closing[1]))
    step = quiet_step(at(now), earliest=at("21:00"), latest=at("23:30"), quiet=Q, fade=F, on=on, since=since and at(since), closing=fading)
    assert step == act


def test_at_the_latest_it_ends_and_motion_no_longer_brings_it_back():
    seen = {"earliest": None, "latest": at("23:30"), "quiet": Q, "fade": F, "on": True, "since": None}
    assert quiet_step(at("23:29"), **seen, closing=None) == "stay"
    assert quiet_step(at("23:30"), **seen, closing=None) == "end"
    assert quiet_step(at("23:29"), **seen, closing=(at("23:25"), at("23:35"))) == "reopen"
    assert quiet_step(at("23:32"), **seen, closing=(at("23:25"), at("23:35"))) == "stay"


def test_with_no_latest_someone_seen_brings_it_back_at_any_time():
    fading = (at("23:25"), at("23:35"))
    assert quiet_step(at("23:32"), earliest=None, latest=None, quiet=Q, fade=F, on=True, since=None, closing=fading) == "reopen"


@pytest.mark.parametrize("fade_s, act", [(0, "end"), (59, "end"), (60, "close")])
def test_with_nothing_to_fade_to_it_ends_when_quiet(fade_s, act):
    """A fade shorter than a minute is not a slow fade: there is nothing for someone seen to bring back."""
    fade = timedelta(seconds=fade_s)
    assert quiet_step(at("22:15"), earliest=None, latest=None, quiet=Q, fade=fade, on=False, since=at("22:00"), closing=None) == act


@pytest.mark.parametrize(
    "minutes, quiet",
    [(15, 15), (0.5, 0.5), (1440, 1440), (1441, 1440), (1e300, 1440)] + [(m, None) for m in (None, 0, -5, float("nan"), float("inf"), float("-inf"))],
)
def test_how_long_it_must_be_quiet_has_one_reader_and_one_limit(minutes, quiet):
    end = ChapterStart(kind="quiet", entity_id=IN_USE, quiet_minutes=minutes)
    assert quiet_for(end) == (None if quiet is None else timedelta(minutes=quiet))
    assert MAX_QUIET_MINUTES == 1440


def test_with_no_time_to_be_quiet_for_it_ends_only_at_the_latest():
    """A stored end with no quiet minutes that can be read. A fade-out already under way still runs to its end."""
    seen = {"earliest": None, "latest": at("23:30"), "quiet": None, "fade": F, "on": False, "since": at("19:00")}
    assert quiet_step(at("23:29"), **seen, closing=None) == "stay"
    assert quiet_step(at("23:30"), **seen, closing=None) == "end"
    fading = (at("22:15"), at("22:25"))
    assert quiet_step(at("22:20"), **seen, closing=fading) == "stay"
    assert quiet_step(at("22:20"), **{**seen, "on": True}, closing=fading) == "reopen"
    assert quiet_step(at("22:25"), **seen, closing=fading) == "end"


def test_a_quiet_end_is_laid_out_as_the_other_waiting_ends_are():
    end = ChapterStart(kind="quiet", entity_id=IN_USE, quiet_minutes=15, earliest="21:00", latest="04:00")
    template = Template(id="t", name="T", chapters=[_ch("evening", clock("18:30"), end=end)])
    (row,) = resolve_day(date(2026, 9, 22), template, None, Settings(), ZONE, None)
    assert (row.end, row.end_pending, row.end_kind) == (None, True, "quiet")
    assert row.end_earliest == at("21:00").isoformat() and row.end_latest == (at("04:00") + timedelta(days=1)).isoformat()


async def test_a_stored_start_of_the_quiet_kind_starts_at_its_latest(engine, fake_ha):
    """No save makes one (`routes._check_quiet`), but a document written by hand may hold one: it waits for nothing it can
    read, as a `sensor` start with no sensor does."""
    _configure(engine, fake_ha)
    odd = ChapterStart(kind="quiet", entity_id=HALL, quiet_minutes=15, earliest="09:00", latest="10:00")
    _template(engine, _ch("day", clock("08:00")), _ch("odd", odd, "day_cloudy"))
    fake_ha.set(HALL, "off", _age_s=3600)
    assert SUNNY in await _tick(engine, on_the_day(8, 30))
    assert await _tick(engine, on_the_day(9, 59)) == [] and _chapter(engine) == "day"
    assert CLOUDY in await _tick(engine, on_the_day(10, 0))
    assert _chapter(engine) == "odd"


async def test_the_sensor_of_a_quiet_end_wakes_the_tick(engine, fake_ha):
    _configure(engine, fake_ha)
    _group(engine)
    end = ChapterStart(kind="quiet", entity_id=IN_USE, quiet_minutes=15, latest="23:30")
    _template(engine, _ch("evening", clock("18:00"), end=end))
    await _tick(engine, on_the_day(19, 0))
    engine._wake.clear()
    await fake_ha.fire(LOUNGE, "on")
    assert engine._wake.is_set()
