"""A night that follows people. Whether a sensor, or a Cadence sensor group, sees someone, and since when not, has one
reader (`Sensors.seen`). What an end "when the building is quiet" does at a moment is one pure rule (`quiet_step`), and the
tick acts on it: the lights fade to the default beneath, and when the fade is over the chapter ends."""

from __future__ import annotations

import asyncio
import copy
import time
from datetime import date, datetime, timedelta

import pytest

from cadence.engine import engine as engine_module
from cadence.engine import hands
from cadence.engine.by_hand import put_back
from cadence.engine.day.defaults import DayDefaults
from cadence.engine.engine import KIND_PLAN, KIND_TEMPLATE, Engine
from cadence.engine.overlays.only_occupied import LIGHTS_FOUND_ON
from cadence.engine.quiet import MAX_QUIET_MINUTES, quiet_for, quiet_step
from cadence.engine.schedule import resolve_day
from cadence.engine.sensors import Seen
from cadence.engine.timetable import ends as ends_module
from cadence.engine.today import Moment, Today
from cadence.models import (
    ChapterHold,
    ChapterMusic,
    ChapterStart,
    DayPlan,
    MusicAction,
    NamedCondition,
    PresenceConfig,
    RuleCondition,
    SensorGroup,
    Settings,
    Template,
    TemplateRule,
    Variant,
    VariantCondition,
)
from cadence.seed import load_seed
from cadence.services import conditions

from .conftest import FakeHA, make_engine, quick_lamp_checks
from .test_after_midnight import _scene, marked
from .test_away import _setup as _away_setup
from .test_carried_day import ZONE, at
from .test_chapter_ends import CLOUDY, SUNNY, _ch, _chapter, _journal, _logged, _template, _tick, clock
from .test_chapter_ends import at as on_the_day
from .test_default_chapter import _def, _grounds, _lamps, _plan, _tmpl
from .test_engine import _configure, _freeze
from .test_lamps_engine import CT
from .test_presence import _block
from .test_presence import _setup as _presence_setup
from .test_rejudge import _stale
from .test_sky_engine import quick
from .test_start_by_light import _differences, _everything
from .test_storylines import _storyline

HALL, LOUNGE, YARD = "binary_sensor.hall", "binary_sensor.lounge", "binary_sensor.yard"
IN_USE = "group:in_use"
BOOKINGS = "calendar.bookings"
NO_OPINION = Seen(None, None)
LOOKS = [
    Variant(key="busy", label="Busy", when=VariantCondition(motion=True), scene_ids=["day_sunny"]),
    Variant(key="quiet", label="Quiet", scene_ids=["day_cloudy"]),
]


DAY = "2026-09-22"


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
    assert engine.sensors.seen(HALL, s) == Seen(True, None)
    fake_ha.set(HALL, "off")
    seen = engine.sensors.seen(HALL, s)
    assert seen.on is False and seen.since == datetime.fromisoformat(fake_ha.states[HALL]["last_changed"])
    for state in ("unavailable", "unknown"):
        fake_ha.set(HALL, state)
        assert engine.sensors.seen(HALL, s) == NO_OPINION
    assert engine.sensors.seen("binary_sensor.never_heard_of", s) == NO_OPINION
    assert engine.sensors.seen(None, s) == engine.sensors.seen("group:gone", s) == NO_OPINION


def test_quiet_is_counted_from_the_latest_change_of_any_member(engine, fake_ha):
    s = _group(engine)
    _since(fake_ha, HALL, "off", "21:00")
    _since(fake_ha, LOUNGE, "off", "21:40")
    assert engine.sensors.seen(IN_USE, s) == Seen(False, at("21:40"))
    _since(fake_ha, LOUNGE, "unavailable", "21:50")
    assert engine.sensors.seen(IN_USE, s) == Seen(False, at("21:50"))  # one that drops out has changed too: it may have seen someone until then
    _since(fake_ha, LOUNGE, "on", "21:55")
    assert engine.sensors.seen(IN_USE, s) == Seen(True, None)


def test_a_group_of_mode_all_is_off_when_one_member_is(engine, fake_ha):
    s = _group(engine, mode="all")
    _since(fake_ha, HALL, "on", "21:00")
    _since(fake_ha, LOUNGE, "off", "21:40")
    assert engine.sensors.seen(IN_USE, s) == Seen(False, at("21:40"))
    _since(fake_ha, LOUNGE, "on", "21:50")
    assert engine.sensors.seen(IN_USE, s) == Seen(True, None)


def test_a_group_with_nothing_to_read_has_no_opinion(engine, fake_ha):
    s = _group(engine)
    fake_ha.set(HALL, "unavailable")
    fake_ha.set(LOUNGE, "unknown")
    assert engine.sensors.seen(IN_USE, s) == NO_OPINION
    assert engine.sensors.seen(IN_USE, _group(engine, entities=())) == NO_OPINION


