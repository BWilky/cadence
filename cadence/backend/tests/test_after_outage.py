"""After an outage: with `resend_after_minutes` set, a storyline that has been stopped or cut off from Home Assistant for
longer than that sends the running chapter's look once when it is back, by the path a timed hold takes when its minutes are
up (`test_hold_for.py`), with that path's limits. With it off nothing is sent and nothing is kept."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo

import pytest

from cadence.config import Options
from cadence.engine import lamp_runner
from cadence.engine.engine import Engine
from cadence.engine.site import Site
from cadence.models import ChapterMusic, LampColour, LampGroup, LampLevel, LampScene
from cadence.seed import load_seed

from .conftest import make_engine
from .test_engine import _configure, _freeze
from .test_hold_for import FADE_BACK, HALL, SUNNY, _by_hand, _chapter, _hold_for, _logged, _settle, _touching
from .test_lamps_engine import _give
from .test_presence import SENSOR
from .test_presence import _setup as _occupied_only

ZONE = "Etc/GMT+7"  # a fixed clock: no time here depends on the machine's time-zone data
NINE = datetime(2026, 9, 22, 9, 0, tzinfo=ZoneInfo(ZONE))  # Daytime (08:30 to 11:45), a 20-minute fade, sunny
HOUR = timedelta(hours=1)
BACK = "Back after 60 minutes: 'Daytime' · Sunny"
MEAL = "scene.meal"


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    monkeypatch.setattr(lamp_runner, "CHECK_AT", (0.05, 0.10, 0.15))
    monkeypatch.setattr(lamp_runner, "FINAL_LOOK_S", 0.05)


@pytest.fixture
def engine(store, fake_ha, tmp_path) -> Engine:
    fake_ha.config["time_zone"] = ZONE
    load_seed(store, "starter")
    return make_engine(store, fake_ha, tmp_path)


# ----------------------------------------------------------------------------- the building
def _resend(engine, minutes: float | None = 10) -> None:
    s = engine.settings()
    s.resend_after_minutes = minutes
    engine.save_settings(s)


def _stamp(engine) -> dict | None:
    return engine.store.get("runtime", "alive")


def _stamped(engine) -> datetime | None:
    raw = _stamp(engine)
    return datetime.fromisoformat(raw["at"]) if raw else None


async def _tick(engine, when: datetime) -> None:
    _freeze(engine, when)
    await engine.tick()
    await _settle()


async def _lit(engine, fake_ha, minutes: float | None = 10, when: datetime = NINE) -> None:
    """Daytime at `when`, its look up, the setting at `minutes`."""
    _configure(engine, fake_ha)
    _resend(engine, minutes)
    fake_ha.lutron_scenes = {SUNNY: ["light.bar"]}
    await _tick(engine, when)
    engine.exec.forget_lutron_fades()
    fake_ha.calls.clear()


async def _start(fake_ha, store, tmp_path, when: datetime) -> Engine:
    """Cadence starts at `when`, as it really does: a first tick before Home Assistant answers, then the connection."""
    fake_ha.connected.clear()
    again = make_engine(store, fake_ha, tmp_path, connect=False)
    await _tick(again, when)
    _connect(again, fake_ha)
    return again


async def _restart(engine, fake_ha, store, tmp_path, when: datetime) -> Engine:
    """The add-on is stopped, and starts again at `when`: not ticked since the connection."""
    await engine.stop()
    fake_ha._listeners.clear()
    fake_ha._conn.clear()
    fake_ha._events = {}
    return await _start(fake_ha, store, tmp_path, when)


def _lose(engine, fake_ha) -> None:
    fake_ha.connected.clear()
    engine._on_connection(False)


def _connect(engine, fake_ha) -> None:
    fake_ha.connected.set()
    engine._on_connection(True)


async def _cut_off(engine, fake_ha, since: datetime, until: datetime) -> None:
    """The connection to Home Assistant is lost at `since` and is back at `until`, with Cadence running: it ticks
    meanwhile, and has not ticked since it is back."""
    _lose(engine, fake_ha)
    for when in (since, since + (until - since) / 2, until):
        await _tick(engine, when)
    _connect(engine, fake_ha)


def _looks(fake_ha) -> list:
    """The looks sent: scenes pressed or faded to."""
    return [c for c in fake_ha.calls if (c[0], c[1]) in (("scene", "turn_on"), ("lutron_scene_fade", "fade_to_scene"))]


# ----------------------------------------------------------------------------- the look sent again
async def test_a_short_stop_sends_nothing(engine, fake_ha, store, tmp_path):
    await _lit(engine, fake_ha)
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + timedelta(minutes=5))
    await _tick(again, NINE + timedelta(minutes=5))
    await _tick(again, NINE + timedelta(minutes=20))
    assert _looks(fake_ha) == [] and not _logged(again, "Back after")


async def test_an_hours_stop_sends_the_look_again_once(engine, fake_ha, store, tmp_path):
    """At the chapter's own fade, its music left as it is, and not again on later ticks."""
    _chapter(engine, music=ChapterMusic(plays=HALL).model_dump())
    await _lit(engine, fake_ha)
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + HOUR)
    assert _looks(fake_ha) == []  # nothing before Home Assistant answers
    # The chapter's music not settled (as after a template change that kept what played): a look applied as a look change
    # would start it; this must not.
    again.applied["music"] = {**again.applied["music"], "key": None}
    await _tick(again, NINE + HOUR)
    assert _looks(fake_ha) == [FADE_BACK]
    assert _logged(again, "Back after") == [BACK]
    assert not [c for c in fake_ha.calls if c[0] == "media_player"]
    assert again.transition and again.transition["label"] == "Daytime"
    for minutes in (1, 9, 30):
        await _tick(again, NINE + HOUR + timedelta(minutes=minutes))
    assert _looks(fake_ha) == [FADE_BACK] and _logged(again, "Back after") == [BACK]


