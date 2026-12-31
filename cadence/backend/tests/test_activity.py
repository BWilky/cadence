"""The day journal in the engine: what happened today, as typed events each stamped with the band that holds from then on."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cadence.config import Options
from cadence.engine.engine import KIND_PLAN, KIND_TEMPLATE, Engine
from cadence.engine.reporting.publish import STATUS_ENTITY
from cadence.models import Chapter, ChapterStart, DayPlan, Template, Variant, VariantCondition
from cadence.seed import load_seed
from cadence.services import commands
from cadence.store import KIND_RUNTIME

from .test_away import NINE as AWAY_NINE
from .test_away import SENSOR as AWAY_SENSOR
from .test_away import _client, _fade, _sent
from .test_away import _setup as away_setup
from .test_engine import _configure, _freeze, _hold_template, _rules_setup
from .test_presence import OFF_LED, SENSOR, _setup
from .test_publish import _give_music, _last, _settle, _timeline
from .test_publish import _settle as _let_music_run
from .test_template_command import _running, _templates

TZ = ZoneInfo("America/Vancouver")


def kinds(engine):
    return [(e["type"], e["band"]) for e in engine.last_status.events]


async def test_first_tick_records_a_state_event(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    assert kinds(engine) == [("state", "lit")]
    await engine.tick()
    assert kinds(engine) == [("state", "lit")]


async def test_chapter_change_is_an_event_with_its_name_and_colour(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    nxt = engine.last_status.next_chapter
    _freeze(engine, datetime.fromisoformat(nxt["at"]) + timedelta(seconds=5))
    await engine.tick()
    e = next(e for e in engine.last_status.events if e["type"] == "chapter")
    assert (e["id"], e["name"], e["band"]) == (nxt["id"], nxt["name"], "lit") and e["color"]


async def test_restart_keeps_the_day_and_marks_it_once(engine, fake_ha, store, tmp_path):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    again = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)
    again.on_connection(True)
    _freeze(again, datetime(2026, 9, 22, 9, 5, tzinfo=TZ))
    await again.tick()
    await again.tick()
    assert [e["type"] for e in again.last_status.events] == ["state", "state"]


async def test_midnight_empties_the_journal_and_carries_a_hold(engine, fake_ha):
    _configure(engine, fake_ha)
    # Without the 00:00 chapter, yesterday's last chapter runs on past midnight: no chapter change releases the hold.
    t = Template(**engine.store.get(KIND_TEMPLATE, "standard_day"))
    t.chapters = [c for c in t.chapters if c.id != "nightlight_early"]
    engine.store.put(KIND_TEMPLATE, "standard_day", t.model_dump())
    _freeze(engine, datetime(2026, 9, 22, 23, 50, tzinfo=TZ))
    await engine.tick()
    assert [e["t"][:10] for e in engine.last_status.events] == ["2026-09-22"]
    engine.hold.begin("switch.led_evening turned off by hand")
    _freeze(engine, datetime(2026, 9, 23, 0, 0, 30, tzinfo=TZ))
    await engine.tick()
    assert engine.hold.active
    ev = engine.last_status.events
    assert ev
    assert all(e["t"].startswith("2026-09-23") for e in ev)
    assert ev[0]["band"] == "hold"


async def test_arrival_quiet_fade_and_empty_are_four_events(engine, fake_ha):
    seven = datetime(2026, 9, 22, 7, 0, tzinfo=TZ)  # the 15 min timeout band; the fade-off takes 10 min
    _setup(engine, fake_ha, seven)
    await engine.tick()
    assert engine.only_occupied.record.state == "empty"
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    assert kinds(engine)[-1] == ("lights_on", "lit")
    on = [e for e in engine.last_status.events if e["type"] == "lights_on"]
    assert len(on) == 1 and on[0]["cause"]
    engine.exec.forget_lutron_fades()  # the look's own fade has long landed
    await fake_ha.fire(SENSOR, "off")
    _freeze(engine, seven + timedelta(minutes=16))
    await engine.tick()
    assert kinds(engine)[-1] == ("fading_off", "fading")
    e = engine.last_status.events[-1]
    assert (e["quiet"], e["fade"]) == (15, 10) and type(e["quiet"]) is int and type(e["fade"]) is int
    _freeze(engine, seven + timedelta(minutes=27))
    await engine.tick()
    assert kinds(engine)[-1] == ("empty", "empty")
    assert [k for k, _ in kinds(engine)].count("lights_on") == 1


async def test_hand_change_holds_and_resume_releases(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    await fake_ha.fire("switch.led_day_sunny", "on")  # the look's own LED lights as expected
    for k in list(engine.look_watch.expected_leds):
        engine.look_watch.expected_leds[k] = (engine.look_watch.expected_leds[k][0], time.time() - 1)
    await fake_ha.fire("switch.led_day_sunny", "off")  # someone turns the look off at a keypad
    await engine.tick()
    assert kinds(engine)[-1] == ("hold", "hold")
    e = engine.last_status.events[-1]
    assert e["reason"] == "The lights of Daytime — Sunny were changed by hand" and e["until"] == engine.last_status.next_chapter["at"]
    assert await commands.handle(engine, {"command": "resume"})
    await engine.tick()
    assert kinds(engine)[-1] == ("hold_released", "lit")
    assert engine.last_status.events[-1]["why"] == "resume"


async def _flap_then_steady(engine, fake_ha, sensor: str, which: str, steady: str) -> None:
    """The sensor drops and comes back five times, ticks 5 s apart: one `down`, nothing back until it has held for a minute."""
    start = engine.now()
    for i in range(10):
        fake_ha.set(sensor, "unavailable" if i % 2 == 0 else steady)
        _freeze(engine, start + timedelta(seconds=5 * (i + 1)))
        await engine.tick()

    def downs():
        return [e["down"] for e in engine.last_status.events if e["type"] == "sensor" and e["which"] == which]

    assert downs() == [True]
    _freeze(engine, start + timedelta(seconds=50 + 61))
    await engine.tick()
    assert downs() == [True, False]


async def test_flapping_sensor_is_one_down_then_one_back_when_steady(engine, fake_ha):
    _setup(engine, fake_ha, led="off", sensor="on")
    await engine.tick()
    await _flap_then_steady(engine, fake_ha, SENSOR, "presence", "on")


async def test_flapping_away_sensor_is_one_down_then_one_back_when_steady(engine, fake_ha):
    away_setup(engine, fake_ha)
    await engine.tick()
    assert engine.away_mode.record is not None
    await _flap_then_steady(engine, fake_ha, AWAY_SENSOR, "away", "off")


# ----------------------------------------------------------------------------- transitions, variants, manual apply
LIGHTS = ["light.bar", "light.lounge"]
EIGHT = datetime(2026, 9, 22, 8, 0, tzinfo=TZ)
LOBBY_DAY = datetime(2026, 9, 22, 8, 30, tzinfo=TZ)  # the second chapter's start


def _fade_day(engine, fake_ha, lux: str = "500"):
    """Early (00:00, no fade), Lobby Day (08:30, a 20 min fade, sunny or cloudy), Evening (18:30). Every look but
    Early's is a Lutron keypad scene, so the Lutron Scene Fade integration fades it."""
    _configure(engine, fake_ha)
    t = Template(
        id="standard_day",
        name="Fade day",
        chapters=[
            Chapter(
                id="early",
                name="Early",
                start=ChapterStart(kind="clock", time="00:00"),
                variants=[Variant(key="q", label="Quiet", scene_ids=["nightlight_quiet"])],
            ),
            Chapter(
                id="lobby_day",
                name="Lobby Day",
                start=ChapterStart(kind="clock", time="08:30"),
                fade_minutes=20,
                variants=[
                    Variant(key="sunny", label="Sunny", when=VariantCondition(sky=["sunny"]), scene_ids=["day_sunny"]),
                    Variant(key="cloudy", label="Cloudy", scene_ids=["day_cloudy"]),
                ],
            ),
            Chapter(
                id="evening",
                name="Evening",
                start=ChapterStart(kind="clock", time="18:30"),
                fade_minutes=20,
                variants=[Variant(key="dark", label="Dark", scene_ids=["evening_dark"])],
            ),
        ],
    )
    engine.store.put(KIND_TEMPLATE, "standard_day", t.model_dump())
    s = engine.settings()
    s.lutron_fade = True
    s.sky.smooth_minutes = 0
    s.sky.min_stay_minutes = 0
    engine.save_settings(s)
    fake_ha.set("sensor.lux", lux, device_class="illuminance")
    fake_ha.lutron_scenes = {"scene.day_sunny": LIGHTS, "scene.day_cloudy": LIGHTS, "scene.evening": LIGHTS}