def test_home_assistant_not_connected_has_no_opinion(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.connected.clear()
    engine = make_engine(store, fake_ha, tmp_path, connect=False)
    s = _group(engine)
    fake_ha.set(LOUNGE, "off")
    for state in ("on", "off"):  # the states kept from before the connection went say nothing of now
        fake_ha.set(HALL, state)
        assert engine.sensors.seen(HALL, s) == engine.sensors.seen(IN_USE, s) == NO_OPINION


def test_the_presence_cause_is_worded_as_before(engine, fake_ha):
    s = _group(engine)
    fake_ha.set(HALL, "off", friendly_name="Hall motion")
    fake_ha.set(LOUNGE, "on", friendly_name="Lounge motion")
    assert engine.sensors.seen_by(IN_USE, s) == engine.sensors.seen_by(LOUNGE, s) == "Lounge motion"
    fake_ha.set(HALL, "on", friendly_name="Hall motion")
    assert engine.sensors.seen_by(IN_USE, s) == "Hall motion"  # the first by id, of two
    fake_ha.set(HALL, "on")
    assert engine.sensors.seen_by(HALL, s) == HALL  # one with no name of its own
    fake_ha.set(HALL, "off", friendly_name="Hall motion")
    fake_ha.set(LOUNGE, "off", friendly_name="Lounge motion")
    assert engine.sensors.seen_by(IN_USE, s) == "In use (group)"
    assert engine.sensors.seen_by(HALL, s) == HALL
    assert engine.sensors.seen_by(None, s) == "sensor"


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
    engine.sensors.motion_last_on[IN_USE] -= 5 * 60  # (the motion memory is on the real clock)
    assert CLOUDY in await _tick(engine, on_the_day(9, 7))
    assert engine.last_status.motion["active"] is False


async def test_with_nothing_remembered_a_groups_hold_counts_from_its_last_change(engine, fake_ha):
    """After a restart: the lounge cleared four minutes ago, the hall an hour ago."""
    _follows_the_group(engine, fake_ha)
    fake_ha.set(LOUNGE, "off", _age_s=4 * 60)
    assert SUNNY in await _tick(engine, on_the_day(9, 0))
    fake_ha.set(LOUNGE, "off", _age_s=6 * 60)
    assert CLOUDY in await _tick(engine, on_the_day(9, 2))


async def test_with_nothing_remembered_a_sensor_that_drops_out_of_a_group_is_not_motion(engine, fake_ha):
    """It has not seen anybody come: no look for motion comes up because a battery has died."""
    _follows_the_group(engine, fake_ha)
    fake_ha.set(LOUNGE, "unavailable")
    assert CLOUDY in await _tick(engine, on_the_day(9, 0))
    assert engine.last_status.motion["active"] is False and engine.sensors.motion_last_on == {}
    fake_ha.set(HALL, "off", _age_s=4 * 60)  # (the hall, which can be read, cleared four minutes ago)
    assert SUNNY in await _tick(engine, on_the_day(9, 1))


async def test_someone_seen_by_a_group_between_two_ticks_wakes_the_tick_and_is_remembered(engine, fake_ha):
    _follows_the_group(engine, fake_ha)
    await _tick(engine, on_the_day(9, 0))
    engine.sensors.motion_last_on[IN_USE] = 0.0  # seen long ago, so the hold does not count from the last change
    engine._wake.clear()
    await fake_ha.fire(LOUNGE, "on")
    assert engine._wake.is_set()
    await fake_ha.fire(LOUNGE, "off")
    assert SUNNY in await _tick(engine, on_the_day(9, 1))


async def test_one_member_of_a_group_of_mode_all_is_not_motion(engine, fake_ha):
    _follows_the_group(engine, fake_ha, mode="all")
    await _tick(engine, on_the_day(9, 0))
    await fake_ha.fire(LOUNGE, "on")
    assert IN_USE not in engine.sensors.motion_last_on
    await fake_ha.fire(HALL, "on")
    assert IN_USE in engine.sensors.motion_last_on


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
    engine.sensors.motion_last_on[IN_USE] = 0.0  # seen long ago, so the hold does not count from the last change
    await fake_ha.fire(LOUNGE, "on")
    await fake_ha.fire(LOUNGE, "off")
    assert SUNNY in await _tick(engine, on_the_day(0, 31, day=23))


async def test_a_motion_sensor_that_is_the_buildings_presence_sensor_too_is_remembered(engine, fake_ha):
    _presence_setup(engine, fake_ha)
    sensor = engine.settings().motion_entity
    await engine.tick()
    assert sensor in engine.only_occupied.members and sensor not in engine.sensors.motion_last_on
    await fake_ha.fire(sensor, "on")
    assert sensor in engine.sensors.motion_last_on


async def test_a_motion_sensor_that_is_the_away_sensor_too_is_remembered(engine, fake_ha):
    _away_setup(engine, fake_ha)
    s = engine.settings()
    s.motion_entity = s.away.sensor
    engine.save_settings(s)
    await engine.tick()
    assert s.away.sensor in engine.away_mode.members and s.away.sensor not in engine.sensors.motion_last_on
    await fake_ha.fire(s.away.sensor, "on")
    assert s.away.sensor in engine.sensors.motion_last_on


async def test_what_a_sensor_says_while_home_assistant_is_not_connected_is_not_remembered(engine, fake_ha):
    _follows_the_group(engine, fake_ha)
    fake_ha.connected.clear()
    await fake_ha.fire(LOUNGE, "on")
    assert IN_USE not in engine.sensors.motion_last_on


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
    assert _chapter(engine) == "day" and engine.remembered.ended == {}
    fake_ha.connected.set()
    await _tick(engine, on_the_day(9, 2))
    assert _chapter(engine) is None and engine.remembered.ended == {"2026-09-22|day": on_the_day(9, 2).isoformat()}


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


# ------------------------------------------------------------------------------------ the end "when the building is quiet"
# The site: Evening (18:30, scene.evening over 5 minutes) ends when the hall and the lounge have been quiet for 15 minutes, no
# sooner than 21:00 and at the latest 23:30; the default beneath is Nightlight (scene.night_quiet over 10 minutes).


QUIET_END = ChapterStart(kind="quiet", entity_id=IN_USE, quiet_minutes=15, earliest="21:00", latest="23:30")
LIGHTS = ["light.bar", "light.lounge"]
FADING = "'Evening' has been quiet for 15 min: fading to 'Nightlight' · Quiet"
STAYED_QUIET = "'Evening' ended: the building stayed quiet"
AT_ITS_LATEST = "'Evening' ended at its latest time"


def _quiet_since(ha: FakeHA, hhmm: str, day: int = 22) -> None:
    """Nobody in the hall nor in the lounge since that time."""
    for eid, name in ((HALL, "Hall motion"), (LOUNGE, "Lounge motion")):
        ha.set(eid, "off", friendly_name=name)
        ha.states[eid]["last_changed"] = at(hhmm, day).isoformat()


def _someone(ha: FakeHA) -> None:
    ha.set(HALL, "on", friendly_name="Hall motion")


def _faded(calls: list) -> list[tuple[str, int]]:
    return [(c[3]["scene"], c[3]["duration"]) for c in calls if c[:2] == ("lutron_scene_fade", "fade_to_scene")]


def _pressed(calls: list) -> list[str]:
    return [c[2]["entity_id"] for c in calls if c[:2] == ("scene", "turn_on")]


def _music_calls(calls: list) -> list:
    return [c for c in calls if c[0] == "media_player"]


def _lines(e: Engine) -> list[str]:
    """Every Activity line."""
    return [x["entry"]["message"] for x in e.events if x.get("type") == "log"]


def _said(e: Engine) -> list[str]:
    """What Activity says of the chapters."""
    return [x["entry"]["message"] for x in e.events if x.get("type") == "log" and x["entry"]["kind"] == "chapter"]


async def _site(store, ha: FakeHA, tmp_path, *more, end=QUIET_END, default: str | None = "nightlight", night: dict | None = None, **evening):
    """The site at 20:00, someone in the hall: Evening's look is up and has landed. `more` are chapters after Evening, `night`
    fields of Nightlight, `evening` fields of Evening."""
    load_seed(store, "starter")
    ha.config["time_zone"] = "Etc/GMT+7"
    e = make_engine(store, ha, tmp_path)
    _configure(e, ha)
    for sid in ("night_quiet", "evening_dim"):
        _scene(e, ha, sid, sid)
    ha.lutron_scenes = {f"scene.{s}": LIGHTS for s in ("evening", "evening_dim", "night_quiet", "day_sunny", "day_cloudy")}
    _group(e)
    quiet = [Variant(key="quiet", label="Quiet", scene_ids=["night_quiet"])]
    _def(e, "nightlight", "Nightlight", **{"variants": quiet, "fade_minutes": 10, **(night or {})})
    template = evening.pop("presence", None)
    _tmpl(e, _ch("evening", clock("18:30"), "evening_dark", end=end, **{"fade_minutes": 5, **evening}), *more, default=default, presence=template)
    _quiet_since(ha, "18:00")
    _someone(ha)
    await _tick(e, at("18:30"))
    await ha.fire("switch.led_evening", "on")
    e.exec.forget_lutron_fades()
    await _tick(e, at("20:00"))
    ha.calls.clear()
    return e, ha


@pytest.fixture
async def site(store, fake_ha, tmp_path):
    return await _site(store, fake_ha, tmp_path)


@pytest.fixture
async def site_without_default(store, fake_ha, tmp_path):
    return await _site(store, fake_ha, tmp_path, default=None)


@pytest.fixture
async def site_with_two_evening_looks(store, fake_ha, tmp_path):
    looks = [
        Variant(key="on", label="On", when=VariantCondition(sky=["sunny"]), scene_ids=["evening_dark"]),
        Variant(key="dim", label="Dim", scene_ids=["evening_dim"]),
    ]
    e, ha = await _site(store, fake_ha, tmp_path, variants=looks)
    quick(e)
    assert await _tick(e, at("20:01")) == [] and e.look_on.record["variant_key"] == "on"
    return e, ha


async def test_quiet_for_the_minutes_fades_to_the_default_and_then_ends(site):
    e, ha = site
    _quiet_since(ha, "21:40")
    assert await _tick(e, at("21:54")) == [] and "closing" not in e.look_on.record
    calls = await _tick(e, at("21:55"))
    assert _faded(calls) == [("scene.night_quiet", 600)] and _pressed(calls) == []
    assert (e.look_on.record["date"], e.look_on.record["chapter_id"], e.look_on.record["variant_key"]) == (DAY, "evening", "on")
    assert e.look_on.record["closing"] == {"since": at("21:55").isoformat(), "until": at("22:05").isoformat()}
    assert e.last_status.chapter["id"] == "evening" and e.last_status.closing == e.look_on.record["closing"]
    assert _said(e)[-1] == FADING
    assert e.look_on.transition["label"] == "Nightlight" and e.look_on.transition["until"] == at("22:05").isoformat()
    assert await _tick(e, at("22:04")) == []
    await _tick(e, at("22:05"))
    assert e.remembered.ended == {f"{DAY}|evening": at("22:05").isoformat()}
    assert e.last_status.chapter["id"] == "default:nightlight" and "closing" not in e.look_on.record
    assert e.last_status.closing is None and e.last_status.chapter["start"] == at("22:05").isoformat()
    assert STAYED_QUIET in _said(e) and AT_ITS_LATEST not in _said(e)
    assert await _tick(e, at("22:06")) == [] and _said(e).count(STAYED_QUIET) == 1


async def test_the_journal_says_when_it_fades_out_and_when_the_default_takes_over(site):
    e, ha = site
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    last = e.day_journal.record.events[-1]
    assert last == {"t": at("21:55").isoformat(timespec="seconds"), "type": "fading_off", "quiet": 15, "fade": 10, "band": "fading"}
    await _tick(e, at("22:04"))
    assert e.day_journal.record.events[-1] == last  # still fading: nothing new
    await _tick(e, at("22:05"))
    last = e.day_journal.record.events[-1]
    assert (last["type"], last["id"], last["band"]) == ("chapter", "default:nightlight", "lit")


async def test_a_lull_before_no_sooner_than_does_nothing(site):
    e, ha = site
    _quiet_since(ha, "19:00")
    lines = len(_lines(e))
    for when in ("20:15", "20:45", "20:59"):
        assert await _tick(e, at(when)) == [] and "closing" not in e.look_on.record
    assert len(_lines(e)) == lines and e.last_status.closing is None
    assert _faded(await _tick(e, at("21:00"))) == [("scene.night_quiet", 600)]
    assert e.look_on.record["closing"]["until"] == at("21:10").isoformat() and _said(e)[-1] == FADING


async def test_a_manual_hold_is_released_as_the_fade_out_begins(site):
    e, ha = site
    _freeze(e, at("21:30"))
    e.hold.begin("The lights were changed by hand")
    _quiet_since(ha, "21:40")
    assert _faded(await _tick(e, at("21:54"))) == [] and e.hold.active
    assert _faded(await _tick(e, at("21:55"))) == [("scene.night_quiet", 600)]
    assert not e.hold.active and [x["why"] for x in _journal(e, "hold_released")] == ["quiet"]
    assert _logged(e, "Manual hold") == ["Manual hold released: the building is quiet"] and _said(e)[-1] == FADING


async def test_a_sensor_that_cannot_be_read_neither_holds_nor_ends(site):
    e, ha = site
    ha.set(HALL, "unavailable")
    ha.set(LOUNGE, "unavailable")
    lines, when = len(_lines(e)), at("20:01")
    while when < at("23:30"):
        assert await _tick(e, when) == [] and _chapter(e) == "evening", when
        when += timedelta(minutes=1)
    assert len(_lines(e)) == lines and e.remembered.ended == {} and "closing" not in e.look_on.record
    calls = await _tick(e, at("23:30"))
    assert _faded(calls) == [("scene.night_quiet", 600)]  # as at any chapter change
    assert e.remembered.ended == {f"{DAY}|evening": at("23:30").isoformat()} and _chapter(e) == "default:nightlight"
    assert AT_ITS_LATEST in _said(e) and "closing" not in e.look_on.record and _journal(e, "fading_off") == []


async def test_a_sensor_that_drops_out_counts_from_when_it_did(site):
    """The lounge has been empty since 20:00. Somebody is in the hall, whose sensor drops out at 22:00: that says nothing of
    whether they have gone, so the building is quiet since then, not since 20:00."""
    e, ha = site
    _quiet_since(ha, "20:00")
    _someone(ha)
    assert await _tick(e, at("21:59")) == []
    _since(ha, HALL, "unavailable", "22:00")
    assert e.sensors.seen(IN_USE, e.settings()) == Seen(False, at("22:00"))
    for when in ("22:01", "22:14"):
        assert await _tick(e, at(when)) == [] and "closing" not in e.look_on.record, when
    assert _faded(await _tick(e, at("22:15"))) == [("scene.night_quiet", 600)]


@pytest.mark.parametrize("why", ["Cadence off", "Home Assistant away"])
async def test_quiet_while_nothing_can_be_sent_begins_when_it_can(site, why):
    e, ha = site
    _quiet_since(ha, "21:40")
    if why == "Cadence off":
        await e.switch.off()
    else:
        ha.connected.clear()
        e.on_connection(False)
    await _tick(e, at("21:50"))
    lines = len(_lines(e))
    for minute in range(10):
        assert await _tick(e, at("21:55") + timedelta(minutes=minute)) == []
    assert "closing" not in e.look_on.record and e.last_status.closing is None and _chapter(e) == "evening"
    assert len(_lines(e)) == lines and _journal(e, "fading_off") == []
    if why == "Cadence off":
        await e.switch.on()
    else:
        ha.connected.set()
        e.on_connection(True)
    assert _faded(await _tick(e, at("22:10"))) == [("scene.night_quiet", 600)]
    assert e.look_on.record["closing"] == {"since": at("22:10").isoformat(), "until": at("22:20").isoformat()}


async def test_a_fade_out_that_ends_while_home_assistant_is_away_ended_when_it_was_due(site):
    """It ends at the fade's own end, past the latest time, whenever the tick comes; the default's look is sent once it can be."""
    e, ha = site
    _quiet_since(ha, "23:10")
    await _tick(e, at("23:25"))
    assert e.look_on.record["closing"]["until"] == at("23:35").isoformat()
    ha.connected.clear()
    e.on_connection(False)
    assert await _tick(e, at("23:34")) == [] and _chapter(e) == "evening" and e.last_status.closing is not None
    assert await _tick(e, at("23:50")) == []
    assert e.remembered.ended == {f"{DAY}|evening": at("23:35").isoformat()} and _chapter(e) == "default:nightlight"
    assert STAYED_QUIET in _said(e) and AT_ITS_LATEST not in _said(e)
    assert e.last_status.closing is None and e.day_journal.record.events[-1]["band"] == "lit"
    ha.connected.set()
    e.on_connection(True)
    assert _faded(await _tick(e, at("23:51"))) == [("scene.night_quiet", 600)] and "closing" not in e.look_on.record


async def test_with_no_default_beneath_it_ends_when_quiet_and_sends_nothing(site_without_default):
    e, ha = site_without_default
    _quiet_since(ha, "21:40")
    assert await _tick(e, at("21:54")) == [] and _chapter(e) == "evening"
    assert await _tick(e, at("21:55")) == [] and _chapter(e) is None
    assert e.remembered.ended == {f"{DAY}|evening": at("21:55").isoformat()} and "closing" not in e.look_on.record
    assert _said(e)[-1] == STAYED_QUIET
    _someone(ha)
    assert await _tick(e, at("21:56")) == [] and _chapter(e) is None  # it has ended


async def test_with_slow_fades_off_it_ends_when_quiet(site):
    e, ha = site
    s = e.settings()
    s.lutron_fade = False
    e.save_settings(s)
    _quiet_since(ha, "21:40")
    calls = await _tick(e, at("21:55"))
    assert _pressed(calls) == ["scene.night_quiet"] and _faded(calls) == []
    assert e.remembered.ended == {f"{DAY}|evening": at("21:55").isoformat()} and _chapter(e) == "default:nightlight"
    assert STAYED_QUIET in _said(e) and "closing" not in e.look_on.record


async def test_someone_seen_during_the_fade_out_brings_the_look_straight_back(site):
    e, ha = site
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    _someone(ha)
    calls = await _tick(e, at("21:58"))
    assert _pressed(calls) == ["scene.evening"] and _faded(calls) == []  # at once, not at the fade's pace
    assert "closing" not in e.look_on.record and e.last_status.closing is None and e.look_on.transition is None
    assert (e.look_on.record["chapter_id"], e.look_on.record["variant_key"]) == ("evening", "on")
    assert _said(e)[-1] == "Someone is here (Hall motion): back to 'Evening' · On"
    assert _journal(e, "lights_on")[-1]["cause"] == "Hall motion" and _journal(e, "variant") == []
    assert e.day_journal.record.events[-1]["band"] == "lit"
    _quiet_since(ha, "22:10")  # the wait starts again
    assert await _tick(e, at("22:24")) == [] and e.remembered.ended == {}
    assert _faded(await _tick(e, at("22:25"))) == [("scene.night_quiet", 600)]


async def test_someone_seen_during_the_fade_out_ends_a_manual_hold_too(site):
    """As someone who walks into an empty building does. (One can begin while the fade-out is being sent.)"""
    e, ha = site
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    _freeze(e, at("21:56"))
    e.hold.begin("The lights were changed by hand")
    assert _pressed(await _tick(e, at("21:57"))) == [] and e.hold.active and e.last_status.closing is not None
    _someone(ha)
    assert _pressed(await _tick(e, at("21:58"))) == ["scene.evening"] and "closing" not in e.look_on.record
    assert not e.hold.active and _logged(e, "Manual hold") == ["Manual hold released: the building is in use again"]
    assert [x["why"] for x in _journal(e, "hold_released")] == ["in_use"]


def _new_end(e: Engine, end: ChapterStart | None) -> None:
    """The page's edit of Evening's end, on the template that runs."""
    doc = e.store.get(KIND_TEMPLATE, "standard_day")
    doc["chapters"][0]["end"] = end.model_dump() if end is not None else None
    e.store.put(KIND_TEMPLATE, "standard_day", doc)


@pytest.mark.parametrize("end", [None, clock("23:00")], ids=["removed", "another kind"])
async def test_a_fade_out_whose_end_is_gone_brings_the_look_back(site, end):
    e, ha = site
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    await ha.fire("switch.led_evening", "off")  # the lights leave the look
    _new_end(e, end)
    calls = await _tick(e, at("21:57"))
    assert _pressed(calls) == ["scene.evening"] and _faded(calls) == []  # at once
    assert "closing" not in e.look_on.record and e.last_status.closing is None and _chapter(e) == "evening"
    assert _said(e)[-1] == "'Evening' no longer ends when the building is quiet: back to 'Evening' · On"
    assert _journal(e, "lights_on") == [] and e.day_journal.record.events[-1]["band"] == "lit"  # nobody was seen
    await ha.fire("switch.led_evening", "on")
    assert await _tick(e, at("22:06")) == [] and e.remembered.ended == {} and not e.hold.active
    await ha.fire("switch.led_evening", "off")
    assert e.hold.active  # a change by hand is judged again


async def test_a_fade_out_whose_end_is_gone_brings_nothing_back_under_a_manual_hold(site):
    e, ha = site
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    _freeze(e, at("21:56"))
    e.hold.begin("The lights were changed by hand")
    _new_end(e, None)
    assert _pressed(await _tick(e, at("21:57"))) == [] and e.hold.active
    e.hold.release()
    assert _pressed(await _tick(e, at("21:58"))) == ["scene.evening"] and "closing" not in e.look_on.record


async def test_a_fade_out_whose_end_is_gone_waits_for_a_hold_that_begins_on_the_same_tick(site):
    """One save makes the day run only when occupied and takes the end away, in mid-fade: the lights found on with nobody seen
    are held from that tick on, and nobody was seen, so the hold stays and the look waits for it."""
    e, ha = site
    _scene(e, ha, "all_off", "all_off")
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    _tmpl(e, _ch("evening", clock("18:30"), "evening_dark", fade_minutes=5), default="nightlight", presence=PresenceConfig(**_block(sensor=LOUNGE)))
    assert _pressed(await _tick(e, at("21:57"))) == [] and e.last_status.closing is not None
    assert e.hold.active and e.hold.reason == LIGHTS_FOUND_ON and _journal(e, "hold_released") == []
    e.hold.release()
    assert _pressed(await _tick(e, at("21:58"))) == ["scene.evening"] and "closing" not in e.look_on.record


async def test_a_chapter_that_waits_for_the_next_one_neither_fades_out_nor_comes_back(site):
    """A template changed "from the next chapter": the chapter that counts as current was never sent."""
    e, ha = site
    evening = _ch("evening", clock("18:30"), "evening_dim", end=QUIET_END)
    _tmpl(e, evening, _ch("late", clock("22:30")), default="nightlight", tid="other", name="Other")
    _freeze(e, at("21:00"))
    ok, _ = await e.template_change.ask({"template_id": "other", "when": "next_chapter"})
    await _tick(e, at("21:00"))
    assert ok and e.look_on.record["deferred"]
    _quiet_since(ha, "21:05")
    ha.calls.clear()
    for when in ("21:20", "21:30", "22:29"):
        assert await _tick(e, at(when)) == [] and "closing" not in e.look_on.record and e.look_on.record["deferred"], when
    assert _journal(e, "fading_off") == []
    assert _pressed(await _tick(e, at("22:30"))) == ["scene.day_sunny"] and _chapter(e) == "late"


async def test_an_outage_during_the_fade_out_sends_nothing_and_it_ends_when_it_was_due(site):
    e, ha = site
    s = e.settings()
    s.resend_after_minutes = 2
    e.save_settings(s)
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    await _tick(e, at("21:56"))
    ha.connected.clear()
    e.on_connection(False)
    await _tick(e, at("21:58"))
    ha.connected.set()
    e.on_connection(True)
    for when in ("22:00", "22:01", "22:04"):
        assert await _tick(e, at(when)) == [] and e.last_status.closing is not None, when
    assert _logged(e, "Back after") == []
    assert _faded(await _tick(e, at("22:05"))) == [("scene.night_quiet", 600)]
    assert e.remembered.ended == {f"{DAY}|evening": at("22:05").isoformat()} and _chapter(e) == "default:nightlight"
    assert _logged(e, "Back after") == []


async def test_a_keypad_change_during_the_fade_out_is_not_judged(site):
    e, ha = site
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    await ha.fire("switch.led_night_quiet", "on")  # it landed
    assert "switch.led_night_quiet" in e.look_watch.active_leds
    for led, state in (("switch.led_night_quiet", "off"), ("switch.led_day_sunny", "on")):
        await ha.fire(led, state)
        assert not e.hold.active and e.telling.hand_change is None and e.keypad_changes.pending is None
    assert await _tick(e, at("21:57")) == [] and e.last_status.closing is not None  # left as set, and it fades on
    await _tick(e, at("22:05"))
    assert _chapter(e) == "default:nightlight"
    await ha.fire("switch.led_day_cloudy", "on")  # once the chapter has ended a change is judged as any
    assert e.hold.active


@pytest.mark.parametrize("beneath", ["night_quiet", "evening_dark"], ids=["another look beneath", "the same scene beneath"])
async def test_a_change_that_waits_to_be_put_back_is_left_as_set_once_the_fade_out_begins(store, fake_ha, tmp_path, monkeypatch, beneath):
    """Also when the default's look is of the very scene of the chapter's, and the record names the same look before and after."""
    for name, value in (("SETTLE_S", 0.02), ("BLIND_S", 0)):
        monkeypatch.setattr(hands, name, value)
    monkeypatch.setattr(put_back, "STILL_S", 0.4)
    looks = [Variant(key="on", label="On", scene_ids=[beneath])]
    e, ha = await _site(store, fake_ha, tmp_path, on_hand_change="put_back", night={"variants": looks})
    _quiet_since(ha, "21:40")
    ha.set("light.bar", "on", friendly_name="Bar")
    await _tick(e, at("21:54"))
    await ha.fire("light.bar", "off", friendly_name="Bar")
    await ha.fire("switch.led_evening", "off")
    await asyncio.sleep(0.1)  # (judged: it waits for the lights to have been still)
    assert e.put_back.wait["phase"] == "waiting" and not e.hold.active
    await _tick(e, at("21:55"))
    assert e.last_status.closing is not None and e.put_back.wait["phase"] == "waiting"
    ha.calls.clear()
    await asyncio.wait_for(e.put_back.wait_task, 5)
    assert ha.calls == [] and _logged(e, "put back") == ["Bar switched off at a wall control: not put back, the chapter is fading out"]


async def test_the_sky_changing_during_the_fade_out_sends_no_look_of_the_chapter(site_with_two_evening_looks):
    e, ha = site_with_two_evening_looks
    _quiet_since(ha, "21:40")
    assert _faded(await _tick(e, at("21:55"))) == [("scene.night_quiet", 600)]
    e.on_connection(True)  # a reconnect forgets the slow fade, and with it what else holds the look back while one runs
    ha.set("sensor.lux", "100")
    for when in ("21:56", "22:00", "22:04"):
        assert await _tick(e, at(when)) == [], when
    assert e.last_status.variant["key"] == "dim" and e.look_on.record["variant_key"] == "on"
    _someone(ha)
    assert _pressed(await _tick(e, at("22:04"))) == ["scene.evening_dim"]  # the look that comes back is the one for the sky as it is
    assert _said(e)[-1] == "Someone is here (Hall motion): back to 'Evening' · Dim"


async def test_the_looks_of_a_fade_out_are_for_the_sky_as_it_is(store, fake_ha, tmp_path):
    """Close to the next chapter a new light level moves no look of the running one. The look a fade-out goes to is not on
    yet, nor is the one that comes back: both are for the light there is."""
    night = [
        Variant(key="dim", label="Dim", when=VariantCondition(sky=["sunny"]), scene_ids=["day_sunny"]),
        Variant(key="quiet", label="Quiet", scene_ids=["night_quiet"]),
    ]
    looks = [
        Variant(key="on", label="On", when=VariantCondition(sky=["sunny"]), scene_ids=["evening_dark"]),
        Variant(key="dim", label="Dim", scene_ids=["evening_dim"]),
    ]
    e, ha = await _site(store, fake_ha, tmp_path, _ch("late", clock("22:15")), night={"variants": night}, variants=looks)
    quick(e)
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:50"))
    ha.set("sensor.lux", "100")
    assert await _tick(e, at("21:54")) == [] and e.last_status.sky["held"] == "chapter_end"
    assert _faded(await _tick(e, at("21:55"))) == [("scene.night_quiet", 600)]
    assert e.look_on.record["variant_key"] == "on"  # the look that was on
    ha.set("sensor.lux", "2000")
    assert await _tick(e, at("21:57")) == [] and e.last_status.sky["held"] == "transition"
    _someone(ha)
    assert _pressed(await _tick(e, at("21:58"))) == ["scene.evening"]


async def test_the_sky_is_held_as_ever_while_a_fade_out_cannot_begin(store, fake_ha, tmp_path):
    """Close to the next chapter a new light level moves no look, and the status says so: also while the building is quiet
    but Cadence is off, so that nothing fades out."""
    looks = [
        Variant(key="on", label="On", when=VariantCondition(sky=["sunny"]), scene_ids=["evening_dark"]),
        Variant(key="dim", label="Dim", scene_ids=["evening_dim"]),
    ]
    e, ha = await _site(store, fake_ha, tmp_path, _ch("late", clock("22:15")), variants=looks)
    quick(e)
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:50"))
    await e.switch.off()
    ha.set("sensor.lux", "100")
    for when in ("21:54", "21:55", "21:56"):
        assert await _tick(e, at(when)) == [], when
        assert (e.last_status.sky["held"], e.last_status.variant["key"]) == ("chapter_end", "on"), when


async def test_a_chapter_of_the_night_that_would_fade_out_starts_by_light(store, fake_ha, tmp_path):
    """Late, marked after midnight at dawn (06:30) by light, may start from 03:30. The building is quiet, so its end would
    begin at once: with Owl still to come the default beneath is the night's own day's, and it would fade out to it. The new
    date's template picks none, and an end with nothing to fade to would have kept Late from starting."""
    dawn = marked(kind="sun", sun_event="dawn", direction="rising", light_lux=200)
    late = _ch("late", dawn, "evening_dim", end=ChapterStart(kind="quiet", entity_id=IN_USE, quiet_minutes=15, latest="07:30"))
    e, ha = await _site(store, fake_ha, tmp_path, late, _ch("owl", marked(kind="clock", time="07:00")), end=None)
    _tmpl(e, _ch("morning", clock("08:00")), default=None, tid="other", name="Other")
    _plan(e, "2026-09-23", template_id="other")
    _quiet_since(ha, "02:00", day=23)
    when = at("03:20", day=23)
    while when <= at("03:35", day=23):
        ha.set("sensor.lux", "250", device_class="illuminance")
        await _tick(e, when)
        when += timedelta(minutes=1)
    assert _logged(e, "'Late' started by light") and _chapter(e) == "late" and e.last_status.closing is not None
    assert _said(e)[-1] == "'Late' has been quiet for 15 min: fading to 'Nightlight' · Quiet"


async def test_a_start_by_light_asks_a_quiet_end_and_writes_nothing(site):
    e, ha = site
    row = copy.deepcopy(next(r for r in e.last_status.timeline if r.chapter_id == "evening"))
    ch = next(c for c in e.rows.chapters_for(date(2026, 9, 22), e.settings(), live=True) if c.id == "evening")
    pick = e.defaults.day_pick(date(2026, 9, 22), e.settings())
    dflt = e.defaults.default_for(pick, e.settings())

    def asked(when: str) -> bool:
        was, before = row.model_dump(), _everything(e)
        t = Today(Moment(e.settings(), at(when)), None, pick, dflt, pick, e.defaults.default_for)
        comes = e.ends.arm(t, date(2026, 9, 22), row, ch, None, ask=True)
        assert row.model_dump() == was and _differences(before, _everything(e)) == {}
        return comes

    assert asked("22:00") is False  # someone is there
    _quiet_since(ha, "21:40")
    assert asked("21:55") is False  # it would fade out first
    assert asked("23:30") is True
    await _tick(e, at("21:55"))
    _someone(ha)
    assert asked("21:58") is False  # it would come back
    assert asked("22:05") is True


async def test_a_dry_run_says_the_fade_out_and_ends_it_all_the_same(site):
    e, ha = site
    s = e.settings()
    s.dry_run = True
    e.save_settings(s)
    _quiet_since(ha, "21:40")
    assert await _tick(e, at("21:55")) == [] and _said(e)[-1] == FADING
    assert e.look_on.record["closing"]["until"] == at("22:05").isoformat() and e.last_status.closing is not None
    assert await _tick(e, at("22:05")) == []
    assert e.remembered.ended == {f"{DAY}|evening": at("22:05").isoformat()} and _chapter(e) == "default:nightlight"
    assert STAYED_QUIET in _said(e) and "closing" not in e.look_on.record


async def test_the_chapters_music_is_still_its_own_during_the_fade_out(store, fake_ha, tmp_path):
    """A look of the chapter picked by hand meanwhile does not start its music again."""
    music = ChapterMusic(plays=[MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id="spotify:playlist:A")])
    e, ha = await _site(store, fake_ha, tmp_path, music=music)
    on = e.look_on.record["music"]
    assert on["ran"] and on["key"] == f"{DAY}|evening"
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    assert e.look_on.record["music"] == on
    assert await e.by_request.look("evening", "on")
    await _tick(e, at("21:56"))
    assert e.look_on.record["music"] == on and _music_calls(ha.calls) == []


