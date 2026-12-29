"""A night that follows people. Whether a sensor, or a Cadence sensor group, sees someone, and since when not, has one
reader (`Engine._seen`)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from cadence.engine.engine import Seen
from cadence.models import ChapterStart, SensorGroup, Variant, VariantCondition
from cadence.seed import load_seed

from .conftest import make_engine
from .test_chapter_ends import CLOUDY, SUNNY, _ch, _chapter, _template, _tick, clock
from .test_chapter_ends import at as on_the_day
from .test_default_chapter import _def, _tmpl
from .test_engine import _configure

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