async def _into_lobby_day(engine, fake_ha, lux: str = "500"):
    """Early runs at 08:00; Lobby Day starts at 08:30 and the tick 5 s later fades into it."""
    _fade_day(engine, fake_ha, lux)
    _freeze(engine, EIGHT)
    await engine.tick()
    assert engine.last_status.transition is None  # Early has no fade
    _freeze(engine, LOBBY_DAY + timedelta(seconds=5))
    await engine.tick()


async def test_entering_a_chapter_with_a_fade_sets_a_transition(engine, fake_ha):
    await _into_lobby_day(engine, fake_ha)
    tr = engine.last_status.transition
    assert tr is not None
    assert (tr["what"], tr["label"]) == ("chapter", "Lobby Day")
    since, until = datetime.fromisoformat(tr["since"]), datetime.fromisoformat(tr["until"])
    assert until - since == timedelta(minutes=20)
    assert tr["since"] == (LOBBY_DAY + timedelta(seconds=5)).isoformat(timespec="seconds")
    assert not any(e["type"] == "fade" for e in engine.last_status.events)
    assert engine.store.get(KIND_RUNTIME, "state")["transition"] == tr  # saved with the runtime state


@pytest.mark.parametrize("why", ["dry run", "no Lutron Scene Fade", "Lutron fade setting off"])
async def test_no_transition_when_nothing_fades_slowly(engine, fake_ha, why):
    _fade_day(engine, fake_ha)
    s = engine.settings()
    s.dry_run = why == "dry run"
    s.lutron_fade = why != "Lutron fade setting off"
    engine.save_settings(s)
    if why == "no Lutron Scene Fade":
        fake_ha.lutron_scenes = {}  # every scene fires at once
    _freeze(engine, LOBBY_DAY + timedelta(seconds=5))
    await engine.tick()
    assert engine.last_status.chapter["name"] == "Lobby Day"
    assert engine.last_status.transition is None