async def test_the_look_it_fades_to_is_for_the_day_the_default_is_of(store, fake_ha, tmp_path):
    """Yesterday's Evening, after midnight: the default that follows it is today's, so a condition switched for today counts."""
    guests = VariantCondition(conditions=[RuleCondition(kind="named", condition_id="guests")])
    night = [
        Variant(key="lit", label="Lit", when=guests, scene_ids=["evening_dim"]),
        Variant(key="quiet", label="Quiet", scene_ids=["night_quiet"]),
    ]
    e, ha = await _site(store, fake_ha, tmp_path, end=QUIET_END.model_copy(update={"latest": "04:00"}), night={"variants": night})
    s = e.settings()
    s.named_conditions = [NamedCondition(id="guests", name="Guests", by_hand=True)]
    e.save_settings(s)
    assert conditions.switch_condition(e, "guests", date(2026, 9, 23), True)[0]
    _quiet_since(ha, "00:20", day=23)
    assert _faded(await _tick(e, at("00:35", day=23))) == [("scene.evening_dim", 600)]
    assert (e.look_on.record["date"], e.look_on.record["chapter_id"]) == (DAY, "evening")
    await _tick(e, at("00:45", day=23))
    assert (_chapter(e), e.look_on.record["date"], e.look_on.record["variant_key"]) == ("default:nightlight", "2026-09-23", "lit")


