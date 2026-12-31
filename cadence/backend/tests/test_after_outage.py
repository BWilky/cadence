"""After an outage: with `resend_after_minutes` set, a storyline that has been stopped or cut off from Home Assistant for
longer than that sends the running chapter's look once when it is back, by the path a timed hold takes when its minutes are
up (`test_hold_for.py`), with that path's limits. With it off nothing is sent and nothing is kept."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo

import pytest

from cadence.config import Options
from cadence.engine.by_hand import hands
from cadence.engine.engine import Engine
from cadence.engine.site import Site
from cadence.models import ChapterDef, ChapterMusic, LampColour, LampGroup, LampLevel, LampScene, Variant
from cadence.seed import load_seed
from cadence.services import away_periods, lamp_editing

from .conftest import make_engine, quick_lamp_checks
from .test_away import _setup as _away_setup
from .test_engine import _configure, _freeze
from .test_hold_for import FADE_BACK, HALL, SUNNY, _by_hand, _chapter, _hold_for, _logged, _settle, _touching
from .test_lamps_engine import CT, _give
from .test_presence import OFF_LED, SENSOR
from .test_presence import _setup as _occupied_only

ZONE = "Etc/GMT+7"  # a fixed clock: no time here depends on the machine's time-zone data
NINE = datetime(2026, 9, 22, 9, 0, tzinfo=ZoneInfo(ZONE))  # Daytime (08:30 to 11:45), a 20-minute fade, sunny
HOUR = timedelta(hours=1)
BACK = "Back after 60 minutes: 'Daytime' · Sunny"
MEAL = "scene.meal"
LED = "switch.led_day_sunny"
AT_ONCE = ("scene", "turn_on", {"entity_id": SUNNY}, None)


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    quick_lamp_checks(monkeypatch)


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


async def _started(fake_ha, store, tmp_path, when: datetime) -> Engine:
    """Cadence starts at `when`, and Home Assistant has not answered yet: one tick. Its monotonic clock moves with the time the
    test gives it: the host's clock is right (`_behind`: when it is not)."""
    fake_ha.connected.clear()
    again = make_engine(store, fake_ha, tmp_path, connect=False)
    again.lamps.clock = lambda: again.now().timestamp()
    again.monotonic, again.outage._began = (lambda: again.now().timestamp()), when.timestamp()  # type: ignore[method-assign]
    await _tick(again, when)
    return again


async def _start(fake_ha, store, tmp_path, when: datetime) -> Engine:
    """Cadence starts at `when`, as it really does: a first tick before Home Assistant answers, then the connection."""
    again = await _started(fake_ha, store, tmp_path, when)
    _connect(again, fake_ha)
    return again


async def _stop(engine, fake_ha) -> None:
    await engine.stop()
    fake_ha._listeners.clear()
    fake_ha._conn.clear()
    fake_ha._events = {}


async def _restart(engine, fake_ha, store, tmp_path, when: datetime) -> Engine:
    """The add-on is stopped, and starts again at `when`: not ticked since the connection."""
    await _stop(engine, fake_ha)
    return await _start(fake_ha, store, tmp_path, when)


def _lose(engine, fake_ha) -> None:
    fake_ha.connected.clear()
    engine.on_connection(False)


def _connect(engine, fake_ha) -> None:
    fake_ha.connected.set()
    engine.on_connection(True)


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
    again.look_on.record["music"] = {**again.look_on.record["music"], "key": None}
    await _tick(again, NINE + HOUR)
    assert _looks(fake_ha) == [FADE_BACK]
    assert _logged(again, "Back after") == [BACK]
    assert not [c for c in fake_ha.calls if c[0] == "media_player"]
    assert again.look_on.transition and again.look_on.transition["label"] == "Daytime"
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
    reads = again.calendars.refresh

    async def connects(day) -> None:
        if not fake_ha.connected.is_set():
            _connect(again, fake_ha)
        await reads(day)

    again.calendars.refresh = connects  # type: ignore[method-assign]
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
    reads = engine.calendars.refresh

    async def connects(day) -> None:
        if not fake_ha.connected.is_set():
            _connect(engine, fake_ha)
        await reads(day)

    engine.calendars.refresh = connects  # type: ignore[method-assign]
    await _tick(engine, noon)
    assert _looks(fake_ha) == [meal]
    await _tick(engine, noon + timedelta(seconds=15))
    assert _looks(fake_ha) == [meal] and not _logged(engine, "Back after")


async def test_a_look_picked_by_hand_just_before_that_tick_stands(engine, fake_ha):
    await _lit(engine, fake_ha)
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    assert await engine.by_request.look("daytime_am", "sunny")
    assert _looks(fake_ha) == [AT_ONCE]
    await _tick(engine, NINE + HOUR)
    assert not _logged(engine, "Back after") and _looks(fake_ha) == [AT_ONCE]  # not again, over the chapter's fade


async def test_a_look_picked_while_home_assistant_was_away_is_sent_when_it_is_back(engine, fake_ha):
    """Picked in the app with no connection, it never reached the lights: the first tick back still looks."""
    await _lit(engine, fake_ha)
    _lose(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=30))
    assert await engine.by_request.look("daytime_am", "sunny")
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
    await _nothing_now_or_later(again, fake_ha, lambda: again.hold.release("released by code"))


async def test_nothing_is_sent_while_cadence_is_off(engine, fake_ha, store, tmp_path):
    """Nor later for the outage: the look that goes out when Cadence is switched on is the switch's own, at once."""
    await _lit(engine, fake_ha)
    await engine.switch.off()
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + HOUR)
    for seconds in (0, 15):
        await _tick(again, NINE + HOUR + timedelta(seconds=seconds))
    assert _looks(fake_ha) == []
    await again.switch.on()
    for seconds in (30, 60):
        await _tick(again, NINE + HOUR + timedelta(seconds=seconds))
    assert _looks(fake_ha) == [AT_ONCE] and not _logged(again, "Back after")


async def _emptied(engine, fake_ha) -> None:
    """A day that runs only when occupied: the look was up while someone was there; they are gone and the lights are off."""
    _occupied_only(engine, fake_ha, NINE, led="off", sensor="on")
    _resend(engine)
    await _tick(engine, NINE)
    assert _looks(fake_ha) == [FADE_BACK] and not engine.look_on.record.get("noted")
    engine.exec.forget_lutron_fades()
    fake_ha.calls.clear()
    fake_ha.set(SENSOR, "off", _age_s=7200)
    engine.only_occupied.record.state = "empty"  # it emptied, and the off scene landed
    engine.kept.save()
    fake_ha.set(OFF_LED, "on")


async def test_nothing_is_sent_to_an_empty_building(engine, fake_ha, store, tmp_path):
    """Whoever comes in later gets the look then, as anyone who walks in does."""
    await _emptied(engine, fake_ha)
    again = await _restart(engine, fake_ha, store, tmp_path, NINE + HOUR)
    await _nothing_now_or_later(again, fake_ha, lambda: None)
    assert again.only_occupied.record.state == "empty"
    await fake_ha.fire(SENSOR, "on")
    await _tick(again, NINE + HOUR + timedelta(minutes=5))
    await _tick(again, NINE + HOUR + timedelta(minutes=6))
    assert _looks(fake_ha) == [AT_ONCE] and len(_logged(again, "In use (")) == 1 and not _logged(again, "Back after")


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
    engine.look_on.record = {**engine.look_on.record, "noted": True}
    engine.kept.save()
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    await _nothing_now_or_later(engine, fake_ha, lambda: engine.look_on.record.pop("noted"))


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
    engine.look_back.resume("released from the panel")
    fake_ha.calls.clear()
    await _tick(engine, NINE + HOUR)
    await _tick(engine, NINE + HOUR)
    assert _looks(fake_ha) == [AT_ONCE]  # at once, as Resume does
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
    lamp_editing.save_lamp_group(engine, LampGroup(id="porch", name="Porch", entities=["light.porch"], leave_alone=True))
    lamp_editing.save_lamp_group(engine, LampGroup(id="path", name="Path", entities=["light.path"]))
    levels = {"light.porch": LampLevel(brightness=60), "light.path": LampLevel(brightness=60)}
    lamp_editing.save_lamp_scene(engine, LampScene(id="up", name="Up", tone=LampColour(kelvin=2700), levels=levels))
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


# ----------------------------------------------------------------------------- the look's own fade still under way
def _left(seconds: int) -> tuple:
    return ("lutron_scene_fade", "fade_to_scene", None, {"scene": SUNNY, "duration": seconds})


async def _fading(engine, fake_ha, minutes: float | None = 10) -> None:
    """At nine Daytime begins its 20-minute fade: the keypad scene, and light.desk from off to 60%. Fifteen seconds in."""
    engine.lamps.clock = lambda: engine.now().timestamp()
    fake_ha.lamp("light.desk")
    lamp_editing.save_lamp_group(engine, LampGroup(id="desk", name="Desk", entities=["light.desk"]))
    lamp_editing.save_lamp_scene(engine, LampScene(id="up", name="Up", tone=LampColour(kelvin=2700), levels={"light.desk": LampLevel(brightness=60)}))
    _give(engine, "day_sunny", "up")
    _configure(engine, fake_ha)
    _give(engine, "day_sunny", "up")  # (`_configure` writes the scene's links)
    _resend(engine, minutes)
    fake_ha.lutron_scenes = {SUNNY: ["light.bar"]}
    await _tick(engine, NINE)
    assert _looks(fake_ha) == [FADE_BACK] and engine.lamps.fading
    await _tick(engine, NINE + timedelta(seconds=15))
    await _line(engine)
    fake_ha.calls.clear()


async def _line(engine) -> None:
    """One pass of the lamp fade at the engine's time, and its sends."""
    await engine.lamps.step(engine.lamps.clock())
    await engine.lamps.settle()


def _percents(fake_ha, lamp: str = "light.desk") -> list[int]:
    """What the lamp was sent since the calls were cleared, in percent."""
    sent = [c for c in fake_ha.calls if c[0] == "light" and lamp in c[2]["entity_id"]]
    return [0 if c[1] == "turn_off" else c[3]["brightness_pct"] for c in sent]


async def _away_until(engine, fake_ha, store, tmp_path, until: datetime, *, restarted: bool) -> Engine:
    since = NINE + timedelta(seconds=15)
    if restarted:
        return await _restart(engine, fake_ha, store, tmp_path, until)
    await _cut_off(engine, fake_ha, since, until)
    return engine


@pytest.mark.parametrize("found", ["as it was", "off", "full"])
@pytest.mark.parametrize("restarted", [False, True])
async def test_a_fade_still_under_way_ends_when_it_would_have(engine, fake_ha, store, tmp_path, restarted, found):
    """Away from 09:00:15 to 09:12, in a fade from 09:00 to 09:20: the keypad scene and the lamp get the eight minutes
    left. The lamp, wherever the outage left it, goes on along the line its fade had (36% at 09:12): never back, never
    from the beginning, and never ahead."""
    await _fading(engine, fake_ha)
    if found == "off":
        fake_ha.set("light.desk", "off", **fake_ha.lamps["light.desk"])
    elif found == "full":
        fake_ha.set("light.desk", "on", **{**fake_ha.lamps["light.desk"], "brightness": 255, **CT})
    back = NINE + timedelta(minutes=12)
    engine = await _away_until(engine, fake_ha, store, tmp_path, back, restarted=restarted)
    await _tick(engine, back)
    await engine.lamps.settle()
    assert _looks(fake_ha) == [_left(480)] and _logged(engine, "Back after") == ["Back after 12 minutes: 'Daytime' · Sunny"]
    ends = NINE + timedelta(minutes=20)
    assert datetime.fromisoformat(engine.look_on.transition["until"]) == ends and engine.look_on.transition["what"] == "chapter"
    assert engine.lamps.fade.ends == ends.timestamp()
    assert set(_percents(fake_ha)) == {36} and round(fake_ha.attr("light.desk", "brightness") / 2.55) == 36
    for minutes, percent in ((16, 48), (20, 60)):
        await _tick(engine, NINE + timedelta(minutes=minutes))
        await _line(engine)
        assert _percents(fake_ha)[-1] == percent, minutes
    assert not engine.lamps.fading and _percents(fake_ha) == sorted(_percents(fake_ha)) and _looks(fake_ha) == [_left(480)]
    engine.lamps.stop_all()


@pytest.mark.parametrize("restarted", [False, True])
async def test_a_fade_that_ended_meanwhile_is_a_look_like_any_other(engine, fake_ha, store, tmp_path, restarted):
    """Its end came at 09:20 and Cadence is back at 09:30: the look at the chapter's own fade."""
    await _fading(engine, fake_ha)
    back = NINE + timedelta(minutes=30)
    engine = await _away_until(engine, fake_ha, store, tmp_path, back, restarted=restarted)
    await _tick(engine, back)
    assert _looks(fake_ha) == [FADE_BACK] and datetime.fromisoformat(engine.look_on.transition["until"]) == back + timedelta(minutes=20)
    assert engine.lamps.fade.ends == (back + timedelta(minutes=20)).timestamp()
    engine.lamps.stop_all()


async def test_a_second_outage_in_the_same_fade_still_ends_it_when_it_would_have(engine, fake_ha):
    _chapter(engine, fade_minutes=60)
    await _lit(engine, fake_ha)
    for back, left in ((15, 2700), (40, 1200)):
        await _cut_off(engine, fake_ha, engine.now(), NINE + timedelta(minutes=back))
        await _tick(engine, NINE + timedelta(minutes=back))
        assert _looks(fake_ha)[-1] == _left(left)