async def test_a_connection_lost_for_an_hour_does_the_same(engine, fake_ha):
    await _lit(engine, fake_ha)
    await _cut_off(engine, fake_ha, NINE + timedelta(seconds=15), NINE + HOUR)
    assert _looks(fake_ha) == []
    await _tick(engine, NINE + HOUR)
    assert _looks(fake_ha) == [FADE_BACK] and _logged(engine, "Back after") == [BACK]
    await _tick(engine, NINE + HOUR + timedelta(seconds=15))
    assert _looks(fake_ha) == [FADE_BACK]


async def test_a_connection_lost_for_a_moment_sends_nothing(engine, fake_ha):
    await _lit(engine, fake_ha)
    await _cut_off(engine, fake_ha, NINE + timedelta(seconds=15), NINE + timedelta(minutes=2))
    await _tick(engine, NINE + timedelta(minutes=2))
    assert _looks(fake_ha) == [] and not _logged(engine, "Back after")


async def test_two_outages_are_two_looks(engine, fake_ha):
    await _lit(engine, fake_ha)
    await _cut_off(engine, fake_ha, NINE, NINE + timedelta(minutes=30))
    await _tick(engine, NINE + timedelta(minutes=30))
    await _cut_off(engine, fake_ha, NINE + timedelta(minutes=30), NINE + HOUR)
    await _tick(engine, NINE + HOUR)
    assert len(_looks(fake_ha)) == 2 and len(_logged(engine, "Back after 30 minutes: ")) == 2


async def test_ticks_further_apart_than_the_limit_are_no_outage(engine, fake_ha):
    """Only a start or a lost connection is judged: a slow building (or a clock set right) is not away."""
    await _lit(engine, fake_ha, minutes=1)
    for minutes in (5, 10, 60):
        await _tick(engine, NINE + timedelta(minutes=minutes))
    assert _looks(fake_ha) == [] and not _logged(engine, "Back after")


@pytest.mark.parametrize(
    ("away", "said"),
    [
        (timedelta(minutes=10), None),  # not more than the limit
        (timedelta(minutes=10, seconds=1), "Back after 10 minutes: "),
        (timedelta(minutes=42, seconds=20), "Back after 42 minutes: "),
        (timedelta(minutes=42, seconds=40), "Back after 43 minutes: "),
        (timedelta(minutes=119), "Back after 119 minutes: "),
        (timedelta(minutes=120), "Back after 2 hours: "),
        (timedelta(minutes=179), "Back after 3 hours: "),
    ],
)
async def test_how_long_it_was_away_is_said(engine, fake_ha, store, tmp_path, away, said):
    start = NINE - timedelta(minutes=25)
    await _lit(engine, fake_ha, when=start)
    again = await _restart(engine, fake_ha, store, tmp_path, start + away)
    await _tick(again, start + away)
    assert _logged(again, "Back after") == ([f"{said}'Daytime' · Sunny"] if said else [])
    assert len(_looks(fake_ha)) == (1 if said else 0)