@pytest.mark.parametrize("todays", [None, "glow"])
async def test_in_a_night_with_a_chapter_still_to_come_it_fades_to_that_nights_default(store, fake_ha, tmp_path, todays):
    """Late (02:00, after midnight) is still to come, so the night is its own day's, whatever the new date's template picks."""
    late = _ch("late", marked(kind="clock", time="02:00"))
    e, ha = await _site(store, fake_ha, tmp_path, late, end=QUIET_END.model_copy(update={"latest": "04:00"}))
    _def(e, "glow", "Glow", "day_cloudy", fade_minutes=20)
    _tmpl(e, _ch("morning", clock("07:00")), default=todays, tid="other", name="Other")
    _plan(e, "2026-09-23", template_id="other")
    assert await _tick(e, at("00:05", day=23)) == [] and _chapter(e) == "evening"
    _quiet_since(ha, "00:10", day=23)
    assert _faded(await _tick(e, at("00:25", day=23))) == [("scene.night_quiet", 600)]
    assert (e.look_on.record["date"], e.look_on.record["chapter_id"]) == (DAY, "evening") and _said(e)[-1] == FADING
    await _tick(e, at("00:35", day=23))
    assert e.remembered.ended == {f"{DAY}|evening": at("00:35", day=23).isoformat()}
    assert (_chapter(e), e.look_on.record["date"]) == ("default:nightlight", DAY)