async def test_the_fade_of_a_chapter_with_no_look_of_its_own_ends_when_it_would_have(engine, fake_ha):
    """Daytime has no look, and its lamps are given the default's beneath it: their fade is the look's as any other is."""
    glow = Variant(key="on", label="On", scene_ids=["day_sunny"])
    engine.store.put("chapter", "glow", ChapterDef(id="glow", name="Glow", variants=[glow]).model_dump())
    _chapter(engine, variants=[])
    t = engine.store.get("template", "standard_day")
    engine.store.put("template", "standard_day", {**t, "default_chapter": "glow", "unnamed_lamps": "default"})
    engine.lamps.clock = lambda: engine.now().timestamp()
    fake_ha.lamp("light.desk")
    lamp_editing.save_lamp_group(engine, LampGroup(id="desk", name="Desk", entities=["light.desk"]))
    lamp_editing.save_lamp_scene(engine, LampScene(id="up", name="Up", tone=LampColour(kelvin=2700), levels={"light.desk": LampLevel(brightness=60)}))
    _configure(engine, fake_ha)
    _give(engine, "day_sunny", "up")
    _resend(engine)
    await _tick(engine, NINE)
    assert engine.look_on.record["chapter_id"] == "daytime_am" and engine.look_on.record["variant_key"] is None and engine.lamps.fading
    back, ends = NINE + timedelta(minutes=12), NINE + timedelta(minutes=20)
    await _cut_off(engine, fake_ha, NINE + timedelta(seconds=15), back)
    fake_ha.calls.clear()
    await _tick(engine, back)
    await engine.lamps.settle()
    assert _logged(engine, "Back after") == ["Back after 12 minutes: 'Daytime'"]
    assert engine.lamps.fade.ends == ends.timestamp() and datetime.fromisoformat(engine.look_on.transition["until"]) == ends
    assert set(_percents(fake_ha)) == {36}  # its place on the line it had
    engine.lamps.stop_all()


async def test_the_last_seconds_of_a_fade_are_not_faded(engine, fake_ha):
    await _lit(engine, fake_ha)
    back = NINE + timedelta(minutes=19, seconds=30)
    await _cut_off(engine, fake_ha, NINE, back)
    await _tick(engine, back)
    assert _looks(fake_ha) == [AT_ONCE] and engine.look_on.transition is None


async def test_the_fade_a_template_change_asked_for_is_the_one_that_counts(engine, fake_ha):
    await _lit(engine, fake_ha)
    ok, _ = await engine.template_change.ask({"fade_minutes": 60})
    assert ok and _looks(fake_ha) == [_left(3600)]
    await _cut_off(engine, fake_ha, NINE, NINE + timedelta(minutes=45))
    await _tick(engine, NINE + timedelta(minutes=45))
    assert _looks(fake_ha)[1:] == [_left(900)]


async def test_another_look_than_the_one_fading_takes_the_chapters_own_fade(engine, fake_ha):
    await _lit(engine, fake_ha)
    fake_ha.lutron_scenes["scene.day_cloudy"] = ["light.bar"]
    engine.look_on.record["variant_key"] = "cloudy"  # the sky has changed: cloudy was fading in, and sunny is wanted now
    await _cut_off(engine, fake_ha, NINE, NINE + timedelta(minutes=12))
    await _tick(engine, NINE + timedelta(minutes=12))
    assert _looks(fake_ha) == [FADE_BACK] and len(_logged(engine, "Back after 12 minutes: ")) == 1


async def test_a_fade_from_before_the_setting_was_on_is_known_by_its_lamps(engine, fake_ha):
    await _fading(engine, fake_ha, None)
    assert "fade_ends" not in engine.look_on.record  # with the setting off the record is as it was
    _resend(engine)
    await _tick(engine, NINE + timedelta(seconds=30))
    await _cut_off(engine, fake_ha, NINE + timedelta(seconds=30), NINE + timedelta(minutes=12))
    await _tick(engine, NINE + timedelta(minutes=12))
    assert _looks(fake_ha) == [_left(480)]
    engine.lamps.stop_all()


async def test_a_look_sent_at_once_has_no_fade_left(engine, fake_ha):
    await _lit(engine, fake_ha)
    assert await engine.by_request.look("daytime_am", "sunny")
    assert "fade_ends" not in engine.look_on.record
    fake_ha.calls.clear()
    await _cut_off(engine, fake_ha, NINE, NINE + timedelta(minutes=12))
    await _tick(engine, NINE + timedelta(minutes=12))
    assert _looks(fake_ha) == [FADE_BACK]


# ----------------------------------------------------------------------------- the wait for the keypads
async def _loading(engine, fake_ha, minutes: int = 60) -> None:
    """Back after an hour, before Home Assistant has loaded the keypads: the first tick is over, and the look waits."""
    await _lit(engine, fake_ha)
    fake_ha.set(LED, "unavailable")
    await _cut_off(engine, fake_ha, NINE, NINE + timedelta(minutes=minutes))
    await _tick(engine, NINE + timedelta(minutes=minutes))
    assert _looks(fake_ha) == [] and not _logged(engine, "Back after")


@pytest.mark.parametrize("state", ["unavailable", "unknown", None])
async def test_the_look_waits_until_the_keypads_are_known(engine, fake_ha, state):
    """The time away is the one the first tick back found, not the one when the look goes out."""
    await _lit(engine, fake_ha)
    fake_ha.states.pop(LED) if state is None else fake_ha.set(LED, state)
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    for seconds in (0, 15, 90, 180):
        await _tick(engine, NINE + HOUR + timedelta(seconds=seconds))
    assert _looks(fake_ha) == [] and not _logged(engine, "Back after")
    fake_ha.set(LED, "off")
    await _tick(engine, NINE + HOUR + timedelta(seconds=195))
    await _tick(engine, NINE + HOUR + timedelta(seconds=210))
    assert _looks(fake_ha) == [FADE_BACK] and _logged(engine, "Back after") == [BACK]


async def test_after_five_minutes_the_look_goes_out_all_the_same(engine, fake_ha):
    await _loading(engine, fake_ha)
    await _tick(engine, NINE + HOUR + timedelta(minutes=4, seconds=59))
    assert _looks(fake_ha) == []
    for minutes in (5, 6):
        await _tick(engine, NINE + HOUR + timedelta(minutes=minutes))
    assert _looks(fake_ha) == [FADE_BACK] and _logged(engine, "Back after") == [BACK]


async def test_a_clock_set_back_does_not_lengthen_the_wait(engine, fake_ha):
    await _loading(engine, fake_ha)
    await _tick(engine, NINE + timedelta(minutes=10))
    assert _looks(fake_ha) == [_left(600)] and _logged(engine, "Back after") == [BACK]


async def test_a_look_only_noted_holds_nothing_back(engine, fake_ha):
    """Nothing waits for it, so a change of look goes out at once, by its own path."""
    await _lit(engine, fake_ha)
    engine.look_on.record = {**engine.look_on.record, "noted": True, "variant_key": "cloudy"}
    fake_ha.set(LED, "unavailable")
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    await _tick(engine, NINE + HOUR)
    assert _looks(fake_ha) == [FADE_BACK] and _logged(engine, "Variant change") and not _logged(engine, "Back after")


async def test_every_keypad_scene_of_the_look_is_waited_for_and_no_other(engine, fake_ha):
    raw = {"id": "hall", "name": "Hall", "ha_scenes": [{"entity_id": "scene.hall", "led_entity": "switch.led_hall"}]}
    engine.store.put("scene", "hall", raw)
    t = engine.store.get("template", "standard_day")
    sunny = next(v for ch in t["chapters"] if ch["id"] == "daytime_am" for v in ch["variants"] if v["key"] == "sunny")
    sunny["scene_ids"].append("hall")
    engine.store.put("template", "standard_day", t)
    await _lit(engine, fake_ha)
    fake_ha.set("switch.led_day_cloudy", "unavailable")  # another look's
    fake_ha.set("switch.led_hall", "unavailable")
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    await _tick(engine, NINE + HOUR)
    assert _looks(fake_ha) == []
    fake_ha.set("switch.led_hall", "off")
    await _tick(engine, NINE + HOUR + timedelta(seconds=15))
    assert len(_looks(fake_ha)) == 2


async def test_a_look_with_no_keypad_led_does_not_wait(engine, fake_ha):
    _configure(engine, fake_ha)
    raw = engine.store.get("scene", "day_sunny")
    await _lit(engine, fake_ha)
    engine.store.put("scene", "day_sunny", {**raw, "ha_scenes": [{"entity_id": SUNNY}]})
    fake_ha.set(LED, "unavailable")
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    await _tick(engine, NINE + HOUR)
    assert _looks(fake_ha) == [FADE_BACK]


async def test_the_fade_left_is_the_one_when_the_look_goes_out(engine, fake_ha):
    await _loading(engine, fake_ha, 12)
    fake_ha.set(LED, "off")
    await _tick(engine, NINE + timedelta(minutes=14))
    assert _looks(fake_ha) == [_left(360)] and len(_logged(engine, "Back after 12 minutes: ")) == 1


async def test_a_look_that_changes_while_it_waits_is_sent_once_as_wanted_then(engine, fake_ha):
    """The sky changes meanwhile: the new look is not pressed on keypads that are not there, it goes out with the wait."""
    fake_ha.set("switch.led_day_cloudy", "unavailable")
    await _loading(engine, fake_ha)
    wanted = engine.choices.look
    engine.choices.look = lambda ch, forced, ctx, *a: wanted(ch, "cloudy", ctx, *a)  # type: ignore[method-assign]
    await _tick(engine, NINE + HOUR + timedelta(seconds=15))
    assert _looks(fake_ha) == []
    fake_ha.set("switch.led_day_cloudy", "off")  # the look to be sent is the one whose keypads count
    for seconds in (30, 45):
        await _tick(engine, NINE + HOUR + timedelta(seconds=seconds))
    assert len(_looks(fake_ha)) == 1 and _touching(fake_ha, "scene.day_cloudy") and not _logged(engine, "Variant change")
    assert _logged(engine, "Back after") == ["Back after 60 minutes: 'Daytime' · Cloudy"]


def _chapter_lines(engine) -> list[str]:
    """Every look Activity says was applied, by whatever path."""
    return [e["entry"]["message"] for e in engine.events if e.get("type") == "log" and e["entry"]["kind"] == "chapter"]


async def _ends_chapter(engine) -> str:
    _freeze(engine, NINE.replace(hour=11, minute=46))
    return "Entering 'Daytime Meal'"


async def _ends_hold(engine) -> str | None:
    engine.hold.begin("The lights were changed by hand")
    engine.hold.release("released by code")  # over again before the next tick
    return None


async def _ends_resume(engine) -> str:
    engine.hold.record.active = True  # a hold in force since before the outage
    engine.look_back.resume("released from the panel")
    return "Resumed: back to"


async def _ends_template(engine) -> str:
    assert (await engine.template_change.ask({}))[0]
    return "Template change → "


async def _ends_template_later(engine) -> str | None:
    assert (await engine.template_change.ask({"when": "next_chapter"}))[0]
    return None


async def _ends_template_while_off(engine) -> str:
    """The same template again while Cadence is off: nothing is sent. Switched on again, the look goes out at once, by the switch."""
    await engine.switch.off()
    assert (await engine.template_change.ask({}))[0]
    await engine.switch.on()
    return "Resumed: back to "


async def _ends_by_hand(engine) -> str:
    assert await engine.by_request.look("daytime_am", "sunny")
    return "Manual apply "


async def _ends_setting(engine) -> None:
    _resend(engine, None)


@pytest.mark.parametrize(
    "ends",
    [_ends_chapter, _ends_hold, _ends_resume, _ends_template, _ends_template_later, _ends_template_while_off, _ends_by_hand, _ends_setting],
)
async def test_what_ends_the_wait(engine, fake_ha, ends):
    """Whatever sends a look of its own, or leaves the lights to someone, while the look waits: one look at most, and never
    the outage's, neither when the keypads are there nor after the five minutes."""
    await _loading(engine, fake_ha)
    n = len(_chapter_lines(engine))
    _freeze(engine, NINE + HOUR + timedelta(seconds=30))
    line = await ends(engine)
    now = engine.now()
    await _tick(engine, now)
    fake_ha.set(LED, "off")
    for later in (15, 30, 400):
        await _tick(engine, now + timedelta(seconds=later))
    looks = _chapter_lines(engine)[n:]
    assert len(looks) == (1 if line else 0) and all(m.startswith(line) for m in looks)


@pytest.mark.parametrize("off_first", [True, False])
async def test_the_limits_are_asked_when_the_look_is_due(engine, fake_ha, off_first):
    await _lit(engine, fake_ha)
    fake_ha.set(LED, "unavailable")
    await (engine.switch.off() if off_first else engine.switch.on())
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    await _tick(engine, NINE + HOUR)
    await (engine.switch.on() if off_first else engine.switch.off())
    fake_ha.set(LED, "off")
    await _tick(engine, NINE + HOUR + timedelta(seconds=30))
    assert _looks(fake_ha) == ([AT_ONCE] if off_first else [])
    await engine.switch.on()
    await _tick(engine, NINE + HOUR + timedelta(seconds=45))
    assert _looks(fake_ha) == [AT_ONCE] and not _logged(engine, "Back after")  # (the switch's own look, once: never the outage's)


