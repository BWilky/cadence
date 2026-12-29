"""sensor.cadence_sky: whether it is dark or light outside, as Cadence's looks read it, for a site's own automations. Posted when
that answer changes, not with every reading."""

from __future__ import annotations

from datetime import timedelta

import pytest

from cadence.engine import engine as engine_module
from cadence.engine.engine import Engine
from cadence.engine.publish import CHAPTER_ENTITY, DAYS_ENTITY, STATUS_ENTITY, build_sky, sky_entity_id
from cadence.seed import load_seed

from .conftest import FakeHA, make_engine
from .test_chapter_ends import _tick
from .test_engine import _configure
from .test_publish import _settle
from .test_quiet_end import at
from .test_site_storylines import _exterior, _pass
from .test_site_storylines import _site as _a_site
from .test_sky_engine import quick
from .test_storylines import _storyline

SKY, EXTERIOR_SKY = "sensor.cadence_sky", "sensor.cadence_exterior_sky"


def _posts(ha: FakeHA, eid: str = SKY) -> list[tuple[str, dict]]:
    return [(state, attrs) for e, state, attrs in getattr(ha, "posted", []) if e == eid]


def _outside(ha: FakeHA, lux: str, elevation: float) -> None:
    ha.set("sensor.lux", lux, device_class="illuminance")
    ha.set("sun.sun", "above_horizon" if elevation > 0 else "below_horizon", elevation=elevation)


async def _look(e: Engine, when) -> None:
    await _tick(e, when)
    await _settle()


@pytest.fixture
def site(store, fake_ha, tmp_path) -> Engine:
    """The starter site in a fixed zone, its light sensor followed with no smoothing: levels Dark, Cloudy and Sunny."""
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    e = make_engine(store, fake_ha, tmp_path)
    _configure(e, fake_ha)
    quick(e)
    return e


def test_the_entity_says_dark_for_the_first_level_and_light_for_any_other():
    at_ten = {"lux": 0.4, "elevation": -7.26, "source": "sensor", "since": "2026-09-22T20:10:00-07:00"}
    assert build_sky("dark", level="Dark", level_key="dark", **at_ten) == {
        SKY: (
            "dark",
            {
                "friendly_name": "Cadence sky",
                "icon": "mdi:weather-night",
                "level": "Dark",
                "level_key": "dark",
                "lux": 0,
                "elevation": -7.3,
                "source": "sensor",
                "since": "2026-09-22T20:10:00-07:00",
            },
        )
    }
    nothing_read = {"lux": None, "elevation": None, "source": "sun", "since": "2026-09-22T20:10:00-07:00"}
    state, attrs = build_sky("unknown", level=None, level_key=None, **nothing_read)[SKY]
    assert state == "unknown" and [attrs[k] for k in ("level", "level_key", "lux", "elevation")] == [None] * 4


async def test_it_says_what_the_looks_go_by(site, fake_ha):
    """Dark for the first level alone. Another level is another answer, though it is light in both."""
    moments = ((at("20:10"), "0", -7.26), (at("20:20"), "2", -5.0), (at("09:00", 23), "150", 20.0), (at("12:00", 23), "20000.4", 40.0))
    for when, lux, elevation in moments:
        _outside(fake_ha, lux, elevation)
        await _look(site, when)
    found = [(state, a["level"], a["level_key"], a["lux"], a["elevation"], a["since"]) for state, a in _posts(fake_ha)]
    assert found == [
        ("dark", "Dark", "dark", 0, -7.3, "2026-09-22T20:10:00-07:00"),
        ("light", "Cloudy", "cloudy", 150, 20.0, "2026-09-23T09:00:00-07:00"),
        ("light", "Sunny", "sunny", 20000, 40.0, "2026-09-23T12:00:00-07:00"),
    ]


async def test_it_is_built_again_only_when_its_answer_changes(site, fake_ha):
    """Twenty ticks of a light and a sun that move within one level are one post, with the readings of the first."""
    for n in range(20):
        _outside(fake_ha, str(600 + 10 * n), 20 + n / 10)
        await _look(site, at("09:00") + timedelta(minutes=n))
    assert site.last_status.sky["lux"] == 790
    (state, attrs) = _posts(fake_ha)[0]
    assert len(_posts(fake_ha)) == 1 and (state, attrs["lux"], attrs["elevation"]) == ("light", 600, 20.0)
    assert attrs["since"] == "2026-09-22T09:00:00-07:00"
    _outside(fake_ha, "100", 25.0)
    await _look(site, at("09:20"))
    state, attrs = _posts(fake_ha)[1]
    assert (state, attrs["level_key"], attrs["lux"], attrs["elevation"]) == ("light", "cloudy", 100, 25.0)
    assert attrs["since"] == "2026-09-22T09:20:00-07:00"