async def test_the_nights_last_chapter_let_go_by_its_holders_end_fades_to_the_new_dates_default(store, fake_ha, tmp_path):
    """Evening keeps Late (01:00, after midnight) waiting while the meeting is on, and ends when the door goes off, at 02:00. Late
    starts then, in a quiet building, and fades out at once: as no row of the night is to come, to the default of the new date."""
    late = _ch("late", marked(kind="clock", time="01:00"), "evening_dim", end=QUIET_END.model_copy(update={"earliest": None, "latest": "04:00"}))
    fake_ha.set("binary_sensor.meeting", "on")
    fake_ha.set("binary_sensor.door", "on")
    door = ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="off")
    e, ha = await _site(store, fake_ha, tmp_path, late, end=door, hold=ChapterHold(entity_id="binary_sensor.meeting", latest="05:00"))
    _def(e, "glow", "Glow", "day_cloudy", fade_minutes=20)
    _tmpl(e, _ch("morning", clock("07:00")), default="glow", tid="other", name="Other")
    _plan(e, "2026-09-23", template_id="other")
    _quiet_since(ha, "00:10", day=23)
    assert await _tick(e, at("01:55", day=23)) == [] and _chapter(e) == "evening"
    ha.set("binary_sensor.door", "off")
    assert _faded(await _tick(e, at("02:00", day=23))) == [("scene.day_cloudy", 1200)]
    assert (e.look_on.record["date"], e.look_on.record["chapter_id"]) == (DAY, "late") and e.last_status.closing is not None
    assert _said(e)[-1] == "'Late' has been quiet for 15 min: fading to 'Glow' · On"
    await _tick(e, at("02:20", day=23))
    assert (_chapter(e), e.look_on.record["date"]) == ("default:glow", "2026-09-23")


@pytest.mark.parametrize("gone", [{"quiet_minutes": None}, {"quiet_minutes": float("nan")}, {"entity_id": None}, {"entity_id": "group:gone"}])
async def test_a_stored_end_with_something_missing_comes_at_its_latest_alone(store, fake_ha, tmp_path, gone):
    e, ha = await _site(store, fake_ha, tmp_path, end=QUIET_END.model_copy(update=gone))
    _quiet_since(ha, "20:30")
    for when in ("21:00", "22:00", "23:29"):
        assert await _tick(e, at(when)) == [] and _chapter(e) == "evening"
    await _tick(e, at("23:30"))
    assert _chapter(e) == "default:nightlight" and AT_ITS_LATEST in _said(e)


async def test_a_stored_end_with_no_latest_time_comes_only_when_quiet(store, fake_ha, tmp_path):
    e, ha = await _site(store, fake_ha, tmp_path, end=QUIET_END.model_copy(update={"latest": None}))
    assert await _tick(e, at("23:45")) == [] and await _tick(e, at("06:00", day=23)) == [] and _chapter(e) == "evening"
    _quiet_since(ha, "06:05", day=23)
    assert _faded(await _tick(e, at("06:20", day=23))) == [("scene.night_quiet", 600)]
    await _tick(e, at("06:30", day=23))
    assert e.remembered.ended == {f"{DAY}|evening": at("06:30", day=23).isoformat()}


async def test_a_stored_quiet_end_sends_nothing_into_a_building_that_runs_only_when_occupied_and_is_empty(store, fake_ha, tmp_path):
    """No save makes one (`routes._check_quiet`). An empty building stays dark: the chapter just ends at its latest."""
    fake_ha.set("switch.led_all_off", "on")  # dark
    fake_ha.lutron_scenes = {}
    presence = PresenceConfig(**_block(sensor=LOUNGE))
    e, ha = await _site(store, fake_ha, tmp_path, presence=presence)
    _scene(e, ha, "all_off", "all_off")
    ha.set("switch.led_all_off", "on")
    _quiet_since(ha, "20:30")
    for when in ("21:00", "21:55", "23:29"):
        assert await _tick(e, at(when)) == [] and "closing" not in e.look_on.record
    assert e.only_occupied.record.state == "empty"
    assert await _tick(e, at("23:30")) == [] and _chapter(e) == "default:nightlight" and e.look_on.record["noted"]


@pytest.mark.parametrize(
    "end",
    [
        ChapterStart(kind="clock", time="22:00"),
        ChapterStart(kind="sensor", entity_id=IN_USE, to_state="off", earliest="21:00", latest="23:30"),
        ChapterStart(kind="motion", earliest="21:00", latest="23:30"),
        ChapterStart(kind="asleep", earliest="21:00", latest="23:30"),
        None,
    ],
)
async def test_a_template_with_no_quiet_end_never_reads_a_sensor_for_one(store, fake_ha, tmp_path, monkeypatch, end):
    asked: list = []
    monkeypatch.setattr(ends_module, "quiet_step", lambda *args, **kwargs: asked.append(args))
    e, ha = await _site(store, fake_ha, tmp_path, end=end)
    _quiet_since(ha, "20:30")
    for when in ("20:59", "21:30", "22:00", "23:30"):
        await _tick(e, at(when))
        assert e.ends.quiet_act is None and "closing" not in e.look_on.record and "closing" not in e.last_status.model_dump()
    assert _chapter(e) == ("evening" if end is None else "default:nightlight")
    assert asked == []


# ------------------------------------------------------------------------------- what else can happen during the fade-out


async def _again(e: Engine, store, ha: FakeHA, tmp_path, when: str) -> Engine:
    """A restart: Cadence's first tick, at `when`, runs before Home Assistant answers, and then Home Assistant does. The fade
    under way is no longer known, nor the lit keypad lights."""
    await e.stop()
    ha.connected.clear()
    e = make_engine(store, ha, tmp_path, connect=False)
    assert await _tick(e, at(when)) == []
    ha.connected.set()
    e.on_connection(True)
    assert e.exec.lutron_fades == {} and e.look_on.transition is None
    return e


async def test_it_can_fade_out_and_come_back_any_number_of_times_with_one_chapter_in_the_journal(site):
    e, ha = site
    for since, fades, back in (("21:40", "21:55", "21:58"), ("22:00", "22:15", "22:24"), ("22:30", "22:45", "22:46")):
        _quiet_since(ha, since)
        assert _faded(await _tick(e, at(fades))) == [("scene.night_quiet", 600)], fades
        _someone(ha)
        assert _pressed(await _tick(e, at(back))) == ["scene.evening"], back
        assert "closing" not in e.look_on.record and e.remembered.ended == {}
    assert len(_journal(e, "fading_off")) == len(_journal(e, "lights_on")) == 3 and _journal(e, "chapter") == []
    _quiet_since(ha, "22:50")
    await _tick(e, at("23:05"))
    await _tick(e, at("23:15"))
    assert e.remembered.ended == {f"{DAY}|evening": at("23:15").isoformat()}
    assert [x["id"] for x in _journal(e, "chapter")] == ["default:nightlight"]  # the one change of chapter of the evening


