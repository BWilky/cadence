"""The day journal in the engine: what happened today, as typed events each stamped with the band that holds from then on."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from cadence.config import Options
from cadence.engine.engine import KIND_TEMPLATE, Engine
from cadence.models import Template

from .test_engine import _configure, _freeze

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
