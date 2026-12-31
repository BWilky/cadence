"""Away mode: the Away template's lights while the building is empty, the day's own template while someone
is there, and a slow fade back to the Away template's current look once it has been quiet."""

from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.routes import build_router
from cadence.engine.engine import KIND_PLAN, KIND_SCENE, KIND_TEMPLATE, Engine
from cadence.engine.reporting.publish import STATUS_ENTITY
from cadence.models import AwayConfig, CadenceScene, Chapter, ChapterStart, DayPlan, SceneLink, Template, Variant
from cadence.services import away_periods, commands, day_views

from .test_engine import TZ, _configure, _freeze

NINE = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)  # Standard day: Daytime (08:30, 20 min fade), sunny. Away: Away day (07:00)
SENSOR = "binary_sensor.station"
LIGHTS = ["light.bar", "light.lounge"]


def _on(scene: str) -> tuple:
    return ("scene", "turn_on", {"entity_id": scene}, None)


def _fade(scene: str, seconds: int) -> tuple:
    return ("lutron_scene_fade", "fade_to_scene", None, {"scene": scene, "duration": seconds})


DAY = _on("scene.day_sunny")
AWAY_DAY = _on("scene.away_day")
AWAY_NIGHT = _on("scene.away_night")
STOP = ("lutron_scene_fade", "stop", None, {"entity_id": LIGHTS})


def _setup(engine, fake_ha, when=NINE, *, sensor="off", lutron=False, period=("2026-09-20", "2026-09-30"), **over):
    _configure(engine, fake_ha)
    for sid in ("away_day", "away_night"):
        sc = CadenceScene(id=sid, name=sid, ha_scenes=[SceneLink(entity_id=f"scene.{sid}", led_entity=f"switch.led_{sid}")])
        engine.store.put(KIND_SCENE, sid, sc.model_dump())
        fake_ha.set(f"switch.led_{sid}", "off")
    away = Template(
        id="away",
        name="Away",
        chapters=[
            Chapter(
                id="away_day",
                name="Away day",
                start=ChapterStart(time="07:00"),
                fade_minutes=5,
                variants=[Variant(key="on", label="On", scene_ids=["away_day"])],
            ),
            Chapter(
                id="away_night",
                name="Away night",
                start=ChapterStart(time="22:00"),
                fade_minutes=5,
                variants=[Variant(key="on", label="On", scene_ids=["away_night"])],
            ),
        ],
    )
    engine.store.put(KIND_TEMPLATE, "away", away.model_dump())
    s = engine.settings()
    cfg = {
        "template_id": "away",
        "sensor": SENSOR,
        "timeouts": [{"start": "00:00", "minutes": 15}, {"start": "08:00", "minutes": 60}],
        "fade_back_minutes": 10,
    }
    cfg.update(over)
    s.away = AwayConfig(**cfg)
    engine.save_settings(s)
    fake_ha.set(SENSOR, sensor, _age_s=7200)
    if lutron:
        fake_ha.lutron_scenes = {k: LIGHTS for k in ("scene.day_sunny", "scene.day_cloudy", "scene.away_day", "scene.away_night", "scene.evening")}
    _freeze(engine, when)
    if period:
        ok, message = away_periods.away_add(engine, *period)
        assert ok, message


def _sent(fake_ha):
    return [c for c in fake_ha.calls if c[0] in ("scene", "lutron_scene_fade", "light", "switch")]


def _logged(engine, text):
    return [e["entry"]["message"] for e in engine.events if e.get("type") == "log" and text in e["entry"]["message"]]


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)


async def _away(engine, fake_ha, when=NINE, **kw):
    """Away is on, the building is empty and the away lights are up."""
    _setup(engine, fake_ha, when, **kw)
    await engine.tick()
    engine.exec.forget_lutron_fades()  # the fade to the away look has long landed
    fake_ha.calls.clear()


async def _visit(engine, fake_ha, when=NINE, **kw):
    """Someone walked in at `when`: the day's own look is up."""
    await _away(engine, fake_ha, when, **kw)
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    engine.exec.forget_lutron_fades()
    fake_ha.calls.clear()