async def test_it_says_sun_while_the_sensor_is_not_followed(site, fake_ha):
    s = site.settings()
    s.sky.smooth_minutes = 15  # (how long a dropout is waited for)
    site.save_settings(s)
    _outside(fake_ha, "150", 20.0)
    await _look(site, at("09:00"))
    fake_ha.set("sensor.lux", "unavailable")
    for hhmm in ("09:01", "09:10"):
        await _look(site, at(hhmm))
    assert [(state, a["source"]) for state, a in _posts(fake_ha)] == [("light", "sensor")]  # still waiting for it
    await _look(site, at("09:20"))
    state, attrs = _posts(fake_ha)[-1]
    assert (state, attrs["source"], attrs["level_key"], attrs["lux"], attrs["elevation"]) == ("light", "sun", "cloudy", None, 20.0)
    _outside(fake_ha, "160", 21.0)
    await _look(site, at("09:30"))
    state, attrs = _posts(fake_ha)[-1]
    assert (state, attrs["source"], attrs["lux"]) == ("light", "sensor", 160) and len(_posts(fake_ha)) == 3


async def test_with_no_light_sensor_it_is_the_suns_answer(site, fake_ha):
    s = site.settings()
    s.sky.lux_entity = None
    site.save_settings(s)
    _outside(fake_ha, "500", 30.0)
    await _look(site, at("12:00"))
    _outside(fake_ha, "500", -10.0)
    await _look(site, at("21:00"))
    found = [(state, a["source"], a["lux"], a["elevation"]) for state, a in _posts(fake_ha)]
    assert found == [("light", "sun", None, 30.0), ("dark", "sun", None, -10.0)]


async def test_a_reconnect_posts_it_again_as_it_was(site, fake_ha):
    _outside(fake_ha, "600", 30.0)
    await _look(site, at("12:00"))
    fake_ha.connected.clear()
    site._on_connection(False)
    await _look(site, at("12:05"))
    assert len(_posts(fake_ha)) == 1  # nothing is posted while Home Assistant is away
    fake_ha.connected.set()
    site._on_connection(True)
    _outside(fake_ha, "700", 31.0)
    await _look(site, at("12:10"))
    first, again = _posts(fake_ha)
    assert again == first


async def test_one_that_cannot_be_built_stops_neither_the_tick_nor_the_other_entities(site, fake_ha, monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("no sky")

    _outside(fake_ha, "600", 30.0)
    with monkeypatch.context() as m:
        m.setattr(engine_module, "build_sky", broken)
        await _look(site, at("12:00"))
    assert set(fake_ha.made) == {STATUS_ENTITY, CHAPTER_ENTITY, DAYS_ENTITY}
    await _look(site, at("12:05"))
    assert [state for state, _ in _posts(fake_ha)] == ["light"]  # there as soon as it can be built


@pytest.fixture
def two_storylines(site, store, fake_ha, tmp_path) -> tuple[Engine, Engine]:
    return site, _storyline(store, fake_ha, tmp_path)


async def test_another_storyline_has_its_own_under_its_own_id(two_storylines, fake_ha):
    assert (sky_entity_id("main"), sky_entity_id("exterior")) == (SKY, EXTERIOR_SKY)
    _outside(fake_ha, "0", -10.0)
    for e in two_storylines:
        await _look(e, at("21:00"))
    ((state, attrs),) = _posts(fake_ha)
    ((their_state, theirs),) = _posts(fake_ha, EXTERIOR_SKY)
    assert (state, attrs["friendly_name"]) == ("dark", "Cadence sky")
    assert (their_state, theirs) == ("dark", {**attrs, "friendly_name": "Cadence sky (Exterior)"})


async def test_it_is_unavailable_after_a_stop_and_removed_with_its_storyline(store, fake_ha, tmp_path):
    site = _a_site(store, fake_ha, tmp_path)
    await _exterior(site, fake_ha)
    await _pass(site)
    assert {SKY, EXTERIOR_SKY} <= set(fake_ha.made)
    await site.change("exterior", name="Outside")  # a new name reaches it with the others, and only the name differs
    await _pass(site)
    (state, before), (same, after) = _posts(fake_ha, EXTERIOR_SKY)
    assert same == state and after == {**before, "friendly_name": "Cadence sky (Outside)"}
    await site.remove("exterior")
    assert EXTERIOR_SKY not in fake_ha.made and ("DELETE", f"/states/{EXTERIOR_SKY}", None) in fake_ha.rest_calls
    assert fake_ha.made[SKY][0] == "light"
    await site.stop()
    assert fake_ha.made[SKY][0] == "unavailable" == fake_ha.made[STATUS_ENTITY][0]
    assert set(fake_ha.made[SKY][1]) == {"friendly_name", "icon"}
    assert not [p for p in _posts(fake_ha, EXTERIOR_SKY) if p[0] == "unavailable"]