@pytest.mark.parametrize("ending", ["its end passes", "a hold starts"])
async def test_transition_clears_when_it_ends_and_when_a_hold_starts(engine, fake_ha, ending):
    await _into_lobby_day(engine, fake_ha)
    assert engine.last_status.transition is not None
    if ending == "its end passes":
        _freeze(engine, LOBBY_DAY + timedelta(minutes=21))
    else:
        _freeze(engine, LOBBY_DAY + timedelta(minutes=5))  # mid-fade
        engine.hold.begin("switch.led_day_sunny turned off by hand")
    await engine.tick()
    assert engine.last_status.transition is None
    assert engine.store.get(KIND_RUNTIME, "state")["transition"] is None


async def test_transition_clears_when_everything_is_switched_off_by_hand(engine, fake_ha):
    _setup(engine, fake_ha, led="off", sensor="on")  # someone is there at 09:00: the look fades in over 20 min
    nine = engine.now()
    await engine.tick()
    assert engine.last_status.transition["what"] == "chapter"
    _freeze(engine, nine + timedelta(minutes=1))
    await engine.tick()  # the lights are on
    # Mid-fade, everything on the off button is switched off and nobody is on the sensors. Set, not fired: the
    # tick finds the LED lit without the state event (a fired one would also start a hold, which clears it too).
    fake_ha.set(SENSOR, "off")
    fake_ha.set(OFF_LED, "on")
    _freeze(engine, nine + timedelta(minutes=2))
    await engine.tick()
    assert kinds(engine)[-1] == ("empty", "empty") and engine.last_status.events[-1]["by_hand"] is True
    assert engine.last_status.transition is None
    assert engine.store.get(KIND_RUNTIME, "state")["transition"] is None


@pytest.mark.parametrize("up", [True, False])
async def test_transition_clears_when_home_assistant_reconnects(engine, fake_ha, up):
    await _into_lobby_day(engine, fake_ha)
    assert engine.last_status.transition is not None
    engine.on_connection(up)  # Cadence forgets the fades it was tracking
    assert engine.look_on.transition is None
    assert engine.store.get(KIND_RUNTIME, "state")["transition"] is None
    if up:
        _freeze(engine, LOBBY_DAY + timedelta(minutes=5))  # mid-fade
        await engine.tick()
        assert engine.last_status.transition is None


async def test_pickup_is_not_a_transition(engine, fake_ha):
    # Someone is there at 09:00: the look fades in over 20 min. They leave; a 5 min quiet time runs out mid-fade.
    _setup(engine, fake_ha, led="off", sensor="on", timeouts=[{"start": "00:00", "minutes": 5}])
    nine = engine.now()
    await engine.tick()
    assert engine.last_status.transition["what"] == "chapter"
    await fake_ha.fire(SENSOR, "off")
    _freeze(engine, nine + timedelta(minutes=6))
    await engine.tick()
    assert kinds(engine)[-1] == ("fading_off", "fading")
    assert engine.last_status.transition is None  # the fade-off is not a transition, and it stops the one running
    _freeze(engine, nine + timedelta(minutes=17))
    await engine.tick()
    assert engine.only_occupied.record.state == "empty"
    await fake_ha.fire(SENSOR, "on")  # an arrival in the empty building
    await engine.tick()
    assert kinds(engine)[-1] == ("lights_on", "lit")
    assert engine.last_status.transition is None


async def test_variant_change_names_both_labels(engine, fake_ha):
    await _into_lobby_day(engine, fake_ha, lux="100")
    assert engine.last_status.variant["key"] == "cloudy"
    fake_ha.set("sensor.lux", "600", device_class="illuminance")
    _freeze(engine, LOBBY_DAY + timedelta(minutes=30))
    await engine.tick()
    assert engine.last_status.variant["key"] == "sunny"
    e = engine.last_status.events[-1]
    assert (e["type"], e["from"], e["to"]) == ("variant", "Cloudy", "Sunny")
    tr = engine.last_status.transition
    assert (tr["what"], tr["label"]) == ("variant", "Sunny")