async def test_one_minute_is_said_as_one(engine, fake_ha, store, tmp_path):
    await _lit(engine, fake_ha, minutes=1)
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + timedelta(seconds=70))
    await _tick(again, NINE + timedelta(seconds=70))
    assert _logged(again, "Back after") == ["Back after 1 minute: 'Daytime' · Sunny"]


async def test_a_tick_that_connects_part_way_does_not_judge_the_next_one_does(engine, fake_ha, store, tmp_path):
    await _lit(engine, fake_ha)
    await engine.stop()
    fake_ha.connected.clear()
    again = make_engine(store, fake_ha, tmp_path, connect=False)
    reads = again._refresh_calendar

    async def connects(day) -> None:
        if not fake_ha.connected.is_set():
            _connect(again, fake_ha)
        await reads(day)

    again._refresh_calendar = connects  # type: ignore[method-assign]
    await _tick(again, NINE + HOUR)
    assert fake_ha.connected.is_set() and _looks(fake_ha) == [] and _stamped(again) == NINE
    await _tick(again, NINE + HOUR)
    assert _looks(fake_ha) == [FADE_BACK] and _logged(again, "Back after") == [BACK]


# ----------------------------------------------------------------------------- the chapter changed meanwhile
def _meal_linked(engine, fake_ha) -> tuple:
    """Daytime Meal (11:45) gets a scene of its own for its sunny look, to be told from Daytime's."""
    raw = engine.store.get("scene", "meal_sunny")
    engine.store.put("scene", "meal_sunny", {**raw, "ha_scenes": [{"entity_id": MEAL}]})
    fake_ha.lutron_scenes[MEAL] = ["light.bar"]
    return ("lutron_scene_fade", "fade_to_scene", None, {"scene": MEAL, "duration": 1200})


async def test_a_chapter_that_changed_meanwhile_comes_up_once_by_its_own_path(engine, fake_ha, store, tmp_path):
    await _lit(engine, fake_ha)
    meal, noon = _meal_linked(engine, fake_ha), NINE.replace(hour=12)
    again = await _restart(engine, fake_ha, store, tmp_path, noon)
    for minutes in (0, 1, 15):
        await _tick(again, noon + timedelta(minutes=minutes))
    assert _looks(fake_ha) == [meal]
    assert len(_logged(again, "Entering 'Daytime Meal'")) == 1 and not _logged(again, "Back after")


async def test_a_look_sent_by_the_tick_that_connected_part_way_is_not_sent_twice(engine, fake_ha):
    """The connection comes back during a tick: that tick brings up the chapter that changed meanwhile. The next one, the
    first connected from its beginning, finds the chapter the same and an hour gone: the look has just been sent."""
    await _lit(engine, fake_ha)
    meal, noon = _meal_linked(engine, fake_ha), NINE.replace(hour=12)
    _lose(engine, fake_ha)
    reads = engine._refresh_calendar

    async def connects(day) -> None:
        if not fake_ha.connected.is_set():
            _connect(engine, fake_ha)
        await reads(day)

    engine._refresh_calendar = connects  # type: ignore[method-assign]
    await _tick(engine, noon)
    assert _looks(fake_ha) == [meal]
    await _tick(engine, noon + timedelta(seconds=15))
    assert _looks(fake_ha) == [meal] and not _logged(engine, "Back after")


async def test_a_look_picked_by_hand_just_before_that_tick_stands(engine, fake_ha):
    await _lit(engine, fake_ha)
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    assert await engine.manual_apply("daytime_am", "sunny")
    at_once = [("scene", "turn_on", {"entity_id": SUNNY}, None)]
    assert _looks(fake_ha) == at_once
    await _tick(engine, NINE + HOUR)
    assert not _logged(engine, "Back after") and _looks(fake_ha) == at_once  # not again, over the chapter's fade


async def test_a_look_picked_while_home_assistant_was_away_is_sent_when_it_is_back(engine, fake_ha):
    """Picked in the app with no connection, it never reached the lights: the first tick back still looks."""
    await _lit(engine, fake_ha)
    _lose(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=30))
    assert await engine.manual_apply("daytime_am", "sunny")
    fake_ha.calls.clear()  # (the fake answers with no connection; Home Assistant would not have)
    _connect(engine, fake_ha)
    await _tick(engine, NINE + HOUR)
    assert _logged(engine, "Back after") == [BACK] and _looks(fake_ha) == [FADE_BACK]