async def test_someone_seen_during_the_fade_out_leaves_the_music_as_it_is(store, fake_ha, tmp_path):
    music = ChapterMusic(plays=[MusicAction(kind="play_playlist", entity_id="media_player.hall", media_content_id="spotify:playlist:A")])
    e, ha = await _site(store, fake_ha, tmp_path, music=music)
    on = e.look_on.record["music"]
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    _someone(ha)
    assert _pressed(await _tick(e, at("21:58"))) == ["scene.evening"]
    await _tick(e, at("21:59"))
    assert _music_calls(ha.calls) == [] and _logged(e, "Music for") == ["Music for 'Evening'"] and e.look_on.record["music"] == on


@pytest.mark.parametrize("back", ["22:00", "22:10"])
async def test_a_restart_during_the_fade_out_ends_it_when_it_was_due(store, fake_ha, tmp_path, back):
    """Back while it would still be fading, or only after it would have ended."""
    e, ha = await _site(store, fake_ha, tmp_path)
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    e = await _again(e, store, ha, tmp_path, back)
    if back == "22:00":
        for when in ("22:00", "22:04"):
            assert await _tick(e, at(when)) == [] and _chapter(e) == "evening", when
            assert e.last_status.closing == {"since": at("21:55").isoformat(), "until": at("22:05").isoformat()}
    assert _faded(await _tick(e, at(max(back, "22:05")))) == [("scene.night_quiet", 600)]
    assert e.remembered.ended == {f"{DAY}|evening": at("22:05").isoformat()} and _chapter(e) == "default:nightlight"
    assert "closing" not in e.look_on.record and e.last_status.closing is None and STAYED_QUIET in _said(e)


async def test_someone_seen_just_after_a_restart_still_brings_the_look_back(store, fake_ha, tmp_path):
    """They came in while Cadence was stopped."""
    e, ha = await _site(store, fake_ha, tmp_path)
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    _someone(ha)
    e = await _again(e, store, ha, tmp_path, "22:00")
    calls = await _tick(e, at("22:00"))
    assert _pressed(calls) == ["scene.evening"] and _faded(calls) == []
    assert _said(e)[-1] == "Someone is here (Hall motion): back to 'Evening' · On" and "closing" not in e.look_on.record
    assert await _tick(e, at("22:05")) == [] and _chapter(e) == "evening" and e.remembered.ended == {}


@pytest.mark.parametrize("starts", ["22:00", "22:05"])
async def test_a_chapter_that_starts_during_the_fade_out_takes_over(store, fake_ha, tmp_path, starts):
    """Half-way through it, or at the moment it would have been over: a start beats an end."""
    e, ha = await _site(store, fake_ha, tmp_path, _ch("late", clock(starts), "evening_dim", fade_minutes=5))
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    assert await _tick(e, at("21:59")) == [] and e.last_status.closing is not None
    calls = await _tick(e, at(starts))
    assert _faded(calls) == [("scene.evening_dim", 300)] and _pressed(calls) == []
    assert _said(e)[-1] == "Entering 'Late' · On" and e.last_status.closing is None and "closing" not in e.look_on.record
    for when in ("22:06", "22:15", "23:30"):
        assert await _tick(e, at(when)) == [] and _chapter(e) == "late", when
    assert e.remembered.ended == {} and STAYED_QUIET not in _said(e) and e.day_journal.record.events[-1]["band"] == "lit"


async def test_a_look_applied_by_hand_ends_the_fade_out(site):
    """The building is still quiet, so it fades out again from the next tick, over the whole time."""
    e, ha = site
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    ha.calls.clear()
    assert await e.by_request.look("evening", "on")
    assert _pressed(ha.calls) == ["scene.evening"] and "closing" not in e.look_on.record
    assert _faded(await _tick(e, at("21:58"))) == [("scene.night_quiet", 600)]
    assert e.look_on.record["closing"] == {"since": at("21:58").isoformat(), "until": at("22:08").isoformat()}
    assert await _tick(e, at("22:07")) == [] and _chapter(e) == "evening"
    await _tick(e, at("22:08"))
    assert e.remembered.ended == {f"{DAY}|evening": at("22:08").isoformat()}


async def test_a_template_change_during_the_fade_out_ends_it(site):
    """To a template whose Evening has the same id (Duplicate keeps them), another look, and no end."""
    e, ha = site
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    _tmpl(e, _ch("evening", clock("18:30"), "evening_dim", fade_minutes=5), default="nightlight", tid="other", name="Other")
    _freeze(e, at("21:58"))
    ha.calls.clear()
    ok, answer = await e.template_change.ask({"template_id": "other"})
    assert ok and answer == "Today switched to Other"
    assert _faded(ha.calls) == [("scene.evening_dim", 300)] and _said(e)[-1] == "Template change → 'Evening' · On"
    assert "closing" not in e.look_on.record and e.last_status.closing is None
    for when in ("21:59", "22:05", "23:30"):
        assert await _tick(e, at(when)) == [] and _chapter(e) == "evening", when
    assert e.remembered.ended == {}


@pytest.mark.parametrize(
    "how", ["Resume with no hold", "Resume just before", "a hold it released", "a hold begun as it is sent", "Resume on that hold"]
)
async def test_a_timed_holds_end_or_a_resume_during_a_fade_out(store, fake_ha, tmp_path, how):
    """Neither brings the look back: while the chapter fades out only someone seen does. Evening holds for five minutes after a
    change by hand. A hold in force as the fade-out begins is over then, whatever minutes it had left, and none begins during
    it; but someone can press a keypad in the moment the fade-out is being sent."""
    e, ha = await _site(store, fake_ha, tmp_path, on_hand_change="hold_for", hold_minutes=5)
    _quiet_since(ha, "21:40")
    if how in ("Resume just before", "a hold it released"):
        _freeze(e, at("21:52"))
        await ha.fire("switch.led_evening", "off")
        assert e.hold.active and e.hold.until == at("21:57").isoformat()
    if how == "Resume just before":
        e.look_back.resume("released from the Now page")
    if how in ("a hold begun as it is sent", "Resume on that hold"):

        async def pressed_meanwhile(target, data) -> None:
            await ha.fire("switch.led_day_sunny", "on")

        ha.failing[("lutron_scene_fade", "fade_to_scene")] = pressed_meanwhile
    ha.calls.clear()
    calls = await _tick(e, at("21:55"))
    ha.failing.clear()
    assert _faded(calls) == [("scene.night_quiet", 600)] and _pressed(calls) == []
    held = how in ("a hold begun as it is sent", "Resume on that hold")
    assert e.hold.active is held and e.last_status.closing is not None
    if how in ("Resume with no hold", "Resume on that hold"):
        _freeze(e, at("21:56"))
        e.look_back.resume("released from the Now page")
    for when in ("21:56", "21:57", "22:00", "22:04"):
        assert await _tick(e, at(when)) == [], when
        assert e.look_on.record["closing"]["until"] == at("22:05").isoformat() and e.last_status.closing is not None
    assert not e.hold.active and _logged(e, "back to") == []
    assert _faded(await _tick(e, at("22:05"))) == [("scene.night_quiet", 600)] and _chapter(e) == "default:nightlight"


async def test_the_looks_own_keypad_light_going_off_while_the_fade_out_is_sent_is_not_a_change_by_hand(site):
    """The lights leave the look as soon as the fade has begun, and Home Assistant may say so before it has answered the call."""
    e, ha = site
    _quiet_since(ha, "21:40")
    assert "switch.led_evening" in e.look_watch.active_leds

    async def its_light_goes_off(target, data) -> None:
        await ha.fire("switch.led_evening", "off")

    ha.failing[("lutron_scene_fade", "fade_to_scene")] = its_light_goes_off
    assert _faded(await _tick(e, at("21:55"))) == [("scene.night_quiet", 600)]
    assert not e.hold.active and e.keypad_changes.pending is None and e.last_status.closing is not None


async def test_a_fade_out_over_two_keypad_scenes_goes_on_when_the_looks_light_goes_off_between_them(store, fake_ha, tmp_path):
    """Read as a change by hand, it began a hold, which stops every fade: the lights then stood part-way until 22:05."""
    e, ha = await _site(store, fake_ha, tmp_path)
    _scene(e, ha, "night_two", "night_two")
    ha.lutron_scenes["scene.night_two"] = ["light.hall"]
    two = [Variant(key="quiet", label="Quiet", scene_ids=["night_quiet", "night_two"])]
    _def(e, "nightlight", "Nightlight", variants=two, fade_minutes=10)
    _quiet_since(ha, "21:40")
    asked = []

    async def its_light_goes_off(target, data) -> None:
        asked.append(data["scene"])
        if len(asked) == 2:  # the first scene's fade is under way
            await ha.fire("switch.led_evening", "off")

    ha.failing[("lutron_scene_fade", "fade_to_scene")] = its_light_goes_off
    both = [("scene.night_quiet", 600), ("scene.night_two", 600)]
    assert _faded(await _tick(e, at("21:55"))) == both
    await asyncio.sleep(0)  # (a hold stops the fades beside the tick)
    assert not e.hold.active and [f.scene for f in e.exec.lutron_fades.values()] == ["scene.night_quiet", "scene.night_two"]
    for when in ("21:56", "22:00", "22:04"):
        assert await _tick(e, at(when)) == [] and e.last_status.closing is not None, when
    assert [c for c in ha.calls if c[:2] == ("lutron_scene_fade", "stop")] == []
    assert _faded(await _tick(e, at("22:05"))) == both and _chapter(e) == "default:nightlight"