async def test_manual_apply_is_an_applied_event(engine, fake_ha):
    await _into_lobby_day(engine, fake_ha)
    assert engine.last_status.transition is not None
    nxt = engine.last_status.next_chapter
    assert await commands.handle(engine, {"command": "apply", "chapter_id": nxt["id"]})
    assert engine.look_on.transition is None  # a look applied by hand comes up at once
    await engine.tick()  # settles the event (and, as before this change, brings the clock's chapter back)
    applied = [e for e in engine.last_status.events if e["type"] == "applied"]
    assert len(applied) == 1
    assert (applied[0]["name"], applied[0]["variant"]) == (nxt["name"], "Dark")


def _sensor_day(engine, fake_ha):
    """Nightlight from 00:00, then Coffee Bar when the Kitchen sensor turns on (06:00 at the earliest, 06:45 at the latest)."""
    _configure(engine, fake_ha)
    t = Template(
        id="standard_day",
        name="Sensor day",
        chapters=[
            Chapter(
                id="night",
                name="Nightlight",
                start=ChapterStart(kind="clock", time="00:00"),
                variants=[Variant(key="q", label="Quiet", scene_ids=["nightlight_quiet"])],
            ),
            Chapter(
                id="coffee",
                name="Coffee Bar",
                start=ChapterStart(kind="sensor", entity_id="binary_sensor.occ", to_state="on", earliest="06:00", latest="06:45"),
                variants=[Variant(key="l", label="Light", scene_ids=["day_sunny"])],
            ),
        ],
    )
    engine.store.put(KIND_TEMPLATE, "standard_day", t.model_dump())
    fake_ha.set("binary_sensor.occ", "off", _age_s=3600, friendly_name="Kitchen Occupancy")


async def test_conditional_chapter_says_what_started_it(engine, fake_ha):
    _sensor_day(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 6, 10, tzinfo=TZ))
    await engine.tick()
    fake_ha.set("binary_sensor.occ", "on", friendly_name="Kitchen Occupancy")
    _freeze(engine, datetime(2026, 9, 22, 6, 20, tzinfo=TZ))
    await engine.tick()
    e = next(e for e in engine.last_status.events if e["type"] == "chapter")
    assert (e["name"], e["by"]) == ("Coffee Bar", "Kitchen Occupancy")


async def test_conditional_chapter_at_its_hard_start_says_so(engine, fake_ha):
    _sensor_day(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 6, 10, tzinfo=TZ))
    await engine.tick()
    _freeze(engine, datetime(2026, 9, 22, 6, 50, tzinfo=TZ))  # the sensor never turned on
    await engine.tick()
    e = next(e for e in engine.last_status.events if e["type"] == "chapter")
    assert (e["name"], e["by"]) == ("Coffee Bar", "hard start")
    _freeze(engine, datetime(2026, 9, 22, 6, 51, tzinfo=TZ))
    await engine.tick()
    assert [e.get("by") for e in engine.last_status.events if e["type"] == "chapter"] == ["hard start"]


async def test_chapter_hold_release_is_an_event(engine, fake_ha):
    _configure(engine, fake_ha)
    _hold_template(engine)
    fake_ha.set("binary_sensor.lounge", "on")
    _freeze(engine, datetime(2026, 9, 22, 22, 30, tzinfo=TZ))
    await engine.tick()
    fake_ha.set("binary_sensor.lounge", "off")  # the lounge empties: Wind down may start
    _freeze(engine, datetime(2026, 9, 22, 22, 40, tzinfo=TZ))
    await engine.tick()
    await engine.tick()
    released = [e for e in engine.last_status.events if e["type"] == "chapter_hold_released"]
    assert [(e["name"], e["why"]) for e in released] == [("Late Night Crowd", "sensor_cleared")]


async def test_chapter_hold_reaching_its_hard_end_is_an_event(engine, fake_ha):
    _configure(engine, fake_ha)
    _hold_template(engine)
    fake_ha.set("binary_sensor.lounge", "on")
    fake_ha.set("sun.sun", "below_horizon", elevation=-30.0)
    _freeze(engine, datetime(2026, 9, 23, 0, 30, tzinfo=TZ))
    await engine.tick()
    _freeze(engine, datetime(2026, 9, 23, 1, 35, tzinfo=TZ))  # still occupied, past the 01:30 hard end
    await engine.tick()
    released = [e for e in engine.last_status.events if e["type"] == "chapter_hold_released"]
    assert [(e["name"], e["why"]) for e in released] == [("Late Night Crowd", "hard_end")]


# ----------------------------------------------------------------------------- template, music and Away
def _of(engine, type: str) -> list[dict]:
    return [e for e in engine.last_status.events if e["type"] == type]


async def test_template_command_is_one_template_event(engine, fake_ha):
    await _running(engine, fake_ha)  # Standard day at nine; "Occupied Day" is the other template
    assert await commands.handle(engine, {"command": "template", "template_id": "occupied", "when": "now"})
    await engine.tick()
    await engine.tick()
    [e] = _of(engine, "template")
    assert (e["name"], e["when"]) == ("Occupied Day", "now")