# ----------------------------------------------------------------------------- the limits
async def _nothing_now_or_later(engine, fake_ha, lift) -> None:
    """The first tick back sends nothing, and neither do the next ones once the limit is gone."""
    await _tick(engine, NINE + HOUR)
    assert _looks(fake_ha) == [] and not _logged(engine, "Back after")
    lift()
    for seconds in (15, 30, 60):
        await _tick(engine, NINE + HOUR + timedelta(seconds=seconds))
    assert _looks(fake_ha) == [] and not _logged(engine, "Back after")


async def test_nothing_is_sent_under_a_manual_hold(engine, fake_ha, store, tmp_path):
    await _lit(engine, fake_ha)
    await _by_hand(engine, fake_ha)
    assert engine.hold.active and not engine.hold.timed
    fake_ha.calls.clear()
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + HOUR)
    assert again.hold.active
    await _nothing_now_or_later(again, fake_ha, lambda: again.release_hold("released by code"))


async def test_nothing_is_sent_with_auto_mode_off(engine, fake_ha, store, tmp_path):
    await _lit(engine, fake_ha)
    engine.set_auto_override("off")
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + HOUR)
    await _nothing_now_or_later(again, fake_ha, lambda: again.set_auto_override("none"))


async def test_nothing_is_sent_to_an_empty_building(engine, fake_ha, store, tmp_path):
    """A day that runs only when occupied: the look was up while someone was there; they are gone and the lights are off."""
    _occupied_only(engine, fake_ha, NINE, led="off", sensor="on")
    _resend(engine)
    await _tick(engine, NINE)
    assert _looks(fake_ha) == [FADE_BACK] and not engine.applied.get("noted")
    engine.exec.forget_lutron_fades()
    fake_ha.calls.clear()
    fake_ha.set(SENSOR, "off", _age_s=7200)
    engine.presence.state = "empty"  # it emptied, and the off scene landed
    engine._persist_runtime()
    fake_ha.set("switch.led_all_off", "on")
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + HOUR)
    await _nothing_now_or_later(again, fake_ha, lambda: None)
    assert again.presence.state == "empty"


async def test_a_building_still_in_use_gets_its_look_again(engine, fake_ha, store, tmp_path):
    _occupied_only(engine, fake_ha, NINE, led="off", sensor="on")
    _resend(engine)
    await _tick(engine, NINE)
    engine.exec.forget_lutron_fades()
    fake_ha.calls.clear()
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + HOUR)
    await _tick(again, NINE + HOUR)
    assert _looks(fake_ha) == [FADE_BACK] and _logged(again, "Back after") == [BACK]


async def test_nothing_is_sent_for_a_look_only_noted(engine, fake_ha):
    """The look was never on (the building was empty when the chapter came on); it is in use when Cadence is back."""
    await _lit(engine, fake_ha)
    engine.applied = {**engine.applied, "noted": True}
    engine._persist_runtime()
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    await _nothing_now_or_later(engine, fake_ha, lambda: engine.applied.pop("noted"))


async def test_a_dry_run_says_it_and_sends_nothing(engine, fake_ha, store, tmp_path):
    await _lit(engine, fake_ha)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + HOUR)
    await _tick(again, NINE + HOUR)
    assert fake_ha.calls == [] and _logged(again, "Back after") == [BACK]


async def test_a_resume_on_the_same_tick_wins(engine, fake_ha):
    await _lit(engine, fake_ha)
    await _by_hand(engine, fake_ha)
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    engine.resume_hold("released from the panel")
    fake_ha.calls.clear()
    await _tick(engine, NINE + HOUR)
    await _tick(engine, NINE + HOUR)
    assert _looks(fake_ha) == [("scene", "turn_on", {"entity_id": SUNNY}, None)]  # at once, as Resume does
    assert len(_logged(engine, "Resumed: back to ")) == 1 and not _logged(engine, "Back after")


async def test_a_timed_hold_that_ended_meanwhile_wins(engine, fake_ha):
    _hold_for(engine, 30)
    await _lit(engine, fake_ha)
    await _by_hand(engine, fake_ha)
    assert engine.hold.timed
    fake_ha.calls.clear()
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    await _tick(engine, NINE + HOUR)
    await _tick(engine, NINE + HOUR)
    assert _looks(fake_ha) == [FADE_BACK]
    assert len(_logged(engine, "Hold over after 30 minutes: fading back to ")) == 1 and not _logged(engine, "Back after")