@pytest.mark.parametrize(("again", "said"), [(1, "60 minutes"), (15, "60 minutes"), (120, "2 hours")])
async def test_cut_off_again_while_it_waits(engine, fake_ha, again, said):
    """The five minutes start again, and Activity keeps the longer of the two."""
    await _loading(engine, fake_ha)
    first, second = NINE + HOUR + timedelta(minutes=2), NINE + HOUR + timedelta(minutes=2 + again)
    _chapter(engine, "meal_lunch", enabled=False)  # (Daytime runs on until the afternoon)
    await _tick(engine, first)
    await _cut_off(engine, fake_ha, first, second)
    for minutes in (0, 4):
        await _tick(engine, second + timedelta(minutes=minutes))
    assert _looks(fake_ha) == []  # more than five minutes after the first connection
    await _tick(engine, second + timedelta(minutes=5))
    assert _looks(fake_ha) == [FADE_BACK] and _logged(engine, "Back after") == [f"Back after {said}: 'Daytime' · Sunny"]


async def test_a_look_picked_while_cut_off_again_does_not_end_the_wait(engine, fake_ha):
    """With no connection it never reached the lights."""
    await _loading(engine, fake_ha)
    _lose(engine, fake_ha)
    assert await engine.by_request.look("daytime_am", "sunny")
    fake_ha.calls.clear()
    fake_ha.set(LED, "off")
    _connect(engine, fake_ha)
    await _tick(engine, NINE + HOUR + timedelta(minutes=1))
    assert _looks(fake_ha) == [FADE_BACK] and _logged(engine, "Back after") == [BACK]


async def test_a_restart_while_it_waits_finds_the_outage_again(engine, fake_ha, store, tmp_path):
    await _loading(engine, fake_ha)
    for minutes in (1, 3):
        await _tick(engine, NINE + HOUR + timedelta(minutes=minutes))
    assert _stamped(engine) == NINE
    now = NINE + HOUR + timedelta(minutes=4)
    again = await _restart(engine, fake_ha, store, tmp_path, now)
    fake_ha.set(LED, "off")
    await _tick(again, now)
    assert _looks(fake_ha) == [FADE_BACK] and _logged(again, "Back after") == ["Back after 64 minutes: 'Daytime' · Sunny"]
    assert _stamped(again) == now  # and from here on the time is kept again


@pytest.mark.parametrize("judged", [True, False])
async def test_the_look_waits_while_a_change_by_hand_is_judged(engine, fake_ha, monkeypatch, judged):
    """On a chapter that puts its lights back, with the keypads there. Not longer than the five minutes (`judged` False)."""
    monkeypatch.setattr(hands, "SETTLE_S", 0.05 if judged else 30)
    monkeypatch.setattr(hands, "BLIND_S", 0)
    _chapter(engine, on_hand_change="put_back")
    fake_ha.set("light.bar", "on", brightness=200)
    await _lit(engine, fake_ha)
    await fake_ha.fire(LED, "on")  # the look has landed
    engine.look_watch.expected_leds.clear()
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    await fake_ha.fire("light.bar", "off")  # someone at a wall control, just after the connection
    await fake_ha.fire(LED, "off")
    assert engine.keypad_changes.pending["mode"] == "put_back"
    await _tick(engine, NINE + HOUR)
    assert _looks(fake_ha) == [] and not _logged(engine, "Back after")
    if judged:
        await asyncio.sleep(0.1)
        assert engine.keypad_changes.pending is None
        await _tick(engine, NINE + HOUR + timedelta(seconds=15))
    else:
        await _tick(engine, NINE + HOUR + timedelta(minutes=5))
    assert _looks(fake_ha) == [FADE_BACK] and _logged(engine, "Back after") == [BACK]
    await engine.stop()


# ----------------------------------------------------------------------------- beside what else a tick can bring
async def _beside_a_template_change(engine, fake_ha) -> str:
    """Asked for just before the first tick back: that tick is the change's own."""
    await _lit(engine, fake_ha)
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    engine.template_change.waiting = {"when": "now", "music": "auto", "fade_seconds": None, "changed": True}
    return "Template change → "


async def _beside_a_change_for_the_next_chapter(engine, fake_ha) -> None:
    await _lit(engine, fake_ha)
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    engine.template_change.waiting = {"when": "next_chapter", "music": "auto", "fade_seconds": None, "changed": True}


async def _beside_a_change_that_waits(engine, fake_ha) -> None:
    """Made before the outage, for the next chapter: the old look stays until then."""
    await _lit(engine, fake_ha)
    assert (await engine.template_change.ask({"when": "next_chapter"}))[0] and engine.look_on.record["deferred"]
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)


async def _beside_someone_walking_in(engine, fake_ha) -> str:
    await _emptied(engine, fake_ha)
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    await fake_ha.fire(SENSOR, "on")
    return "In use ("


async def _beside_the_away_lights_coming(engine, fake_ha) -> str:
    _away_setup(engine, fake_ha, NINE, period=None)
    _resend(engine)
    await _tick(engine, NINE)
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    assert away_periods.away_add(engine, "2026-09-20", "2026-09-30")[0]
    return "Away → "


async def _beside_someone_coming_to_the_away_lights(engine, fake_ha) -> str:
    _away_setup(engine, fake_ha, NINE)
    _resend(engine)
    await _tick(engine, NINE)
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    fake_ha.set("binary_sensor.station", "on")
    return "Someone is here ("


async def _beside_the_away_lights_going(engine, fake_ha) -> str:
    _away_setup(engine, fake_ha, NINE)
    _resend(engine)
    await _tick(engine, NINE)
    await _cut_off(engine, fake_ha, NINE, NINE + HOUR)
    assert away_periods.away_end(engine)[0]
    return "Away ended → "


@pytest.mark.parametrize(
    "beside",
    [
        _beside_a_template_change,
        _beside_a_change_for_the_next_chapter,
        _beside_a_change_that_waits,
        _beside_someone_walking_in,
        _beside_the_away_lights_coming,
        _beside_someone_coming_to_the_away_lights,
        _beside_the_away_lights_going,
    ],
)
async def test_what_else_the_first_tick_back_brings_goes_by_its_own_path(engine, fake_ha, beside):
    line = await beside(engine, fake_ha)
    fake_ha.calls.clear()
    for seconds in (0, 15, 330):
        await _tick(engine, NINE + HOUR + timedelta(seconds=seconds))
    assert len(_looks(fake_ha)) == (1 if line else 0) and not _logged(engine, "Back after")
    if line:
        assert len([m for m in _logged(engine, line) if " · " in m]) == 1


async def test_the_away_look_is_sent_again_as_any_look(engine, fake_ha):
    """On the away lights with nothing new: theirs is the look that was on. Still fading back to them, over what is left, and
    that fade keeps its own state (no `transition`)."""
    _away_setup(engine, fake_ha, NINE, lutron=True, fade_back_minutes=30, timeouts=[{"start": "00:00", "minutes": 1}])
    _resend(engine)
    await _tick(engine, NINE)
    await fake_ha.fire("binary_sensor.station", "on")
    await _tick(engine, NINE + timedelta(minutes=1))
    await fake_ha.fire("binary_sensor.station", "off")
    began = NINE + timedelta(minutes=3)
    await _tick(engine, began)
    assert engine.away_mode.record.state == "returning"
    back = began + timedelta(minutes=20)
    await _cut_off(engine, fake_ha, began, back)
    fake_ha.calls.clear()
    await _tick(engine, back)
    assert _looks(fake_ha) == [("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.away_day", "duration": 600})]
    assert engine.away_mode.record.state == "returning" and engine.look_on.transition is None and len(_logged(engine, "Back after 20 minutes: ")) == 1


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
    # The last tick before the loss: neither a lost tick, the stop nor the first tick of the start counts.
    assert _stamped(again) == NINE + timedelta(seconds=30)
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
    build = engine.status.make

    def losing(*args, **kwargs):
        _lose(engine, fake_ha)
        return build(*args, **kwargs)

    engine.status.make = losing  # type: ignore[method-assign]
    await _tick(engine, NINE + timedelta(minutes=5))
    engine.status.make = build  # type: ignore[method-assign]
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
    fresh.place.where = None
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


# ----------------------------------------------------------------------------- a host whose clock is behind after a power cut
SLOW = HOUR  # how far the clock of a host with no clock battery is behind after an hour without power


async def _behind(engine, true: datetime, by: timedelta = SLOW) -> None:
    """A tick at the time `true`, while the host's clock is `by` behind. The monotonic clock follows the true time."""
    engine.monotonic = lambda: true.timestamp()  # type: ignore[method-assign]
    await _tick(engine, true - by)


async def _powered(engine, fake_ha, store, tmp_path, true: datetime = NINE + HOUR, by: timedelta = SLOW) -> Engine:
    """The power was cut at nine and is back at `true`: Cadence starts and is connected, with the clock `by` behind. Not
    ticked since the connection."""
    again = await _restart(engine, fake_ha, store, tmp_path, true - by)
    again.monotonic, again.outage._began = (lambda: true.timestamp()), true.timestamp()  # type: ignore[method-assign]
    return again


def _later(minutes: float) -> datetime:
    return NINE + HOUR + timedelta(minutes=minutes)


async def test_the_outage_is_judged_again_when_the_clock_is_put_right(engine, fake_ha, store, tmp_path):
    """The clock starts at the minute the power went, so the first tick sees no outage. Three minutes later it is right."""
    await _lit(engine, fake_ha)
    again = await _powered(engine, fake_ha, store, tmp_path)
    for minutes in (0, 1, 2):
        await _behind(again, _later(minutes))
    assert _looks(fake_ha) == [] and not _logged(again, "Back after")
    assert _stamped(again) == NINE + timedelta(minutes=2)  # the ticks meanwhile kept a time of their own
    for minutes in (3, 4, 9, 30):
        await _behind(again, _later(minutes), timedelta(0))
    assert _looks(fake_ha) == [FADE_BACK]
    assert _logged(again, "Back after") == [BACK]  # to the first tick, not to the one that saw the clock put right
    assert _stamped(again) == _later(30)


@pytest.mark.parametrize(("seconds", "sent"), [(60, False), (61, True)])
async def test_a_minute_is_what_a_clock_may_drift(engine, fake_ha, store, tmp_path, seconds, sent):
    """Away for 55 seconds by the clock at first, with the setting at one minute; the clock then goes forward by `seconds`."""
    await _lit(engine, fake_ha, minutes=1)
    ahead = timedelta(seconds=seconds)
    first = NINE + timedelta(seconds=55) + ahead
    again = await _powered(engine, fake_ha, store, tmp_path, first, ahead)
    await _behind(again, first, ahead)
    await _behind(again, first + timedelta(seconds=15), timedelta(0))
    assert len(_looks(fake_ha)) == int(sent)


@pytest.mark.parametrize(("minutes", "sent"), [(10, True), (10.1, False)])
async def test_ten_minutes_after_the_start_the_clock_is_taken_as_it_is(engine, fake_ha, store, tmp_path, minutes, sent):
    await _lit(engine, fake_ha)
    again = await _powered(engine, fake_ha, store, tmp_path)
    for early in (1, 5, 9.9):
        await _behind(again, _later(early))
    for late in (minutes, minutes + 1):
        await _behind(again, _later(late), timedelta(0))
    assert len(_looks(fake_ha)) == int(sent)


@pytest.mark.parametrize("cut_off", [False, True])
async def test_a_clock_put_right_is_judged_once(engine, fake_ha, store, tmp_path, cut_off):
    """Put forward by five minutes first, which makes no outage, and by the rest later. A connection lost for a moment
    between the two is no second start."""
    await _lit(engine, fake_ha)
    again = await _powered(engine, fake_ha, store, tmp_path)
    await _behind(again, _later(0))
    await _behind(again, _later(1), SLOW - timedelta(minutes=5))
    if cut_off:
        _lose(again, fake_ha)
        _connect(again, fake_ha)
        await _behind(again, _later(1.5), SLOW - timedelta(minutes=5))
    for minutes in (2, 3):
        await _behind(again, _later(minutes), timedelta(0))
    assert _looks(fake_ha) == [] and not _logged(again, "Back after")


async def test_a_clock_put_back_after_a_start_is_no_outage(engine, fake_ha, store, tmp_path):
    await _lit(engine, fake_ha)
    again = await _powered(engine, fake_ha, store, tmp_path, NINE + timedelta(minutes=5), timedelta(0))
    await _behind(again, NINE + timedelta(minutes=5), timedelta(0))
    for minutes in (6, 7):
        await _behind(again, NINE + timedelta(minutes=minutes), timedelta(minutes=30))
    assert _looks(fake_ha) == [] and not _logged(again, "Back after")


async def test_the_clocks_going_forward_after_a_start_are_no_jump(engine, fake_ha, store, tmp_path):
    zone = _Spring()
    before = NINE.replace(minute=0, second=50, tzinfo=zone)
    after = NINE.replace(hour=10, minute=1, second=5, tzinfo=zone)  # fifteen seconds later
    await _lit(engine, fake_ha, when=before)
    again = await _restart(engine, fake_ha, store, tmp_path, before)
    await _tick(again, before)
    await _tick(again, after)
    assert _looks(fake_ha) == [] and not _logged(again, "Back after")
    # Nor do they stand in for one: the clock is found to be twenty minutes behind only now.
    again.monotonic = lambda: after.timestamp() + 15  # type: ignore[method-assign]
    await _tick(again, after + timedelta(minutes=20, seconds=15))
    assert len(_looks(fake_ha)) == 1 and len(_logged(again, "Back after 20 minutes: ")) == 1