async def test_planner_template_change_is_caught(engine, fake_ha):
    await _running(engine, fake_ha)
    plan = DayPlan(date="2026-09-22", template_id="occupied")
    assert _client(engine).put("/api/plans/2026-09-22", json=plan.model_dump(mode="json")).status_code == 200
    await engine.tick()
    [e] = _of(engine, "template")
    assert e["name"] == "Occupied Day" and "when" not in e


async def test_an_event_just_after_midnight_does_not_make_the_new_days_template_a_change(engine, fake_ha):
    _templates(engine, fake_ha)  # Standard day by default; tomorrow is set to run "Occupied Day"
    engine.store.put(KIND_PLAN, "2026-09-23", DayPlan(date="2026-09-23", template_id="occupied").model_dump())
    _freeze(engine, datetime(2026, 9, 22, 23, 50, tzinfo=TZ))
    await engine.tick()
    _freeze(engine, datetime(2026, 9, 23, 0, 0, 10, tzinfo=TZ))
    engine.day_journal.event("music_failed", entity_id="media_player.lobby", error="no such device")  # outside a tick
    _freeze(engine, datetime(2026, 9, 23, 0, 0, 20, tzinfo=TZ))
    await engine.tick()
    assert engine.last_status.template_name == "Occupied Day"
    assert _of(engine, "template") == []


async def test_refused_music_is_one_event(engine, fake_ha):
    _configure(engine, fake_ha)
    _give_music(engine, "daytime_am", [{"kind": "play_playlist", "entity_id": "media_player.lobby", "media_content_id": "x", "label": "Morning Mix"}])
    fake_ha.failing[("media_player", "play_media")] = "no such device"
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))  # Daytime: entering it runs the chapter's music
    for _ in range(3):
        await engine.tick()
        await _let_music_run()
    [e] = _of(engine, "music_failed")
    assert (e["entity_id"], e["label"], e["error"]) == ("media_player.lobby", "Morning Mix", "no such device")
    # Tried again two minutes on (past the journal's own one-minute repeat rule), refused the same way: still one.
    tries = engine.chapter_music.tries
    _freeze(engine, datetime(2026, 9, 22, 9, 2, tzinfo=TZ))
    assert await commands.handle(engine, {"command": "apply", "chapter_id": "daytime_am"})
    await _let_music_run()
    await engine.tick()
    assert engine.chapter_music.tries > tries
    assert len(_of(engine, "music_failed")) == 1


async def test_away_day_bands(engine, fake_ha):
    away_setup(engine, fake_ha)  # Away runs today; nobody is in at nine
    await engine.tick()
    assert kinds(engine)[-1] == ("away", "away")
    assert engine.last_status.events[-1]["what"] == "started"
    await fake_ha.fire(AWAY_SENSOR, "on")
    await engine.tick()
    visit = _of(engine, "away")[-1]
    assert (visit["what"], visit["band"]) == ("visit", "lit") and visit["cause"]
    await fake_ha.fire(AWAY_SENSOR, "off")
    _freeze(engine, AWAY_NINE + timedelta(minutes=61))  # quiet past the 60 min band
    await engine.tick()
    back = _of(engine, "away")[-1]
    assert (back["what"], back["band"]) == ("returning", "fading")
    assert [e["what"] for e in _of(engine, "away")] == ["started", "visit", "returning"]
    assert _of(engine, "template") == []


async def test_ending_away_early_is_one_ended_event(engine, fake_ha):
    away_setup(engine, fake_ha)
    await engine.tick()
    assert await commands.handle(engine, {"command": "away", "action": "end"})
    await engine.tick()
    assert [(e["what"], e.get("cause")) for e in _of(engine, "away")] == [("started", None), ("ended", "ended early")]
    assert _of(engine, "template") == []


async def test_the_period_running_out_is_an_ended_event(engine, fake_ha):
    away_setup(engine, fake_ha, period=("2026-09-20", "2026-09-22"))
    await engine.tick()
    _freeze(engine, datetime(2026, 9, 23, 9, 0, tzinfo=TZ))
    await engine.tick()
    [e] = _of(engine, "away")  # yesterday's `started` went with yesterday's journal
    assert (e["what"], e["cause"]) == ("ended", "the period is over")
    assert _of(engine, "template") == []