@pytest.mark.parametrize(
    "pressed, hours, judged",
    [
        ([("switch.led_day_sunny", "on")], 0, True),
        ([("switch.led_evening", "off")], 0, False),
        ([("switch.led_evening", "off")], 2, False),
        ([("switch.led_night_quiet", "on")], 0, False),
        ([("switch.led_evening", "off"), ("switch.led_evening", "on"), ("switch.led_evening", "off")], 0, True),
    ],
    ids=["another look's keypad", "the look switched off", "the same hours later", "the default's keypad", "the look switched off again"],
)
async def test_a_look_that_comes_back_within_its_grace_time(site, monkeypatch, pressed, hours, judged):
    """Known, and older than the fade-out: a look sent expects the keypad lights of the one it leaves to go out, and that stays
    expected when that look comes back before they have. The first time they do go out is then taken for it, also when it is
    someone switching the look off, and however late: the grace time does not end it. So is the default's own light coming on.
    Everything else is judged as ever."""
    e, ha = site
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    _someone(ha)
    assert _pressed(await _tick(e, at("21:58"))) == ["scene.evening"] and ha.is_on("switch.led_evening")
    clock_now = time.time() + hours * 3600  # (the grace time, 11 minutes from the fade-out's start, is on the real clock)
    monkeypatch.setattr(engine_module.time, "time", lambda: clock_now)
    for led, state in pressed:
        assert not e.hold.active
        await ha.fire(led, state)
    assert e.hold.active is judged


async def test_a_look_whose_keypad_light_went_out_before_it_comes_back_is_judged_as_ever(site):
    e, ha = site
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    await ha.fire("switch.led_evening", "off")  # the lights leave the look
    _someone(ha)
    await _tick(e, at("21:58"))
    await ha.fire("switch.led_evening", "on")  # and are back
    assert not e.hold.active
    await ha.fire("switch.led_evening", "off")
    assert e.hold.active


async def test_at_the_latest_time_a_fade_out_under_way_runs_to_its_end(site):
    e, ha = site
    _quiet_since(ha, "23:10")
    assert _faded(await _tick(e, at("23:25"))) == [("scene.night_quiet", 600)]
    assert await _tick(e, at("23:30")) == [] and _chapter(e) == "evening" and e.last_status.closing is not None
    _someone(ha)
    for when in ("23:32", "23:34"):
        assert await _tick(e, at(when)) == [] and e.look_on.record["closing"]["until"] == at("23:35").isoformat() and e.remembered.ended == {}, when
    assert _faded(await _tick(e, at("23:35"))) == [("scene.night_quiet", 600)]
    assert e.remembered.ended == {f"{DAY}|evening": at("23:35").isoformat()} and _chapter(e) == "default:nightlight"
    assert STAYED_QUIET in _said(e) and AT_ITS_LATEST not in _said(e) and _journal(e, "lights_on") == []


@pytest.fixture
async def site_with_lamps(store, fake_ha, tmp_path, monkeypatch):
    """The site with lamps: light.a (a door light, left alone once changed), light.b and light.c. Evening's look has a and b at
    40 %, Nightlight's b at 10 %. Evening puts back what is changed by hand. The lamps go by the ticks' clock."""
    quick_lamp_checks(monkeypatch)
    e, ha = await _site(store, fake_ha, tmp_path, on_hand_change="put_back")
    _grounds(e, ha)
    _lamps(e, "evening", "evening_dark", {"light.a": 40, "light.b": 40})
    _lamps(e, "night", "night_quiet", {"light.b": 10})
    e.lamps.clock = lambda: e.now().timestamp()
    assert await e.by_request.look("evening", "on")
    await e.lamps.settle()
    assert [ha.attr(x, "brightness") for x in ("light.a", "light.b", "light.c")] == [102, 102, None]
    await ha.fire("switch.led_evening", "on")
    ha.calls.clear()
    yield e, ha
    e.lamps.stop_all()
    await e.lamps.settle()


async def _lamps_at(e: Engine, when: datetime) -> list:
    """A tick, and the lamps' fade as far as it is then."""
    calls = await _tick(e, when)
    await e.lamps.step(e.lamps.clock())
    await e.lamps.settle()
    return calls


async def test_a_lamp_changed_by_hand_during_the_fade_out_goes_off_when_the_chapter_ends(site_with_lamps):
    """The door light and an ordinary lamp: each stays as somebody set it until then, and nothing is put back."""
    e, ha = site_with_lamps
    _quiet_since(ha, "21:40")
    await _lamps_at(e, at("21:55"))
    await _lamps_at(e, at("21:57"))
    assert 0 < ha.attr("light.a", "brightness") < 102  # on its way off
    for lamp in ("light.a", "light.c"):
        await ha.fire(lamp, "on", **ha.lamps[lamp], brightness=200, **CT)
    assert e.lamps.by_hand == {"light.a", "light.c"} and not e.hold.active and e.lamp_changes.judging == {}
    for when in ("22:00", "22:04"):
        await _lamps_at(e, at(when))
        assert [ha.attr(x, "brightness") for x in ("light.a", "light.c")] == [200, 200], when
    await _lamps_at(e, at("22:05"))
    assert _chapter(e) == "default:nightlight" and e.lamps.by_hand == set() and e.lamps.left == {}
    await _lamps_at(e, at("22:15"))
    assert [ha.state(x) for x in ("light.a", "light.b", "light.c")] == ["off", "on", "off"] and ha.attr("light.b", "brightness") == 26


async def test_a_light_let_go_of_during_the_fade_is_taken_by_the_defaults_look_at_the_end(store, fake_ha, tmp_path):
    """Someone changes a light the fade is stepping: the fade leaves that light alone, and nobody judges the change, though
    Evening puts its lights back. Once the chapter has ended the default's look goes to every light of it again."""
    e, ha = await _site(store, fake_ha, tmp_path, on_hand_change="put_back")
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    (job,) = e.exec.lutron_fades
    _freeze(e, at("21:58"))
    await ha.emit_event("lutron_scene_fade_released", {"job_id": job, "entity_id": "light.lounge", "reason": "override"})
    assert e.exec.lutron_fades[job].overridden == {"light.lounge"}
    assert e.keypad_changes.pending is None and not e.hold.active and e.telling.hand_change is None
    assert await _tick(e, at("22:04")) == [] and e.last_status.closing is not None
    assert _faded(await _tick(e, at("22:05"))) == [("scene.night_quiet", 600)]
    (job,) = e.exec.lutron_fades.values()
    assert _chapter(e) == "default:nightlight" and job.entities == LIGHTS and job.overridden == set()


@pytest.mark.parametrize(
    "quiet, begins, ends",
    [(("00:20", 23), ("00:35", 23), ("00:45", 23)), (("23:40", 22), ("23:55", 22), ("00:05", 23))],
    ids=["after midnight", "across midnight"],
)
async def test_yesterdays_evening_fades_out_after_midnight_under_yesterdays_key(store, fake_ha, tmp_path, quiet, begins, ends):
    e, ha = await _site(store, fake_ha, tmp_path, end=QUIET_END.model_copy(update={"latest": "04:00"}))
    _quiet_since(ha, *quiet)
    assert _faded(await _tick(e, at(*begins))) == [("scene.night_quiet", 600)]
    if begins[1] == 22:
        assert await _tick(e, at("00:00", day=23)) == [] and _chapter(e) == "evening" and e.last_status.closing is not None
    assert (e.look_on.record["date"], e.look_on.record["chapter_id"], e.look_on.record["closing"]["until"]) == (DAY, "evening", at(*ends).isoformat())
    assert _faded(await _tick(e, at(*ends))) == [("scene.night_quiet", 600)]
    assert e.remembered.ended == {f"{DAY}|evening": at(*ends).isoformat()}
    assert (_chapter(e), e.look_on.record["date"], "closing" in e.look_on.record) == ("default:nightlight", "2026-09-23", False)
    _someone(ha)
    assert await _tick(e, at("03:00", day=23)) == [] and _chapter(e) == "default:nightlight"
    assert _faded(await _tick(e, at("18:30", day=23))) == [("scene.evening", 300)]  # today's own Evening has not ended


async def test_todays_first_chapter_takes_over_from_an_evening_people_are_still_in(store, fake_ha, tmp_path):
    coffee = _ch("coffee", clock("06:45"), fade_minutes=5)
    e, ha = await _site(store, fake_ha, tmp_path, coffee, end=QUIET_END.model_copy(update={"latest": "09:00"}))
    for when in (at("23:59"), at("00:01", day=23), at("04:00", day=23), at("06:44", day=23)):
        assert await _tick(e, when) == [] and _chapter(e) == "evening" and e.last_status.closing is None, when
    assert _faded(await _tick(e, at("06:45", day=23))) == [("scene.day_sunny", 300)] and _chapter(e) == "coffee"
    assert e.remembered.ended == {} and _said(e)[-1] == "Entering 'Coffee' · On"


@pytest.fixture
async def two_storylines(store, fake_ha, tmp_path):
    """The site, and beside it the storyline "exterior" with an Evening of its own under the same id: its look is scene.x_night,
    and it ends when the yard is quiet, to a default whose look is scene.x_late over 20 minutes. Someone is in the yard."""
    e, ha = await _site(store, fake_ha, tmp_path)
    ext = _storyline(store, ha, tmp_path)
    ha.lutron_scenes |= {"scene.x_night": ["light.porch"], "scene.x_late": ["light.porch"]}
    yard = QUIET_END.model_copy(update={"entity_id": YARD})
    _def(ext, "x_dark", "Dark", "x_late", fade_minutes=20)
    _tmpl(ext, _ch("evening", clock("18:30"), "x_night", end=yard), default="x_dark", tid="x_day", name="Exterior day")
    ha.set(YARD, "on", friendly_name="Yard motion")
    assert _pressed(await _tick(ext, at("20:00"))) == ["scene.x_night"]
    ha.calls.clear()
    return e, ext, ha


