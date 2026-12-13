"""Run only when occupied: lights off while the building is empty, the look on activity, a slow fade-off after."""

from __future__ import annotations

from datetime import time
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.routes import build_router
from cadence.engine.engine import KIND_SCENE, KIND_TEMPLATE
from cadence.engine.presence import timeout_minutes
from cadence.models import CadenceScene, PresenceConfig, Template, TimeoutBand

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