async def test_tomorrow_lists_tomorrows_chapters(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    await _settle()
    t = _last(fake_ha, STATUS_ENTITY)[2]["tomorrow"]
    assert t["date"] == "2026-09-23" and t["template"] and t["away"] is False and t["pending"] is False
    assert t["chapters"] and set(t["chapters"][0]) == {"id", "name", "color", "kind", "nominal", "latest", "fade"}
    assert all(c["nominal"].startswith("2026-09-23") for c in t["chapters"])
    assert (t["template_id"], t["template_kind"]) == ("standard_day", "default")
    rows = {c["id"]: c for c in t["chapters"]}
    assert (rows["coffee"]["kind"], rows["coffee"]["nominal"], rows["coffee"]["latest"]) == ("clock", "2026-09-23T06:46:00-07:00", None)
    assert rows["coffee"]["name"] and rows["coffee"]["color"]
    assert isinstance(rows["coffee"]["fade"], int) and rows["coffee"]["fade"] == 20  # whole minutes as a whole number
    assert rows["nightlight_early"]["fade"] == 0.1
    assert (rows["nightlight_late"]["kind"], rows["nightlight_late"]["latest"]) == ("asleep", "2026-09-24T01:00:00-07:00")


async def test_tomorrow_leaves_out_disabled_chapters(engine, fake_ha):
    _configure(engine, fake_ha)
    raw = engine.store.get(KIND_TEMPLATE, "standard_day")
    raw["chapters"][0]["enabled"] = False
    engine.store.put(KIND_TEMPLATE, "standard_day", raw)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    ids = [c["id"] for c in engine.last_status.tomorrow["chapters"]]
    assert raw["chapters"][0]["id"] not in ids and ids == [c["id"] for c in raw["chapters"][1:] if c.get("enabled", True)]


async def test_tomorrow_says_when_a_rule_may_still_change_it(engine, fake_ha):
    _rules_setup(engine, fake_ha)  # a sensor rule can only be settled on the day itself
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    t = engine.last_status.tomorrow
    assert (t["template"], t["template_kind"], t["pending"]) == ("Vacant", "default", True)


async def test_tomorrow_without_a_template_is_none(engine, fake_ha):
    _rules_setup(engine, fake_ha, default=None)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    await _settle()
    assert engine.last_status.tomorrow is None and _last(fake_ha, STATUS_ENTITY)[2]["tomorrow"] is None


async def test_tomorrow_inside_an_away_period_is_the_away_template(engine, fake_ha):
    away_setup(engine, fake_ha, period=("2026-09-23", "2026-09-30"))  # Away starts tomorrow
    await engine.tick()
    t = engine.last_status.tomorrow
    assert (t["template"], t["template_id"], t["template_kind"], t["away"], t["pending"]) == ("Away", "away", "away", True, False)
    assert [(c["id"], c["nominal"], c["fade"]) for c in t["chapters"]] == [
        ("away_day", "2026-09-23T07:00:00-07:00", 5),
        ("away_night", "2026-09-23T22:00:00-07:00", 5),
    ]


async def test_tomorrow_after_the_away_period_is_the_days_own(engine, fake_ha):
    away_setup(engine, fake_ha, period=("2026-09-20", "2026-09-22"))  # Away ends tonight
    await engine.tick()
    assert engine.last_status.template_name == "Away"
    t = engine.last_status.tomorrow
    assert (t["template_id"], t["away"]) == ("standard_day", False)


async def test_a_tomorrow_that_cannot_be_worked_out_never_breaks_a_tick(engine, fake_ha, caplog, monkeypatch):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))

    def broken(day, s):
        raise ValueError("no such template")

    monkeypatch.setattr(engine.days_ahead, "tomorrow", broken)
    with caplog.at_level(logging.WARNING, logger="cadence.engine.reporting.days_ahead"):
        await engine.tick()
        await engine.tick()
    await _settle()
    assert engine.last_status.tomorrow is None and engine.last_status.chapter["name"] == "Daytime"
    assert _last(fake_ha, STATUS_ENTITY)[2]["tomorrow"] is None
    assert len([r for r in caplog.records if "tomorrow" in r.getMessage()]) == 1  # once, not every tick


async def test_a_heavy_day_stays_under_the_limit_and_keeps_todays_chapters(engine, fake_ha):
    _configure(engine, fake_ha)
    art = "https://example.com/" + "a" * 400
    many = [{"kind": "spotify_context", "entity_id": f"media_player.spotify_{i}", "label": f"Playlist {i}", "image": art} for i in range(12)]
    _give_music(engine, "daytime_am", many)
    _give_music(engine, "daytime_pm", many)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    for i in range(60):
        engine.day_journal.event("variant", to=f"Variant {i} " + "x" * 40, **{"from": "y" * 40})
    rows, attrs = await _timeline(engine, fake_ha)
    assert len(json.dumps(attrs)) <= 14000
    assert rows["daytime_am"]["name"] == "Daytime" and len(attrs["timeline"]) == len(engine.last_status.timeline)
    assert len(attrs["events"]) in (60, 20, 0)
    assert attrs["events_dropped"] + len(attrs["events"]) == 60  # the 60 added here; the tick stamps them and so adds no `state` event of its own


# ----------------------------------------------------------------------------- restarts, swaps and a broken journal
def _at(hm: tuple[int, int]) -> datetime:
    return datetime(2026, 9, 22, *hm, tzinfo=TZ)


async def _restart(fake_ha, store, tmp_path, when: datetime) -> Engine:
    """The add-on starts again at `when`, as it does in production: the loop's first tick runs before the
    connection to Home Assistant is up, while the engine still reads the clock in UTC. Then it connects."""
    fake_ha.connected.clear()
    again = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)
    clock = {"now": when}
    again.now = lambda: clock["now"].astimezone(again.place.tz())  # datetime.now(self.place.tz()), as the engine reads it
    await again.tick()
    fake_ha.connected.set()
    again.on_connection(True)
    clock["now"] = when + timedelta(seconds=15)
    return again


