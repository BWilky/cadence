"""The day journal in the engine: what happened today, as typed events each stamped with the band that holds from then on."""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from cadence.config import Options
from cadence.engine.engine import KIND_TEMPLATE, Engine
from cadence.models import Template

from .test_away import SENSOR as AWAY_SENSOR
from .test_away import _setup as away_setup
from .test_engine import _configure, _freeze
from .test_presence import SENSOR, _setup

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


async def test_auto_off_and_on_are_events(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    engine.set_auto_override("off")
    await engine.tick()
    engine.set_auto_override("on")
    await engine.tick()
    assert [(e["on"], e["band"]) for e in engine.last_status.events if e["type"] == "auto"] == [(False, "off"), (True, "lit")]


async def test_restart_keeps_the_day_and_marks_it_once(engine, fake_ha, store, tmp_path):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    again = Engine(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)
    again._on_connection(True)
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
    engine._begin_hold("switch.led_evening turned off by hand")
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
    assert engine.presence.state == "empty"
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
    for k in list(engine.expected_leds):
        engine.expected_leds[k] = (engine.expected_leds[k][0], time.time() - 1)
    await fake_ha.fire("switch.led_day_sunny", "off")  # someone turns the look off at a keypad
    await engine.tick()
    assert kinds(engine)[-1] == ("hold", "hold")
    e = engine.last_status.events[-1]
    assert "led_day_sunny" in e["reason"] and e["until"] == engine.last_status.next_chapter["at"]
    assert await engine.handle_command({"command": "resume"})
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
    assert engine.away is not None
    await _flap_then_steady(engine, fake_ha, AWAY_SENSOR, "away", "off")
