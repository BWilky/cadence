"""Run only when occupied: lights off while the building is empty, the look on activity, a slow fade-off after."""

from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.routes import build_router
from cadence.engine.engine import KIND_PLAN, KIND_SCENE, KIND_TEMPLATE, Engine
from cadence.engine.overlays.only_occupied import timeout_minutes
from cadence.engine.site import Site
from cadence.models import CadenceScene, PresenceConfig, PresenceRuntime, SceneLink, Template, TimeoutBand
from cadence.services import planner

from .conftest import press
from .test_engine import _configure, _freeze

TZ = ZoneInfo("America/Vancouver")
BANDS = [
    TimeoutBand(start="20:00", minutes=30),
    TimeoutBand(start="06:00", minutes=30),
    TimeoutBand(start="23:00", minutes=15),
    TimeoutBand(start="08:00", minutes=60),
]


def _block(**over) -> dict:
    d = {
        "enabled": True,
        "sensor": "binary_sensor.motion",
        "timeouts": [{"start": "00:00", "minutes": 15}, {"start": "08:00", "minutes": 60}],
        "off_scene_id": "all_off",
        "fade_off_minutes": 10,
    }
    d.update(over)
    return d


# ----------------------------------------------------------------------------- settings
def test_band_lookup():
    for hhmm, want in [("05:59", 15), ("06:00", 30), ("07:59", 30), ("08:00", 60), ("19:59", 60), ("22:59", 30), ("23:00", 15), ("00:30", 15)]:
        h, m = map(int, hhmm.split(":"))
        assert timeout_minutes(BANDS, time(h, m)) == want, hhmm
    assert timeout_minutes([TimeoutBand(start="09:00", minutes=45)], time(3, 0)) == 45


def test_enabled_block_is_validated():
    PresenceConfig()  # a disabled, empty block is fine
    PresenceConfig(**_block())
    for bad in (
        _block(timeouts=[]),
        _block(timeouts=[{"start": "08:00", "minutes": 10}, {"start": "08:00", "minutes": 20}]),
        _block(sensor=None),
        _block(off_scene_id=None),
        _block(timeouts=[{"start": "08:00", "minutes": 0}]),
        _block(timeouts=[{"start": "8am", "minutes": 5}]),
    ):
        with pytest.raises(ValueError):
            PresenceConfig(**bad)


def test_template_without_block_loads(engine):
    raw = engine.store.get(KIND_TEMPLATE, "standard_day")
    raw.pop("presence", None)  # as a 0.6.0 database holds it
    assert Template(**raw).presence is None


def _client(engine) -> TestClient:
    app = FastAPI()
    app.include_router(build_router(engine))
    return TestClient(app)


def test_template_needs_an_existing_off_scene(engine):
    c = _client(engine)
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    t["presence"] = _block(off_scene_id="nope")
    r = c.put("/api/templates/standard_day", json=t)
    assert r.status_code == 400 and "off scene" in r.json()["detail"]
    engine.store.put(KIND_SCENE, "all_off", CadenceScene(id="all_off", name="All Off").model_dump())
    t["presence"] = _block()
    assert c.put("/api/templates/standard_day", json=t).status_code == 200


def test_off_scene_in_use_cannot_be_deleted(engine):
    c = _client(engine)
    engine.store.put(KIND_SCENE, "all_off", CadenceScene(id="all_off", name="All Off").model_dump())
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    t["presence"] = _block()
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    r = c.delete("/api/scenes/all_off")
    assert r.status_code == 409 and "Standard" in r.json()["detail"]


# ----------------------------------------------------------------------------- engine
TZ = ZoneInfo("America/Vancouver")
NINE = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)  # Daytime (08:30), lux 500 -> sunny; timeout band 60 min
SENSOR = "binary_sensor.motion"
OFF_LED = "switch.led_all_off"
LIGHTS = ["light.bar", "light.lounge", "switch.plug"]
LOOK = ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None)
OFF = ("scene", "turn_on", {"entity_id": "scene.all_off"}, None)
FADE_OFF = ("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.all_off", "duration": 600})