async def test_a_second_storyline_with_the_same_chapter_id_is_not_faded_out(two_storylines, store, tmp_path):
    e, ext, ha = two_storylines
    _quiet_since(ha, "21:40")
    assert _faded(await _tick(e, at("21:55"))) == [("scene.night_quiet", 600)]
    assert await _tick(ext, at("21:55")) == [] and "closing" not in ext.look_on.record and ext.last_status.closing is None
    await ext.stop()
    ext = _storyline(store, ha, tmp_path)  # a restart: what it reads back is its own
    assert await _tick(ext, at("22:00")) == [] and "closing" not in ext.look_on.record and ext.last_status.closing is None
    await _tick(e, at("22:05"))
    assert _chapter(e) == "default:nightlight" and await _tick(ext, at("22:06")) == [] and _chapter(ext) == "evening"
    assert ext.remembered.ended == {}
    _someone(ha)  # indoors: nothing to the yard
    _since(ha, YARD, "off", "22:00")
    assert _faded(await _tick(ext, at("22:15"))) == [("scene.x_late", 1200)] and ext.last_status.closing is not None
    assert await _tick(e, at("22:16")) == [] and e.last_status.closing is None and e.remembered.ended == {f"{DAY}|evening": at("22:05").isoformat()}


async def _swapped_in_mid_fade(site, cid: str, end: ChapterStart | None) -> tuple[Engine, FakeHA]:
    """Evening fades out from 21:55; at 21:58 today's template is changed from the next chapter, to one whose chapter from 18:30 is
    `cid`, with a look of its own (scene.evening_dim) and `end`. Nothing goes out."""
    e, ha = site
    _quiet_since(ha, "21:40")
    await _tick(e, at("21:55"))
    _tmpl(e, _ch(cid, clock("18:30"), "evening_dim", end=end, fade_minutes=5), default="nightlight", tid="other", name="Other")
    _freeze(e, at("21:58"))
    ha.calls.clear()
    assert (await e.template_change.ask({"template_id": "other", "when": "next_chapter"}))[0] and ha.calls == []
    return e, ha


@pytest.mark.parametrize("seen", [False, True], ids=["nobody", "someone"])
async def test_a_template_change_from_the_next_chapter_made_during_a_fade_out(site, seen):
    """The fade-out goes on: the chapter ends when it was due, and someone seen before that brings the look back, by then the new
    template's for that chapter."""
    e, ha = await _swapped_in_mid_fade(site, "evening", QUIET_END)
    assert e.look_on.record["deferred"] and e.last_status.closing == {"since": at("21:55").isoformat(), "until": at("22:05").isoformat()}
    assert await _tick(e, at("22:00")) == [] and e.last_status.closing is not None
    if seen:
        _someone(ha)
        assert _pressed(await _tick(e, at("22:02"))) == ["scene.evening_dim"] and "deferred" not in e.look_on.record
        assert await _tick(e, at("22:05")) == [] and _chapter(e) == "evening" and e.remembered.ended == {}
    else:
        assert _faded(await _tick(e, at("22:05"))) == [("scene.night_quiet", 600)]
        assert e.remembered.ended == {f"{DAY}|evening": at("22:05").isoformat()} and _chapter(e) == "default:nightlight"


async def test_a_template_change_in_mid_fade_to_the_same_chapter_with_no_quiet_end_comes_up_at_once(site):
    # A known limit: it was asked for from the next chapter, but the new template's Evening has no end the fade-out could belong
    # to, so its look comes up on the next tick, as when a chapter's end is taken away.
    e, ha = await _swapped_in_mid_fade(site, "evening", None)
    assert _pressed(await _tick(e, at("21:59"))) == ["scene.evening_dim"]
    assert _chapter(e) == "evening" and "closing" not in e.look_on.record and "deferred" not in e.look_on.record
    assert await _tick(e, at("22:05")) == [] and e.remembered.ended == {}


async def test_a_template_change_in_mid_fade_to_another_chapter_leaves_the_lights_at_the_defaults_look(site):
    # A known limit: the fade-out is Evening's, and the chapter that counts as current now is another, which waits for the next one
    # as after any such change. The lights land at the default's look and stay there until then, also when someone is seen.
    e, ha = await _swapped_in_mid_fade(site, "dusk", None)
    assert e.last_status.closing is None and "closing" not in e.look_on.record
    assert await _tick(e, at("22:05")) == [] and _chapter(e) == "dusk" and e.look_on.record["deferred"]
    _someone(ha)
    assert await _tick(e, at("22:10")) == [] and await _tick(e, at("23:59")) == [] and _chapter(e) == "dusk" and e.remembered.ended == {}


@pytest.mark.parametrize("seen", [False, True], ids=["nobody", "someone"])
async def test_a_change_of_todays_template_leaves_yesterdays_fade_out_under_way(store, fake_ha, tmp_path, seen):
    """After midnight: today's new template has not started, and the chapter that fades out is yesterday's."""
    e, ha = await _site(store, fake_ha, tmp_path, end=QUIET_END.model_copy(update={"latest": "04:00"}))
    _tmpl(e, _ch("morning", clock("07:00")), default="nightlight", tid="other", name="Other")
    _quiet_since(ha, "00:20", day=23)
    await _tick(e, at("00:35", day=23))
    _freeze(e, at("00:38", day=23))
    ha.calls.clear()
    assert (await e.template_change.ask({"template_id": "other"}))[0] and ha.calls == []
    assert await _tick(e, at("00:42", day=23)) == [] and e.last_status.closing is not None
    if seen:
        _someone(ha)
        assert _pressed(await _tick(e, at("00:44", day=23))) == ["scene.evening"] and _chapter(e) == "evening"
        assert await _tick(e, at("00:45", day=23)) == [] and e.remembered.ended == {}
    else:
        assert _faded(await _tick(e, at("00:45", day=23))) == [("scene.night_quiet", 600)]
        assert e.remembered.ended == {f"{DAY}|evening": at("00:45", day=23).isoformat()} and _chapter(e) == "default:nightlight"


@pytest.mark.parametrize("seen", [False, True], ids=["nobody", "someone"])
async def test_a_rule_that_replaces_todays_decision_leaves_yesterdays_fade_out_under_way(store, fake_ha, tmp_path, seen):
    """After midnight, with nobody at the app: a booking added in mid-fade gives today another template."""
    e, ha = await _site(store, fake_ha, tmp_path, end=QUIET_END.model_copy(update={"latest": "04:00"}))
    _tmpl(e, _ch("morning", clock("07:00")), default="nightlight", tid="other", name="Other")
    s = e.settings()
    s.calendars, s.rule_scan_until = [BOOKINGS], "12:00"
    s.rules = [
        TemplateRule(id="booked", name="Booked", template_id="other", conditions=[RuleCondition(kind="calendar", terms=[], calendars=[BOOKINGS])]),
        TemplateRule(id="every_day", name="Every day", template_id="standard_day"),
    ]
    e.save_settings(s)
    await _tick(e, at("00:05", day=23))
    assert e.plan(date(2026, 9, 23)).decision.rule_id == "every_day"
    _quiet_since(ha, "00:20", day=23)
    assert _faded(await _tick(e, at("00:35", day=23))) == [("scene.night_quiet", 600)]
    on = copy.deepcopy(e.look_on.record)
    ha.calendar_events.append({"calendar": BOOKINGS, "summary": "Group visit", "start": "2026-09-23", "end": "2026-09-24"})
    _stale(e)
    calls = [c for c in await _tick(e, at("00:38", day=23)) if c[:2] != ("calendar", "get_events")]
    assert e.plan(date(2026, 9, 23)).decision.rule_id == "booked"
    assert calls == [] and e.look_on.record == on and e.last_status.closing is not None
    assert await _tick(e, at("00:42", day=23)) == [] and e.last_status.closing is not None
    if seen:
        _someone(ha)
        assert _pressed(await _tick(e, at("00:44", day=23))) == ["scene.evening"] and _chapter(e) == "evening"
        assert await _tick(e, at("00:45", day=23)) == [] and e.remembered.ended == {}
    else:
        assert _faded(await _tick(e, at("00:45", day=23))) == [("scene.night_quiet", 600)]
        assert e.remembered.ended == {f"{DAY}|evening": at("00:45", day=23).isoformat()} and _chapter(e) == "default:nightlight"


async def test_the_tick_works_out_todays_default_once(site, monkeypatch):
    """Whatever asks for it: the carry, the ends step, the quiet end and its fade-out, and the default that then runs."""
    e, ha = site
    _def(e, "owl", "Owl")
    _tmpl(e, _ch("late", clock("22:30")), default="owl", tid="other", name="Other")
    for day in ("2026-09-21", "2026-09-23"):
        _plan(e, day, template_id="other")
    read, real = [], DayDefaults.read_default
    monkeypatch.setattr(DayDefaults, "read_default", lambda self, ref: (read.append(ref), real(self, ref))[1])

    async def times(when: str) -> int:
        read.clear()
        await _tick(e, at(when))
        return read.count("nightlight")

    assert await times("21:00") == 1 and _chapter(e) == "evening"  # someone is there
    _quiet_since(ha, "21:40")
    assert await times("21:55") == 1 and e.last_status.closing is not None  # the fade-out begins
    assert await times("22:00") == 1
    assert await times("22:05") == 1 and _chapter(e) == "default:nightlight"
    assert await times("22:06") == 1