async def test_a_clock_put_forward_with_no_start_before_it_is_no_outage(engine, fake_ha, store, tmp_path):
    """Neither while it runs, nor after a lost connection."""
    await _lit(engine, fake_ha)
    engine = await _restart(engine, fake_ha, store, tmp_path, NINE)
    await _tick(engine, NINE)
    later = NINE + timedelta(minutes=11)
    await _tick(engine, later)
    await _cut_off(engine, fake_ha, later, later + timedelta(minutes=1))
    await _tick(engine, later + timedelta(minutes=1))
    engine.monotonic = lambda: later.timestamp() + 75  # type: ignore[method-assign]
    await _tick(engine, later + HOUR)
    assert _looks(fake_ha) == [] and not _logged(engine, "Back after")


async def test_a_chapter_that_changed_by_the_right_clock_comes_up_by_its_own_path(engine, fake_ha, store, tmp_path):
    await _lit(engine, fake_ha)
    meal, noon = _meal_linked(engine, fake_ha), NINE.replace(hour=12)
    again = await _powered(engine, fake_ha, store, tmp_path, noon, 3 * HOUR)
    await _behind(again, noon, 3 * HOUR)
    for minutes in (1, 2, 9):
        await _behind(again, noon + timedelta(minutes=minutes), timedelta(0))
    assert _looks(fake_ha) == [meal] and not _logged(again, "Back after")


@pytest.mark.parametrize("known", [4, None])
async def test_the_wait_for_the_keypads_counts_from_the_connection_whatever_the_clock(engine, fake_ha, store, tmp_path, known):
    """The clock is right after two minutes and the keypads are not there: the look waits, until they are (after four) or
    until five minutes from the connection."""
    await _lit(engine, fake_ha)
    fake_ha.set(LED, "unavailable")
    again = await _powered(engine, fake_ha, store, tmp_path)
    await _behind(again, _later(0))
    for minutes in (2, 3, 3.9):
        await _behind(again, _later(minutes), timedelta(0))
    assert _looks(fake_ha) == [] and not _logged(again, "Back after")
    if known:
        fake_ha.set(LED, "off")
        await _behind(again, _later(known), timedelta(0))
    else:
        await _behind(again, _later(4.9), timedelta(0))
        assert _looks(fake_ha) == []
        await _behind(again, _later(5), timedelta(0))
    assert _looks(fake_ha) == [FADE_BACK] and _logged(again, "Back after") == [BACK]


@pytest.mark.parametrize("right_at", [2.5, 1.2])
async def test_the_connection_lost_again_before_the_clock_is_right(engine, fake_ha, store, tmp_path, right_at):
    """The five minutes are the last connection's (a minute and a half after the start), whether the clock was put right
    after it or while it was away."""
    await _lit(engine, fake_ha)
    fake_ha.set(LED, "unavailable")
    again = await _powered(engine, fake_ha, store, tmp_path)

    async def at(minutes: float) -> None:
        await _behind(again, _later(minutes), SLOW if minutes < right_at else timedelta(0))

    await at(0)
    _lose(again, fake_ha)
    await at(1)
    await at(1.5)
    _connect(again, fake_ha)
    for minutes in (1.5, 3, 6.4):
        await at(minutes)
        assert _looks(fake_ha) == [], minutes
    await at(6.5)
    assert _looks(fake_ha) == [FADE_BACK] and len(_logged(again, "Back after")) == 1


async def test_an_outage_seen_too_short_at_first_is_named_right_and_sent_once(engine, fake_ha, store, tmp_path):
    """The clock is three quarters of an hour behind: fifteen minutes are seen at first, and the look waits for the keypads."""
    await _lit(engine, fake_ha)
    fake_ha.set(LED, "unavailable")
    behind = timedelta(minutes=45)
    again = await _powered(engine, fake_ha, store, tmp_path, by=behind)
    await _behind(again, _later(0), behind)
    assert again.outage.resend.away == timedelta(minutes=15)
    await _behind(again, _later(1), timedelta(0))
    assert _looks(fake_ha) == []  # the clock put forward does not end the wait
    fake_ha.set(LED, "off")
    for minutes in (2, 3):
        await _behind(again, _later(minutes), timedelta(0))
    assert _looks(fake_ha) == [FADE_BACK] and _logged(again, "Back after") == [BACK]


async def _nothing_ends_it(engine) -> None:
    pass


async def _seen_and_sent(engine) -> None:
    """(the clock is only three quarters of an hour behind: the first tick saw an outage)"""


async def _cadence_off(engine) -> None:
    await engine.switch.off()


@pytest.mark.parametrize(
    ("ends", "looks"),
    [
        (_nothing_ends_it, 1),
        (_ends_by_hand, 1),
        (_ends_hold, 0),
        (_ends_resume, 1),
        (_ends_template, 1),
        (_ends_template_later, 0),
        (_ends_template_while_off, 1),
        (_ends_setting, 0),
        (_seen_and_sent, 1),
        (_cadence_off, 1),  # (the look that goes out when it is switched on again, below)
    ],
)
async def test_what_ends_the_judging_again(engine, fake_ha, store, tmp_path, ends, looks):
    """What ends the wait for the keypads ends this too, between the first tick and the clock put right; and a limit that
    stops the look then stops it for good."""
    by = timedelta(minutes=45) if ends is _seen_and_sent else SLOW
    await _lit(engine, fake_ha)
    again = await _powered(engine, fake_ha, store, tmp_path, by=by)
    await _behind(again, _later(0), by)
    await ends(again)
    await _behind(again, _later(1), by)
    for minutes in (2, 3):
        await _behind(again, _later(minutes), timedelta(0))
    if ends is _cadence_off:
        assert _looks(fake_ha) == []
    await again.switch.on()
    if ends is _ends_setting:
        _resend(again)
    for minutes in (4, 8):
        await _behind(again, _later(minutes), timedelta(0))
    assert len(_looks(fake_ha)) == looks
    assert len(_logged(again, "Back after")) == (1 if ends in (_nothing_ends_it, _seen_and_sent) else 0)


async def test_a_limit_that_stopped_the_look_at_first_stops_it_for_good(engine, fake_ha, store, tmp_path):
    """The clock is three quarters of an hour behind: the first tick sees fifteen minutes away, with Cadence off. Cadence is
    on again when the clock is put right: its look goes out then, by the switch, and no other for the outage."""
    await _lit(engine, fake_ha)
    await engine.switch.off()
    behind = timedelta(minutes=45)
    again = await _powered(engine, fake_ha, store, tmp_path, by=behind)
    await _behind(again, _later(0), behind)
    assert _looks(fake_ha) == []
    await again.switch.on()
    await _behind(again, _later(1), behind)
    for minutes in (2, 3):
        await _behind(again, _later(minutes), timedelta(0))
    assert _looks(fake_ha) == [AT_ONCE] and not _logged(again, "Back after")


async def test_a_look_only_noted_is_not_judged_again(engine, fake_ha, store, tmp_path):
    await _lit(engine, fake_ha)
    engine.look_on.record = {**engine.look_on.record, "noted": True}
    engine.kept.save()
    again = await _powered(engine, fake_ha, store, tmp_path)
    await _behind(again, _later(0))
    again.look_on.record.pop("noted")
    for minutes in (1, 2):
        await _behind(again, _later(minutes), timedelta(0))
    assert _looks(fake_ha) == [] and not _logged(again, "Back after")


async def test_a_look_that_went_out_before_the_first_judging_is_not_judged_again(engine, fake_ha, store, tmp_path):
    """The connection comes during a tick, which brings up the chapter that changed. The first judging is then a later
    connection's, and what the start found is no longer asked about."""
    await _lit(engine, fake_ha, when=NINE.replace(hour=11, minute=40))
    meal, lunch = _meal_linked(engine, fake_ha), NINE.replace(hour=12, minute=46)
    again = await _restart(engine, fake_ha, store, tmp_path, lunch - HOUR)
    _lose(again, fake_ha)
    again.outage._began = lunch.timestamp()
    reads = again.calendars.refresh

    async def connects(day) -> None:
        if not fake_ha.connected.is_set():
            _connect(again, fake_ha)
        await reads(day)

    again.calendars.refresh = connects  # type: ignore[method-assign]
    await _behind(again, lunch)
    assert _looks(fake_ha) == [meal]
    again.calendars.refresh = reads  # type: ignore[method-assign]
    await _behind(again, lunch + timedelta(seconds=15))
    _lose(again, fake_ha)
    _connect(again, fake_ha)
    await _behind(again, lunch + timedelta(seconds=30))
    for minutes in (1, 2):
        await _behind(again, lunch + timedelta(minutes=minutes), timedelta(0))
    assert _looks(fake_ha) == [meal] and not _logged(again, "Back after")


async def test_a_second_start_before_the_clock_is_right_still_finds_the_outage(engine, fake_ha, store, tmp_path):
    """The time in the store is by then the wrong clock's, and the clock put right counts from that."""
    await _lit(engine, fake_ha)
    again = await _powered(engine, fake_ha, store, tmp_path)
    for minutes in (0, 1, 2):
        await _behind(again, _later(minutes))
    again = await _powered(again, fake_ha, store, tmp_path, _later(3))
    await _behind(again, _later(3))
    assert _looks(fake_ha) == []
    await _behind(again, _later(4), timedelta(0))
    assert _looks(fake_ha) == [FADE_BACK] and len(_logged(again, "Back after 61 minutes: ")) == 1


async def test_the_fade_left_is_told_by_the_clock_put_right(engine, fake_ha, store, tmp_path):
    """Twelve minutes without power in a fade of twenty; the clock is right a minute after the start."""
    await _lit(engine, fake_ha)
    back, away = NINE + timedelta(minutes=12), timedelta(minutes=12)
    again = await _powered(engine, fake_ha, store, tmp_path, back, away)
    await _behind(again, back, away)
    await _behind(again, back + timedelta(minutes=1), timedelta(0))
    assert _looks(fake_ha) == [_left(420)] and len(_logged(again, "Back after 12 minutes: ")) == 1


@pytest.mark.parametrize("raw", [{}, {"at": None}, {"at": "yesterday"}, []])
async def test_a_kept_time_that_cannot_be_read_is_none(engine, fake_ha, store, tmp_path, raw):
    await _lit(engine, fake_ha)
    await engine.stop()
    store.put("runtime", "alive", raw)
    again = await _start(fake_ha, store, tmp_path, NINE + HOUR)
    await _tick(again, NINE + HOUR)
    assert _looks(fake_ha) == [] and _stamped(again) == NINE + HOUR


# ----------------------------------------------------------------------------- the lights left alone are set right too
#
# Cabins: a door dimmer and a door switch in a group that is left alone once changed by hand, and a path light in an ordinary
# one. Dusk (17:30) has all three on (the dimmers at 40%), Late (23:30) and Small hours (01:00) have the doors off and the path
# on, Morning (07:00) has everything off.
DOOR, SWITCH, PATH = "light.cabin_door", "switch.cabin_porch", "light.cabin_path"
DOORS = (DOOR, SWITCH)
EVENING = {DOOR: 40, SWITCH: 100, PATH: 40}
NIGHT = {DOOR: 0, SWITCH: 0, PATH: 40}
DAY = {DOOR: 0, SWITCH: 0, PATH: 0}
SIX_PM = datetime(2026, 9, 22, 18, 0, tzinfo=ZoneInfo(ZONE))
CUT = timedelta(minutes=20)
TOO = "Back after 20 minutes: the lights left alone are set right too"


def _night(hour: int, minute: int = 0) -> datetime:
    """A time in the night that begins on the 22nd."""
    return SIX_PM.replace(day=22 if hour >= 12 else 23, hour=hour, minute=minute)


def _left_too(engine, on: bool = True) -> None:
    s = engine.settings()
    s.resend_left_alone = on
    engine.save_settings(s)


async def _cabins(engine, fake_ha, when: datetime = SIX_PM, *, fade: float = 0, too: bool = True, alone: bool = True, **settings) -> None:
    """The cabins' lights as the look of `when` has them, with the outage setting at ten minutes and the one for the lights
    left alone `too`."""
    engine.lamps.clock = lambda: engine.now().timestamp()
    _configure(engine, fake_ha)
    for eid in (DOOR, PATH):
        fake_ha.lamp(eid)
    fake_ha.switch(SWITCH)
    lamp_editing.save_lamp_group(engine, LampGroup(id="doors", name="Doors", entities=list(DOORS), leave_alone=alone))
    lamp_editing.save_lamp_group(engine, LampGroup(id="paths", name="Paths", entities=[PATH]))
    for name, levels in (("evening", EVENING), ("night", NIGHT), ("day", DAY)):
        doc = LampScene(id=name, name=name, tone=LampColour(kelvin=2700), levels={e: LampLevel(brightness=p) for e, p in levels.items()})
        lamp_editing.save_lamp_scene(engine, doc)
        engine.store.put("scene", f"c_{name}", {"id": f"c_{name}", "name": name.capitalize(), "lamp_scene_ids": [name]})
    chapters = []
    for cid, start, scene in (("morning", "07:00", "day"), ("dusk", "17:30", "evening"), ("late", "23:30", "night"), ("small", "01:00", "night")):
        look = {"key": "on", "label": "On", "scene_ids": [f"c_{scene}"]}
        place = {"kind": "clock", "time": start, "after_midnight": cid == "small"}
        chapters.append({"id": cid, "name": cid.capitalize(), "start": place, "fade_minutes": fade, "variants": [look], **settings})
    engine.store.put("template", "cabins", {"id": "cabins", "name": "Cabins", "chapters": chapters})
    s = engine.settings()
    s.default_template_id, s.rules, s.resend_after_minutes, s.resend_left_alone = "cabins", [], 10, too
    engine.save_settings(s)
    await _nights_tick(engine, when)
    if fade:
        await _nights_tick(engine, when + timedelta(minutes=fade))
    fake_ha.calls.clear()