async def test_a_lamp_left_alone_is_not_sent_while_its_neighbours_are(engine, fake_ha):
    """Both lamps are off when Home Assistant is back: the porch light is in a group left alone once changed by hand."""
    _chapter(engine, fade_minutes=0)
    for eid in ("light.porch", "light.path"):
        fake_ha.lamp(eid)
    engine.save_lamp_group(LampGroup(id="porch", name="Porch", entities=["light.porch"], leave_alone=True))
    engine.save_lamp_group(LampGroup(id="path", name="Path", entities=["light.path"]))
    levels = {"light.porch": LampLevel(brightness=60), "light.path": LampLevel(brightness=60)}
    engine.save_lamp_scene(LampScene(id="up", name="Up", tone=LampColour(kelvin=2700), levels=levels))
    _give(engine, "day_sunny", "up")
    await _lit(engine, fake_ha)
    await engine.lamps.settle()
    assert fake_ha.state("light.porch") == fake_ha.state("light.path") == "on"
    fake_ha.calls.clear()
    _lose(engine, fake_ha)
    for eid in ("light.porch", "light.path"):
        fake_ha.set(eid, "off", **fake_ha.lamps[eid])  # changed while Cadence could not hear
    _connect(engine, fake_ha)
    await _tick(engine, NINE + HOUR)
    await engine.lamps.settle()
    assert _logged(engine, BACK) and _touching(fake_ha, "light.path") and not _touching(fake_ha, "light.porch")
    assert fake_ha.state("light.path") == "on" and fake_ha.state("light.porch") == "off"


# ----------------------------------------------------------------------------- what is kept, and when
async def test_with_the_setting_off_nothing_is_kept_and_nothing_sent(engine, fake_ha, store, tmp_path, monkeypatch):
    touched: list[tuple] = []
    for name in ("put", "delete"):
        real = getattr(store, name)
        monkeypatch.setattr(store, name, lambda kind, id_, *rest, real=real: (touched.append((kind, id_)), real(kind, id_, *rest))[1])
    await _lit(engine, fake_ha, minutes=None)
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    await _tick(engine, NINE + HOUR)
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + 2 * HOUR)
    await _tick(again, NINE + 2 * HOUR)
    await again.stop()
    assert _looks(fake_ha) == [] and not _logged(engine, "Back after") and not _logged(again, "Back after")
    assert ("runtime", "alive") not in touched and _stamp(again) is None


async def test_the_time_is_kept_at_most_once_a_minute_and_once_at_the_stop(engine, fake_ha):
    await _lit(engine, fake_ha)
    assert _stamped(engine) == NINE
    for seconds, kept in ((15, 0), (45, 0), (60, 60), (75, 60), (119, 60), (125, 125), (140, 125)):
        await _tick(engine, NINE + timedelta(seconds=seconds))
        assert _stamped(engine) == NINE + timedelta(seconds=kept), seconds
    await engine.stop()
    assert _stamped(engine) == NINE + timedelta(seconds=140)


async def test_a_stop_during_a_lost_connection_hides_nothing(engine, fake_ha, store, tmp_path):
    await _lit(engine, fake_ha)
    await _tick(engine, NINE + timedelta(seconds=30))
    _lose(engine, fake_ha)
    await _tick(engine, NINE + timedelta(minutes=50))
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + HOUR)
    assert _stamped(again) == NINE  # neither the lost ticks, the stop nor the first tick of the start kept a time
    await _tick(again, NINE + HOUR)
    assert _looks(fake_ha) == [FADE_BACK] and _logged(again, "Back after") == [BACK]


async def test_a_stop_just_after_the_connection_is_back_hides_nothing(engine, fake_ha, store, tmp_path):
    """Back after an hour and stopped again before a tick could look: the next start still finds the hour."""
    await _lit(engine, fake_ha)
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + HOUR)
    await _tick(again, NINE + HOUR)
    assert _looks(fake_ha) == [FADE_BACK] and _logged(again, "Back after") == [BACK]


