"""What changing today to each template would mean: whether it runs only when occupied."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from cadence.engine.engine import KIND_TEMPLATE

from .test_engine import TZ, _freeze
from .test_publish import STATUS_ENTITY, _last, _settle
from .test_storylines_api import _site_client
from .test_template_command import _templates, _vacant_mode

NINE = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)


def _one_only_when_occupied(engine, fake_ha):
    """"standard_day" runs only when occupied, "occupied" does not."""
    _templates(engine, fake_ha)
    _vacant_mode(engine, fake_ha)
    _freeze(engine, NINE)


def test_outlook_says_which_template_runs_only_when_occupied(engine, fake_ha):
    _one_only_when_occupied(engine, fake_ha)
    assert engine.template_outlook(engine.settings()) == {"standard_day": {"occupied_only": True}, "occupied": {"occupied_only": False}}


async def test_status_templates_carry_the_outlook(engine, fake_ha):
    _one_only_when_occupied(engine, fake_ha)
    await engine.tick()
    await _settle()
    _, _, attrs = _last(fake_ha, STATUS_ENTITY)
    got = {t["id"]: t["occupied_only"] for t in attrs["templates"]}
    assert got["occupied"] is False
    assert len(json.dumps(attrs)) <= 14000


def test_outlook_route(store, fake_ha, tmp_path):
    _, c = _site_client(store, fake_ha, tmp_path)
    assert set(c.get("/api/template-outlook").json()) == {t["id"] for t in c.get("/api/templates").json()}


# ----------------------------------------------------------------------------- the outlook writes nothing
BROKEN = {
    "enabled": True,
    "sensor": "binary_sensor.motion",
    "timeouts": [{"start": "00:00", "minutes": 60}],
    "off_scene_id": "gone",  # an off scene that no longer exists: run only when occupied cannot run
    "fade_off_minutes": 10,
}


async def _warnings_in_six_ticks(engine, fake_ha, template_id: str) -> int:
    _templates(engine, fake_ha)  # today runs "standard_day", the default
    t = engine.store.get(KIND_TEMPLATE, template_id)
    t["presence"] = BROKEN
    engine.store.put(KIND_TEMPLATE, template_id, t)
    for n in range(6):
        _freeze(engine, NINE + timedelta(seconds=5 * n))
        await engine.tick()
        await _settle()
    return len([e for e in engine.store.recent_log(500) if "Run only when occupied is switched on but" in e["message"]])


async def test_a_broken_template_that_does_not_run_today_writes_no_warning(engine, fake_ha):
    assert await _warnings_in_six_ticks(engine, fake_ha, "occupied") == 0
    assert engine.template_outlook(engine.settings())["occupied"]["occupied_only"] is False


async def test_a_broken_template_that_runs_today_warns_once(engine, fake_ha):
    assert await _warnings_in_six_ticks(engine, fake_ha, "standard_day") == 1


async def test_a_failing_outlook_does_not_stop_the_status_entity(engine, fake_ha, monkeypatch, caplog):
    _templates(engine, fake_ha)

    def broken(s):
        raise RuntimeError("no outlook today")

    monkeypatch.setattr(engine, "template_outlook", broken)
    with caplog.at_level(logging.WARNING):
        for n in range(2):
            _freeze(engine, NINE + timedelta(seconds=5 * n))
            await engine.tick()
            await _settle()
    _, _, attrs = _last(fake_ha, STATUS_ENTITY)
    assert {t["id"] for t in attrs["templates"]} == {"occupied", "standard_day"}
    assert all("occupied_only" not in t for t in attrs["templates"])  # the entries, without what a switch would do
    warned = [r for r in caplog.records if r.levelno >= logging.WARNING and "outlook" in r.getMessage()]
    assert len(warned) == 1