async def _nights_tick(engine, when: datetime) -> None:
    await _tick(engine, when)
    await _line(engine)


def _shows(fake_ha, *lamps: str) -> dict[str, int]:
    """What each lamp shows, in percent (a switch: 0 or 100)."""

    def percent(eid: str) -> int:
        if fake_ha.state(eid) != "on":
            return 0
        return 100 if eid.startswith("switch.") else round((fake_ha.attr(eid, "brightness") or 255) / 2.55)

    return {eid: percent(eid) for eid in lamps or (DOOR, SWITCH, PATH)}


def _put(fake_ha, eid: str, percent: int | None) -> tuple[str, dict]:
    """The state and attributes of a lamp at `percent` (None: it cannot be reached)."""
    if percent is None:
        return "unavailable", {}
    if eid.startswith("switch."):
        return ("on" if percent else "off"), {"friendly_name": eid}
    return ("on" if percent else "off"), {**fake_ha.lamps[eid], **({"brightness": round(percent * 2.55), **CT} if percent else {})}


async def _guest(fake_ha, eid: str, percent: int) -> None:
    """Somebody sets a door light at its own switch."""
    state, attrs = _put(fake_ha, eid, percent)
    await fake_ha.fire(eid, state, **attrs)


async def _power_cut(
    engine, fake_ha, store, tmp_path, cut: datetime, *, back: datetime | None = None, levels: dict[str, int | None] | None = None
) -> Engine:
    """The power goes at `cut` and Cadence starts at `back` (20 minutes later), connected and not ticked since. The lamps are by
    then at `levels` (as they were, for one it does not name)."""
    await _nights_tick(engine, cut)
    back = back or cut + CUT
    await engine.stop()
    fake_ha._listeners.clear()
    fake_ha._conn.clear()
    fake_ha._events = {}
    for eid, percent in (levels or {}).items():
        state, attrs = _put(fake_ha, eid, percent)
        fake_ha.set(eid, state, **attrs)
    fake_ha.calls.clear()
    return await _start(fake_ha, store, tmp_path, back)


def _lines(engine, eid: str) -> list[str]:
    return [e["message"] for e in reversed(engine.store.recent_log()) if eid in e["message"]]


def _sent_to(fake_ha, *lamps: str) -> list:
    return [c for c in fake_ha.calls if c[0] in ("light", "switch") and set(lamps) & set(c[2]["entity_id"])]


FULL, OFF, AS_IT_WAS = {DOOR: 100, SWITCH: 100, PATH: 100}, {DOOR: 0, SWITCH: 0, PATH: 0}, {}


@pytest.mark.parametrize("minutes_later", [0, 3], ids=["with Cadence", "minutes later"])
@pytest.mark.parametrize("found", [FULL, OFF, AS_IT_WAS], ids=["full on", "off", "as they were"])
@pytest.mark.parametrize(
    ("cut", "right"),
    [(_night(23, 50), NIGHT), (_night(3), NIGHT), (_night(20), EVENING), (SIX_PM.replace(hour=17, minute=20), EVENING)],
    ids=["23:50", "03:00", "20:00", "across dusk"],
)
@pytest.mark.parametrize("touched", [False, True], ids=["nobody", "a guest before"])
async def test_the_door_lights_are_right_after_a_power_cut(engine, fake_ha, store, tmp_path, cut, right, found, minutes_later, touched):
    """However they come back, with Cadence or minutes after it, and whatever a guest had set before the cut: twenty minutes
    without power, and each has its level again. Said once. A change after that is a guest's, for the rest of the night."""
    began = {23: _night(23, 30), 3: _night(1), 20: SIX_PM, 17: SIX_PM.replace(hour=7)}[cut.hour]
    await _cabins(engine, fake_ha, began)
    before = _shows(fake_ha)
    if touched:
        await _nights_tick(engine, cut - timedelta(minutes=5))
        for eid in DOORS:
            await _guest(fake_ha, eid, 0 if before[eid] else 100)
        assert set(engine.lamps.left) == set(DOORS)
    held = {eid: found.get(eid, _shows(fake_ha)[eid]) for eid in EVENING}  # what each comes back at
    gone = dict.fromkeys(held) if minutes_later else held
    again = await _power_cut(engine, fake_ha, store, tmp_path, cut, levels=gone)
    await _nights_tick(again, cut + CUT)
    if minutes_later:
        await _nights_tick(again, cut + CUT + timedelta(minutes=2))
        for eid in DOORS:
            await _guest(fake_ha, eid, held[eid])  # (its first report since the start)
        await again.lamps.settle()
    assert _shows(fake_ha, *DOORS) == {eid: right[eid] for eid in DOORS} and again.lamps.left == {}
    if not minutes_later:
        assert _shows(fake_ha) == right
    assert [m for m in _logged(again, "Back after") if "left alone" in m] == [TOO]
    for minutes in (5, 20):
        await _nights_tick(again, cut + CUT + timedelta(minutes=minutes))
    assert _shows(fake_ha, *DOORS) == {eid: right[eid] for eid in DOORS} and len(_logged(again, "set right too")) == 1

    fake_ha.calls.clear()
    for eid in DOORS:  # a guest again
        await _guest(fake_ha, eid, 0 if right[eid] else 100)
    guests = _shows(fake_ha, *DOORS)
    assert set(again.lamps.left) == set(DOORS)
    for when in (_night(23, 30), _night(1), _night(6, 59)):
        if when > again.now():
            await _nights_tick(again, when)
    assert _sent_to(fake_ha, *DOORS) == [] and _shows(fake_ha, *DOORS) == guests
    await _nights_tick(again, _night(7))  # the next day's first chapter
    assert _shows(fake_ha) == DAY and again.lamps.left == {}


async def test_without_the_switch_they_are_as_before(engine, fake_ha, store, tmp_path):
    """The door lights found on are taken for a guest's, until the night ends; the look is sent to the others."""
    await _cabins(engine, fake_ha, _night(23, 30), too=False)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels={**FULL, SWITCH: None})
    await _nights_tick(again, _night(0, 10))
    await _guest(fake_ha, SWITCH, 100)
    await _nights_tick(again, _night(1))
    assert _shows(fake_ha) == {**FULL, PATH: 40} and set(again.lamps.left) == set(DOORS)
    assert _logged(again, "Back after") == ["Back after 20 minutes: 'Late' · On"] and not _sent_to(fake_ha, *DOORS)
    assert set(_stamp(again)) == {"at"}


async def test_what_is_said_of_a_power_cut(engine, fake_ha, store, tmp_path):
    """The look, and that the lights left alone are set right with it, once. None of them is first said to be left alone."""
    await _cabins(engine, fake_ha, _night(23, 30))
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels=FULL)
    for minute in (10, 11, 25):
        await _nights_tick(again, _night(0, minute))
    assert _logged(again, "Back after") == ["Back after 20 minutes: 'Late' · On", TOO]
    assert [m for eid in DOORS for m in _lines(again, eid)] == []
    assert len(_sent_to(fake_ha, DOOR)) == len(_sent_to(fake_ha, SWITCH)) == 1


FOUND = "was found changed after Cadence was away: left alone until the night ends"


async def test_nor_is_one_seen_while_the_look_waits(engine, fake_ha, store, tmp_path):
    """A lamp found at the connection, one that reports for the first time meanwhile, and one the look does not name."""
    await _cabins(engine, fake_ha, _night(23, 30))
    fake_ha.lamp("light.cabin_side")
    lamp_editing.save_lamp_group(engine, LampGroup(id="doors", name="Doors", entities=[*DOORS, "light.cabin_side"], leave_alone=True))
    scene = engine.store.get("scene", "c_night")
    engine.store.put("scene", "c_night", {**scene, "ha_scenes": [{"entity_id": SUNNY, "led_entity": LED}]})
    levels = {**FULL, LED: None, SWITCH: None, "light.cabin_side": None}
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels=levels)
    await _nights_tick(again, _night(0, 10))
    await _guest(fake_ha, SWITCH, 100)
    await _guest(fake_ha, "light.cabin_side", 100)
    assert set(again.lamps.left) == {*DOORS, "light.cabin_side"} and not _logged(again, "until the night ends")
    fake_ha.set(LED, "off")
    await _nights_tick(again, _night(0, 12))
    await _nights_tick(again, _night(0, 25))
    assert _logged(again, "Back after")[-1] == TOO and not _logged(again, "until the night ends") and again.lamps.left == {}


@pytest.mark.parametrize("seen", ["at the connection", "later"])
async def test_a_guests_change_before_the_look_goes_out_is_said(engine, fake_ha, store, tmp_path, seen):
    """Its mark is the guest's then, and is said as it becomes so, once."""
    again = await _waiting_for_keypads(engine, fake_ha, store, tmp_path, None if seen == "later" else 100)
    if seen == "later":
        await _guest(fake_ha, DOOR, 100)
    assert not _lines(again, DOOR)
    await _guest(fake_ha, DOOR, 25)
    await _guest(fake_ha, DOOR, 50)
    said = _lines(again, DOOR)
    assert len(said) == 1 and said[0].endswith("left alone until the night ends")
    fake_ha.set(LED, "off")
    await _nights_tick(again, _night(0, 12))
    assert _lines(again, DOOR) == said and set(again.lamps.left) == {DOOR} and _shows(fake_ha, DOOR) == {DOOR: 50}


@pytest.mark.parametrize("why", ["the switch is off", "the stop was short", "a limit", "the switch goes off", "a hold begins"])
async def test_where_they_are_not_set_right_the_lines_come(engine, fake_ha, store, tmp_path, why):
    """At the connection, as ever, when it is known by then; else on the tick that finds nothing will set them right."""
    await _cabins(engine, fake_ha, too=why != "the switch is off")
    scene = engine.store.get("scene", "c_evening")
    if why in ("the switch goes off", "a hold begins"):
        engine.store.put("scene", "c_evening", {**scene, "ha_scenes": [{"entity_id": SUNNY, "led_entity": LED}]})
    if why == "a limit":
        await engine.switch.off()
    back = _night(20, 5) if why == "the stop was short" else _night(20, 20)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(20), back=back, levels={DOOR: 100, SWITCH: 0, LED: None})
    lines = [f"{DOOR} {FOUND}", f"{SWITCH} {FOUND}"]
    known = why in ("the switch is off", "the stop was short")
    assert _logged(again, FOUND) == (lines if known else [])
    await _nights_tick(again, back)
    if why == "the switch goes off":
        assert not _logged(again, FOUND)
        _left_too(again, False)
    if why == "a hold begins":
        assert not _logged(again, FOUND)
        again.hold.begin("Held from the app")
    for minutes in (1, 2, 8):
        await _nights_tick(again, back + timedelta(minutes=minutes))
    assert _logged(again, FOUND) == lines and set(again.lamps.left) == set(DOORS) and not _logged(again, "set right too")


@pytest.mark.parametrize("cut", [True, False])
async def test_a_machine_that_has_just_booted_may_have_the_wrong_time(engine, fake_ha, store, tmp_path, cut):
    """The clock starts at the minute the power went, so the stop reads as short at first. A machine up for two minutes only
    keeps the lines back until the clock has been put right, or for ten minutes, when it takes the time as it is."""
    await _cabins(engine, fake_ha, _night(23, 30))
    await _nights_tick(engine, _night(23, 50))
    await _stop(engine, fake_ha)
    for eid in DOORS:
        state, attrs = _put(fake_ha, eid, 100)
        fake_ha.set(eid, state, **attrs)
    fake_ha.connected.clear()
    fresh = make_engine(store, fake_ha, tmp_path, connect=False)
    fresh.lamps.clock = lambda: fresh.now().timestamp()
    fresh.outage._began = 120.0  # the machine had been up for two minutes

    async def at(minutes: float, by: timedelta) -> None:
        """A tick so long after the start, at ten past midnight, with the clock `by` behind."""
        fresh.monotonic = lambda: 120.0 + minutes * 60  # type: ignore[method-assign]
        await _nights_tick(fresh, _night(0, 10) + timedelta(minutes=minutes) - by)

    await at(0, CUT)
    _connect(fresh, fake_ha)
    for minutes in (0.2, 1):
        await at(minutes, CUT)
    assert set(fresh.lamps.left) == set(DOORS) and not _logged(fresh, FOUND)
    if cut:
        await at(3, timedelta(0))
        await at(12, timedelta(0))
        assert _logged(fresh, TOO) and not _logged(fresh, FOUND) and fresh.lamps.left == {}
    else:
        await at(9, CUT)
        assert not _logged(fresh, FOUND)
        await at(10.5, CUT)
        assert len(_logged(fresh, FOUND)) == 2 and set(fresh.lamps.left) == set(DOORS)


async def test_a_storyline_that_leaves_nothing_alone_says_nothing_of_it(engine, fake_ha, store, tmp_path):
    await _cabins(engine, fake_ha, _night(23, 30), alone=False)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels=FULL)
    await _nights_tick(again, _night(0, 10))
    assert _logged(again, "Back after") == ["Back after 20 minutes: 'Late' · On"] and _shows(fake_ha) == NIGHT