async def test_a_tick_that_loses_the_connection_keeps_no_time(engine, fake_ha):
    await _lit(engine, fake_ha)
    build = engine._build_status

    def losing(*args, **kwargs):
        _lose(engine, fake_ha)
        return build(*args, **kwargs)

    engine._build_status = losing  # type: ignore[method-assign]
    await _tick(engine, NINE + timedelta(minutes=5))
    engine._build_status = build  # type: ignore[method-assign]
    assert _stamped(engine) == NINE
    _connect(engine, fake_ha)
    await _tick(engine, NINE + timedelta(minutes=11))
    assert _logged(engine, "Back after 11 minutes: ")


async def test_a_time_that_cannot_be_written_at_the_stop_does_not_stop_the_rest(engine, fake_ha, monkeypatch):
    await _lit(engine, fake_ha)
    await _tick(engine, NINE + timedelta(seconds=30))  # a time not written yet
    fake_ha.posted = []
    real = engine.store.put

    def full(kind, id_, body) -> None:
        if (kind, id_) == ("runtime", "alive"):
            raise OSError("disk full")
        real(kind, id_, body)

    monkeypatch.setattr(engine.store, "put", full)
    await engine.stop()
    assert [p for p in fake_ha.posted if p[1] == "unavailable"]


async def test_nothing_is_kept_before_the_building_is_placed(engine, fake_ha, store, tmp_path):
    _configure(engine, fake_ha)
    _resend(engine)
    fresh = make_engine(store, fake_ha, tmp_path, connect=False)  # Home Assistant answers, but has not said where it is
    state = store.get("runtime", "state") or {}
    store.put("runtime", "state", {**state, "place": None})
    fresh._place = None
    await _tick(fresh, NINE)
    assert _stamp(fresh) is None


# ----------------------------------------------------------------------------- the setting switched on and off
async def test_switched_on_while_running_the_first_time_is_kept_then(engine, fake_ha):
    await _lit(engine, fake_ha, minutes=None)
    assert _stamp(engine) is None
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    _resend(engine)  # during the outage: there is no time to judge it by
    await _tick(engine, NINE + HOUR)
    assert _looks(fake_ha) == [] and _stamped(engine) == NINE + HOUR
    await _cut_off(engine, fake_ha, NINE + HOUR, NINE + 2 * HOUR)
    await _tick(engine, NINE + 2 * HOUR)
    assert _looks(fake_ha) == [FADE_BACK]


@pytest.mark.parametrize("restarted", [False, True])
async def test_switched_off_and_on_again_later_is_no_outage(engine, fake_ha, store, tmp_path, restarted):
    await _lit(engine, fake_ha)
    _resend(engine, None)
    await _tick(engine, NINE + timedelta(seconds=15))
    assert _stamp(engine) is None  # nothing is left behind
    now = NINE + HOUR
    if restarted:
        engine = await _restart(engine, fake_ha, store, tmp_path, now)
    _resend(engine)
    await _cut_off(engine, fake_ha, now, now)  # and the next tick is the first one back
    await _tick(engine, now)
    assert _looks(fake_ha) == [] and not _logged(engine, "Back after") and _stamped(engine) == now


async def test_switched_off_and_stopped_before_a_tick(engine, fake_ha, store, tmp_path):
    """Off, and the add-on stopped at once: the stop keeps no time, and what is there goes at the next start."""
    await _lit(engine, fake_ha)
    await _tick(engine, NINE + timedelta(seconds=30))
    _resend(engine, None)
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + HOUR)
    assert _stamped(again) == NINE
    await _tick(again, NINE + HOUR)
    assert _stamp(again) is None and _looks(fake_ha) == []


# ----------------------------------------------------------------------------- clocks
async def test_a_clock_that_went_backwards_is_no_outage(engine, fake_ha, store, tmp_path):
    await _lit(engine, fake_ha, when=NINE + HOUR)
    again = await _restart(engine, fake_ha, store, tmp_path, NINE)
    await _tick(again, NINE)
    assert _looks(fake_ha) == [] and not _logged(again, "Back after")
    assert _stamped(again) == NINE  # and the time kept is the clock's again, so the next outage counts from there
    await _cut_off(again, fake_ha, NINE, NINE + timedelta(minutes=20))
    await _tick(again, NINE + timedelta(minutes=20))
    assert _logged(again, "Back after 20 minutes: ")