@pytest.mark.parametrize(
    ("ticks", "restart"),
    [
        (((9, 0), (9, 30), (10, 0)), (11, 0)),  # 18:00 UTC: the right day, the wrong clock
        (((17, 5), (17, 20), (17, 40)), (18, 0)),  # 01:00 UTC: already tomorrow in UTC
    ],
)
async def test_a_restart_that_ticks_before_home_assistant_connects_keeps_the_day(engine, fake_ha, store, tmp_path, ticks, restart):
    _configure(engine, fake_ha)
    _freeze(engine, _at(ticks[0]))
    await engine.tick()
    await engine.switch.off()
    _freeze(engine, _at(ticks[1]))
    await engine.tick()
    await engine.switch.on()
    _freeze(engine, _at(ticks[2]))
    await engine.tick()
    day = engine.last_status.events
    assert [e["type"] for e in day] == ["state", "pause", "pause"]
    stored = store.get(KIND_RUNTIME, "journal")

    fake_ha.connected.clear()
    again = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)
    clock = {"now": _at(restart)}
    again.now = lambda: clock["now"].astimezone(again.place.tz())
    await again.tick()  # before Home Assistant connects: the timezone is not known yet
    assert store.get(KIND_RUNTIME, "journal") == stored and again.day_journal.record.dump() == stored
    assert again.last_status.events == day  # a card still sees the day

    fake_ha.connected.set()
    again.on_connection(True)
    clock["now"] = _at(restart) + timedelta(seconds=15)
    await again.tick()
    await again.tick()
    ev = again.last_status.events
    assert ev[:-1] == day  # nothing lost, nothing doubled
    assert (ev[-1]["type"], ev[-1]["t"]) == ("state", clock["now"].isoformat())  # the restart, once, on the local clock


async def test_an_event_before_home_assistant_connects_is_not_recorded(fake_ha, store, tmp_path):
    fake_ha.connected.clear()
    eng = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)
    eng.day_journal.event("hold", reason="by hand")
    assert eng.day_journal.record.events == [] and store.get(KIND_RUNTIME, "journal") is None


async def test_a_restart_across_a_chapter_boundary_records_the_new_chapter(engine, fake_ha, store, tmp_path):
    _configure(engine, fake_ha)
    _freeze(engine, _at((11, 0)))  # Daytime
    await engine.tick()
    again = await _restart(fake_ha, store, tmp_path, _at((12, 0)))  # Daytime Meal began at 11:45, while Cadence was stopped
    await again.tick()
    await again.tick()
    assert [(e["type"], e.get("name")) for e in again.last_status.events] == [("state", None), ("chapter", "Daytime Meal")]
    assert again.last_status.events[-1]["id"] == "meal_lunch"


async def test_a_restart_within_a_chapter_records_one_state_event(engine, fake_ha, store, tmp_path):
    _configure(engine, fake_ha)
    _freeze(engine, _at((11, 0)))
    await engine.tick()
    again = await _restart(fake_ha, store, tmp_path, _at((11, 30)))
    await again.tick()
    await again.tick()
    assert [e["type"] for e in again.last_status.events] == ["state", "state"]


@pytest.mark.parametrize(
    ("held", "restart"),
    [
        ((14, 0), (15, 13)),  # 22:13 UTC: another chapter of the same day
        ((17, 5), (18, 0)),  # 01:00 UTC: already tomorrow in UTC
    ],
)
async def test_a_restart_keeps_a_manual_hold(engine, fake_ha, store, tmp_path, held, restart):
    _configure(engine, fake_ha)
    _freeze(engine, _at(held))
    await engine.tick()
    engine.hold.begin("switch.led_day_sunny turned off by hand")
    hold = engine.hold.record.model_dump()
    again = await _restart(fake_ha, store, tmp_path, _at(restart))  # the same chapter still runs on the building's clock
    await again.tick()
    assert again.hold.active and again.hold.record.model_dump() == hold
    assert again.last_status.hold.active


async def test_the_upgrade_from_a_version_that_did_not_save_the_place_keeps_a_manual_hold(engine, fake_ha, store, tmp_path):
    _configure(engine, fake_ha)
    _freeze(engine, _at((14, 0)))
    await engine.tick()
    engine.hold.begin("switch.led_day_sunny turned off by hand")
    rt = store.get(KIND_RUNTIME, "state")
    del rt["place"]  # as 0.15.0 and earlier saved it: this start reads the clock in UTC until Home Assistant connects
    store.put(KIND_RUNTIME, "state", rt)
    again = await _restart(fake_ha, store, tmp_path, _at((15, 13)))
    await again.tick()
    assert again.hold.active and store.get(KIND_RUNTIME, "state")["place"]["time_zone"] == "America/Vancouver"