def _setup(engine, fake_ha, when=NINE, *, led="on", sensor="off", lutron=True, **over):
    _configure(engine, fake_ha)
    off = CadenceScene(id="all_off", name="All Off", ha_scenes=[SceneLink(entity_id="scene.all_off", led_entity=OFF_LED)])
    engine.store.put(KIND_SCENE, "all_off", off.model_dump())
    t = engine.store.get(KIND_TEMPLATE, "standard_day")
    t["presence"] = _block(**over)
    engine.store.put(KIND_TEMPLATE, "standard_day", t)
    fake_ha.set(OFF_LED, led)
    fake_ha.set(SENSOR, sensor, _age_s=7200)
    fake_ha.set("light.bar", "on", brightness=128)
    fake_ha.set("light.lounge", "off")
    fake_ha.set("switch.plug", "on")
    if lutron:
        fake_ha.lutron_scenes = {"scene.day_sunny": LIGHTS, "scene.day_cloudy": LIGHTS, "scene.all_off": LIGHTS}
    _freeze(engine, when)


def _sent(fake_ha):
    return [c for c in fake_ha.calls if c[0] in ("scene", "lutron_scene_fade", "light", "switch")]


def _logged(engine, text):
    return [e["entry"]["message"] for e in engine.events if e.get("type") == "log" and text in e["entry"]["message"]]


async def _in_use_then_quiet(engine, fake_ha, when=NINE, **over):
    """Someone was there at `when` and left: the look is up, the sensor has just gone off."""
    _setup(engine, fake_ha, when, led="off", sensor="on", **over)
    await engine.tick()
    engine.exec.forget_lutron_fades()  # the look's own slow fade has long landed
    await fake_ha.fire(SENSOR, "off")
    fake_ha.calls.clear()


async def _fading(engine, fake_ha, **over):
    await _in_use_then_quiet(engine, fake_ha, **over)
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"