class _Spring(tzinfo):
    """A zone whose clocks go from 09:01 to 10:01 on the day of these tests (its own rules: nothing of the machine's)."""

    def utcoffset(self, dt) -> timedelta:
        return timedelta(hours=-7 if dt.replace(tzinfo=None) < NINE.replace(minute=1, tzinfo=None) else -6)

    def dst(self, dt) -> timedelta:
        return self.utcoffset(dt) + timedelta(hours=7)

    def tzname(self, dt) -> str:
        return "spring"


async def test_the_clocks_going_forward_is_no_outage(engine, fake_ha):
    zone = _Spring()
    before = NINE.replace(minute=0, second=50, tzinfo=zone)
    after = NINE.replace(hour=10, minute=1, second=5, tzinfo=zone)  # fifteen seconds later
    assert after.astimezone(UTC) - before.astimezone(UTC) == timedelta(seconds=15)
    await _lit(engine, fake_ha, when=before)
    await _cut_off(engine, fake_ha, before, before)
    await _tick(engine, after)
    assert _looks(fake_ha) == [] and not _logged(engine, "Back after")


@pytest.mark.parametrize("raw", [{}, {"at": None}, {"at": "yesterday"}, []])
async def test_a_kept_time_that_cannot_be_read_is_none(engine, fake_ha, store, tmp_path, raw):
    await _lit(engine, fake_ha)
    await engine.stop()
    store.put("runtime", "alive", raw)
    again = await _start(fake_ha, store, tmp_path, NINE + HOUR)
    await _tick(again, NINE + HOUR)
    assert _looks(fake_ha) == [] and _stamped(again) == NINE + HOUR


# ----------------------------------------------------------------------------- two storylines
async def _two(store, fake_ha, tmp_path) -> Site:
    """The first storyline on Daytime with the setting off; "Exterior", added as the app adds one, live, with one chapter all
    day whose look is the keypad scene scene.x_night."""
    fake_ha.config["time_zone"] = ZONE
    load_seed(store, "starter")
    events: list[dict] = []
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), events.append)  # type: ignore[arg-type]
    site.main.events = events  # type: ignore[attr-defined]
    _configure(site.main, fake_ha)
    _connect_site(fake_ha)
    if store.get("storyline", "exterior") is None:
        await site.add("Exterior")
        ext = site.engine("exterior")
        ext.store.put("scene", "x_night", {"id": "x_night", "name": "Night", "ha_scenes": [{"entity_id": "scene.x_night"}]})
        start, look = {"kind": "clock", "time": "00:00"}, {"key": "on", "label": "On", "scene_ids": ["x_night"]}
        night = {"id": "night", "name": "Night", "start": start, "fade_minutes": 0, "variants": [look]}
        ext.store.put("template", "x_day", {"id": "x_day", "name": "Exterior day", "chapters": [night]})
        s = ext.settings()
        s.default_template_id = "x_day"
        ext.save_settings(s)
        await site.change("exterior", dry_run=False)
    return site


def _connect_site(fake_ha) -> None:
    fake_ha.connected.set()
    for cb in list(fake_ha._conn):
        cb(True)


async def _pass(site, when: datetime) -> None:
    for eng in site.engines.values():
        _freeze(eng, when)
    await site.tick_all()
    await asyncio.sleep(0.01)


async def test_each_storyline_goes_by_its_own_setting(store, fake_ha, tmp_path):
    site = await _two(store, fake_ha, tmp_path)
    await _pass(site, NINE)
    assert store.get("runtime", "alive") is None and store.get("runtime:exterior", "alive")
    await site.stop()
    fake_ha.calls.clear()
    fake_ha._conn.clear()
    site = await _two(store, fake_ha, tmp_path)
    await _pass(site, NINE + HOUR)
    assert _looks(fake_ha) == [("scene", "turn_on", {"entity_id": "scene.x_night"}, None)]
    assert _logged(site.main, "Back after") == ["Back after 60 minutes: 'Night' · On"]
    assert store.get("runtime", "alive") is None
    await site.stop()


async def test_a_removed_storyline_leaves_no_time_behind(store, fake_ha, tmp_path):
    site = await _two(store, fake_ha, tmp_path)
    await _pass(site, NINE)
    ext = site.engine("exterior")
    _freeze(ext, NINE + HOUR)
    await site.remove("exterior")
    assert store.keyed("runtime:exterior") == []
    await ext.stop()  # whatever still holds it
    await site.stop()
    assert store.keyed("runtime:exterior") == []