async def test_a_dry_run_says_what_would_be_set_right(engine, fake_ha, store, tmp_path):
    await _cabins(engine, fake_ha, _night(23, 30))
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels=FULL)
    await _nights_tick(again, _night(0, 10))
    assert fake_ha.calls == []
    assert _logged(again, "left alone") == ["Back after 20 minutes: the lights left alone would be set right too (dry run)"]


async def test_a_dry_run_forgets_no_mark(engine, fake_ha, store, tmp_path):
    """A guest's from before the cut: nothing was sent, so nothing changes. Live again the same night, it is left as it was."""
    await _cabins(engine, fake_ha, _night(23, 30))
    await _guest(fake_ha, SWITCH, 100)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels={DOOR: None})
    await _nights_tick(again, _night(0, 10))
    assert len(_logged(again, "would be set right too")) == 1
    assert set(again.lamps.left) == {SWITCH} == set(store.get("runtime", "state")["lamps"]["left"]) and SWITCH in again.lamps.by_hand
    s.dry_run = False
    again.save_settings(s)
    await _guest(fake_ha, DOOR, 100)  # first seen now: no look has set anything right, so it is as before
    await _nights_tick(again, _night(1))
    assert set(again.lamps.left) == set(DOORS) and _shows(fake_ha, *DOORS) == {DOOR: 100, SWITCH: 100}


async def test_a_stop_shorter_than_the_minutes_is_as_before(engine, fake_ha, store, tmp_path):
    await _cabins(engine, fake_ha, _night(23, 30))
    await _guest(fake_ha, SWITCH, 100)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), back=_night(23, 59), levels={DOOR: 100, PATH: None})
    for minute in (0, 5):
        await _nights_tick(again, _night(0, minute))
    assert set(again.lamps.left) == set(DOORS) and _shows(fake_ha, *DOORS) == {DOOR: 100, SWITCH: 100}
    assert not _sent_to(fake_ha, *DOORS) and not _logged(again, "Back after")


async def test_a_lost_connection_is_no_power_cut(engine, fake_ha):
    """An hour without Home Assistant, Cadence running: the look is sent again, the door lights changed before it or during it
    are a guest's."""
    await _cabins(engine, fake_ha)
    await _guest(fake_ha, SWITCH, 0)
    _lose(engine, fake_ha)
    for minutes in (1, 30, 60):
        await _nights_tick(engine, SIX_PM + timedelta(minutes=minutes))
    state, attrs = _put(fake_ha, DOOR, 100)
    fake_ha.set(DOOR, state, **attrs)
    _connect(engine, fake_ha)
    fake_ha.calls.clear()
    await _nights_tick(engine, SIX_PM + HOUR)
    assert _logged(engine, "Back after") == ["Back after 60 minutes: 'Dusk' · On"]
    assert set(engine.lamps.left) == set(DOORS) and not _sent_to(fake_ha, *DOORS) and _sent_to(fake_ha, PATH)
    assert _shows(fake_ha, *DOORS) == {DOOR: 100, SWITCH: 0}


@pytest.mark.parametrize(("stopped", "right"), [(1, False), (10, False), (11, True)])
async def test_a_restart_during_a_lost_connection_counts_from_the_stop(engine, fake_ha, store, tmp_path, stopped, right):
    """Home Assistant is away for an hour; in it Cadence is stopped for `stopped` minutes. That long, not the hour, is what the
    lights left alone go by. The look is sent again either way."""
    await _cabins(engine, fake_ha)
    await _guest(fake_ha, SWITCH, 0)
    _lose(engine, fake_ha)
    for minutes in range(1, 41):
        await _nights_tick(engine, SIX_PM + timedelta(minutes=minutes))
    await engine.stop()
    fake_ha._listeners.clear()
    fake_ha._conn.clear()
    back = SIX_PM + timedelta(minutes=40 + stopped)
    again = await _start(fake_ha, store, tmp_path, back)
    fake_ha.calls.clear()
    await _nights_tick(again, back)
    assert _logged(again, "Back after")[0] == f"Back after {40 + stopped} minutes: 'Dusk' · On"
    assert len(_logged(again, "set right too")) == int(right)
    assert _shows(fake_ha) == (EVENING if right else {**EVENING, SWITCH: 0}) and set(again.lamps.left) == (set() if right else {SWITCH})
    await _nights_tick(again, back + timedelta(minutes=2))
    assert set(_stamp(again)) == {"at"}  # connected again: the one time says it all


@pytest.mark.parametrize("lost", [True, False], ids=["away at the stop", "there at the stop"])
@pytest.mark.parametrize("starts", [1, 2])
async def test_a_short_restart_is_no_power_cut_however_long_home_assistant_takes(engine, fake_ha, store, tmp_path, lost, starts):
    """Cadence is stopped for a minute (once, or twice), and Home Assistant answers twenty minutes later. The look is sent again
    for the whole outage; the lights left alone go by how long Cadence itself was stopped."""
    await _cabins(engine, fake_ha)
    await _guest(fake_ha, SWITCH, 0)
    minute = 5
    await _nights_tick(engine, SIX_PM + timedelta(minutes=minute))
    if lost:
        _lose(engine, fake_ha)
        minute += 1
        await _nights_tick(engine, SIX_PM + timedelta(minutes=minute))
    again = engine
    for _ in range(starts):
        await _stop(again, fake_ha)
        minute += 1
        again = await _started(fake_ha, store, tmp_path, SIX_PM + timedelta(minutes=minute))
        for _ in range(8):
            minute += 1
            await _nights_tick(again, SIX_PM + timedelta(minutes=minute))
    minute += 3
    _freeze(again, SIX_PM + timedelta(minutes=minute))
    _connect(again, fake_ha)
    fake_ha.calls.clear()
    await _nights_tick(again, SIX_PM + timedelta(minutes=minute))
    assert _logged(again, "Back after") == [f"Back after {minute - 5} minutes: 'Dusk' · On"]
    assert set(again.lamps.left) == {SWITCH} and _shows(fake_ha) == {**EVENING, SWITCH: 0}


@pytest.mark.parametrize(("stopped", "right"), [(9, False), (11, True)])
async def test_a_short_cut_counts_by_the_stop_alone(engine, fake_ha, store, tmp_path, stopped, right):
    """Without power for nine minutes or eleven; Home Assistant answers six minutes after Cadence has started."""
    await _cabins(engine, fake_ha, _night(23, 30))
    start = _night(23, 50) + timedelta(minutes=stopped)
    await _nights_tick(engine, _night(23, 50))
    await _stop(engine, fake_ha)
    for eid in DOORS:
        state, attrs = _put(fake_ha, eid, 100)
        fake_ha.set(eid, state, **attrs)
    again = await _started(fake_ha, store, tmp_path, start)
    for minutes in (3, 6):
        await _nights_tick(again, start + timedelta(minutes=minutes))
    _connect(again, fake_ha)
    await _nights_tick(again, start + timedelta(minutes=6))
    assert _logged(again, "Back after")[0] == f"Back after {stopped + 6} minutes: 'Late' · On"
    assert set(again.lamps.left) == (set() if right else set(DOORS)) and len(_logged(again, "set right too")) == int(right)


async def test_two_starts_before_home_assistant_answers_are_one_power_cut(engine, fake_ha, store, tmp_path):
    """After the cut Cadence starts, waits minutes for Home Assistant, and is started again before it answers."""
    await _cabins(engine, fake_ha, _night(23, 30))
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels=FULL)
    _lose(again, fake_ha)
    fake_ha._conn.clear()
    for minute in (10, 14):
        await _nights_tick(again, _night(0, minute))
    await again.stop()
    fake_ha._listeners.clear()
    again = await _start(fake_ha, store, tmp_path, _night(0, 15))
    await _nights_tick(again, _night(0, 15))
    assert _shows(fake_ha) == NIGHT and _logged(again, "set right too") == ["Back after 25 minutes: the lights left alone are set right too"]


# ---- the limits
async def _holding(engine) -> None:
    engine.hold.begin("Held from the app")


async def _switched_off(engine) -> None:
    await engine.switch.off()


async def _nobody_there(engine) -> None:
    raw = engine.store.get("template", "cabins")
    presence = {"enabled": True, "sensor": SENSOR, "off_scene_id": "c_day", "timeouts": [{"start": "00:00", "minutes": 30}]}
    engine.store.put("template", "cabins", {**raw, "presence": presence})
    engine.ha.set(SENSOR, "off", _age_s=7200)
    await _nights_tick(engine, engine.now())
    engine.hold.release("released by the test")
    engine.only_occupied.record.state = "empty"
    engine.kept.save()


@pytest.mark.parametrize("limit", [_holding, _switched_off, _nobody_there])
async def test_what_stops_the_look_leaves_the_marks(engine, fake_ha, store, tmp_path, limit):
    """Nothing is sent and every mark stays, for good: a limit that goes later changes nothing of this outage."""
    await _cabins(engine, fake_ha)
    await _guest(fake_ha, SWITCH, 0)
    await _nights_tick(engine, _night(19))
    await limit(engine)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(20), levels={DOOR: 100})
    await _nights_tick(again, _night(20, 20))
    assert not _sent_to(fake_ha, *DOORS) and set(again.lamps.left) == set(DOORS) and not _logged(again, "Back after")
    if limit is _nobody_there:
        return
    again.hold.release("released by the test")
    await again.switch.on()
    for when in (_night(20, 21), _night(23, 30), _night(23, 45)):
        await _nights_tick(again, when)
    assert again.look_on.record["chapter_id"] == "late" and not _sent_to(fake_ha, *DOORS) and set(again.lamps.left) == set(DOORS)
    assert not _logged(again, "set right too")


# ---- however the look comes up
async def test_a_chapter_that_changed_meanwhile_sets_them_right(engine, fake_ha, store, tmp_path):
    """From 00:50 to 01:10, over the start of Small hours: a chapter of the same night, which would leave a mark alone."""
    await _cabins(engine, fake_ha, _night(23, 30))
    await _guest(fake_ha, SWITCH, 100)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(0, 50), levels={DOOR: 100})
    await _nights_tick(again, _night(1, 10))
    assert _logged(again, "Back after") == [TOO] and len(_logged(again, "Entering 'Small'")) == 1
    assert _shows(fake_ha) == NIGHT and again.lamps.left == {}


async def _a_timed_hold(engine) -> None:
    engine.hold.begin("Held from the app")  # (for ten minutes: they are up when Cadence is back)
    assert engine.hold.timed


async def _a_resume(engine) -> None:
    engine.look_back.resume("released from the panel")


async def _another_template(engine) -> None:
    ok, _ = await engine.template_change.ask({"template_id": "cabins", "when": "now"})
    assert ok


@pytest.mark.parametrize(
    ("before", "after", "said"),
    [
        (_a_timed_hold, None, "Hold over after 10 minutes: fading back to 'Dusk' · On"),
        (_holding, _a_resume, "Resumed: back to 'Dusk' · On"),
        (_nothing_ends_it, _another_template, "Template change → 'Dusk' · On"),
    ],
    ids=["a timed hold over", "Resume", "a template change"],
)
async def test_whatever_else_brings_the_look_up_sets_them_right(engine, fake_ha, store, tmp_path, before, after, said):
    await _cabins(engine, fake_ha, on_hand_change="hold_for", hold_minutes=10)
    await _guest(fake_ha, SWITCH, 0)
    await _nights_tick(engine, _night(20))
    if before is _holding:  # (one that lasts until the next chapter)
        engine.hold.begin("Held from the app", by_hand=False)
    else:
        await before(engine)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(20), levels={DOOR: 100})
    if after is not None:
        await after(again)
    await _nights_tick(again, _night(20, 20))
    assert _logged(again, said) and _logged(again, "Back after") == [TOO]
    assert _shows(fake_ha) == EVENING and again.lamps.left == {}


async def test_a_look_sent_by_the_tick_that_connected_part_way_sets_them_right(engine, fake_ha, store, tmp_path):
    """The connection comes during the first tick, which brings up the chapter that changed: no tick ever judges the outage."""
    await _cabins(engine, fake_ha, _night(23, 30))
    await _nights_tick(engine, _night(0, 50))
    await engine.stop()
    fake_ha._listeners.clear()
    fake_ha._conn.clear()
    for eid in DOORS:
        state, attrs = _put(fake_ha, eid, 100)
        fake_ha.set(eid, state, **attrs)
    fake_ha.connected.clear()
    again = make_engine(store, fake_ha, tmp_path, connect=False)
    again.lamps.clock = lambda: again.now().timestamp()
    reads = again.calendars.refresh

    async def connects(day) -> None:
        if not fake_ha.connected.is_set():
            _connect(again, fake_ha)
        await reads(day)

    again.calendars.refresh = connects  # type: ignore[method-assign]
    for minute in (10, 11):
        await _nights_tick(again, _night(1, minute))
    assert len(_logged(again, "Entering 'Small'")) == 1 and _logged(again, "Back after") == [TOO]
    assert _shows(fake_ha) == NIGHT and again.lamps.left == {}


@pytest.mark.parametrize("ticked", [False, True])
async def test_a_look_applied_by_hand_as_cadence_is_back_sets_them_right(engine, fake_ha, store, tmp_path, ticked):
    """Before the first tick, or while the look waits for its keypads: the look a person asks for is the one that comes up."""
    await _cabins(engine, fake_ha)
    scene = engine.store.get("scene", "c_evening")
    engine.store.put("scene", "c_evening", {**scene, "ha_scenes": [{"entity_id": SUNNY, "led_entity": LED}]})
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(20), levels={**OFF, LED: None})
    if ticked:
        await _nights_tick(again, _night(20, 20))
        assert set(again.lamps.left) == set(DOORS) and not _logged(again, "Back after")  # (it waits)
    assert await again.by_request.look(None, None)
    await again.lamps.settle()
    assert _shows(fake_ha) == EVENING and again.lamps.left == {}
    await _nights_tick(again, _night(20, 21))
    assert _logged(again, "Back after") == [TOO]


