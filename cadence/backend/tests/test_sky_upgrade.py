"""Upgrading from 0.11: the first start on the stored documents 0.11 left sends nothing and raises nothing."""

from __future__ import annotations

from datetime import datetime

import pytest

from cadence.engine.engine import KIND_SETTINGS, KIND_TEMPLATE
from cadence.models import Variant, VariantCondition
from cadence.store import KIND_RUNTIME
from tests.conftest import make_engine
from tests.test_engine import TZ, _configure, _freeze


def _dark_or_else_light(engine):
    """Daytime as the building's templates have it: Dark when `light: dark`, else a fallback Light."""
    tmpl = engine.templates()[engine.settings().default_template_id]
    ch = next(c for c in tmpl.chapters if c.id == "daytime_am")
    ch.variants = [
        Variant(key="dark", label="Dark", when=VariantCondition(light="dark"), scene_ids=["evening_dark"]),
        Variant(key="light", label="Light", when=VariantCondition(), scene_ids=["day_sunny"]),
    ]
    engine.store.put(KIND_TEMPLATE, tmpl.id, tmpl.model_dump())


def _as_0_11_left_it(store):
    """Settings at schema 1 with the old thresholds, a runtime with no `sky`, an applied record with no `sky`."""
    raw = store.get(KIND_SETTINGS, "main")
    sky = raw["sky"]
    for k in ("levels", "smooth_minutes", "min_stay_minutes", "quiet_end_minutes", "no_sensor_level", "light_elevation", "window_elevation"):
        sky.pop(k, None)
    sky.update(dark_lux=30, sunny_lux=400, hysteresis_pct=15, min_dwell_minutes=10)
    raw["schema_version"] = 1
    store.put(KIND_SETTINGS, "main", raw)
    rt = store.get(KIND_RUNTIME, "state")
    rt.pop("sky", None)
    if rt.get("applied"):
        rt["applied"].pop("sky", None)
    store.put(KIND_RUNTIME, "state", rt)


@pytest.mark.parametrize("lux, look", [("500", "light"), ("5", "dark"), ("28", "dark"), ("33", "light")])
@pytest.mark.parametrize(
    "ran, restart",
    [((9, 0), (9, 1)), ((11, 0), (11, 20))],  # mid-chapter; inside the last half hour before Daytime Meal at 11:45
    ids=["mid-chapter", "quiet-end"],
)
async def test_the_first_start_after_the_upgrade_sends_nothing(store, fake_ha, tmp_path, engine, lux, look, ran, restart):
    _configure(engine, fake_ha)
    _dark_or_else_light(engine)
    fake_ha.set("sensor.lux", lux)
    _freeze(engine, datetime(2026, 9, 22, *ran, tzinfo=TZ))
    await engine.tick()  # 0.11 ran the look
    assert engine.look_on.record["variant_key"] == look
    n = len(fake_ha.calls)
    _as_0_11_left_it(store)

    again = make_engine(store, fake_ha, tmp_path, connect=False)
    assert again.settings().schema_version == 3
    assert [(lv.key, lv.low, lv.high) for lv in again.settings().sky.levels] == [("dark", None, None), ("cloudy", 10, 90), ("sunny", 300, 500)]
    hour, minute = restart
    _freeze(again, datetime(2026, 9, 22, hour, minute, tzinfo=TZ))
    states, fake_ha.states = fake_ha.states, {}
    fake_ha.connected.clear()
    await again.tick()  # before Home Assistant answers
    fake_ha.states = states
    fake_ha.connected.set()
    again.on_connection(True)
    for later in (1, 2, 10):
        _freeze(again, datetime(2026, 9, 22, hour, minute + later, tzinfo=TZ))
        await again.tick()
    assert fake_ha.calls[n:] == []
    assert again.last_status.variant["key"] == look