async def _left(engine, fake_ha, **kw):
    """Someone was there at nine and the sensor has just gone quiet."""
    await _visit(engine, fake_ha, **kw)
    await fake_ha.fire(SENSOR, "off")
    fake_ha.calls.clear()


# ----------------------------------------------------------------------------- the three states
async def test_no_period_runs_the_normal_day(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    await engine.tick()
    assert _sent(fake_ha) == [DAY]
    assert engine.away_mode.record is None
    assert engine.last_status.away["active"] is False


async def test_empty_building_gets_the_away_look(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    assert _sent(fake_ha) == [AWAY_DAY]
    st = engine.last_status
    assert engine.away_mode.record.state == "away"
    assert st.template_name == "Away" and st.chapter["id"] == "away_day"
    assert st.away["active"] and st.away["state"] == "away"
    await engine.tick()
    assert _sent(fake_ha) == [AWAY_DAY]  # and it is not sent again


async def test_away_starts_with_a_slow_fade(engine, fake_ha):
    _setup(engine, fake_ha, lutron=True)
    await engine.tick()
    assert _sent(fake_ha) == [_fade("scene.away_day", 600)]


async def test_someone_arriving_gets_the_days_own_look_at_once(engine, fake_ha):
    await _away(engine, fake_ha, lutron=True)
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    assert _sent(fake_ha) == [DAY]  # fired directly: never the chapter's 20 minute fade
    st = engine.last_status
    assert engine.away_mode.record.state == "visit"
    assert st.template_name == "Standard day" and st.chapter["id"] == "daytime_am"
    assert st.away["state"] == "visit" and st.away["sensor_active"] is True
    assert _logged(engine, "Away: someone is here")


async def test_a_visit_stays_on_the_days_template_while_it_is_not_quiet_long_enough(engine, fake_ha):
    await _left(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=59))
    await engine.tick()
    assert _sent(fake_ha) == [] and engine.away_mode.record.state == "visit"
    assert engine.last_status.away["back_at"] == (NINE + timedelta(minutes=60)).isoformat()


async def test_quiet_for_the_band_fades_back_to_the_away_look(engine, fake_ha):
    await _left(engine, fake_ha, lutron=True)
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert _sent(fake_ha) == [_fade("scene.away_day", 600)]
    assert engine.away_mode.record.state == "returning"
    assert engine.last_status.template_name == "Away"
    assert _logged(engine, "Quiet for 60 min")
    _freeze(engine, NINE + timedelta(minutes=72))
    await engine.tick()
    assert engine.away_mode.record.state == "away"


async def test_the_band_for_the_current_time_counts(engine, fake_ha):
    await _visit(engine, fake_ha, datetime(2026, 9, 22, 7, 40, tzinfo=TZ))  # the 15 minute band
    await fake_ha.fire(SENSOR, "off")
    _freeze(engine, datetime(2026, 9, 22, 7, 56, tzinfo=TZ))
    await engine.tick()
    assert engine.away_mode.record.state != "visit"


async def test_without_slow_fades_the_away_look_is_simply_fired(engine, fake_ha):
    await _left(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert _sent(fake_ha) == [AWAY_DAY]


async def test_arriving_during_the_fade_back_brings_the_look_straight_back(engine, fake_ha):
    await _left(engine, fake_ha, lutron=True)
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    fake_ha.calls.clear()
    await fake_ha.fire(SENSOR, "on")
    _freeze(engine, NINE + timedelta(minutes=64))
    await engine.tick()
    assert _sent(fake_ha) == [STOP, DAY]
    assert engine.away_mode.record.state == "visit"


async def test_the_away_template_moves_through_its_chapters_while_empty(engine, fake_ha):
    await _away(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 22, 5, tzinfo=TZ))
    await engine.tick()
    assert _sent(fake_ha) == [AWAY_NIGHT]
    assert engine.last_status.chapter["id"] == "away_night"


async def test_before_the_away_templates_first_chapter_last_nights_one_runs(engine, fake_ha):
    _setup(engine, fake_ha, datetime(2026, 9, 22, 3, 0, tzinfo=TZ), period=("2026-09-22", "2026-09-30"))
    await engine.tick()
    assert _sent(fake_ha) == [AWAY_NIGHT]


async def test_the_timeline_is_the_template_that_is_running(engine, fake_ha):
    await _away(engine, fake_ha)
    assert [r.chapter_id for r in engine.last_status.timeline] == ["away_day", "away_night"]
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    assert "daytime_am" in [r.chapter_id for r in engine.last_status.timeline]


async def test_motion_variants_match_during_a_visit(engine, fake_ha):
    await _away(engine, fake_ha, datetime(2026, 9, 22, 2, 0, tzinfo=TZ))
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    assert engine.last_status.variant["key"] == "motion"  # Nightlight: someone is there


# ----------------------------------------------------------------------------- starting and ending
async def test_away_starting_with_someone_there_waits_for_them_to_leave(engine, fake_ha):
    _setup(engine, fake_ha, sensor="on", period=None)
    await engine.tick()
    fake_ha.calls.clear()
    assert away_periods.away_add(engine, "2026-09-22", "2026-09-30")[0]
    await engine.tick()
    assert engine.away_mode.record.state == "visit" and _sent(fake_ha) == []
    assert engine.last_status.template_name == "Standard day"


async def test_the_period_ending_hands_the_building_back(engine, fake_ha):
    await _away(engine, fake_ha, period=("2026-09-20", "2026-09-22"))
    _freeze(engine, datetime(2026, 9, 23, 9, 0, tzinfo=TZ))
    await engine.tick()
    assert _sent(fake_ha) == [DAY]
    assert engine.away_mode.record is None and engine.last_status.away["active"] is False
    assert engine.last_status.template_name == "Standard day"
    assert _logged(engine, "Away ended")


async def test_the_last_day_runs_to_midnight(engine, fake_ha):
    await _away(engine, fake_ha, datetime(2026, 9, 22, 23, 58, tzinfo=TZ), period=("2026-09-20", "2026-09-22"))
    assert engine.away_mode.record.state == "away"
    assert engine.last_status.away["until"] == "2026-09-23T00:00:00-07:00"


async def test_a_period_in_the_future_changes_nothing_yet(engine, fake_ha):
    _setup(engine, fake_ha, period=("2026-09-25", "2026-09-30"))
    await engine.tick()
    assert _sent(fake_ha) == [DAY] and engine.away_mode.record is None
    st = engine.last_status.away
    assert st["active"] is False and [p["start"] for p in st["periods"]] == ["2026-09-25"]


async def test_run_only_when_occupied_is_set_aside_while_away(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    off = CadenceScene(id="all_off", name="All Off", ha_scenes=[SceneLink(entity_id="scene.all_off", led_entity="switch.led_all_off")])
    engine.store.put(KIND_SCENE, "all_off", off.model_dump())
    fake_ha.set("switch.led_all_off", "off")
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    t["presence"] = {
        "enabled": True,
        "sensor": SENSOR,
        "timeouts": [{"start": "00:00", "minutes": 5}],
        "off_scene_id": "all_off",
        "fade_off_minutes": 10,
    }
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    assert away_periods.away_add(engine, "2026-09-20", "2026-09-30")[0]
    await engine.tick()
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    await fake_ha.fire(SENSOR, "off")
    fake_ha.calls.clear()
    _freeze(engine, NINE + timedelta(minutes=30))  # past the template's own 5 minutes, inside Away's 60
    await engine.tick()
    assert engine.only_occupied.record is None and engine.away_mode.record.state == "visit" and _sent(fake_ha) == []
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert _sent(fake_ha) == [AWAY_DAY]  # the away look, never the off scene


async def test_ending_on_a_run_only_when_occupied_day_leaves_the_lights_to_its_timeout(engine, fake_ha):
    _setup(engine, fake_ha, period=("2026-09-20", "2026-09-22"))
    off = CadenceScene(id="all_off", name="All Off", ha_scenes=[SceneLink(entity_id="scene.all_off", led_entity="switch.led_all_off")])
    engine.store.put(KIND_SCENE, "all_off", off.model_dump())
    fake_ha.set("switch.led_all_off", "off")
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    t["presence"] = {
        "enabled": True,
        "sensor": SENSOR,
        "timeouts": [{"start": "00:00", "minutes": 5}],
        "off_scene_id": "all_off",
        "fade_off_minutes": 0,
    }
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    await engine.tick()
    fake_ha.calls.clear()
    _freeze(engine, datetime(2026, 9, 23, 9, 0, tzinfo=TZ))
    await engine.tick()
    assert engine.away_mode.record is None and engine.only_occupied.record is not None
    assert _sent(fake_ha) == []  # nobody is there: the day's look is not brought up for an empty building
    _freeze(engine, datetime(2026, 9, 23, 9, 6, tzinfo=TZ))
    await engine.tick()
    assert _sent(fake_ha) == [_on("scene.all_off")]


async def test_a_restart_keeps_the_state(engine, fake_ha, store, tmp_path):
    await _visit(engine, fake_ha)
    from cadence.config import Options

    again = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    again.on_connection(True)
    _freeze(again, NINE + timedelta(minutes=1))
    await again.tick()
    assert again.away_mode.record.state == "visit" and _sent(fake_ha) == []


# ----------------------------------------------------------------------------- things that get in the way
async def test_switched_off_for_today_away_does_not_act(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.switch.off(today=True)
    await engine.tick()
    assert _sent(fake_ha) == []
    assert engine.last_status.paused is not None and engine.away_mode.record is None  # (the period waits where it is: it has not begun)


async def test_a_dead_sensor_never_sends_the_building_back_to_away(engine, fake_ha):
    await _visit(engine, fake_ha)
    await fake_ha.fire(SENSOR, "unavailable")
    _freeze(engine, NINE + timedelta(hours=3))
    await engine.tick()
    assert engine.away_mode.record.state == "visit" and _sent(fake_ha) == []
    assert len(_logged(engine, "sensor is unavailable")) == 1


async def test_a_keypad_press_on_away_lights_is_an_ordinary_hold(engine, fake_ha):
    await _away(engine, fake_ha)
    fake_ha.set("switch.led_away_day", "on")
    engine.look_watch.active_leds.add("switch.led_away_day")
    engine.look_watch.expected_leds.clear()
    await fake_ha.fire("switch.led_evening", "on")
    await engine.tick()
    assert engine.hold.active and engine.away_mode.record.state == "away"


async def test_leds_moving_during_the_fade_back_are_not_a_hold(engine, fake_ha):
    await _left(engine, fake_ha, lutron=True)
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    engine.look_watch.expected_leds.clear()
    await fake_ha.fire("switch.led_evening", "on")
    assert not engine.hold.active


async def test_a_hold_does_not_keep_the_building_off_away_lights(engine, fake_ha):
    await _left(engine, fake_ha)
    engine.hold.begin("pressed by hand")
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert _sent(fake_ha) == [AWAY_DAY] and not engine.hold.active


async def test_same_chapter_ids_do_not_share_a_sensor_start(engine, fake_ha):
    _setup(engine, fake_ha, datetime(2026, 9, 22, 21, 30, tzinfo=TZ), sensor="on")
    away = engine.store.get(KIND_TEMPLATE, "away")
    late = copy.deepcopy(next(c for c in engine.store.get(KIND_TEMPLATE, "standard_day")["chapters"] if c["id"] == "nightlight_late"))
    late["start"] = {"kind": "sensor", "entity_id": "binary_sensor.never", "to_state": "on", "earliest": "21:00", "latest": "23:00"}
    late["variants"] = [{"key": "on", "label": "On", "scene_ids": ["away_night"]}]
    away["chapters"] = [c for c in away["chapters"] if c["id"] != "away_night"] + [late]
    engine.store.put(KIND_TEMPLATE, "away", away)
    fake_ha.set("binary_sensor.never", "off")
    s = engine.settings()
    s.asleep_entity = "binary_sensor.asleep"
    engine.save_settings(s)
    fake_ha.set("binary_sensor.asleep", "on")
    await engine.tick()  # a visit: the standard day's Nightlight starts now, the building being asleep
    assert engine.last_status.chapter["id"] == "nightlight_late"
    await fake_ha.fire(SENSOR, "off")
    _freeze(engine, datetime(2026, 9, 22, 22, 35, tzinfo=TZ))  # quiet for over an hour
    await engine.tick()
    assert engine.away_mode.record.state != "visit"
    assert engine.last_status.chapter["id"] == "away_day"  # Away's own Nightlight still waits for its sensor


# ----------------------------------------------------------------------------- periods
def test_periods_are_whole_days_and_merge(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    assert away_periods.away_add(engine, "2026-09-25", "2026-09-27")[0]
    assert away_periods.away_add(engine, "2026-10-10", "2026-10-12")[0]
    assert [(p.start, p.end) for p in engine.away_mode.periods()] == [("2026-09-25", "2026-09-27"), ("2026-10-10", "2026-10-12")]
    ok, message = away_periods.away_add(engine, "2026-09-27", "2026-09-29")  # overlaps the first
    assert ok and "Sep 25" in message and "Sep 29" in message
    assert [(p.start, p.end) for p in engine.away_mode.periods()] == [("2026-09-25", "2026-09-29"), ("2026-10-10", "2026-10-12")]
    assert away_periods.away_add(engine, "2026-09-30", "2026-10-02")[0]  # the day after: one stretch
    assert [(p.start, p.end) for p in engine.away_mode.periods()][0] == ("2026-09-25", "2026-10-02")


def test_bad_periods_are_refused(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    for start, end, why in [("2026-09-25", "2026-09-24", "before"), ("2026-09-01", "2026-09-10", "past"), ("2026-09-25", "2028-01-01", "long")]:
        ok, message = away_periods.away_add(engine, start, end)
        assert not ok and why in message, message
    assert engine.away_mode.periods() == []


def test_away_needs_setting_up_first(engine, fake_ha):
    _setup(engine, fake_ha, period=None, template_id=None)
    ok, message = away_periods.away_add(engine, "2026-09-25", "2026-09-27")
    assert not ok and "Settings" in message


def test_old_periods_are_dropped(engine, fake_ha):
    _setup(engine, fake_ha, period=("2026-09-22", "2026-09-23"))
    _freeze(engine, datetime(2026, 9, 26, 9, 0, tzinfo=TZ))
    assert engine.away_mode.periods() == []


async def test_adding_over_a_hand_picked_day_says_so(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    engine.store.put(KIND_PLAN, "2026-09-26", DayPlan(date="2026-09-26", template_id="standard_day").model_dump())
    ok, message = away_periods.away_add(engine, "2026-09-25", "2026-09-27")
    assert ok and "hand-picked" in message


# ----------------------------------------------------------------------------- commands from Home Assistant
def _cmd(**kw) -> dict:
    return {"command": "away", **kw}


async def test_command_adds_a_period_by_days(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    assert await commands.handle(engine, _cmd(days=3))
    assert [(p.start, p.end) for p in engine.away_mode.periods()] == [("2026-09-22", "2026-09-24")]
    assert engine.last_command["ok"] and "Sep 24" in engine.last_command["message"]


async def test_command_adds_a_period_by_dates(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    assert await commands.handle(engine, _cmd(start="2026-10-01", end="2026-10-05", fade_minutes="", action=""))  # the script sends '' for blanks
    assert await commands.handle(engine, _cmd(until="2026-09-23T15:00:00"))  # "until" takes the date part
    assert [(p.start, p.end) for p in engine.away_mode.periods()] == [("2026-09-22", "2026-09-23"), ("2026-10-01", "2026-10-05")]


async def test_command_refusals_are_reported(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    assert not await commands.handle(engine, _cmd())
    assert "end date" in engine.last_command["message"]
    assert not await commands.handle(engine, _cmd(end="soon"))
    assert not await commands.handle(engine, _cmd(action="dance"))
    assert engine.away_mode.periods() == []


async def test_command_removes_a_period(engine, fake_ha):
    _setup(engine, fake_ha, period=("2026-10-01", "2026-10-05"))
    pid = engine.away_mode.periods()[0].id
    assert await commands.handle(engine, _cmd(action="remove", period_id=pid))
    assert engine.away_mode.periods() == []
    assert not await commands.handle(engine, _cmd(action="remove", period_id=pid))


async def test_command_ends_away_now(engine, fake_ha):
    await _away(engine, fake_ha)
    assert await commands.handle(engine, _cmd(action="end"))
    assert engine.away_mode.periods() == [] and engine.away_mode.record is None
    assert _sent(fake_ha) == [DAY]
    assert "ended" in engine.last_command["message"]
    assert not await commands.handle(engine, _cmd(action="end"))  # nothing to end


async def test_ending_keeps_the_days_still_to_come(engine, fake_ha):
    await _away(engine, fake_ha)
    assert away_periods.away_add(engine, "2026-10-10", "2026-10-12")[0]
    assert await commands.handle(engine, _cmd(action="end"))
    assert [(p.start, p.end) for p in engine.away_mode.periods()] == [("2026-10-10", "2026-10-12")]


async def test_go_to_away_lights_now(engine, fake_ha):
    await _visit(engine, fake_ha, lutron=True)
    assert await commands.handle(engine, _cmd(action="now"))
    assert _sent(fake_ha) == [_fade("scene.away_day", 600)]
    assert engine.away_mode.record.state == "returning"
    fake_ha.calls.clear()
    _freeze(engine, NINE + timedelta(minutes=3))  # still walking out past the sensors
    await engine.tick()
    assert engine.away_mode.record.state == "returning" and _sent(fake_ha) == []
    _freeze(engine, NINE + timedelta(minutes=12))  # ten minutes on and someone is still there: they stay lit
    await engine.tick()
    assert engine.away_mode.record.state == "visit"


async def test_go_now_needs_away_to_be_on(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    assert not await commands.handle(engine, _cmd(action="now"))
    assert "not on" in engine.last_command["message"]


async def test_template_change_while_away_waits_for_a_visit(engine, fake_ha):
    await _away(engine, fake_ha)
    t = copy.deepcopy(engine.store.get(KIND_TEMPLATE, "standard_day"))
    t["id"], t["name"] = "occupied", "Occupied Day"
    occ = CadenceScene(id="occ_day", name="Occupied day", ha_scenes=[SceneLink(entity_id="scene.occupied_day")])
    engine.store.put(KIND_SCENE, "occ_day", occ.model_dump())
    for c in t["chapters"]:
        if c["id"] == "daytime_am":
            for v in c["variants"]:
                v["scene_ids"] = ["occ_day"]
    engine.store.put(KIND_TEMPLATE, "occupied", t)
    assert await commands.handle(engine, {"command": "template", "template_id": "occupied", "fade_minutes": 0})
    assert _sent(fake_ha) == []  # the away lights stay
    assert "Away" in engine.last_command["message"]
    assert engine.last_status.template_name == "Away" and engine.last_status.away["normal_template_id"] == "occupied"
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    assert _sent(fake_ha) == [_on("scene.occupied_day")]


# ----------------------------------------------------------------------------- what is published
async def test_status_entity_carries_away(engine, fake_ha):
    await _left(engine, fake_ha)
    await engine.tick()
    await _settle()
    _, _, attrs = next(p for p in reversed(fake_ha.posted) if p[0] == STATUS_ENTITY)
    a = attrs["away"]
    assert a["configured"] and a["active"] and a["state"] == "visit"
    assert a["period"]["end"] == "2026-09-30" and a["until"].startswith("2026-10-01T00:00")
    assert a["template"] == "Away" and a["normal_template"] == "Standard day" and a["normal_template_id"] == "standard_day"
    assert a["timeout_minutes"] == 60 and a["fade_back_minutes"] == 10
    assert a["back_at"] and "last_activity" not in a
    assert attrs["template"] == "Standard day"
    assert attrs["template_kind"] == "default"


async def test_status_says_so_while_on_away_lights(engine, fake_ha):
    await _away(engine, fake_ha)
    st = engine.last_status
    assert st.template_kind == "away" and "Sep 30" in st.template_reason


async def test_status_without_setup(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    a = engine.last_status.away
    assert a == {"configured": False, "active": False, "state": None, "periods": [], "problem": "no Away template is chosen"}


async def test_periods_without_a_working_setup_say_why(engine, fake_ha):
    _setup(engine, fake_ha)
    engine.store.delete(KIND_TEMPLATE, "away")
    await engine.tick()
    assert _sent(fake_ha) == [DAY] and engine.away_mode.record is None
    assert engine.last_status.away["problem"]
    await engine.tick()
    assert len(_logged(engine, "Away is scheduled but")) == 1


# ----------------------------------------------------------------------------- the app's API
def _client(engine) -> TestClient:
    app = FastAPI()
    app.include_router(build_router(engine))
    return TestClient(app)


def test_api_lists_adds_and_removes_periods(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    c = _client(engine)
    assert c.get("/api/away").json()["periods"] == []
    r = c.post("/api/away/periods", json={"start": "2026-09-25", "end": "2026-09-27"})
    assert r.status_code == 200 and r.json()["ok"]
    periods = c.get("/api/away").json()["periods"]
    assert [(p["start"], p["end"]) for p in periods] == [("2026-09-25", "2026-09-27")]
    r = c.post("/api/away/periods", json={"start": "2026-09-25", "end": "2026-09-20"})
    assert r.status_code == 400 and "before" in r.json()["detail"]
    assert c.delete(f"/api/away/periods/{periods[0]['id']}").status_code == 200
    assert c.get("/api/away").json()["periods"] == []
    assert c.delete("/api/away/periods/nope").status_code == 404


def test_the_away_template_cannot_be_deleted(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    r = _client(engine).delete("/api/templates/away")
    assert r.status_code == 409 and "Away" in r.json()["detail"]


async def test_planner_days_say_they_are_away(engine, fake_ha):
    _setup(engine, fake_ha, period=("2026-09-23", "2026-09-24"))
    views = await day_views.day_views(engine, NINE.date(), NINE.date() + timedelta(days=3))
    assert [v.away for v in views] == [False, True, True, False]
    assert views[1].template_name == "Standard day"  # the day's own template is what a visitor gets


async def test_a_period_added_in_the_app_is_running_when_the_answer_comes_back(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    await engine.tick()
    r = _client(engine).post("/api/away/periods", json={"start": "2026-09-22", "end": "2026-09-24"})
    assert r.status_code == 200 and r.json()["active"] is True and r.json()["state"] == "away"
    assert _sent(fake_ha)[-1] == AWAY_DAY


async def test_the_planner_marks_no_days_while_away_is_not_set_up(engine, fake_ha):
    _setup(engine, fake_ha, period=("2026-09-23", "2026-09-24"))
    s = engine.settings()
    s.away.sensor = None
    engine.save_settings(s)
    views = await day_views.day_views(engine, NINE.date(), NINE.date() + timedelta(days=3))
    assert [v.away for v in views] == [False, False, False, False]


async def test_refusals_read_as_sentences(engine, fake_ha):
    _setup(engine, fake_ha, period=None)
    for kw in [
        {"start": "2026-09-25", "end": "2026-09-24"},
        {"start": "2026-09-01", "end": "2026-09-02"},
        {"days": 0},
        {"start": "soon", "days": 2},
        {},
    ]:
        assert not await commands.handle(engine, _cmd(**kw))
        message = engine.last_command["message"]
        assert message[0].isupper(), message


async def test_status_says_how_the_days_own_template_was_chosen(engine, fake_ha):
    await _away(engine, fake_ha)
    assert engine.last_status.template_kind == "away" and engine.last_status.away["normal_template_kind"] == "default"
    engine.store.put(KIND_PLAN, "2026-09-22", DayPlan(date="2026-09-22", template_id="standard_day").model_dump())
    await engine.tick()
    assert engine.last_status.away["normal_template_kind"] == "custom"  # a picker can offer "back to automatic"