async def test_the_clock_is_the_buildings_from_the_start_after_a_restart(engine, fake_ha, store, tmp_path):
    assert str(engine.place.tz()) == "America/Vancouver" and engine.place.sun() is not None
    fake_ha.connected.clear()
    again = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # Home Assistant has not answered
    assert str(again.place.tz()) == "America/Vancouver"
    day = _at((12, 0)).date()
    # sun-timed chapters too
    assert again.place.sun() is not None and again.place.sun().event(day, "sunset") == engine.place.sun().event(day, "sunset")


async def test_a_swap_to_a_copy_with_the_same_chapter_ids_records_the_renamed_chapter(engine, fake_ha):
    _configure(engine, fake_ha)
    t = Template(**engine.store.get(KIND_TEMPLATE, "standard_day"))
    t.id, t.name = "copy_day", "Copy day"
    for c in t.chapters:
        c.name, c.color = f"Hall {c.name}", "#123456"
    engine.store.put(KIND_TEMPLATE, "copy_day", t.model_dump())
    _freeze(engine, _at((9, 0)))
    await engine.tick()
    _freeze(engine, _at((9, 5)))
    assert await commands.handle(engine, {"command": "template", "template_id": "copy_day", "when": "now"})
    await engine.tick()
    ev = [e for e in engine.last_status.events if e["type"] in ("template", "chapter")]
    assert [(e["type"], e["name"]) for e in ev] == [("template", "Copy day"), ("chapter", "Hall Daytime")]
    assert (ev[1]["id"], ev[1]["color"]) == ("daytime_am", "#123456")


async def test_a_chapter_mark_stored_by_the_previous_version_is_not_a_change(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, _at((9, 0)))
    await engine.tick()
    engine.day_journal.record.marks["chapter"] = "2026-09-22|daytime_am"  # the date|id form 0.10.0's first build stored
    _freeze(engine, _at((9, 5)))
    await engine.tick()
    assert [e["type"] for e in engine.last_status.events] == ["state"]
    _freeze(engine, _at((11, 50)))  # and the next chapter is still caught
    await engine.tick()
    assert [(e["type"], e.get("name")) for e in engine.last_status.events] == [("state", None), ("chapter", "Daytime Meal")]


async def test_a_journal_that_fails_never_stops_a_chapter_change(engine, fake_ha, caplog):
    _configure(engine, fake_ha)
    _freeze(engine, _at((8, 0)))  # Breakfast
    await engine.tick()

    def broken(*args, **kwargs):
        raise RuntimeError("the journal broke")

    engine.day_journal.record.roll = engine.day_journal.record.add = engine.day_journal.record.settle = broken
    with caplog.at_level(logging.WARNING, logger="cadence.engine.reporting.day_journal"):
        for minute in (31, 32):  # Daytime starts at 08:30
            _freeze(engine, _at((8, minute)))
            await engine.tick()
    await _settle()
    assert engine.look_on.record["chapter_id"] == "daytime_am" and ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None) in fake_ha.calls
    assert _last(fake_ha, STATUS_ENTITY)[2]["chapter"]["id"] == "daytime_am"
    [r] = [r for r in caplog.records if "journal" in r.getMessage()]  # once, not every tick
    assert r.exc_info


async def test_a_broken_stored_journal_does_not_stop_the_engine(fake_ha, store, tmp_path):
    load_seed(store, "starter")
    store.put(KIND_RUNTIME, "journal", {"date": "2026-09-22", "events": [{"t": "2026-09-22T08:00:00-07:00", "band": "lit"}], "marks": None})
    eng = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)
    eng.on_connection(True)
    _configure(eng, fake_ha)
    _freeze(eng, _at((8, 0)))
    await eng.tick()
    _freeze(eng, _at((8, 31)))
    await eng.tick()
    assert eng.look_on.record["chapter_id"] == "daytime_am"
    assert [e["type"] for e in eng.last_status.events] == ["state", "chapter"]


async def test_the_fade_back_to_the_away_lights_is_not_a_transition(engine, fake_ha):
    away_setup(engine, fake_ha, lutron=True)
    await engine.tick()
    assert engine.last_status.transition["what"] == "template"  # Away starting fades the building: a transition
    engine.exec.forget_lutron_fades()
    await fake_ha.fire(AWAY_SENSOR, "on")
    await engine.tick()
    engine.exec.forget_lutron_fades()
    await fake_ha.fire(AWAY_SENSOR, "off")
    fake_ha.calls.clear()
    _freeze(engine, AWAY_NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.away_mode.record.state == "returning" and _sent(fake_ha) == [_fade("scene.away_day", 600)]  # the lights fade as before
    assert engine.last_status.transition is None and engine.look_on.transition is None  # the band says `fading`
    assert _of(engine, "away")[-1]["band"] == "fading"
    engine.exec.forget_lutron_fades()
    _freeze(engine, AWAY_NINE + timedelta(minutes=72))
    await engine.tick()
    assert engine.away_mode.record.state == "away"
    assert await commands.handle(engine, {"command": "away", "action": "end"})
    assert engine.last_status.transition["what"] == "template"  # Away ending fades the building back: a transition