async def _waiting_for_keypads(engine, fake_ha, store, tmp_path, door: int | None = 100) -> Engine:
    """Back at 00:10 with the door dimmer full on (or at `door`; None: out of reach), the door switch out of reach, and the look
    waiting for a keypad Home Assistant has not loaded."""
    await _cabins(engine, fake_ha, _night(23, 30))
    scene = engine.store.get("scene", "c_night")
    engine.store.put("scene", "c_night", {**scene, "ha_scenes": [{"entity_id": SUNNY, "led_entity": LED}]})
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels={**FULL, LED: None, SWITCH: None, DOOR: door})
    await _nights_tick(again, _night(0, 10))
    assert not _logged(again, "Back after") and set(again.lamps.left) == ({DOOR} if door else set())
    return again


async def test_a_change_while_the_look_waits_is_a_guests(engine, fake_ha, store, tmp_path):
    """The door dimmer was seen at the start, and then set by a guest: the look leaves it. The switch is seen for the first
    time while the look waits: it lost its level, and is set right with the look."""
    again = await _waiting_for_keypads(engine, fake_ha, store, tmp_path)
    await _guest(fake_ha, DOOR, 25)
    await _guest(fake_ha, SWITCH, 100)
    fake_ha.set(LED, "off")
    await _nights_tick(again, _night(0, 12))
    assert _logged(again, "Back after") == ["Back after 20 minutes: 'Late' · On", TOO]
    assert _shows(fake_ha) == {**NIGHT, DOOR: 25} and set(again.lamps.left) == {DOOR}


@pytest.mark.parametrize("marked", ["found at the start", "before the cut"])
async def test_a_change_nobody_heard_while_the_look_waits_is_a_guests(engine, fake_ha, store, tmp_path, marked):
    """The door dimmer was seen full on at the start. Home Assistant is lost once more, and a guest sets it to a quarter
    meanwhile: it is found so at the connection."""
    await _cabins(engine, fake_ha, _night(23, 30))
    scene = engine.store.get("scene", "c_night")
    engine.store.put("scene", "c_night", {**scene, "ha_scenes": [{"entity_id": SUNNY, "led_entity": LED}]})
    if marked == "before the cut":
        await _guest(fake_ha, DOOR, 100)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels={**FULL, LED: None})
    await _nights_tick(again, _night(0, 10))
    _lose(again, fake_ha)
    await _nights_tick(again, _night(0, 11))
    state, attrs = _put(fake_ha, DOOR, 25)
    fake_ha.set(DOOR, state, **attrs)
    fake_ha.set(LED, "off")
    _connect(again, fake_ha)
    for minute in (12, 13):
        await _nights_tick(again, _night(0, minute))
    assert _logged(again, "Back after") == ["Back after 20 minutes: 'Late' · On", TOO]
    assert _shows(fake_ha) == {**NIGHT, DOOR: 25} and set(again.lamps.left) == {DOOR}


@pytest.mark.parametrize("cut_again", [False, True], ids=["a restart", "a second cut"])
async def test_a_guests_change_before_a_restart_while_the_look_waits(engine, fake_ha, store, tmp_path, cut_again):
    """Seen at the start and set by a guest while the look waits; then Cadence is restarted, still in that wait: the light is the
    guest's. Had the power gone a second time instead, for twenty minutes, it would be forgotten with the rest."""
    again = await _waiting_for_keypads(engine, fake_ha, store, tmp_path)
    await _guest(fake_ha, DOOR, 25)
    await _nights_tick(again, _night(0, 11))
    assert store.get("runtime", "state")["lamps"]["theirs"] == [DOOR]
    await again.stop()
    fake_ha._listeners.clear()
    fake_ha._conn.clear()
    fake_ha.set(LED, "off")
    back = _night(0, 31) if cut_again else _night(0, 12)
    again = await _start(fake_ha, store, tmp_path, back)
    await _nights_tick(again, back)
    assert len(_logged(again, "set right too")) == 1
    assert _shows(fake_ha) == (NIGHT if cut_again else {**NIGHT, DOOR: 25}) and set(again.lamps.left) == (set() if cut_again else {DOOR})


async def test_a_change_from_before_the_cut_is_forgotten_whatever_follows(engine, fake_ha, store, tmp_path):
    """A guest's change at eleven, saved as theirs, and an update at a quarter past, which keeps it theirs. Then the power goes, and
    after it Cadence starts twice before Home Assistant answers."""
    await _cabins(engine, fake_ha)
    await _guest(fake_ha, SWITCH, 0)
    await _nights_tick(engine, _night(22, 50))
    engine = await _restart(engine, fake_ha, store, tmp_path, _night(22, 51))
    await _nights_tick(engine, _night(22, 51))
    assert store.get("runtime", "state")["lamps"]["theirs"] == [SWITCH] and engine.lamps._unsure == set()
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(22, 55))
    _lose(again, fake_ha)
    fake_ha._conn.clear()
    for minute in (15, 17):
        await _nights_tick(again, _night(23, minute))
    assert store.get("runtime", "alive")["cut"] is True
    await again.stop()
    fake_ha._listeners.clear()
    again = await _start(fake_ha, store, tmp_path, _night(23, 18))
    await _nights_tick(again, _night(23, 18))
    assert _shows(fake_ha) == EVENING and again.lamps.left == {} and len(_logged(again, "set right too")) == 1
    assert set(_stamp(again)) == {"at"}


async def test_whose_a_mark_is_is_stored_with_the_switch_on_only(engine, fake_ha, store):
    await _cabins(engine, fake_ha, too=False)
    await _guest(fake_ha, SWITCH, 0)
    assert set(store.get("runtime", "state")["lamps"]) == {"targets", "by_hand", "fade", "left", "night"}
    _left_too(engine)
    await _guest(fake_ha, DOOR, 100)
    assert store.get("runtime", "state")["lamps"]["theirs"] == sorted(DOORS)
    for bad in (7, DOOR, {"a": 1}, [None, PATH]):
        engine.lamps.load({**store.get("runtime", "state")["lamps"], "theirs": bad})
        assert set(engine.lamps.left) == engine.lamps._unsure == set(DOORS), bad


async def test_a_change_before_the_first_tick_is_a_guests(engine, fake_ha, store, tmp_path):
    await _cabins(engine, fake_ha, _night(23, 30))
    await _guest(fake_ha, SWITCH, 100)  # (and one left from before the cut, that a guest changes again)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels={PATH: 100})
    assert set(again.lamps.left) == {SWITCH}
    await _guest(fake_ha, DOOR, 25)
    await _guest(fake_ha, SWITCH, 0)
    await _guest(fake_ha, SWITCH, 100)
    await _nights_tick(again, _night(0, 10))
    assert _shows(fake_ha) == {**NIGHT, DOOR: 25, SWITCH: 100} and set(again.lamps.left) == set(DOORS)


async def test_a_hold_begun_while_the_look_waits_leaves_the_marks(engine, fake_ha, store, tmp_path):
    again = await _waiting_for_keypads(engine, fake_ha, store, tmp_path)
    again.hold.begin("Held from the app")
    fake_ha.set(LED, "off")
    await _nights_tick(again, _night(0, 12))
    again.hold.release("released by the test")
    await _nights_tick(again, _night(1))
    assert set(again.lamps.left) == {DOOR} and _shows(fake_ha, DOOR) == {DOOR: 100} and not _logged(again, "Back after")


async def test_a_chapter_that_changes_while_the_look_waits_and_the_connection_is_lost(engine, fake_ha, store, tmp_path):
    """Home Assistant restarts once more while the look waits, and Small hours begins meanwhile."""
    await _cabins(engine, fake_ha, _night(23, 30))
    scene = engine.store.get("scene", "c_night")
    engine.store.put("scene", "c_night", {**scene, "ha_scenes": [{"entity_id": SUNNY, "led_entity": LED}]})
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(0, 38), levels={**FULL, LED: None})
    await _nights_tick(again, _night(0, 58))
    _lose(again, fake_ha)
    for minute in (0, 1):
        await _nights_tick(again, _night(1, minute))
    _connect(again, fake_ha)
    await _nights_tick(again, _night(1, 2))
    assert len(_logged(again, "Entering 'Small'")) == 1 and _logged(again, "Back after") == [TOO]
    assert _shows(fake_ha) == NIGHT and again.lamps.left == {}


async def test_a_restart_while_the_look_waits_sets_them_right_then(engine, fake_ha, store, tmp_path):
    again = await _waiting_for_keypads(engine, fake_ha, store, tmp_path)
    await again.stop()
    fake_ha._listeners.clear()
    fake_ha._conn.clear()
    fake_ha.set(LED, "off")
    again = await _start(fake_ha, store, tmp_path, _night(0, 12))
    await _nights_tick(again, _night(0, 12))
    assert _shows(fake_ha) == {**NIGHT, SWITCH: 0} and again.lamps.left == {}
    assert _logged(again, "set right too") == ["Back after 22 minutes: the lights left alone are set right too"]


async def test_a_restart_after_the_connection_was_lost_while_the_look_waits(engine, fake_ha, store, tmp_path):
    """Home Assistant restarts while the look waits, and Cadence with it, minutes later: still the one power cut."""
    again = await _waiting_for_keypads(engine, fake_ha, store, tmp_path)
    _lose(again, fake_ha)
    for minute in (11, 13, 15):
        await _nights_tick(again, _night(0, minute))
    await again.stop()
    fake_ha._listeners.clear()
    fake_ha._conn.clear()
    fake_ha.set(LED, "off")
    again = await _start(fake_ha, store, tmp_path, _night(0, 16))
    await _nights_tick(again, _night(0, 16))
    assert _shows(fake_ha) == NIGHT and again.lamps.left == {} and len(_logged(again, "set right too")) == 1


async def test_a_short_stop_after_a_long_loss_while_the_look_waits(engine, fake_ha, store, tmp_path):
    """Home Assistant was away for five minutes, Cadence running, and the look waits for its keypads for four when Cadence is
    restarted for one; the minutes are three."""
    await _cabins(engine, fake_ha)
    scene = engine.store.get("scene", "c_evening")
    engine.store.put("scene", "c_evening", {**scene, "ha_scenes": [{"entity_id": SUNNY, "led_entity": LED}]})
    _resend(engine, 3)
    await _guest(fake_ha, SWITCH, 0)
    fake_ha.set(LED, "unavailable")
    _lose(engine, fake_ha)
    for minutes in (1, 3, 5):
        await _nights_tick(engine, SIX_PM + timedelta(minutes=minutes))
    _connect(engine, fake_ha)
    for minutes in (5, 7, 9):
        await _nights_tick(engine, SIX_PM + timedelta(minutes=minutes))
    assert not _logged(engine, "Back after")
    again = await _restart(engine, fake_ha, store, tmp_path, SIX_PM + timedelta(minutes=10))
    fake_ha.set(LED, "off")
    await _nights_tick(again, SIX_PM + timedelta(minutes=10))
    assert _logged(again, "Back after") == ["Back after 10 minutes: 'Dusk' · On"] and set(again.lamps.left) == {SWITCH}


async def test_with_the_switch_off_no_time_is_kept_while_home_assistant_is_away(engine, fake_ha):
    await _cabins(engine, fake_ha, too=False)
    _lose(engine, fake_ha)
    for minutes in (1, 5):
        await _nights_tick(engine, SIX_PM + timedelta(minutes=minutes))
    assert _stamp(engine) == {"at": SIX_PM.astimezone(UTC).isoformat()}
    _left_too(engine)
    await _nights_tick(engine, SIX_PM + timedelta(minutes=6))
    assert _stamped(engine) == SIX_PM and datetime.fromisoformat(_stamp(engine)["up"]) == SIX_PM + timedelta(minutes=6)


async def test_the_setting_switched_off_while_the_look_waits(engine, fake_ha, store, tmp_path):
    again = await _waiting_for_keypads(engine, fake_ha, store, tmp_path)
    _left_too(again, False)
    fake_ha.set(LED, "off")
    await _nights_tick(again, _night(0, 12))
    assert _logged(again, "Back after") == ["Back after 20 minutes: 'Late' · On"] and set(again.lamps.left) == {DOOR}


# ---- the clock put forward
async def test_the_clock_put_right_sets_them_right_too(engine, fake_ha, store, tmp_path):
    """The host's clock starts at the minute the power went: the first tick sees no outage, and the door lights found on are
    left alone. Three minutes later the clock is right. What a guest set meanwhile stays; what came back meanwhile is set
    right with the rest."""
    await _cabins(engine, fake_ha, _night(23, 30))
    back = _night(0, 10)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), back=back - CUT, levels={**FULL, SWITCH: None})
    again.monotonic, again.outage._began = (lambda: back.timestamp()), back.timestamp()  # type: ignore[method-assign]
    for minutes in (0, 1):
        await _behind(again, back + timedelta(minutes=minutes), CUT)
    await _guest(fake_ha, SWITCH, 100)
    assert set(again.lamps.left) == set(DOORS) and not _logged(again, "Back after")
    await _behind(again, back + timedelta(minutes=2), CUT)
    await _behind(again, back + timedelta(minutes=3), timedelta(0))
    await again.lamps.settle()
    assert _logged(again, "Back after") == ["Back after 20 minutes: 'Late' · On", TOO]
    assert _shows(fake_ha) == NIGHT and again.lamps.left == {}