async def test_empty_building_stays_dark(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    assert _sent(fake_ha) == []
    assert engine.only_occupied.record.state == "empty"


async def test_motion_picks_up_quickly(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    assert _sent(fake_ha) == [LOOK]  # pressed, not slowly faded
    assert engine.only_occupied.record.state == "in_use"
    assert _logged(engine, "In use (")
    await engine.tick()
    assert _sent(fake_ha) == [LOOK]


async def test_pickup_uses_the_motion_variant(engine, fake_ha):
    _setup(engine, fake_ha, datetime(2026, 9, 22, 3, 0, tzinfo=TZ))
    await engine.tick()
    assert engine.last_status.variant["key"] == "quiet"
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    assert engine.last_status.variant["key"] == "motion"
    assert engine.look_on.record["variant_key"] == "motion"


async def test_chapter_change_while_empty_sends_nothing(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    _freeze(engine, datetime(2026, 9, 22, 11, 50, tzinfo=TZ))
    await engine.tick()
    assert _sent(fake_ha) == []
    assert engine.look_on.record["chapter_id"] == "meal_lunch"


async def test_scheduled_change_while_in_use_still_fades_slowly(engine, fake_ha):
    _setup(engine, fake_ha, led="off", sensor="on")
    await engine.tick()
    fake_ha.calls.clear()
    fake_ha.lutron_scenes["scene.meal"] = LIGHTS
    _freeze(engine, datetime(2026, 9, 22, 13, 20, tzinfo=TZ))  # Daytime again after lunch
    await engine.tick()
    assert [c for c in _sent(fake_ha) if c[1] == "fade_to_scene"]


async def test_someone_who_comes_in_while_cadence_is_off_gets_no_look(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    assert engine.only_occupied.record.state == "empty"
    await engine.switch.off()
    await engine.tick()
    assert engine.only_occupied.record is None
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    assert _sent(fake_ha) == []


async def test_timeout_uses_the_band_for_now(engine, fake_ha):
    await _in_use_then_quiet(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=59))
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use" and _sent(fake_ha) == []
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"


async def test_short_band_at_night(engine, fake_ha):
    seven = datetime(2026, 9, 22, 7, 0, tzinfo=TZ)
    await _in_use_then_quiet(engine, fake_ha, seven)
    _freeze(engine, seven + timedelta(minutes=14))
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use"
    _freeze(engine, seven + timedelta(minutes=16))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"
    assert _logged(engine, "Quiet for 15 min")


async def test_motion_keeps_the_building_in_use(engine, fake_ha):
    await _in_use_then_quiet(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=50))
    await fake_ha.fire(SENSOR, "on")
    await fake_ha.fire(SENSOR, "off")
    _freeze(engine, NINE + timedelta(minutes=100))
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use"


async def test_dead_sensors_never_fade_off(engine, fake_ha):
    await _in_use_then_quiet(engine, fake_ha)
    await fake_ha.fire(SENSOR, "unavailable")
    for hours in (3, 4):
        _freeze(engine, NINE + timedelta(hours=hours))
        await engine.tick()
    assert engine.only_occupied.record.state == "in_use" and _sent(fake_ha) == []
    assert len(_logged(engine, "sensor is unavailable")) == 1


async def test_off_led_that_never_lights_is_not_activity(engine, fake_ha):
    _setup(engine, fake_ha, led="off")
    engine.only_occupied.record = PresenceRuntime(state="empty", since=NINE.isoformat(), last_activity=NINE.isoformat())
    await engine.tick()
    await engine.tick()
    assert engine.only_occupied.record.state == "empty" and not engine.hold.active and _sent(fake_ha) == []


async def test_hand_light_in_empty_building_is_held_not_replaced(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    _freeze(engine, datetime(2026, 9, 22, 11, 50, tzinfo=TZ))  # a new chapter starts while nobody is there
    await fake_ha.fire(OFF_LED, "off")  # someone switched a light on at the wall
    await engine.tick()
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active
    assert _sent(fake_ha) == []


async def test_lights_already_on_get_the_timeout(engine, fake_ha):
    _setup(engine, fake_ha, led="off")  # mode switched on with lights on and nobody on the sensors
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active and _sent(fake_ha) == []
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"


async def test_restart_keeps_state(engine, fake_ha, store):
    await _in_use_then_quiet(engine, fake_ha)
    again = Engine(fake_ha, store, engine.opts, lambda e: None)  # type: ignore[arg-type]
    again.on_connection(True)
    _freeze(again, NINE + timedelta(minutes=30))
    await again.tick()
    assert again.only_occupied.record.state == "in_use" and again.only_occupied.record.last_activity == NINE.isoformat()
    assert _sent(fake_ha) == []


async def test_template_without_presence_unchanged(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    assert engine.only_occupied.record is None and LOOK in fake_ha.calls


# ----------------------------------------------------------------------------- fade-off and coming back
async def test_quiet_building_fades_off_over_ten_minutes(engine, fake_ha):
    await _fading(engine, fake_ha)
    assert _sent(fake_ha) == [FADE_OFF]
    assert engine.only_occupied.record.snapshot == {"light.bar": 128, "light.lounge": 0, "switch.plug": "on"}
    assert _logged(engine, "Quiet for 60 min → fading off over 10 min")


async def test_fade_lands_on_off_scene_and_empties(engine, fake_ha):
    await _fading(engine, fake_ha)
    await fake_ha.emit_event("lutron_scene_fade_finished", {"job_id": 2, "scene": "scene.all_off", "entity_ids": LIGHTS})
    _freeze(engine, NINE + timedelta(minutes=71, seconds=10))
    await engine.tick()
    assert _sent(fake_ha) == [FADE_OFF, OFF]
    assert engine.only_occupied.record.state == "empty" and engine.exec.lutron_fades == {}
    await fake_ha.fire(OFF_LED, "on")
    await engine.tick()
    assert engine.only_occupied.record.led_confirmed and not engine.hold.active


async def test_motion_during_fade_brings_look_back(engine, fake_ha):
    await _fading(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=65))
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    stop = ("lutron_scene_fade", "stop", None, {"entity_id": sorted(LIGHTS)})
    assert _sent(fake_ha) == [FADE_OFF, stop, LOOK]
    assert engine.only_occupied.record.state == "in_use" and not engine.hold.active


async def test_motion_during_fade_restores_hand_levels(engine, fake_ha):
    await _in_use_then_quiet(engine, fake_ha)
    engine.hold.begin("dimmer moved")
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and engine.only_occupied.record.by_hand
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    sent = _sent(fake_ha)
    assert LOOK not in sent
    assert ("light", "turn_on", {"entity_id": ["light.bar"]}, {"brightness": 128, "transition": 2}) in sent
    assert ("light", "turn_off", {"entity_id": ["light.lounge"]}, {"transition": 2}) in sent
    assert ("switch", "turn_on", {"entity_id": ["switch.plug"]}, None) in sent
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active


async def test_hand_change_during_fade_stops_it(engine, fake_ha):
    await _fading(engine, fake_ha)
    t = NINE + timedelta(minutes=65)
    _freeze(engine, t)
    await fake_ha.emit_event("lutron_scene_fade_released", {"job_id": 2, "entity_id": "light.lounge", "reason": "override"})
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"  # still collecting what was changed
    _freeze(engine, t + timedelta(seconds=3))
    await engine.tick()
    sent = _sent(fake_ha)
    assert ("lutron_scene_fade", "stop", None, {"entity_id": sorted(LIGHTS)}) in sent
    assert ("light", "turn_on", {"entity_id": ["light.bar"]}, {"brightness": 128, "transition": 2}) in sent
    assert not [c for c in sent if c[0] == "light" and "light.lounge" in c[2]["entity_id"]]
    assert LOOK not in sent
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active


async def test_led_changes_during_fade_are_ignored(engine, fake_ha):
    await _fading(engine, fake_ha)
    await fake_ha.fire("switch.led_evening", "on")  # another all-off button lights as the building goes dark
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and not engine.hold.active


async def test_restart_mid_fade_still_lands(engine, fake_ha, store):
    await _fading(engine, fake_ha)
    again = Engine(fake_ha, store, engine.opts, lambda e: None)  # type: ignore[arg-type]
    again.on_connection(True)
    _freeze(again, NINE + timedelta(minutes=72))
    await again.tick()
    assert OFF in _sent(fake_ha) and again.only_occupied.record.state == "empty"


async def test_non_lutron_off_scene_fires_at_once(engine, fake_ha):
    await _in_use_then_quiet(engine, fake_ha, lutron=False)
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert _sent(fake_ha) == [OFF]
    assert engine.only_occupied.record.state == "empty"


async def test_manual_apply_brings_an_empty_building_into_use(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    assert await press(engine, None, None)
    assert engine.only_occupied.record.state == "in_use" and LOOK in _sent(fake_ha)
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use"


async def test_dry_run_sends_nothing(engine, fake_ha):
    _setup(engine, fake_ha, led="off", sensor="on")
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    await engine.tick()
    await fake_ha.fire(SENSOR, "off")
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off"
    _freeze(engine, NINE + timedelta(minutes=72))
    await engine.tick()
    assert engine.only_occupied.record.state == "empty"
    assert fake_ha.calls == []
    await asyncio.sleep(0)


# ----------------------------------------------------------------------------- days of their own, status
async def test_detached_day_keeps_the_mode(engine, fake_ha):
    _setup(engine, fake_ha)
    plan = planner.detach_day(engine, NINE.date())
    assert plan.presence and plan.presence.enabled and plan.presence.off_scene_id == "all_off"
    await engine.tick()
    assert engine.only_occupied.record.state == "empty" and _sent(fake_ha) == []
    plan.presence.enabled = False  # switched off for this day only
    engine.store.put(KIND_PLAN, plan.date, plan.model_dump())
    await engine.tick()
    assert engine.only_occupied.record is None


async def test_pasted_day_keeps_the_mode(engine, fake_ha):
    _setup(engine, fake_ha)
    (pasted,) = planner.copy_day(engine, NINE.date(), [NINE.date() + timedelta(days=1)])
    assert pasted.presence and pasted.presence.enabled


async def test_reset_day_follows_template_again(engine, fake_ha):
    _setup(engine, fake_ha)
    planner.detach_day(engine, NINE.date())
    plan = planner.reset_day(engine, NINE.date())
    assert plan is None or plan.presence is None


async def test_status_reports_presence(engine, fake_ha):
    await _in_use_then_quiet(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=10))
    await engine.tick()
    pr = engine.last_status.presence
    assert pr["state"] == "in_use" and pr["active"] is False and pr["timeout_minutes"] == 60
    assert pr["off_at"] == (NINE + timedelta(minutes=60)).isoformat()
    assert engine.last_status.motion["active"] is True
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    pr = engine.last_status.presence
    assert pr["state"] == "fading_off" and pr["fade_ends_at"] and pr["off_at"] is None


async def test_status_entity_has_presence(engine, fake_ha):
    from cadence.engine.reporting.publish import STATUS_ENTITY

    _setup(engine, fake_ha)
    await engine.tick()
    for _ in range(5):
        await asyncio.sleep(0)
    attrs = next(p for p in reversed(fake_ha.posted) if p[0] == STATUS_ENTITY)[2]
    assert attrs["presence"]["state"] == "empty" and "last_activity" not in attrs["presence"]
    _configure(engine, fake_ha)


async def test_status_without_the_mode_has_no_presence(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, NINE)
    await engine.tick()
    assert engine.last_status.presence is None


# ----------------------------------------------------------------------------- found in review
async def test_all_switched_off_by_hand_empties_the_building(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    await fake_ha.fire(OFF_LED, "off")  # a light flipped on where no sensor sees
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use" and engine.hold.active
    await fake_ha.fire(OFF_LED, "on")  # and flipped off again: everything is dark
    await engine.tick()
    assert engine.only_occupied.record.state == "empty" and not engine.hold.active
    await fake_ha.fire(SENSOR, "on")  # the next person through the door gets the look
    await engine.tick()
    assert _sent(fake_ha) == [LOOK]


async def test_pickup_is_not_undone_while_the_off_led_is_still_lit(engine, fake_ha):
    _setup(engine, fake_ha)
    await engine.tick()
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    await fake_ha.fire(SENSOR, "off")  # gone again before the keypad has reported the lights coming up
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use"


async def test_reconnect_mid_fade_motion_still_stops_the_fade(engine, fake_ha):
    await _fading(engine, fake_ha)
    engine.on_connection(True)  # Cadence lost track of the fade; Home Assistant is still running it
    await fake_ha.fire(SENSOR, "on")
    await engine.tick()
    stop = ("lutron_scene_fade", "stop", None, {"entity_id": sorted(LIGHTS)})
    assert _sent(fake_ha) == [FADE_OFF, stop, LOOK]


async def test_reconnect_mid_fade_hand_change_still_stops_it(engine, fake_ha):
    await _fading(engine, fake_ha)
    engine.on_connection(True)
    t = NINE + timedelta(minutes=65)
    _freeze(engine, t)
    await fake_ha.emit_event("lutron_scene_fade_released", {"job_id": 2, "entity_id": "light.lounge", "reason": "override"})
    _freeze(engine, t + timedelta(seconds=3))
    await engine.tick()
    sent = _sent(fake_ha)
    assert ("lutron_scene_fade", "stop", None, {"entity_id": sorted(LIGHTS)}) in sent
    assert OFF not in sent and engine.only_occupied.record.state == "in_use" and engine.hold.active


async def test_mode_starting_with_someone_in_a_dark_building_lights_it(engine, fake_ha):
    _setup(engine, fake_ha, led="on", sensor="on")
    await engine.tick()
    assert _sent(fake_ha) == [LOOK] and engine.only_occupied.record.state == "in_use"


async def test_a_change_during_a_tick_is_not_slept_through(engine, store, fake_ha):
    site = Site(fake_ha, store, engine.opts, lambda e: None)  # (whose loop is the one that runs)
    engine = site.main
    _setup(engine, fake_ha)
    real, ticks = engine.tick, []

    async def tick():
        ticks.append(1)
        if len(ticks) == 1:
            engine.wake()  # a sensor changed while this tick was running
        await real()

    engine.tick = tick  # type: ignore[method-assign]
    site.start()
    await asyncio.sleep(0.3)
    await site.stop()
    assert 2 <= len(ticks) <= 4  # picked up at once, and no busy loop


# ----------------------------------------------------------------------------- keeps it awake
AWAKE = "binary_sensor.kitchen"


async def _lit_then_quiet(engine, fake_ha, awake="on"):
    """Someone was in the building at nine and has left the watched rooms; the kitchen sensor is `awake`."""
    await _in_use_then_quiet(engine, fake_ha, keep_awake=AWAKE)
    await fake_ha.fire(AWAKE, awake)
    fake_ha.calls.clear()


async def test_keep_awake_sensor_holds_off_the_fade(engine, fake_ha):
    await _lit_then_quiet(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=90))  # half an hour past the timeout, someone still in the kitchen
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use" and _sent(fake_ha) == []
    await fake_ha.fire(AWAKE, "off")  # they leave: the usual timeout runs from now
    _freeze(engine, NINE + timedelta(minutes=149))
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use" and _sent(fake_ha) == []
    _freeze(engine, NINE + timedelta(minutes=151))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and _sent(fake_ha) == [FADE_OFF]


async def test_keep_awake_sensor_never_lights_an_empty_building(engine, fake_ha):
    _setup(engine, fake_ha, keep_awake=AWAKE)
    await engine.tick()
    assert engine.only_occupied.record.state == "empty"
    await fake_ha.fire(AWAKE, "on")
    await engine.tick()
    await engine.tick()
    assert engine.only_occupied.record.state == "empty" and _sent(fake_ha) == []
    assert engine.last_status.presence["active"] is False


async def test_keep_awake_sensor_during_the_fade_brings_the_look_back(engine, fake_ha):
    await _fading(engine, fake_ha, keep_awake=AWAKE)
    fake_ha.calls.clear()
    await fake_ha.fire(AWAKE, "on")
    await engine.tick()
    assert engine.only_occupied.record.state == "in_use" and engine.only_occupied.record.cause == AWAKE
    assert _sent(fake_ha) == [("lutron_scene_fade", "stop", None, {"entity_id": sorted(LIGHTS)}), LOOK]


async def test_keep_awake_sensor_that_is_unavailable_does_not_block_the_fade(engine, fake_ha):
    await _lit_then_quiet(engine, fake_ha, awake="unavailable")
    _freeze(engine, NINE + timedelta(minutes=61))
    await engine.tick()
    assert engine.only_occupied.record.state == "fading_off" and not engine.only_occupied.record.sensor_down


async def test_keep_awake_change_wakes_the_engine_and_counts_as_activity(engine, fake_ha):
    await _lit_then_quiet(engine, fake_ha)
    await engine.tick()
    assert AWAKE in engine.only_occupied.members
    _freeze(engine, NINE + timedelta(minutes=40))
    await fake_ha.fire(AWAKE, "off")  # between ticks: they were there until this moment
    assert engine.only_occupied.record.last_activity == (NINE + timedelta(minutes=40)).isoformat()


async def test_status_says_what_keeps_the_building_awake(engine, fake_ha):
    await _lit_then_quiet(engine, fake_ha)
    _freeze(engine, NINE + timedelta(minutes=10))
    await engine.tick()
    pr = engine.last_status.presence
    assert pr["state"] == "in_use" and pr["active"] is True and pr["off_at"] is None
    assert pr["kept_awake_by"] == AWAKE
    await fake_ha.fire(AWAKE, "off")
    await engine.tick()
    pr = engine.last_status.presence
    assert pr["active"] is False and pr["kept_awake_by"] is None
    assert pr["off_at"] == (NINE + timedelta(minutes=70)).isoformat()


async def test_everything_switched_off_by_hand_empties_despite_the_kitchen(engine, fake_ha):
    await _lit_then_quiet(engine, fake_ha)
    await engine.tick()
    await fake_ha.fire(OFF_LED, "on")  # the last light in the watched rooms was switched off at the wall
    await engine.tick()
    assert engine.only_occupied.record.state == "empty"


def test_block_without_a_keep_awake_sensor_loads():
    assert PresenceConfig(**_block()).keep_awake is None
    assert PresenceConfig(**_block(keep_awake="group:kitchen")).keep_awake == "group:kitchen"
    assert PresenceConfig(**_block(keep_awake="")).keep_awake is None