@pytest.mark.parametrize("touched", [False, True], ids=["found at the start", "a guest's before too"])
async def test_a_guests_change_before_the_clock_is_right_stays(engine, fake_ha, store, tmp_path, touched):
    await _cabins(engine, fake_ha, _night(23, 30))
    if touched:
        await _guest(fake_ha, DOOR, 60)  # (saved as a guest's)
    back = _night(0, 10)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), back=back - CUT, levels=FULL)
    again.monotonic, again.outage._began = (lambda: back.timestamp()), back.timestamp()  # type: ignore[method-assign]
    await _behind(again, back, CUT)
    await _guest(fake_ha, DOOR, 25)
    await _behind(again, back + timedelta(minutes=3), timedelta(0))
    await again.lamps.settle()
    assert _shows(fake_ha) == {**NIGHT, DOOR: 25} and set(again.lamps.left) == {DOOR}


async def _host_restarted(engine, fake_ha, store, tmp_path) -> tuple[Engine, datetime]:
    """The machine is restarted at eight, five minutes in all, with the lights on power and a guest's change among them. Its
    clock starts five minutes behind, and Home Assistant answers seven minutes after Cadence."""
    await _cabins(engine, fake_ha)
    await _guest(fake_ha, SWITCH, 0)
    await _nights_tick(engine, _night(20))
    await _stop(engine, fake_ha)
    start, behind = _night(20, 5), timedelta(minutes=5)
    again = await _started(fake_ha, store, tmp_path, start - behind)
    again.outage._began = start.timestamp()
    for minutes in (0, 3, 7):
        await _behind(again, start + timedelta(minutes=minutes), behind)
    _connect(again, fake_ha)
    return again, start


async def test_a_clock_put_right_makes_no_power_cut_of_a_slow_start(engine, fake_ha, store, tmp_path):
    """Twelve minutes away by the right clock, five of them stopped."""
    again, start = await _host_restarted(engine, fake_ha, store, tmp_path)
    await _behind(again, start + timedelta(minutes=7), timedelta(minutes=5))
    assert not _logged(again, "Back after")
    for minutes in (8, 9):
        await _behind(again, start + timedelta(minutes=minutes), timedelta(0))
    assert _logged(again, "Back after") == ["Back after 12 minutes: 'Dusk' · On"]
    assert set(again.lamps.left) == {SWITCH} and _shows(fake_ha) == {**EVENING, SWITCH: 0}


async def test_nor_does_a_look_applied_by_hand_before_the_first_tick(engine, fake_ha, store, tmp_path):
    again, start = await _host_restarted(engine, fake_ha, store, tmp_path)
    again.monotonic = lambda: (start + timedelta(minutes=8)).timestamp()  # type: ignore[method-assign]
    _freeze(again, start + timedelta(minutes=8))
    assert await again.by_request.look(None, None)
    await again.lamps.settle()
    assert set(again.lamps.left) == {SWITCH} and _shows(fake_ha) == {**EVENING, SWITCH: 0} and not _logged(again, "set right too")


# ---- the rest of that outage's recovery
async def _right_at_ten_past(engine, fake_ha, store, tmp_path, **levels) -> Engine:
    """Back at 00:10 with the door switch still out of reach, and the look sent."""
    await _cabins(engine, fake_ha, _night(23, 30))
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels={**FULL, SWITCH: None})
    await _nights_tick(again, _night(0, 10))
    assert _shows(fake_ha, DOOR) == {DOOR: 0} and _logged(again, "set right too")
    fake_ha.calls.clear()
    return again


async def test_a_door_light_that_comes_back_hours_later_the_same_night(engine, fake_ha, store, tmp_path):
    """After another chapter of the night has begun: still the same outage's. Only its first sight is; the next time it comes
    back otherwise than it was, somebody changed it."""
    again = await _right_at_ten_past(engine, fake_ha, store, tmp_path)
    await _nights_tick(again, _night(2))
    await _guest(fake_ha, SWITCH, 100)
    await again.lamps.settle()
    assert _shows(fake_ha, SWITCH) == {SWITCH: 0} and again.lamps.left == {}
    await fake_ha.fire(SWITCH, "unavailable")
    await _guest(fake_ha, SWITCH, 100)
    await again.lamps.settle()
    assert _shows(fake_ha, SWITCH) == {SWITCH: 100} and set(again.lamps.left) == {SWITCH}


async def test_the_recovery_ends_with_the_night(engine, fake_ha, store, tmp_path):
    """A door light out of reach since the cut, first seen on the next evening: as before, a light found changed."""
    again = await _right_at_ten_past(engine, fake_ha, store, tmp_path)
    for hour, minute in ((1, 0), (7, 0)):
        await _nights_tick(again, _night(hour, minute))
    await _guest(fake_ha, SWITCH, 100)
    await again.lamps.settle()
    assert _shows(fake_ha, SWITCH) == {SWITCH: 100} and set(again.lamps.left) == {SWITCH}


async def test_the_recovery_ends_when_the_default_takes_over(engine, fake_ha, store, tmp_path):
    """The night ends then for lights left alone, so it does for this."""
    again = await _right_at_ten_past(engine, fake_ha, store, tmp_path)
    again.lamps.end_night()  # (what the tick calls as the default takes over: `test_default_chapter.py`)
    await _guest(fake_ha, SWITCH, 100)
    await again.lamps.settle()
    assert _shows(fake_ha, SWITCH) == {SWITCH: 100} and set(again.lamps.left) == {SWITCH}


@pytest.mark.parametrize("found", [100, 0])
async def test_a_door_light_first_found_at_a_later_connection(engine, fake_ha, store, tmp_path, found):
    """Home Assistant restarts once more after the look was sent, and the door switch is there when it is back."""
    again = await _right_at_ten_past(engine, fake_ha, store, tmp_path)
    _lose(again, fake_ha)
    await _nights_tick(again, _night(0, 12))
    fake_ha.set(SWITCH, "on" if found else "off", friendly_name=SWITCH)
    _connect(again, fake_ha)
    await _nights_tick(again, _night(0, 14))
    assert _shows(fake_ha, SWITCH) == {SWITCH: 0} and again.lamps.left == {}
    await _guest(fake_ha, SWITCH, 100)
    assert set(again.lamps.left) == {SWITCH}


@pytest.mark.parametrize("by", ["the tick", "a look"])
async def test_a_door_light_back_while_cadence_does_not_run_the_look(engine, fake_ha, store, tmp_path, by):
    """Cadence is off when it is seen again: nothing is sent, and it is nobody's. It gets its level when Cadence is on."""
    again = await _right_at_ten_past(engine, fake_ha, store, tmp_path)
    await again.switch.off()
    await _nights_tick(again, _night(0, 12))
    await _guest(fake_ha, SWITCH, 100)
    await _nights_tick(again, _night(0, 13))
    assert _sent_to(fake_ha, *DOORS) == [] and again.lamps.left == {}
    if by == "a look":
        again.lamps.apply(dict(again.lamps.targets))  # one that goes out first takes it, and it is not sent to twice
        await again.lamps.settle()
    await again.switch.on()
    await _nights_tick(again, _night(0, 14))
    # (once; and where a look has gone out already, by the look that switching Cadence on brings)
    assert _shows(fake_ha, SWITCH) == {SWITCH: 0} and len(_sent_to(fake_ha, SWITCH)) == (2 if by == "a look" else 1)


async def test_a_door_light_back_and_changed_while_cadence_does_not_run_the_look(engine, fake_ha, store, tmp_path):
    again = await _right_at_ten_past(engine, fake_ha, store, tmp_path)
    await again.switch.off()
    await _nights_tick(again, _night(0, 12))
    await _guest(fake_ha, SWITCH, 0)
    await _guest(fake_ha, SWITCH, 100)  # seen off first: now it is somebody's
    await again.switch.on()
    await _nights_tick(again, _night(0, 14))
    assert _shows(fake_ha, SWITCH) == {SWITCH: 100} and set(again.lamps.left) == {SWITCH} and not _sent_to(fake_ha, SWITCH)


async def test_a_door_light_the_look_does_not_name(engine, fake_ha, store, tmp_path):
    """It has no level to be sent. A guest's mark from before the cut is forgotten all the same, and its first sight marks
    nothing."""
    await _cabins(engine, fake_ha, _night(23, 30))
    levels = {DOOR: LampLevel(brightness=0), PATH: LampLevel(brightness=40)}
    lamp_editing.save_lamp_scene(engine, LampScene(id="night", name="night", tone=LampColour(kelvin=2700), levels=levels))
    assert await engine.by_request.look(None, None)
    await engine.lamps.settle()
    await _guest(fake_ha, SWITCH, 100)
    assert engine.lamps.left == {SWITCH: None}
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels={SWITCH: None})
    await _nights_tick(again, _night(0, 10))
    await _guest(fake_ha, SWITCH, 100)
    assert again.lamps.left == {} and _sent_to(fake_ha, SWITCH) == []
    await _guest(fake_ha, SWITCH, 0)
    assert again.lamps.left == {SWITCH: None}


@pytest.mark.parametrize("found", [100, 0, 40])
async def test_door_lights_in_a_slow_fade(engine, fake_ha, store, tmp_path, found):
    """Cut from 17:20 to 17:40, over the start of Dusk, which fades in over twenty minutes from then. The door light seen at the
    start fades from where it is; one that comes back five minutes later joins on its way."""
    await _cabins(engine, fake_ha, SIX_PM.replace(hour=7), fade=20)
    start = SIX_PM.replace(hour=17, minute=40)
    lamp_editing.save_lamp_group(engine, LampGroup(id="doors", name="Doors", entities=[*DOORS, "light.cabin_side"], leave_alone=True))
    fake_ha.lamp("light.cabin_side")
    scene = engine.lamp_scenes()["evening"]
    lamp_editing.save_lamp_scene(engine, scene.model_copy(update={"levels": {**scene.levels, "light.cabin_side": LampLevel(brightness=40)}}))
    levels = {DOOR: found, "light.cabin_side": None}
    again = await _power_cut(engine, fake_ha, store, tmp_path, start - CUT, levels=levels)
    await _nights_tick(again, start)
    assert again.lamps.fading and again.lamps.left == {} and _logged(again, "Back after") == [TOO]
    _freeze(again, start + timedelta(minutes=5))
    await _guest(fake_ha, "light.cabin_side", 100)
    await again.lamps.settle()
    assert _shows(fake_ha, "light.cabin_side") == {"light.cabin_side": 10} and again.lamps.left == {}
    await _nights_tick(again, start + timedelta(minutes=20))
    assert not again.lamps.fading and _shows(fake_ha, DOOR, "light.cabin_side", PATH) == {DOOR: 40, "light.cabin_side": 40, PATH: 40}


async def test_a_chapter_that_puts_its_lights_back_does_it_too(engine, fake_ha, store, tmp_path):
    await _cabins(engine, fake_ha, _night(23, 30), on_hand_change="put_back", leave_on=True)
    again = await _power_cut(engine, fake_ha, store, tmp_path, _night(23, 50), levels=FULL)
    await _nights_tick(again, _night(0, 10))
    assert _shows(fake_ha) == NIGHT and again.lamps.left == {}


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


async def test_each_storyline_sets_its_own_lights_right(store, fake_ha, tmp_path):
    """The first storyline does not, "Exterior" does; both have a door light somebody switched on, and both send their look."""
    doors = {"main": "light.hall_door", "exterior": "light.x_door"}

    def lamps(site) -> None:
        for sid in doors:
            eng = site.engine(sid)
            eng.lamps.clock = lambda eng=eng: eng.now().timestamp()
            _resend(eng)
            _left_too(eng, sid == "exterior")

    site = await _two(store, fake_ha, tmp_path)
    for sid, door in doors.items():
        eng, scene = site.engine(sid), "day_sunny" if sid == "main" else "x_night"
        fake_ha.lamp(door)
        lamp_editing.save_lamp_group(eng, LampGroup(id=f"{sid}_doors", name="Doors", entities=[door], leave_alone=True))
        lamp_editing.save_lamp_scene(eng, LampScene(id=f"{sid}_out", name="Out", levels={door: LampLevel(brightness=0)}))
        _give(eng, scene, f"{sid}_out")
    lamps(site)
    await _pass(site, NINE)
    for eng, door in zip(site.engines.values(), doors.values(), strict=True):
        await eng.lamps.settle()
        await fake_ha.fire(door, "on", **fake_ha.lamps[door], brightness=255)
        assert set(eng.lamps.left) == {door}
    await site.stop()
    fake_ha.calls.clear()
    fake_ha._conn.clear()
    fake_ha._listeners.clear()
    site = await _two(store, fake_ha, tmp_path)
    lamps(site)
    await _pass(site, NINE + HOUR)
    for eng in site.engines.values():
        await eng.lamps.settle()
    assert {door: fake_ha.state(door) for door in doors.values()} == {"light.hall_door": "on", "light.x_door": "off"}
    assert set(site.main.lamps.left) == {"light.hall_door"} and site.engine("exterior").lamps.left == {}
    said = [(e.get("storyline"), e["message"]) for e in store.recent_log() if "left alone are" in e["message"]]
    assert said == [("exterior", "Back after 60 minutes: the lights left alone are set right too")]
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
