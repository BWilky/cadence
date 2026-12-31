"""A chapter that starts by the sun can start up to three hours sooner when the light sensor says it is dark (or light) enough:
the sun time stays the latest it starts. The light must be trusted (steady on every reading for a whole smoothing time, and a
report within the smoothing time), Home Assistant connected and the building's place known. Once started it is remembered
as a waiting start is (`triggered`, under its day), so a restart keeps it started. A template with no start by light never
runs a line of the new step past its first test.

The building's clock here is a fixed offset, UTC-7 (`Etc/GMT+7`), so no time below depends on a machine's time-zone data: on
2026-09-22 its dusk is at 19:43 (the window opens at 16:43) and sunrise at 07:01; the next morning's dawn is at 06:30 (worked out
by the sun alone, and asserted from the schedule in `test_the_day_is_as_the_tests_say`)."""

from __future__ import annotations

import contextlib
import copy
import inspect
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

from cadence.engine import engine as engine_module
from cadence.engine.engine import Engine
from cadence.engine.timetable.starts import Starts
from cadence.engine.today import Moment, Today
from cadence.models import ChapterOverride, ChapterStart, Variant
from cadence.store import KIND_RUNTIME

from . import test_chapter_ends as ends
from .conftest import make_engine
from .test_after_midnight import LATE, _night, marked
from .test_chapter_ends import CLOUDY, SUNNY, D, _ch, _chapter, _fresh, _journal, _logged, _template, _tick, clock, first_start, utc
from .test_default_chapter import _plan
from .test_engine import _configure, _freeze
from .test_publish import CHAPTER_ENTITY, CHAPTER_KEYS_0_23, STATUS_ENTITY, STATUS_KEYS_0_23, TIMELINE_ROW_KEYS, _last, _settle, _with_ends

ZONE = "Etc/GMT+7"  # the building's time zone in these tests: UTC-7 all year, in every time-zone database
FIXED = timezone(timedelta(hours=-7))
SUN_TIME = "2026-09-22T19:43:20"  # Dusk's sun time, to the second, in the building (see `test_the_day_is_as_the_tests_say`)
DUSK_FADE = ("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.evening", "duration": 600})
DUSK_ALT = ("lutron_scene_fade", "fade_to_scene", None, {"scene": "scene.day_cloudy", "duration": 600})
NIGHT = CLOUDY  # Night, 22:00


def at(h, m=0, day=22) -> datetime:
    """A time on the building's clock (UTC-7)."""
    return datetime(2026, 9, day, h, m, tzinfo=FIXED)


@pytest.fixture
def fake_ha(fake_ha):
    """The shared stand-in for Home Assistant, with the building on a fixed UTC-7 clock."""
    fake_ha.config["time_zone"] = ZONE
    return fake_ha


def _fixed_clock(engine, ha) -> None:
    """An engine made with another stand-in (`_fresh`): put its building on the fixed UTC-7 clock."""
    ha.config["time_zone"] = ZONE
    engine.on_connection(True)


def dusk(light_lux: float | None = 40, not_before: str | None = None) -> ChapterStart:
    return ChapterStart(kind="sun", sun_event="dusk", light_lux=light_lux, light_not_before=not_before)


def _dusk_day(engine, fake_ha, start: ChapterStart | None = None, **dusk_fields) -> None:
    """Daytime 08:00 (scene.day_sunny), Dusk by the sun at dusk with a light level of 40 lx (its default look scene.evening,
    over a 10-minute fade; another look, `alt`, on scene.day_cloudy), Night 22:00 (scene.day_cloudy). The light sensor is `sensor.lux`."""
    _configure(engine, fake_ha)
    looks = [Variant(key="alt", label="Alt", scene_ids=["day_cloudy"]), Variant(key="on", label="On", scene_ids=["evening_dark"])]
    _template(
        engine,
        _ch("daytime", clock("08:00")),
        _ch("dusk", start or dusk(), variants=looks, fade_minutes=10, **dusk_fields),
        _ch("night", clock("22:00"), "day_cloudy"),
    )
    fake_ha.lutron_scenes = {"scene.evening": ["light.porch"], "scene.day_cloudy": ["light.porch"]}


@pytest.fixture(autouse=True)
def _a_start_by_light_is_the_chapter(monkeypatch):
    """Every test here: on the tick Activity says a chapter started by light, that chapter is the status's chapter at the end
    of the tick, and its row says `by: "light"`. (Nothing is said that does not happen.)"""
    real = Engine.tick

    async def tick(self) -> None:
        n = len(getattr(self, "events", []))
        await real(self)
        for e in getattr(self, "events", [])[n:]:
            message = e["entry"]["message"] if e.get("type") == "log" else ""
            if " started by light: " in message:
                name = message.split("'")[1]
                st = self.last_status
                assert st.chapter is not None and st.chapter["name"] == name and st.chapter["start"] == st.now, (
                    f"said {message!r} at {st.now}, but the chapter is {st.chapter}"
                )
                row = next((r for r in st.timeline if r.chapter_id == st.chapter["id"] and not r.tail), None)  # (today's own)
                assert row is None or row.by == "light", f"said {message!r}, but its row is {row}"

    monkeypatch.setattr(Engine, "tick", tick)


def _lux(fake_ha, value: float, age_s: float = 0) -> None:
    fake_ha.set("sensor.lux", str(value), _age_s=age_s, device_class="illuminance")


def _minutes(start: datetime, end: datetime, step: int = 1):
    when = start
    while when <= end:
        yield when
        when += timedelta(minutes=step)


async def _walk(engine, start: datetime, end: datetime, step: int = 1) -> list[tuple[datetime, list]]:
    """Tick every `step` minutes from `start` to `end`: each tick's time and the calls it made."""
    return [(when, await _tick(engine, when)) for when in _minutes(start, end, step)]


def _scenes(calls: list) -> list:
    return [c for c in calls if c[0] == "scene" or (c[0] == "lutron_scene_fade" and c[1] == "fade_to_scene")]


def _messages(engine) -> list[str]:
    return [e["entry"]["message"] for e in engine.events if e.get("type") == "log"]


def _by_light(engine) -> list[str]:
    return _logged(engine, "started by light")


async def _chapters(engine, start: datetime, end: datetime, step: int = 1) -> list[tuple[datetime, str | None, list]]:
    """Tick every `step` minutes: each tick's time, the chapter current after it and the scenes it sent."""
    out = []
    for when in _minutes(start, end, step):
        calls = await _tick(engine, when)
        out.append((when, _chapter(engine), _scenes(calls)))
    return out


def _started_at(walked: list[tuple[datetime, str | None, list]], cid: str) -> datetime | None:
    return next((when for when, chapter, _ in walked if chapter == cid), None)


# ----------------------------------------------------------------------------------------------- the day


async def test_the_day_is_as_the_tests_say(engine, fake_ha):
    _dusk_day(engine, fake_ha)
    rows = {r.chapter_id: r for r in engine.rows.resolve(date(2026, 9, 22), engine.settings())[2]}
    sun = datetime.fromisoformat(rows["dusk"].start)
    assert engine.place.tz().key == ZONE and sun.isoformat().startswith(SUN_TIME) and sun.utcoffset() == timedelta(hours=-7)
    assert datetime.fromisoformat(rows["dusk"].light_from) == sun - timedelta(hours=3)
    assert not rows["dusk"].pending_condition
    sun = engine.place.sun()
    assert sun.resolve(date(2026, 9, 22), "sunrise", None, "rising", 0).strftime("%H:%M") == "07:01"
    assert sun.resolve(date(2026, 9, 23), "dawn", None, "rising", 0).strftime("%H:%M") == "06:30"


# ----------------------------------------------------------------------------------------------- the promise


def _gate(fn) -> set[int]:
    """The lines of `fn`'s first test: the line that asks whether any row is a light start, and its `return`."""
    lines, first = inspect.getsourcelines(fn)
    i = next((i for i, line in enumerate(lines) if "if not any(" in line), None)
    assert i is not None, f"the first test of {fn.__qualname__} (`if not any(...)`) is not where the spy looks for it: update `_gate`"
    return {first + i, first + i + 1}


@contextlib.contextmanager
def _lines_run(fn):
    """Every line of `fn` that runs while inside, in order (sys.monitoring, on `fn`'s own code only), and each call."""
    mon = sys.monitoring
    tool = next(i for i in (3, 4) if mon.get_tool(i) is None)
    code = fn.__code__
    seen: dict[str, list] = {"lines": [], "calls": []}
    mon.use_tool_id(tool, "start-by-light spy")
    mon.register_callback(tool, mon.events.LINE, lambda c, line: seen["lines"].append(line) if c is code else None)
    mon.register_callback(
        tool, mon.events.PY_START, lambda c, off: seen["calls"].append(sys._getframe(1).f_back.f_code.co_name) if c is code else None
    )
    mon.set_local_events(tool, code, mon.events.LINE | mon.events.PY_START)
    try:
        yield seen
    finally:
        mon.set_local_events(tool, code, 0)
        mon.register_callback(tool, mon.events.LINE, None)
        mon.register_callback(tool, mon.events.PY_START, None)
        mon.free_tool_id(tool)


async def _a_night_with_a_restart(tmp_path) -> None:
    """The previous release's night template (Overnight 23:30, Late marked after midnight at 01:00, Morning 07:00), from the
    evening through a restart at 00:45 to the next morning."""
    eng, ha, store = _fresh(tmp_path, "night")
    _fixed_clock(eng, ha)
    _night(eng, ha)
    for when in (at(18, 0), at(23, 35), at(0, 30, day=23)):
        await _tick(eng, when)
    await eng.stop()
    eng = make_engine(store, ha, tmp_path)
    for when in (at(0, 45, day=23), at(1, 0, day=23), at(1, 30, day=23), at(7, 0, day=23)):
        await _tick(eng, when)
    assert _chapter(eng) == "morning"
    await eng.stop()


@pytest.mark.skipif(sys.version_info < (3, 12), reason="the spy needs sys.monitoring, which Python has from 3.12")
async def test_a_template_with_no_light_start_never_arms_one(engine, fake_ha, tmp_path):
    """What this proves: on the seed template through a whole day (a sensor start, a manual hold, a restart, a chapter hold,
    midnight), on a template carried over from yesterday, and on the night template of the previous release (a row marked after
    midnight, the night's step, a restart), the new step is called on every tick and from the night's step, and no line of it
    past its first test ever runs. A positive control shows the spy sees the lines past it when a row is a light start."""
    gate = _gate(Starts._arm_light)
    with _lines_run(Starts._arm_light) as seen:
        for late in (False, True):
            await ends._whole_day(tmp_path, f"seed{late}", late=late)
        await _a_night_with_a_restart(tmp_path)
    assert seen["calls"].count("_the_day") > 100 and "_the_night" in seen["calls"]
    assert seen["lines"] and set(seen["lines"]) <= gate
    _dusk_day(engine, fake_ha)
    _lux(fake_ha, 30)
    with _lines_run(Starts._arm_light) as control:
        await _walk(engine, at(17, 30), at(17, 45))
    assert set(control["lines"]) - gate  # (the spy sees what runs past the gate)
    assert _chapter(engine) == "dusk"


# ----------------------------------------------------------------------------------------------- starting by light


async def test_dusk_starts_sooner_when_it_is_dark_enough(engine, fake_ha):
    """30 lx from 17:30 (the window is open from 16:43): the reading is trusted once it has been steady a whole smoothing time
    (15 minutes), so Dusk starts at 17:45; its look goes out once, over its own fade; Activity says so before the usual line;
    the journal's chapter event says by light; the status says it started at 17:45, and showed the sun time until then."""
    _dusk_day(engine, fake_ha)
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(17, 44))
    assert {c for _, c, _ in walked} == {"daytime"} and engine.remembered.triggered == {}
    assert engine.last_status.next_chapter["id"] == "dusk" and engine.last_status.next_chapter["at"].startswith(SUN_TIME)
    said = len(engine.events)
    calls = await _tick(engine, at(17, 45))
    assert _scenes(calls) == [DUSK_FADE]
    assert _chapter(engine) == "dusk" and engine.look_on.record["chapter_id"] == "dusk" and engine.look_on.record["date"] == D
    assert engine.remembered.triggered == {f"{D}|dusk": at(17, 45).isoformat()}
    assert engine.store.get(KIND_RUNTIME, "state")["triggered"] == {f"{D}|dusk": at(17, 45).isoformat()}
    lines = [e["entry"]["message"] for e in engine.events[said:] if e.get("type") == "log"]
    assert lines[:2] == ["'Dusk' started by light: 30 lx (the sun time was 19:43)", "Entering 'Dusk' · On"]
    assert _journal(engine, "chapter")[-1]["id"] == "dusk" and _journal(engine, "chapter")[-1]["by"] == "light"
    assert engine.last_status.chapter["start"] == at(17, 45).isoformat()
    assert engine.last_status.next_chapter["id"] == "night"  # (not Dusk at its sun time: it is running)
    later = await _walk(engine, at(17, 46), at(19, 50), step=1)
    assert [c for _, calls in later for c in _scenes(calls)] == []  # nothing again, at the sun time neither
    assert _chapter(engine) == "dusk" and engine.last_status.chapter["start"] == at(17, 45).isoformat()
    assert len(_by_light(engine)) == 1
    assert _scenes(await _tick(engine, at(22, 0))) == [NIGHT]


async def _afternoon(tmp_path, name: str, light_lux: float | None, lux_at) -> list[dict]:
    """An engine of its own, Dusk with `light_lux`, ticked every 5 minutes from 16:00 to 20:00 (and at 19:43 and 19:44) with the
    light sensor at `lux_at(when)`: what each tick sent, said, applied, recorded and saved."""
    eng, ha, store = _fresh(tmp_path, name)
    _fixed_clock(eng, ha)
    _dusk_day(eng, ha, dusk(light_lux))
    out = []
    times = sorted({*_minutes(at(16, 0), at(20, 0), 5), at(19, 43), at(19, 44)})
    for when in times:
        _lux(ha, lux_at(when))
        said = len(eng.events)
        calls = await _tick(eng, when)
        st = eng.last_status
        out.append(
            {
                "at": when.isoformat(),
                "calls": calls,
                "activity": [e["entry"]["message"] for e in eng.events[said:] if e.get("type") == "log"],
                "applied": copy.deepcopy(eng.look_on.record),
                "chapter": st.chapter,
                "next": st.next_chapter,
                "journal": eng.day_journal.record.dump(),
                "saved": store.get(KIND_RUNTIME, "state"),
            }
        )
    await eng.stop()
    return out


async def test_bright_enough_waits_for_the_sun_time(tmp_path):
    """900 lx all afternoon: Dusk starts at its sun time, exactly as its twin with no light level does, and nothing is in
    `triggered`."""
    by_light = await _afternoon(tmp_path, "light", 40, lambda when: 900)
    twin = await _afternoon(tmp_path, "twin", None, lambda when: 900)
    assert by_light == twin
    first = next(t for t in by_light if (t["chapter"] or {}).get("id") == "dusk")
    assert first["at"] == at(19, 44).isoformat() and DUSK_FADE in first["calls"]
    assert not by_light[-1]["saved"].get("triggered")


async def test_nothing_before_the_window(engine, fake_ha):
    """5 lx from 16:00, a storm: nothing starts before the window opens at 16:43, then Dusk starts on the first tick in it."""
    _dusk_day(engine, fake_ha)
    _lux(fake_ha, 5)
    walked = await _chapters(engine, at(16, 0), at(16, 50))
    assert _started_at(walked, "dusk") == at(16, 44)
    assert engine.remembered.triggered == {f"{D}|dusk": at(16, 44).isoformat()}
    assert _by_light(engine) == ["'Dusk' started by light: 5 lx (the sun time was 19:43)"]


async def test_not_before_is_respected(engine, fake_ha):
    """Not before 18:00, 30 lx from 17:00: Dusk starts at 18:00, not at 17:15 when the reading was first trusted."""
    _dusk_day(engine, fake_ha, dusk(40, "18:00"))
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 0), at(18, 5))
    assert _started_at(walked, "dusk") == at(18, 0)
    assert engine.remembered.triggered == {f"{D}|dusk": at(18, 0).isoformat()}


async def test_a_short_dip_is_not_enough(engine, fake_ha):
    """5 lx for 4 minutes inside the window, then 900 again: the smoothed reading (the median over 15 minutes) never passed
    40 lx, so nothing starts by light; Dusk starts at its sun time."""
    _dusk_day(engine, fake_ha)
    _lux(fake_ha, 900)
    smoothed = []
    for when in _minutes(at(16, 30), at(19, 44)):
        _lux(fake_ha, 5 if at(17, 30) <= when < at(17, 34) else 900)
        await _tick(engine, when)
        smoothed.append(engine.daylight.reading.smoothed)
    assert min(smoothed) == 900
    assert engine.remembered.triggered == {} and _by_light(engine) == []
    assert _chapter(engine) == "dusk" and engine.last_status.chapter["start"].startswith(SUN_TIME)


async def test_a_dead_sensor_that_last_said_zero_starts_nothing(engine, fake_ha):
    """The sensor last said 0 lx three hours ago and the sun is below +3 degrees: the sky calls the reading live (a sensor that
    reads 0 all night), but it is not fresh, so Dusk starts at its sun time, not when the window opens."""
    _dusk_day(engine, fake_ha)
    fake_ha.set("sun.sun", "above_horizon", elevation=2.0)
    _lux(fake_ha, 0, age_s=3 * 3600)
    walked = await _chapters(engine, at(16, 30), at(19, 45), step=5)
    assert engine.last_status.sky["sensor"] == "live" and engine.daylight.reading.steady and not engine.daylight.reading.fresh
    assert _started_at(walked, "dusk") == at(19, 45)
    assert engine.remembered.triggered == {} and _by_light(engine) == []


async def test_no_sensor_starts_at_the_sun_time(engine, fake_ha):
    _dusk_day(engine, fake_ha)
    s = engine.settings()
    s.sky.lux_entity = None
    engine.save_settings(s)
    _lux(fake_ha, 5)
    walked = await _chapters(engine, at(16, 30), at(19, 45), step=5)
    assert engine.last_status.sky["sensor"] == "none"
    assert _started_at(walked, "dusk") == at(19, 45)
    assert engine.remembered.triggered == {} and _by_light(engine) == []


async def test_nothing_starts_by_light_while_home_assistant_is_away(engine, fake_ha):
    """Steady from 16:00, 30 lx from 16:41, Home Assistant away from 16:42 to 17:30: nothing starts while it is away; once
    it is back the reading must be steady a whole smoothing time again, so Dusk starts at 17:46, not at 17:31."""
    _dusk_day(engine, fake_ha)
    _lux(fake_ha, 900)
    await _walk(engine, at(16, 0), at(16, 40))
    _lux(fake_ha, 30)
    await _tick(engine, at(16, 41))
    fake_ha.connected.clear()
    walked = await _chapters(engine, at(16, 42), at(17, 30))
    assert {c for _, c, sent in walked} == {"daytime"} and all(sent == [] for _, _, sent in walked)
    assert engine.remembered.triggered == {} and _by_light(engine) == []
    fake_ha.connected.set()
    walked = await _chapters(engine, at(17, 31), at(17, 50))
    assert _started_at(walked, "dusk") == at(17, 46)
    assert engine.remembered.triggered == {f"{D}|dusk": at(17, 46).isoformat()}


async def test_nothing_starts_by_light_on_the_utc_tick(engine, fake_ha, store, tmp_path):
    """A first start (no place saved): until Home Assistant has said where the building is, the clock reads UTC and there is no
    sun, so Dusk falls back to 12:00 UTC and its window is 09:00 to 12:00 by that clock. Connected, with 30 lx steady and
    `now` inside that window, nothing starts, is recorded or saved; once the place is known Dusk starts by light, on the tick
    after the first by the building's clock (that one enters Daytime, which started since the last tick)."""
    await engine.stop()
    eng = await first_start(store, fake_ha, tmp_path, lambda e: _dusk_day(e, fake_ha))
    _lux(fake_ha, 30)
    await eng.tick()  # (before Home Assistant has answered, as at a real start)
    fake_ha.connected.set()  # connected, but not yet told where the building is
    for when in _minutes(utc(at(2, 40)), utc(at(3, 0))):
        _freeze(eng, when)
        await eng.tick()
        assert eng.place.where is None
    row = next(r for r in eng.last_status.timeline if r.chapter_id == "dusk")
    now = utc(at(3, 0))
    assert datetime.fromisoformat(row.light_from) <= now < datetime.fromisoformat(row.start)  # (inside its window by that clock)
    assert eng.daylight.reading.steady and eng.daylight.reading.fresh and eng.daylight.reading.smoothed == 30
    assert eng.remembered.triggered == {} and _by_light(eng) == []
    assert not (store.get(KIND_RUNTIME, "state") or {}).get("triggered")
    eng.on_connection(True)
    walked = await _chapters(eng, at(17, 30), at(17, 31))
    assert walked[0][1] == "daytime" and _started_at(walked, "dusk") == at(17, 31)
    await eng.stop()


async def test_a_restart_before_it_fired_waits_for_a_steady_reading(engine, fake_ha, store, tmp_path):
    """900 lx until 17:29, then a restart at 17:30 with 30 lx: the new engine does not start Dusk at once on a reading of one
    sample; after a whole smoothing time of live readings it does, at 17:45. The restart sends nothing meanwhile."""
    _dusk_day(engine, fake_ha)
    _lux(fake_ha, 900)
    await _walk(engine, at(16, 0), at(17, 29))
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    _lux(fake_ha, 30)
    walked = await _chapters(again, at(17, 30), at(17, 44))
    assert {c for _, c, _ in walked} == {"daytime"} and all(sent == [] for _, _, sent in walked)
    assert again.remembered.triggered == {}
    assert _scenes(await _tick(again, at(17, 45))) == [DUSK_FADE]
    assert again.remembered.triggered == {f"{D}|dusk": at(17, 45).isoformat()}
    await again.stop()


async def test_a_restart_after_it_fired_keeps_it_started(engine, fake_ha, store, tmp_path):
    """Dusk started by light at 17:45; a restart at 18:00, with the light back up to 900 lx: nothing is sent again, `applied`
    is unchanged, and the chapter is still Dusk, started at 17:45, through its sun time."""
    _dusk_day(engine, fake_ha)
    _lux(fake_ha, 30)
    await _walk(engine, at(17, 30), at(17, 45))
    assert _chapter(engine) == "dusk"
    fake_ha.set("switch.led_evening", "on")  # the look landed
    applied = copy.deepcopy(engine.look_on.record)
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    _lux(fake_ha, 900)
    walked = await _chapters(again, at(18, 0), at(19, 50), step=5)
    assert all(sent == [] for _, _, sent in walked) and {c for _, c, _ in walked} == {"dusk"}
    assert again.look_on.record == applied
    assert again.last_status.chapter["start"] == at(17, 45).isoformat()
    assert again.remembered.triggered == {f"{D}|dusk": at(17, 45).isoformat()} and _by_light(again) == []
    await again.stop()


@pytest.mark.parametrize(("lux", "starts"), [(250, (5, 45)), (150, (7, 2))])
async def test_a_rising_start_begins_when_it_is_light_enough(engine, fake_ha, lux, starts):
    """Morning by sunrise (07:01) with a light level of 200 lx, which it waits to RISE above: 250 lx from 05:30 starts it at
    05:45, once trusted; 150 lx never does, and it starts at sunrise."""
    _configure(engine, fake_ha)
    _template(
        engine,
        _ch("night", clock("00:00"), "day_cloudy"),
        _ch("morning", ChapterStart(kind="sun", sun_event="sunrise", direction="rising", light_lux=200)),
        _ch("day", clock("12:00"), "evening_dark"),
    )
    fake_ha.set("sun.sun", "below_horizon", elevation=-6.0)
    _lux(fake_ha, lux)
    walked = await _chapters(engine, at(5, 30), at(7, 2))
    assert _started_at(walked, "morning") == at(*starts)
    if lux > 200:
        assert _by_light(engine) == ["'Morning' started by light: 250 lx (the sun time was 07:01)"]
        assert engine.remembered.triggered == {f"{D}|morning": at(5, 45).isoformat()}
    else:
        assert _by_light(engine) == [] and engine.remembered.triggered == {}
    assert sum(1 for _, _, sent in walked if SUNNY in sent) == 1


@pytest.mark.parametrize("bound", [None, "05:00"])
async def test_a_marked_dawn_chapter_starts_by_light_in_the_night(engine, fake_ha, store, tmp_path, bound):
    """Late is marked after midnight at dawn (06:30 the next morning) with a light level of 200 lx: 250 lx from 03:00 starts
    it when its window opens at 03:30, from the night's step, under its own day's key, and it runs, across a restart at 03:40
    that sends nothing, until Morning (07:00).
    With the new date's own first chapter at 05:00 (the bound) and the light only coming at 05:10, the night is over: nothing
    starts by light, nothing is recorded."""
    early = (_ch("early", clock(bound), "day_sunny"),) if bound else ()
    _night(engine, fake_ha, marked(kind="sun", sun_event="dawn", direction="rising", light_lux=200), *early)
    fake_ha.set("sun.sun", "below_horizon", elevation=-12.0)
    _lux(fake_ha, 500)
    await _tick(engine, at(23, 35))
    if bound:
        _lux(fake_ha, 100)
        await _walk(engine, at(3, 0, day=23), at(5, 9, day=23), step=5)
        _lux(fake_ha, 250)
        walked = await _chapters(engine, at(5, 10, day=23), at(6, 40, day=23))
        assert {c for _, c, _ in walked} == {"early"}
        assert engine.remembered.triggered == {} and _by_light(engine) == []
        return
    _lux(fake_ha, 250)
    walked = await _chapters(engine, at(3, 0, day=23), at(3, 35, day=23))
    assert _started_at(walked, "late") == at(3, 31, day=23)
    assert [sent for when, _, sent in walked if when == at(3, 31, day=23)] == [[LATE]]
    assert engine.remembered.triggered == {f"{D}|late": at(3, 31, day=23).isoformat()}
    assert engine.store.get(KIND_RUNTIME, "state")["triggered"] == {f"{D}|late": at(3, 31, day=23).isoformat()}
    assert _by_light(engine) == ["'Late' started by light: 250 lx (the sun time was 06:30)"]
    assert engine.look_on.record["date"] == D and _journal(engine, "chapter")[-1]["by"] == "light"
    applied = copy.deepcopy(engine.look_on.record)
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    assert await _tick(again, at(3, 40, day=23)) == [] and _chapter(again) == "late" and again.look_on.record == applied
    assert again.last_status.carry_over.since == at(3, 31, day=23).isoformat()  # (it began after 00:00: by light, at 03:31)
    walked = await _chapters(again, at(3, 50, day=23), at(7, 0, day=23), step=10)
    assert [sent for _, _, sent in walked if sent] == [[SUNNY]] and _chapter(again) == "morning"
    await again.stop()


async def test_a_chapter_started_by_light_can_be_held_and_ended_by_a_waiting_end_with_no_earliest(engine, fake_ha):
    """A manual hold begun under Daytime lasts until the next chapter, Dusk at its sun time; Dusk starting sooner by light
    releases it as any chapter change does. Dusk has a waiting end with no earliest, which may come from the moment the chapter
    started: the building is asleep at 18:10, before the sun time, and Dusk ends then. A hold begun under Dusk is released by
    that end. (An end with a time is read against the sun time instead: `test_an_end_is_read_against_the_sun_time`.)"""
    _dusk_day(engine, fake_ha, end=ChapterStart(kind="asleep"))
    s = engine.settings()
    s.asleep_entity = "binary_sensor.asleep"
    engine.save_settings(s)
    fake_ha.set("binary_sensor.asleep", "off")
    _lux(fake_ha, 30)
    await _walk(engine, at(17, 30), at(17, 40))
    engine.hold.begin("The lights were changed by hand")
    assert engine.hold.active and engine.hold.until.startswith("2026-09-22T19:43:20")  # until Dusk's sun time
    assert await _walk(engine, at(17, 41), at(17, 44)) and engine.hold.active
    calls = await _tick(engine, at(17, 45))
    assert not engine.hold.active and _logged(engine, "released at chapter change")
    assert _scenes(calls) == [DUSK_FADE] and _chapter(engine) == "dusk"
    await _walk(engine, at(17, 46), at(17, 50))
    engine.hold.begin("The lights were changed by hand")
    assert engine.hold.active and engine.hold.until is None  # until the chapter ends: its end may come first
    fake_ha.set("binary_sensor.asleep", "on")
    calls = await _tick(engine, at(18, 10))
    assert engine.remembered.ended == {f"{D}|dusk": at(18, 10).isoformat()} and _chapter(engine) is None
    assert not engine.hold.active and len(_logged(engine, "released at chapter change")) == 2
    assert _scenes(calls) == []
    assert _scenes(await _tick(engine, at(22, 0))) == [NIGHT]


@pytest.mark.parametrize("override", ["disabled", "look", "start"])
async def test_a_disabled_or_overridden_light_start(engine, fake_ha, override):
    """Dusk switched off for the day never starts, by light or by the sun. An override that only forces its look still starts
    it by light, with that look. An override that moves its start to dusk with a light level of 20 lx reads the override's
    level: 30 lx is not dark enough, so Dusk starts at its sun time."""
    _dusk_day(engine, fake_ha)
    o = {
        "disabled": ChapterOverride(chapter_id="dusk", enabled=False),
        "look": ChapterOverride(chapter_id="dusk", variant_key="alt"),
        "start": ChapterOverride(chapter_id="dusk", start=dusk(20)),
    }[override]
    _plan(engine, D, chapter_overrides=[o])
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(19, 45), step=1)
    sent = [c for _, _, s in walked for c in s]
    if override == "disabled":
        assert _started_at(walked, "dusk") is None and sent == [SUNNY]
        assert engine.remembered.triggered == {} and _by_light(engine) == []
    elif override == "look":
        assert _started_at(walked, "dusk") == at(17, 45) and sent == [SUNNY, DUSK_ALT]
        assert engine.remembered.triggered == {f"{D}|dusk": at(17, 45).isoformat()}
    else:
        assert _started_at(walked, "dusk") == at(19, 44) and sent == [SUNNY, DUSK_FADE]
        assert engine.remembered.triggered == {} and _by_light(engine) == []


async def test_a_dry_run_records_the_start_by_light_and_sends_nothing(engine, fake_ha):
    """In a dry run Dusk starts by light as for real: recorded, saved and said; its look is logged, not sent."""
    _dusk_day(engine, fake_ha)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(17, 45))
    assert _started_at(walked, "dusk") == at(17, 45) and fake_ha.calls == []
    assert engine.store.get(KIND_RUNTIME, "state")["triggered"] == {f"{D}|dusk": at(17, 45).isoformat()}
    assert _by_light(engine) == ["'Dusk' started by light: 30 lx (the sun time was 19:43)"]
    assert any("DRY RUN" in m for m in _messages(engine))


async def test_a_record_at_or_after_the_sun_time_is_not_a_start_by_light(engine, fake_ha):
    """Dusk waited for the building to be asleep and started at 21:00 (`triggered`); then its start is changed to dusk with a
    light level. The record is after its sun time, so it is not read as a start by light: Dusk reads as started at its sun
    time, and nothing is sent again."""
    _dusk_day(engine, fake_ha, ChapterStart(kind="asleep", earliest="19:00", latest="23:00"))
    s = engine.settings()
    s.asleep_entity = "binary_sensor.asleep"
    engine.save_settings(s)
    fake_ha.set("binary_sensor.asleep", "off")
    _lux(fake_ha, 30)
    await _tick(engine, at(20, 0))
    fake_ha.set("binary_sensor.asleep", "on")
    assert _scenes(await _tick(engine, at(21, 0))) == [DUSK_FADE]
    assert engine.remembered.triggered == {f"{D}|dusk": at(21, 0).isoformat()}
    _dusk_day(engine, fake_ha)
    assert _scenes(await _tick(engine, at(21, 30))) == []
    assert _chapter(engine) == "dusk" and engine.last_status.chapter["start"].startswith(SUN_TIME)
    assert _by_light(engine) == []


# ----------------------------------------------------------------------------------------------- only as the next chapter


def _afternoon_day(engine, fake_ha, between: ChapterStart, **fields) -> None:
    """Daytime 08:00 (scene.day_sunny), a chapter between, Afternoon (scene.day_cloudy, no fade), Dusk by light (40 lx, sun
    time 19:43), Night 22:00."""
    _dusk_day(engine, fake_ha)
    t = engine.store.get("template", "standard_day")
    t["chapters"].insert(1, _ch("afternoon", between, "day_cloudy", **fields).model_dump())
    engine.store.put("template", "standard_day", t)


def _next(engine) -> tuple[str, str]:
    st = engine.last_status.next_chapter
    return st["id"], st["at"]


async def test_a_chapter_by_light_waits_to_be_the_next_one(engine, fake_ha):
    """Daytime 08:00, Afternoon 18:00, Dusk by light (sun time 19:43). Dark enough and trusted from 17:45: nothing starts then,
    since Afternoon comes first; Afternoon starts at 18:00 and Dusk by light on the next tick. Each look goes out once, the
    status's next chapter is true at every tick, and a manual hold begun at 17:50 lasts until 18:00 and is released then."""
    _afternoon_day(engine, fake_ha, clock("18:00"))
    _lux(fake_ha, 30)
    sent = []
    for when in _minutes(at(17, 30), at(17, 59)):
        sent += _scenes(await _tick(engine, when))
        assert _chapter(engine) == "daytime" and _next(engine) == ("afternoon", at(18, 0).isoformat())
        if when == at(17, 50):
            engine.hold.begin("The lights were changed by hand")
            assert engine.hold.until == at(18, 0).isoformat()
    assert engine.daylight.reading.steady and engine.remembered.triggered == {} and _by_light(engine) == []
    sent += _scenes(await _tick(engine, at(18, 0)))
    assert _chapter(engine) == "afternoon" and not engine.hold.active and _logged(engine, "released at chapter change")
    assert _next(engine)[0] == "dusk" and _next(engine)[1].startswith(SUN_TIME)
    sent += _scenes(await _tick(engine, at(18, 1)))
    assert _chapter(engine) == "dusk" and _next(engine) == ("night", at(22, 0).isoformat())
    assert engine.remembered.triggered == {f"{D}|dusk": at(18, 1).isoformat()}
    for when in _minutes(at(18, 2), at(19, 50), 4):
        sent += _scenes(await _tick(engine, when))
    assert sent == [SUNNY, CLOUDY, DUSK_FADE]


async def test_a_chapter_between_switched_off_for_the_day_is_not_waited_for(engine, fake_ha):
    _afternoon_day(engine, fake_ha, clock("18:00"))
    _plan(engine, D, chapter_overrides=[ChapterOverride(chapter_id="afternoon", enabled=False)])
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(18, 5))
    assert _started_at(walked, "dusk") == at(17, 45) and [c for _, _, s in walked for c in s] == [SUNNY, DUSK_FADE]


@pytest.mark.parametrize("door", [(18, 10), None], ids=["it starts", "its latest"])
async def test_a_chapter_between_that_waits_is_waited_for(engine, fake_ha, door):
    """Afternoon waits for the door from 17:00, at 18:30 at the latest: armed, not started. Dusk by light waits for it: when
    the door opens at 18:10, Afternoon starts and Dusk follows on the next tick; with the door shut, Afternoon starts at its
    latest, 18:30, and Dusk follows."""
    fake_ha.set("binary_sensor.door", "off")
    _afternoon_day(engine, fake_ha, ChapterStart(kind="sensor", entity_id="binary_sensor.door", earliest="17:00", latest="18:30"))
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), door and at(*door) - timedelta(minutes=1) or at(18, 29))
    assert {c for _, c, _ in walked} == {"daytime"} and engine.remembered.triggered == {}
    if door:
        fake_ha.set("binary_sensor.door", "on")
    starts = at(*door) if door else at(18, 30)
    walked = await _chapters(engine, starts, starts + timedelta(minutes=2))
    assert [(c, s) for _, c, s in walked] == [("afternoon", [CLOUDY]), ("dusk", [DUSK_FADE]), ("dusk", [])]
    assert engine.remembered.triggered == {f"{D}|afternoon": starts.isoformat(), f"{D}|dusk": (starts + timedelta(minutes=1)).isoformat()}


async def test_two_chapters_by_light_in_a_row_start_one_after_the_other(engine, fake_ha):
    """Glow by light at sunset (19:11) and Dusk by light at dusk (19:43), both below 40 lx: when the light is trusted at 17:45
    both windows are open, but Dusk is not the next chapter until Glow has started. Glow starts at 17:45, Dusk at 17:46."""
    _afternoon_day(engine, fake_ha, ChapterStart(kind="sun", sun_event="sunset", light_lux=40))
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(17, 50))
    assert [(w, c, s) for w, c, s in walked if s] == [
        (at(17, 30), "daytime", [SUNNY]),
        (at(17, 45), "afternoon", [CLOUDY]),
        (at(17, 46), "dusk", [DUSK_FADE]),
    ]
    assert engine.remembered.triggered == {f"{D}|afternoon": at(17, 45).isoformat(), f"{D}|dusk": at(17, 46).isoformat()}
    assert [m.split(":")[0] for m in _by_light(engine)] == ["'Afternoon' started by light", "'Dusk' started by light"]


async def test_a_marked_chapter_by_light_waits_for_the_nights_chapter_before_it(engine, fake_ha):
    """The night's rows: Overnight 23:30, Owl marked after midnight at 04:00, and Late marked at dawn (06:30) by light above 200
    lx. Light enough from 03:00 and Late's window open from 03:30, but Owl comes first: Owl starts at 04:00 and Late by light
    on the next tick, under its own day's key."""
    from .test_after_midnight import OWL

    _night(
        engine,
        fake_ha,
        marked(kind="sun", sun_event="dawn", direction="rising", light_lux=200),
        _ch("owl", marked(kind="clock", time="04:00"), "owl_glow"),
    )
    fake_ha.set("sun.sun", "below_horizon", elevation=-12.0)
    _lux(fake_ha, 500)
    await _tick(engine, at(23, 35))
    _lux(fake_ha, 250)
    walked = await _chapters(engine, at(3, 0, day=23), at(4, 5, day=23))
    assert [(w, c, s) for w, c, s in walked if s] == [(at(4, 0, day=23), "owl", [OWL]), (at(4, 1, day=23), "late", [LATE])]
    assert {c for w, c, _ in walked if w < at(4, 0, day=23)} == {"overnight"}
    assert engine.remembered.triggered == {f"{D}|late": at(4, 1, day=23).isoformat()}


# ----------------------------------------------------------------------------------------------- what is reported


async def _posted(engine, fake_ha) -> tuple[dict, dict]:
    """The status and the chapter entity's attributes as last posted to Home Assistant."""
    await _settle()
    return _last(fake_ha, STATUS_ENTITY)[2], _last(fake_ha, CHAPTER_ENTITY)[2]


def _row(rows: list[dict], cid: str, key: str = "id") -> dict:
    return next(r for r in rows if r[key] == cid)


TOMORROW_ROW_KEYS = ("id", "name", "color", "kind", "nominal", "latest", "fade")


def _with_light(keys: tuple, after: str) -> tuple:
    i = keys.index(after) + 1
    return (*keys[:i], "light_from", *keys[i:])


async def test_a_template_with_no_light_start_publishes_as_before(engine, fake_ha):
    """Dusk by the sun with no light level: through the day (and with the sensor saying it is dark) the status
    entity has exactly the keys 0.23.0 posted (in its order), its rows, tomorrow's rows and the chapter entity too; the status
    as the pages receive it (rows, tomorrow, the current chapter) has neither `light_from` nor `by`."""
    _dusk_day(engine, fake_ha, dusk(None))
    for when in (at(9, 0), at(17, 30), at(19, 44), at(22, 30)):
        _lux(fake_ha, 30)
        await _tick(engine, when)
        attrs, chapter = await _posted(engine, fake_ha)
        assert tuple(attrs) == tuple(STATUS_KEYS_0_23) and tuple(chapter) == CHAPTER_KEYS_0_23
        assert all(tuple(r) == _with_ends(TIMELINE_ROW_KEYS, r) for r in attrs["timeline"])
        assert all(tuple(r) == _with_ends(TOMORROW_ROW_KEYS, r, "fade") for r in attrs["tomorrow"]["chapters"])
        dump = engine.last_status.model_dump()
        assert not any(k in r for r in [*dump["timeline"], *dump["tomorrow"]["chapters"]] for k in ("light_from", "by"))
        assert "by" not in (dump["chapter"] or {})


async def test_a_light_start_publishes_when_its_window_opens(engine, fake_ha):
    """Dusk with a light level (window from the sun time less three hours, 16:43): its row, today's and tomorrow's, says when
    the window opens, as the schedule works it out, after `latest` and beside no other new key; the other rows, and the chapter
    entity, are as before. Its `start` stays the sun time. The key is the same all day, so a change of light posts nothing."""
    _dusk_day(engine, fake_ha)
    _lux(fake_ha, 900)
    await _tick(engine, at(16, 0))
    attrs, chapter = await _posted(engine, fake_ha)
    assert tuple(attrs) == tuple(STATUS_KEYS_0_23) and tuple(chapter) == CHAPTER_KEYS_0_23
    row = _row(attrs["timeline"], "dusk")
    sun = datetime.fromisoformat(row["start"])
    assert row["start"] == row["nominal"] and row["start"].startswith(SUN_TIME)
    assert tuple(row) == _with_light(TIMELINE_ROW_KEYS, "latest") and datetime.fromisoformat(row["light_from"]) == sun - timedelta(hours=3)
    assert row["light_from"].startswith("2026-09-22T16:43:20") and row["pending"] is False
    assert [tuple(r) for r in attrs["timeline"] if r["id"] != "dusk"] == [TIMELINE_ROW_KEYS] * 2
    tomorrow = _row(attrs["tomorrow"]["chapters"], "dusk")
    assert tuple(tomorrow) == _with_light(TOMORROW_ROW_KEYS, "fade") and tomorrow["nominal"].startswith("2026-09-23T")
    assert datetime.fromisoformat(tomorrow["light_from"]) == datetime.fromisoformat(tomorrow["nominal"]) - timedelta(hours=3)
    assert [tuple(r) for r in attrs["tomorrow"]["chapters"] if r["id"] != "dusk"] == [TOMORROW_ROW_KEYS] * 2
    dump = engine.last_status.model_dump()
    assert _row(dump["timeline"], "dusk", "chapter_id")["light_from"] == row["light_from"]
    assert "by" not in _row(dump["timeline"], "dusk", "chapter_id") and "light_from" not in _row(dump["timeline"], "daytime", "chapter_id")
    assert _row(dump["tomorrow"]["chapters"], "dusk")["light_from"] == tomorrow["light_from"]
    posts = len(fake_ha.posted)
    for when, lux in ((at(16, 1), 800), (at(16, 30), 700), (at(16, 50), 600)):  # (the window opens: nothing to say yet)
        _lux(fake_ha, lux)
        await _tick(engine, when)
    await _settle()
    assert len(fake_ha.posted) == posts


async def test_the_row_shows_the_time_it_started_by_light(engine, fake_ha, store, tmp_path):
    """Started by light at 17:45: the in-process row's `start` is then 17:45 (its `nominal` the sun time) with `by: "light"`
    beside it; the posted row has `start` 17:45 and `light_from` still, no `by` (the journal's event says it), and the
    chapter entity says Dusk since 17:45; `next` is Night. A restart keeps all of it; a Dusk that waited for the sun time has
    its sun time and no `by`."""
    _dusk_day(engine, fake_ha)
    _lux(fake_ha, 30)
    await _walk(engine, at(17, 30), at(17, 45))
    attrs, chapter = await _posted(engine, fake_ha)
    row = _row(attrs["timeline"], "dusk")
    assert (row["start"], row["nominal"][:19], row["pending"]) == (at(17, 45).isoformat(), SUN_TIME, False)
    assert tuple(row) == _with_light(TIMELINE_ROW_KEYS, "latest") and row["light_from"].startswith("2026-09-22T16:43:20")
    assert attrs["chapter"]["start"] == at(17, 45).isoformat() and (chapter["chapter_id"], chapter["since"]) == ("dusk", at(17, 45).isoformat())
    assert (attrs["next"]["id"], tuple(chapter)) == ("night", CHAPTER_KEYS_0_23)
    assert not any("by" in r for r in attrs["timeline"]) and "by" not in attrs["chapter"]
    mine = _row(engine.last_status.model_dump()["timeline"], "dusk", "chapter_id")
    assert (mine["start"], mine["by"], mine["nominal"][:19]) == (at(17, 45).isoformat(), "light", SUN_TIME)
    assert not any("by" in r for r in engine.last_status.model_dump()["timeline"] if r["chapter_id"] != "dusk")
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    _lux(fake_ha, 900)
    for when in (at(18, 0), at(19, 50)):  # (through its sun time)
        await _tick(again, when)
        back = _row(again.last_status.model_dump()["timeline"], "dusk", "chapter_id")
        assert (back["start"], back["by"]) == (at(17, 45).isoformat(), "light")
    attrs, _ = await _posted(again, fake_ha)
    assert _row(attrs["timeline"], "dusk")["start"] == at(17, 45).isoformat()
    await again.stop()


async def test_a_start_at_the_sun_time_shows_the_sun_time_and_no_by(engine, fake_ha):
    """Light 900 lx all afternoon: Dusk starts at its sun time; its row says that time, still the window's start, and no `by`."""
    _dusk_day(engine, fake_ha)
    _lux(fake_ha, 900)
    await _walk(engine, at(19, 30), at(19, 50))
    attrs, _ = await _posted(engine, fake_ha)
    row = _row(attrs["timeline"], "dusk")
    assert _chapter(engine) == "dusk" and row["start"].startswith(SUN_TIME) and "light_from" in row
    assert "by" not in _row(engine.last_status.model_dump()["timeline"], "dusk", "chapter_id")


async def test_a_light_start_after_midnight_publishes_apart_with_its_window(engine, fake_ha):
    """A dawn chapter marked after midnight with a light level: its row is under `after_midnight` (not `timeline`) and carries
    `light_from`, read on the next day; tomorrow's rows, which leave out a marked row, gain nothing."""
    _night(engine, fake_ha, marked(kind="sun", sun_event="dawn", direction="rising", light_lux=200))
    fake_ha.set("sun.sun", "below_horizon", elevation=-12.0)
    _lux(fake_ha, 20)
    await _tick(engine, at(23, 35))
    attrs, _ = await _posted(engine, fake_ha)
    row = _row(attrs["after_midnight"], "late")
    dawn = datetime.fromisoformat(row["start"])
    assert dawn.date() == date(2026, 9, 23) and datetime.fromisoformat(row["light_from"]) == dawn - timedelta(hours=3)
    assert row["day"] == D and not any("light_from" in r for r in attrs["timeline"])
    assert not any("light_from" in r for r in attrs["tomorrow"]["chapters"])


# ----------------------------------------------------------------------------------------------- behind last night's chapters

TOMORROW = "2026-09-23"


def _light_morning(engine, fake_ha, late: ChapterStart, *extra) -> None:
    """The night template (Morning, Dusk 17:00, Overnight 23:30, Late marked after midnight, and `extra`) with Late's start
    `late`, and Morning by sunrise (07:02 on the 23rd) once the light rises above 200 lx."""
    _night(engine, fake_ha, late, *extra)
    t = engine.store.get("template", "standard_day")
    for ch in t["chapters"]:
        if ch["id"] == "morning":
            ch["start"] = ChapterStart(kind="sun", sun_event="sunrise", direction="rising", light_lux=200).model_dump()
    engine.store.put("template", "standard_day", t)
    fake_ha.set("sun.sun", "below_horizon", elevation=-12.0)
    _lux(fake_ha, 250)


def _opens(engine, cid: str) -> datetime:
    """The first whole minute of a row's window, from the status (`light_from`)."""
    row = next(r for r in engine.last_status.timeline if r.chapter_id == cid)
    t = datetime.fromisoformat(row.light_from)
    return t if t.second == 0 and t.microsecond == 0 else t.replace(second=0, microsecond=0) + timedelta(minutes=1)


async def test_a_chapter_by_light_waits_for_last_nights_chapter_still_to_come(engine, fake_ha):
    """Last night's Late is marked after midnight at 05:00; today's Morning starts by sunrise once the light is above 200 lx, and
    it is from 03:50, trusted. Morning's window opens at 04:02, but Late comes first: nothing starts by light before 05:00, Late
    starts at 05:00 and Morning by light on the next tick. The status's next chapter is true at every tick."""
    _light_morning(engine, fake_ha, marked(kind="clock", time="05:00"))
    await _tick(engine, at(23, 35))
    sent = []
    for when in _minutes(at(3, 50, day=23), at(4, 59, day=23)):
        sent += _scenes(await _tick(engine, when))
        assert _chapter(engine) == "overnight" and _next(engine) == ("late", at(5, 0, day=23).isoformat())
    assert engine.daylight.reading.steady and _opens(engine, "morning") < at(4, 59, day=23)
    assert engine.remembered.triggered == {} and _by_light(engine) == []
    sent += _scenes(await _tick(engine, at(5, 0, day=23)))
    assert _chapter(engine) == "late" and _next(engine)[0] == "morning"
    assert datetime.fromisoformat(_next(engine)[1]) > at(7, 0, day=23)  # (Morning at its sun time, until it starts)
    sent += _scenes(await _tick(engine, at(5, 1, day=23)))
    assert _chapter(engine) == "morning" and _next(engine) == ("dusk", at(17, 0, day=23).isoformat())
    assert engine.remembered.triggered == {f"{TOMORROW}|morning": at(5, 1, day=23).isoformat()}
    assert sent == [LATE, SUNNY]


async def test_last_nights_chapter_the_day_has_taken_over_from_is_not_waited_for(engine, fake_ha):
    """An own chapter at 04:30 (Early) bounds the night: Late, marked at 05:00, comes after it and does not run. Morning waits
    for Early, not for Late: it starts by light on the tick after Early starts."""
    _light_morning(engine, fake_ha, marked(kind="clock", time="05:00"), _ch("early", clock("04:30"), "owl_glow"))
    await _tick(engine, at(23, 35))
    walked = await _chapters(engine, at(3, 50, day=23), at(5, 10, day=23))
    assert _started_at(walked, "early") == at(4, 30, day=23) and _started_at(walked, "morning") == at(4, 31, day=23)
    assert LATE not in [c for _, _, s in walked for c in s]


async def test_last_nights_chapter_switched_off_is_not_waited_for(engine, fake_ha):
    _light_morning(engine, fake_ha, marked(kind="clock", time="05:00"))
    _plan(engine, D, chapter_overrides=[ChapterOverride(chapter_id="late", enabled=False)])
    await _tick(engine, at(23, 35))
    walked = await _chapters(engine, at(3, 50, day=23), at(4, 30, day=23))
    assert _started_at(walked, "morning") == _opens(engine, "morning") and LATE not in [c for _, _, s in walked for c in s]


async def test_last_nights_waiting_chapter_is_waited_for_until_it_starts(engine, fake_ha):
    """Late waits for the building to be asleep from 04:30, at 05:30 at the latest: armed and not started, Morning waits for it;
    the building falls asleep at 05:10, Late starts then and Morning by light on the next tick."""
    fake_ha.set("binary_sensor.asleep", "off")
    _light_morning(engine, fake_ha, marked(kind="asleep", earliest="04:30", latest="05:30"))
    s = engine.settings()
    s.asleep_entity = "binary_sensor.asleep"
    engine.save_settings(s)
    await _tick(engine, at(23, 35))
    walked = await _chapters(engine, at(3, 50, day=23), at(5, 9, day=23))
    assert {c for _, c, _ in walked} == {"overnight"} and engine.remembered.triggered == {}
    fake_ha.set("binary_sensor.asleep", "on")
    walked = await _chapters(engine, at(5, 10, day=23), at(5, 12, day=23))
    assert [(c, s) for _, c, s in walked] == [("late", [LATE]), ("morning", [SUNNY]), ("morning", [])]
    assert engine.remembered.triggered == {f"{D}|late": at(5, 10, day=23).isoformat(), f"{TOMORROW}|morning": at(5, 11, day=23).isoformat()}


async def test_a_marked_start_by_light_keeps_todays_records(engine, fake_ha):
    """Late, marked at dawn by light, starts at 03:31 from the night's step: the records are pruned as of today, so a key of
    today (a hold released) is kept."""
    _night(engine, fake_ha, marked(kind="sun", sun_event="dawn", direction="rising", light_lux=200))
    fake_ha.set("sun.sun", "below_horizon", elevation=-12.0)
    _lux(fake_ha, 250)
    await _tick(engine, at(23, 35))
    await _tick(engine, at(3, 0, day=23))
    engine.remembered.released[f"{TOMORROW}|morning"] = at(3, 0, day=23).isoformat()
    await _walk(engine, at(3, 1, day=23), at(3, 31, day=23))
    assert engine.remembered.triggered == {f"{D}|late": at(3, 31, day=23).isoformat()}
    assert f"{TOMORROW}|morning" in engine.remembered.released and f"{TOMORROW}|morning" in engine.store.get(KIND_RUNTIME, "state")["released"]


# ----------------------------------------------------------------------------------------------- behind a chapter hold


def _hold_on(engine, cid: str, latest: str | None = None, **fields) -> None:
    """Chapter `cid` keeps the next one waiting while `binary_sensor.meeting` is on (until `latest`, if given); `fields`
    replace more of its placing (an end, say)."""
    from cadence.models import ChapterHold

    t = engine.store.get("template", "standard_day")
    ch = next(c for c in t["chapters"] if c["id"] == cid)
    ch["hold"] = ChapterHold(entity_id="binary_sensor.meeting", while_state="on", latest=latest).model_dump()
    ch.update({k: v.model_dump() for k, v in fields.items()})
    engine.store.put("template", "standard_day", t)


async def _meeting_holds_daytime(engine, fake_ha, latest: str | None = None, **fields) -> None:
    """Daytime keeps the next chapter waiting while the meeting is on. No meeting in the morning (so yesterday's Daytime holds
    nothing into today), then one from 17:00."""
    _hold_on(engine, "daytime", latest, **fields)
    fake_ha.set("binary_sensor.meeting", "off")
    _lux(fake_ha, 900)
    await _tick(engine, at(9, 0))
    assert _chapter(engine) == "daytime" and engine.last_status.chapter_hold is None
    fake_ha.set("binary_sensor.meeting", "on")


async def test_a_chapter_hold_before_it_keeps_a_start_by_light_from_coming(engine, fake_ha):
    """Daytime keeps the next chapter waiting while the meeting is on. Dark and trusted from 17:45: nothing starts by light,
    nothing is said or recorded while the meeting is on, and nothing is held back (Dusk is not due until its sun time). The
    meeting ends at 18:30: on that tick the hold would let Dusk start, so Dusk starts by light, said as such, `by: "light"`,
    and the hold's release is recorded with it (there is no chapter between for the hold to have kept waiting)."""
    _dusk_day(engine, fake_ha)
    await _meeting_holds_daytime(engine, fake_ha)
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(18, 29))
    assert {c for _, c, _ in walked} == {"daytime"} and engine.last_status.chapter_hold is None
    assert engine.daylight.reading.steady and engine.remembered.triggered == {} and _by_light(engine) == []
    fake_ha.set("binary_sensor.meeting", "off")
    calls = await _tick(engine, at(18, 30))
    assert _chapter(engine) == "dusk" and _scenes(calls) == [DUSK_FADE]
    assert (
        engine.remembered.triggered == {f"{D}|dusk": at(18, 30).isoformat()} and engine.remembered.released[f"{D}|daytime"] == at(18, 30).isoformat()
    )
    assert _by_light(engine) == ["'Dusk' started by light: 30 lx (the sun time was 19:43)"]
    assert _journal(engine, "chapter")[-1]["id"] == "dusk" and _journal(engine, "chapter")[-1]["by"] == "light"


async def test_a_chapter_hold_that_lasts_past_the_sun_time_follows_the_hold(engine, fake_ha):
    """The meeting runs until 20:00: Dusk never starts by light; at its sun time Daytime's hold keeps it waiting, as it would
    with no light level, and it starts when the meeting ends. Nothing anywhere says by light."""
    _dusk_day(engine, fake_ha)
    await _meeting_holds_daytime(engine, fake_ha)
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(19, 59))
    assert {c for _, c, _ in walked} == {"daytime"} and engine.last_status.chapter_hold["chapter_id"] == "daytime"
    fake_ha.set("binary_sensor.meeting", "off")
    assert _scenes(await _tick(engine, at(20, 0))) == [DUSK_FADE] and _chapter(engine) == "dusk"
    assert engine.remembered.triggered == {} and _by_light(engine) == []
    assert [e.get("by") for e in _journal(engine, "chapter") if e["id"] == "dusk"] == [None]


# ----------------------------------------------------------------------------------------------- an end and the sun time


def _times(*spans) -> list[datetime]:
    return sorted({t for a, b, step in spans for t in _minutes(a, b, step)})


@pytest.mark.parametrize("dark", [True, False], ids=["started by light", "started at the sun time"])
@pytest.mark.parametrize(
    ("end", "ends"),
    [
        (clock("19:00"), None),
        (clock("21:00"), (21, 0)),
        (ChapterStart(kind="asleep", earliest="19:00", latest="23:30"), None),
        (ChapterStart(kind="asleep", earliest="21:00", latest="23:30"), (21, 0)),
    ],
    ids=["fixed before the sun time", "fixed after it", "waiting from before it", "waiting from after it"],
)
async def test_an_end_is_read_against_the_sun_time(engine, fake_ha, dark, end, ends):
    """An end with a time is read against the chapter's sun time, whenever it started: one at or before the sun time (19:43) is
    the next day's, so Dusk started by light at 17:45 runs on to Night as Dusk started at its sun time does; one after it is the
    same day's. The same for a waiting end's earliest (the building asleep from 19:10). A template means the same on a dark day
    as on a clear one."""
    _dusk_day(engine, fake_ha, end=end)
    s = engine.settings()
    s.asleep_entity = "binary_sensor.asleep"
    engine.save_settings(s)
    fake_ha.set("binary_sensor.asleep", "off")
    _lux(fake_ha, 30 if dark else 900)
    seen = {}
    for when in _times((at(17, 30), at(17, 50), 1), (at(17, 55), at(22, 0), 5), (at(19, 44), at(19, 44), 1)):
        if when == at(19, 10):
            fake_ha.set("binary_sensor.asleep", "on")
        await _tick(engine, when)
        seen[when] = _chapter(engine)
    assert seen[at(17, 45)] == ("dusk" if dark else "daytime") and seen[at(19, 44)] == "dusk"
    row = next(r for r in engine.last_status.timeline if r.chapter_id == "dusk")
    if end.kind == "clock":
        assert row.end == (at(*ends) if ends else at(int(end.time[:2]), 0, day=23)).isoformat()
    if ends:
        assert seen[at(20, 55)] == "dusk" and seen[at(21, 0)] is None
    else:
        assert seen[at(21, 55)] == "dusk" and engine.remembered.ended == {}
    assert seen[at(22, 0)] == "night"


async def _dusk_holds(engine, fake_ha, latest: str, dark: bool, until: datetime) -> dict[datetime, str | None]:
    """Dusk keeps Night waiting while the meeting is on (from 17:30), until `latest`; the light sensor dark (30 lx) or bright
    (900 lx) all afternoon. Tick from 16:00 to `until` (every 5 minutes, and at 16:44 and 19:44): the chapter after each tick."""
    _dusk_day(engine, fake_ha)
    _hold_on(engine, "dusk", latest)
    fake_ha.set("binary_sensor.meeting", "off")
    _lux(fake_ha, 30 if dark else 900)
    seen = {}
    for when in _times((at(16, 0), until, 5), (at(16, 44), at(16, 44), 1), (at(19, 44), at(19, 44), 1)):
        if when == at(17, 30):
            fake_ha.set("binary_sensor.meeting", "on")
        await _tick(engine, when)
        seen[when] = _chapter(engine)
    return seen


def _hard_end(engine, now: datetime) -> datetime | None:
    """Dusk's hold's hard end, as the hold reads it now (asked: nothing recorded)."""
    row = next(r for r in engine.last_status.timeline if r.chapter_id == "dusk")
    ch = next(c for c in engine.rows.chapters_for(date(2026, 9, 22), engine.settings(), live=True) if c.id == "dusk")
    return engine.chapter_holds.release(Moment(engine.settings(), now), date(2026, 9, 22), row, ch, now, ask=True)[2]


@pytest.mark.parametrize("dark", [True, False], ids=["started by light", "started at the sun time"])
@pytest.mark.parametrize(
    ("latest", "ends"),
    [("19:00", at(19, 0, day=23)), ("21:00", at(21, 0))],
    ids=["until before the sun time", "until after it"],
)
async def test_a_chapter_holds_hard_end_is_read_against_the_sun_time(engine, fake_ha, dark, latest, ends):
    """Dusk holds Night back while the meeting is on (from 17:30), "until" a time. That time is read against Dusk's sun time
    (19:43), whenever it started: "until 19:00", at or before the sun time, is 19:00 the next day, so Night is held back at
    22:00 as on a clear day (Dusk started by light at 16:44 would otherwise have let go at 19:00 that day); "until 21:00" is
    21:00 that day, on both, and Night starts at 22:00. A template means the same on a dark day as on a clear one."""
    seen = await _dusk_holds(engine, fake_ha, latest, dark, at(22, 0))
    assert seen[at(16, 44)] == ("dusk" if dark else "daytime") and seen[at(19, 44)] == "dusk"
    assert next(r for r in engine.last_status.timeline if r.chapter_id == "dusk").by == ("light" if dark else None)
    assert _hard_end(engine, at(22, 0)) == ends
    if ends.day == 23:
        assert seen[at(22, 0)] == "dusk" and engine.last_status.chapter_hold["until"] == ends.isoformat()
    else:
        assert seen[at(22, 0)] == "night" and engine.last_status.chapter_hold is None


async def test_a_chapter_holds_hard_end_after_a_restart_is_read_against_the_sun_time(engine, fake_ha, store, tmp_path):
    """Dusk started by light at 16:44, holding "until 19:00"; Cadence restarts at 20:00. The new engine reads the hard end
    against the sun time too: 19:00 the next day, and Night is held back at 22:00."""
    await _dusk_holds(engine, fake_ha, "19:00", True, at(20, 0))
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    _lux(fake_ha, 30)
    seen = set()
    for when in _minutes(at(20, 5), at(22, 0), 5):
        await _tick(again, when)
        seen.add(_chapter(again))
    assert seen == {"dusk"} and again.last_status.chapter["start"] == at(16, 44).isoformat()
    assert _hard_end(again, at(22, 0)) == at(19, 0, day=23)
    assert again.last_status.chapter_hold["until"] == at(19, 0, day=23).isoformat()
    await again.stop()


# ----------------------------------------------------------------------------------------------- Cadence switched off, away lights


async def test_a_start_by_light_while_cadence_is_off_is_recorded_as_a_waiting_start_is(engine, fake_ha):
    """Cadence is off until 18:00. Dusk starts by light at 17:45 as a waiting start would start then: recorded, saved and said,
    with nothing sent; at 18:00, when it is switched on again, Dusk's look comes up once, at once, and nothing is said by light again."""
    _dusk_day(engine, fake_ha)
    await engine.switch.off()
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(17, 59))
    assert _started_at(walked, "dusk") == at(17, 45) and fake_ha.calls == [] and engine.last_status.paused is not None
    assert engine.store.get(KIND_RUNTIME, "state")["triggered"] == {f"{D}|dusk": at(17, 45).isoformat()}
    assert _by_light(engine) == ["'Dusk' started by light: 30 lx (the sun time was 19:43)"]
    await engine.switch.on()
    walked = await _chapters(engine, at(18, 0), at(18, 5))
    dusk = ("scene", "turn_on", {"entity_id": "scene.evening"}, None)
    assert [c for _, _, s in walked for c in s] == [dusk] and len(_by_light(engine)) == 1


async def test_a_start_by_light_on_the_away_template(engine, fake_ha):
    """On away lights the Away template runs; its Away night starts by light (dusk, 40 lx) as any chapter does, remembered under
    the Away template's own key, so the day's template's chapter of the same day is not started with it."""
    from .test_away import AWAY_NIGHT
    from .test_away import _setup as _away_setup

    _away_setup(engine, fake_ha, at(17, 0))
    away = engine.store.get("template", "away")
    away["chapters"][1]["start"] = dusk().model_dump()
    engine.store.put("template", "away", away)
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(17, 50))
    assert _started_at(walked, "away_night") == at(17, 45) and AWAY_NIGHT in [c for _, _, s in walked for c in s]
    assert engine.remembered.triggered == {f"{D}|away:away_night": at(17, 45).isoformat()}
    assert _by_light(engine) == ["'Away night' started by light: 30 lx (the sun time was 19:43)"]


@pytest.mark.parametrize(
    ("what", "fields"),
    [("its hard end has passed", {"latest": "17:30"}), ("it has ended", {"end": clock("17:00")})],
)
async def test_a_hold_that_has_let_go_does_not_keep_a_start_by_light_waiting(engine, fake_ha, what, fields):
    """Daytime holds while the meeting is on, and it still is at 17:45, when it is dark (and has been since a reading at
    09:00: trusted at once); but Daytime's hold no longer keeps anything waiting (`what`): at 17:45 Dusk starts by light,
    and the hold's release is recorded with it."""
    _dusk_day(engine, fake_ha)
    await _meeting_holds_daytime(engine, fake_ha, **fields)
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 45), at(17, 50))
    assert f"{D}|daytime" in engine.remembered.released and _started_at(walked, "dusk") == at(17, 45) and len(_by_light(engine)) == 1


async def test_a_hold_released_earlier_in_the_day_does_not_keep_a_start_by_light_waiting(engine, fake_ha):
    """Daytime's hold let Afternoon start at 15:00 (the meeting was over): that hold has let go for the day. The meeting is on
    again from 17:00, and Dusk still starts by light at 17:45 (Afternoon holds nothing)."""
    _afternoon_day(engine, fake_ha, clock("15:00"))
    await _meeting_holds_daytime(engine, fake_ha)
    fake_ha.set("binary_sensor.meeting", "off")
    await _walk(engine, at(14, 55), at(15, 5), step=5)
    assert _chapter(engine) == "afternoon" and f"{D}|daytime" in engine.remembered.released
    fake_ha.set("binary_sensor.meeting", "on")
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 45), at(17, 50))
    assert _started_at(walked, "dusk") == at(17, 45)


async def test_a_hold_of_a_chapter_after_it_does_not_keep_a_start_by_light_waiting(engine, fake_ha):
    """Night holds while the meeting is on (not last night: its hold let Daytime start), and it is from 17:00: Night has not
    started, so its hold keeps nothing waiting, and Dusk starts by light at 17:45."""
    _dusk_day(engine, fake_ha)
    _hold_on(engine, "night")
    fake_ha.set("binary_sensor.meeting", "off")
    _lux(fake_ha, 900)
    await _tick(engine, at(9, 0))
    fake_ha.set("binary_sensor.meeting", "on")
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 45), at(17, 50))
    assert _started_at(walked, "dusk") == at(17, 45)


async def test_yesterdays_chapter_holding_into_the_morning_keeps_a_start_by_light_waiting(engine, fake_ha):
    """Morning by sunrise (07:01) above 200 lx is the day's first chapter; yesterday's Evening (18:00) holds while the meeting
    is on, and it is until 05:30: Morning does not start by light while it holds, and does when it lets go at 05:30 (the
    hold kept no chapter of today waiting)."""
    _configure(engine, fake_ha)
    _template(
        engine,
        _ch("morning", ChapterStart(kind="sun", sun_event="sunrise", direction="rising", light_lux=200)),
        _ch("evening", clock("18:00"), "day_cloudy"),
    )
    _hold_on(engine, "evening")
    fake_ha.set("binary_sensor.meeting", "on")
    fake_ha.set("sun.sun", "below_horizon", elevation=-8.0)
    _lux(fake_ha, 5)
    await _tick(engine, at(20, 0, day=21))
    _lux(fake_ha, 250)
    walked = await _chapters(engine, at(4, 30), at(5, 29))
    assert {c for _, c, _ in walked} == {"evening"} and engine.remembered.triggered == {} and _by_light(engine) == []
    fake_ha.set("binary_sensor.meeting", "off")
    walked = await _chapters(engine, at(5, 30), at(5, 31))
    assert _started_at(walked, "morning") == at(5, 30) and engine.remembered.triggered == {f"{D}|morning": at(5, 30).isoformat()}


async def test_last_nights_hold_keeps_a_marked_start_by_light_waiting(engine, fake_ha):
    """Late is marked at dawn (06:30) by light above 200 lx, its window open from 03:30; Overnight holds while the meeting is
    on, until 04:00. Late does not start by light while Overnight holds, and does when it lets go at 04:00."""
    _night(engine, fake_ha, marked(kind="sun", sun_event="dawn", direction="rising", light_lux=200))
    _hold_on(engine, "overnight")
    fake_ha.set("binary_sensor.meeting", "on")
    fake_ha.set("sun.sun", "below_horizon", elevation=-12.0)
    _lux(fake_ha, 250)
    await _tick(engine, at(23, 35))
    walked = await _chapters(engine, at(3, 0, day=23), at(3, 59, day=23))
    assert {c for _, c, _ in walked} == {"overnight"} and engine.remembered.triggered == {} and _by_light(engine) == []
    fake_ha.set("binary_sensor.meeting", "off")
    walked = await _chapters(engine, at(4, 0, day=23), at(4, 1, day=23))
    assert _started_at(walked, "late") == at(4, 0, day=23) and engine.remembered.triggered == {f"{D}|late": at(4, 0, day=23).isoformat()}


async def test_last_nights_waiting_chapter_the_day_has_taken_over_from_is_not_waited_for(engine, fake_ha):
    """Late waits for the building to be asleep from 04:00 (at 05:30 at the latest), and it never is; Early, an own chapter at
    04:30, bounds the night: from then Late will not run, and Morning starts by light on the next tick."""
    fake_ha.set("binary_sensor.asleep", "off")
    _light_morning(engine, fake_ha, marked(kind="asleep", earliest="04:00", latest="05:30"), _ch("early", clock("04:30"), "owl_glow"))
    s = engine.settings()
    s.asleep_entity = "binary_sensor.asleep"
    engine.save_settings(s)
    await _tick(engine, at(23, 35))
    walked = await _chapters(engine, at(3, 50, day=23), at(5, 40, day=23))
    assert _started_at(walked, "early") == at(4, 30, day=23) and _started_at(walked, "morning") == at(4, 31, day=23)
    assert LATE not in [c for _, _, s in walked for c in s]


# ----------------------------------------------------------------------------------------------- after the holds


def _no_light_level(engine) -> None:
    """The same template with no light level on any start: what the day does with no start by light."""
    t = engine.store.get("template", "standard_day")
    for ch in t["chapters"]:
        ch["start"]["light_lux"] = None
    engine.store.put("template", "standard_day", t)


async def _afternoon_held(engine, fake_ha, light: bool, **afternoon_hold) -> None:
    """Daytime 08:00 holds while the meeting is on, Afternoon 15:00 (scene.day_cloudy), Dusk by light below 40 lx (or with no
    light level), Night 22:00. No meeting in the morning; one from 14:00, so Daytime keeps Afternoon waiting from 15:00.
    `afternoon_hold`: Afternoon's own hold, on `binary_sensor.b`."""
    _afternoon_day(engine, fake_ha, clock("15:00"))
    if not light:
        _no_light_level(engine)
    _hold_on(engine, "daytime")
    if afternoon_hold:
        from cadence.models import ChapterHold

        t = engine.store.get("template", "standard_day")
        next(c for c in t["chapters"] if c["id"] == "afternoon")["hold"] = ChapterHold(entity_id="binary_sensor.b", **afternoon_hold).model_dump()
        engine.store.put("template", "standard_day", t)
    fake_ha.set("binary_sensor.meeting", "off")
    _lux(fake_ha, 900)
    await _tick(engine, at(9, 0))
    assert _chapter(engine) == "daytime" and engine.last_status.chapter_hold is None
    fake_ha.set("binary_sensor.meeting", "on")
    for h in (14, 15, 16, 17):
        await _tick(engine, at(h, 0))
    assert _chapter(engine) == "daytime" and engine.last_status.chapter_hold["chapter_id"] == "daytime"


@pytest.mark.parametrize("light", [True, False], ids=["by light", "with no light level"])
async def test_a_chapter_a_hold_kept_waiting_runs_before_a_start_by_light(engine, fake_ha, light):
    """Daytime keeps Afternoon (15:00) waiting until the meeting ends at 17:50; it is dark and trusted from 17:30. Afternoon
    starts at 17:50, as with no light level; Dusk starts by light on the next tick (with no light level, at its sun time)."""
    await _afternoon_held(engine, fake_ha, light)
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(17, 49))
    assert {c for _, c, _ in walked} == {"daytime"} and engine.remembered.triggered == {} and _by_light(engine) == []
    fake_ha.set("binary_sensor.meeting", "off")
    walked = await _chapters(engine, at(17, 50), at(17, 53))
    assert [(w, c, s) for w, c, s in walked if s] == [(at(17, 50), "afternoon", [CLOUDY]), *([(at(17, 51), "dusk", [DUSK_FADE])] if light else [])]
    assert engine.remembered.triggered == ({f"{D}|dusk": at(17, 51).isoformat()} if light else {})


async def test_a_hold_pushed_with_its_chapter_keeps_a_start_by_light_waiting(engine, fake_ha):
    """Daytime's hold pushes Afternoon (15:00) to 17:50; Afternoon holds while `binary_sensor.b` is on, until 17:30 at the
    latest, which from a start at 17:50 is tomorrow's 17:30; B is on. Dark from 17:50: Dusk does not start by light, nothing
    is recorded or said, Afternoon stays current. B clears at 18:50: the hold lets go, and Dusk starts by light then."""
    await _afternoon_held(engine, fake_ha, True, latest="17:30")
    fake_ha.set("binary_sensor.b", "on")
    await _chapters(engine, at(17, 30), at(17, 49))
    fake_ha.set("binary_sensor.meeting", "off")
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 50), at(18, 49))
    assert {c for _, c, _ in walked} == {"afternoon"} and engine.remembered.triggered == {} and _by_light(engine) == []
    row = next(r for r in engine.last_status.timeline if r.chapter_id == "dusk")
    assert row.by is None and row.start == "2026-09-22T19:43:20.073596-07:00"
    fake_ha.set("binary_sensor.b", "off")
    walked = await _chapters(engine, at(18, 50), at(18, 52))
    assert [c for _, c, _ in walked] == ["dusk"] * 3 and engine.remembered.triggered == {f"{D}|dusk": at(18, 50).isoformat()}
    assert [e.get("by") for e in _journal(engine, "chapter") if e["id"] == "dusk"] == ["light"]


async def test_last_nights_chapter_its_own_hold_kept_waiting_runs_before_a_start_by_light(engine, fake_ha):
    """Overnight holds while the meeting is on, until 05:30, keeping Late (marked at 05:00) waiting; Morning starts by sunrise
    above 200 lx, and it is. Late starts at 05:30 when the hold lets go, as with no light level, and Morning by light on the
    next tick."""
    _light_morning(engine, fake_ha, marked(kind="clock", time="05:00"))
    _hold_on(engine, "overnight")
    fake_ha.set("binary_sensor.meeting", "on")
    await _tick(engine, at(23, 35))
    walked = await _chapters(engine, at(3, 50, day=23), at(5, 29, day=23))
    assert {c for _, c, _ in walked} == {"overnight"} and engine.remembered.triggered == {} and _by_light(engine) == []
    fake_ha.set("binary_sensor.meeting", "off")
    walked = await _chapters(engine, at(5, 30, day=23), at(5, 32, day=23))
    assert [(c, s) for _, c, s in walked] == [("late", [LATE]), ("morning", [SUNNY]), ("morning", [])]
    assert engine.remembered.triggered == {f"{TOMORROW}|morning": at(5, 31, day=23).isoformat()}


async def test_last_nights_chapter_its_own_hold_kept_waiting_with_no_light_level(engine, fake_ha):
    _light_morning(engine, fake_ha, marked(kind="clock", time="05:00"))
    _no_light_level(engine)
    _hold_on(engine, "overnight")
    fake_ha.set("binary_sensor.meeting", "on")
    await _tick(engine, at(23, 35))
    await _chapters(engine, at(3, 50, day=23), at(5, 29, day=23))
    fake_ha.set("binary_sensor.meeting", "off")
    walked = await _chapters(engine, at(5, 30, day=23), at(5, 32, day=23))
    assert [(c, s) for _, c, s in walked] == [("late", [LATE]), ("late", []), ("late", [])]


async def test_a_chapter_yesterdays_hold_kept_waiting_runs_before_a_start_by_light(engine, fake_ha):
    """Yesterday's Evening holds into the morning while the meeting is on, until 05:30, keeping today's Early (05:00)
    waiting; Morning starts by sunrise above 200 lx, and it is. Early starts at 05:30, Morning by light at 05:31."""
    _configure(engine, fake_ha)
    _template(
        engine,
        _ch("early", clock("05:00"), "day_cloudy"),
        _ch("morning", ChapterStart(kind="sun", sun_event="sunrise", direction="rising", light_lux=200)),
        _ch("evening", clock("18:00"), "day_cloudy"),
    )
    _hold_on(engine, "evening")
    fake_ha.set("binary_sensor.meeting", "on")
    fake_ha.set("sun.sun", "below_horizon", elevation=-8.0)
    _lux(fake_ha, 5)
    await _tick(engine, at(20, 0, day=21))
    _lux(fake_ha, 250)
    walked = await _chapters(engine, at(4, 30), at(5, 29))
    assert {c for _, c, _ in walked} == {"evening"} and engine.remembered.triggered == {} and _by_light(engine) == []
    fake_ha.set("binary_sensor.meeting", "off")
    walked = await _chapters(engine, at(5, 30), at(5, 32))
    assert [(c, s) for _, c, s in walked] == [("early", [CLOUDY]), ("morning", [SUNNY]), ("morning", [])]
    assert engine.remembered.triggered == {f"{D}|morning": at(5, 31).isoformat()}


async def test_yesterdays_hold_pushed_with_its_chapter_keeps_a_start_by_light_waiting(engine, fake_ha):
    """Yesterday Daytime (12:00) held Evening (18:00) to 18:30; Evening holds while B is on until 18:15 at the latest, which
    from 18:30 is today's 18:15; B is on. This morning Morning's light comes (above 200 lx from 04:00): Evening is still
    holding, so nothing starts by light, nothing is recorded or said."""
    _configure(engine, fake_ha)
    _template(
        engine,
        _ch("morning", ChapterStart(kind="sun", sun_event="sunrise", direction="rising", light_lux=200)),
        _ch("daytime", clock("12:00"), "day_sunny"),
        _ch("evening", clock("18:00"), "day_cloudy"),
    )
    _hold_on(engine, "daytime")
    from cadence.models import ChapterHold

    t = engine.store.get("template", "standard_day")
    next(c for c in t["chapters"] if c["id"] == "evening")["hold"] = ChapterHold(entity_id="binary_sensor.b", latest="18:15").model_dump()
    engine.store.put("template", "standard_day", t)
    fake_ha.set("binary_sensor.meeting", "off")
    fake_ha.set("binary_sensor.b", "on")
    fake_ha.set("sun.sun", "above_horizon", elevation=30.0)
    _lux(fake_ha, 900)
    for h, m in ((9, 0), (12, 0), (12, 30)):
        await _tick(engine, at(h, m, day=21))
    fake_ha.set("binary_sensor.meeting", "on")
    for h, m in ((13, 0), (18, 0), (18, 10), (18, 20)):
        await _tick(engine, at(h, m, day=21))
    fake_ha.set("binary_sensor.meeting", "off")
    fake_ha.set("sun.sun", "below_horizon", elevation=-8.0)
    _lux(fake_ha, 5)
    for h, m in ((18, 30), (18, 31), (20, 0)):
        await _tick(engine, at(h, m, day=21))
    await _tick(engine, at(3, 0))
    assert _chapter(engine) == "evening" and engine.last_status.chapter_hold is None
    _lux(fake_ha, 250)
    walked = await _chapters(engine, at(4, 0), at(4, 40))
    assert {c for _, c, _ in walked} == {"evening"} and engine.remembered.triggered == {} and _by_light(engine) == []


async def test_a_chapter_between_by_light_after_a_hold(engine, fake_ha):
    """Daytime holds while the meeting is on, until 17:50; Glow by light at sunset (19:11) and Dusk by light at dusk (19:43),
    both below 40 lx, and it is from 17:30. 17:50: the hold lets go and Glow starts by light; Dusk by light at 17:51."""
    _afternoon_day(engine, fake_ha, ChapterStart(kind="sun", sun_event="sunset", light_lux=40))
    await _meeting_holds_daytime(engine, fake_ha)
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(17, 49))
    assert {c for _, c, _ in walked} == {"daytime"} and engine.remembered.triggered == {}
    fake_ha.set("binary_sensor.meeting", "off")
    walked = await _chapters(engine, at(17, 50), at(17, 53))
    assert [(w, c, s) for w, c, s in walked] == [
        (at(17, 50), "afternoon", [CLOUDY]),
        (at(17, 51), "dusk", [DUSK_FADE]),
        (at(17, 52), "dusk", []),
        (at(17, 53), "dusk", []),
    ]
    assert [m.split(":")[0] for m in _by_light(engine)] == ["'Afternoon' started by light", "'Dusk' started by light"]


async def test_a_restart_on_the_tick_after_a_hold_let_go(engine, fake_ha, store, tmp_path):
    """Daytime's hold lets go at 17:50 and Afternoon, which it kept waiting, starts then (its release recorded and saved);
    Cadence restarts before the next tick. The new engine starts nothing by light at once: Afternoon is current, and Dusk
    starts by light once the reading is steady again, said once; the hold's release is kept."""
    await _afternoon_held(engine, fake_ha, True)
    _lux(fake_ha, 30)
    await _walk(engine, at(17, 30), at(17, 49))
    fake_ha.set("binary_sensor.meeting", "off")
    await _tick(engine, at(17, 50))
    assert _chapter(engine) == "afternoon" and engine.remembered.triggered == {}
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    _lux(fake_ha, 30)
    walked = await _chapters(again, at(17, 51), at(18, 30))
    assert walked[0][1] == "afternoon" and again.remembered.released[f"{D}|daytime"] == at(17, 50).isoformat()
    when = _started_at(walked, "dusk")
    assert when is not None and at(17, 51) < when < at(18, 30) and len(_by_light(again)) == 1
    assert again.remembered.triggered == {f"{D}|dusk": when.isoformat()}
    await again.stop()


async def test_by_light_only_on_a_chapter_that_started_by_light(engine, fake_ha, store, tmp_path):
    """Dusk is due by light from 17:50 while Afternoon's hold (pushed to 17:50, B on, until tomorrow's 17:30) keeps it
    waiting; the light comes back up at 18:40 and B clears at 18:50. Dusk does not start at B's release (the light no longer
    says so) but at its sun time, and is not "by light" in the status, the journal or after a restart."""
    await _afternoon_held(engine, fake_ha, True, latest="17:30")
    fake_ha.set("binary_sensor.b", "on")
    await _chapters(engine, at(17, 30), at(17, 49))
    fake_ha.set("binary_sensor.meeting", "off")
    _lux(fake_ha, 30)
    await _walk(engine, at(17, 50), at(18, 39))
    _lux(fake_ha, 900)
    await _walk(engine, at(18, 40), at(18, 49))
    fake_ha.set("binary_sensor.b", "off")
    walked = await _chapters(engine, at(18, 50), at(19, 50), step=2)
    assert _started_at(walked, "dusk") == at(19, 44) and engine.remembered.triggered == {} and _by_light(engine) == []
    row = next(r for r in engine.last_status.timeline if r.chapter_id == "dusk")
    assert row.by is None and [e.get("by") for e in _journal(engine, "chapter") if e["id"] == "dusk"] == [None]
    await engine.stop()
    again = make_engine(store, fake_ha, tmp_path)
    await _tick(again, at(19, 55))
    row = next(r for r in again.last_status.timeline if r.chapter_id == "dusk")
    assert _chapter(again) == "dusk" and row.by is None and again.remembered.triggered == {}
    await again.stop()


@pytest.mark.parametrize("light", [True, False], ids=["by light", "with no light level"])
async def test_last_nights_own_chapter_its_hold_kept_waiting_runs_before_a_start_by_light(engine, fake_ha, light):
    """Last night Dusk (17:00) held Overnight (23:30) waiting while the meeting was on, and it is until 05:30; Late, marked
    after midnight, is at 08:00, after Morning's sunrise (07:02), so the night does not run it. Morning starts by light above
    200 lx, and it is. Overnight starts at 05:30 when the hold lets go (a row of the night kept waiting starts when it lets go,
    before the bound), and Morning by light on the next tick (with no light level, at its sun time)."""
    _light_morning(engine, fake_ha, marked(kind="clock", time="08:00"))
    if not light:
        _no_light_level(engine)
    _hold_on(engine, "dusk")
    fake_ha.set("binary_sensor.meeting", "off")
    await _tick(engine, at(16, 0))
    fake_ha.set("binary_sensor.meeting", "on")
    await _tick(engine, at(23, 35))
    assert _chapter(engine) == "dusk" and engine.last_status.chapter_hold["chapter_id"] == "dusk"
    walked = await _chapters(engine, at(3, 50, day=23), at(5, 29, day=23))
    assert {c for _, c, _ in walked} == {"dusk"} and engine.remembered.triggered == {} and _by_light(engine) == []
    fake_ha.set("binary_sensor.meeting", "off")
    walked = await _chapters(engine, at(5, 30, day=23), at(5, 32, day=23))
    if light:
        assert [(c, s) for _, c, s in walked] == [("overnight", [CLOUDY]), ("morning", [SUNNY]), ("morning", [])]
    else:  # (what the ticks after send is the night's own business: the same before this change)
        assert [c for _, c, _ in walked] == ["overnight"] * 3 and walked[0][2] == [CLOUDY]


async def test_last_nights_own_chapter_its_hold_kept_waiting_runs_before_a_marked_start_by_light(engine, fake_ha):
    """Last night Dusk held Overnight waiting while the meeting was on, and it is until 04:00; Late is marked at dawn (06:30)
    by light above 200 lx, its window open from 03:30. Late does not start by light over Overnight: Overnight starts at 04:00
    when the hold lets go, Late by light at 04:01."""
    _night(engine, fake_ha, marked(kind="sun", sun_event="dawn", direction="rising", light_lux=200))
    _hold_on(engine, "dusk")
    fake_ha.set("binary_sensor.meeting", "off")
    await _tick(engine, at(16, 0))
    fake_ha.set("binary_sensor.meeting", "on")
    fake_ha.set("sun.sun", "below_horizon", elevation=-12.0)
    _lux(fake_ha, 250)
    await _tick(engine, at(23, 35))
    walked = await _chapters(engine, at(3, 0, day=23), at(3, 59, day=23))
    assert {c for _, c, _ in walked} == {"dusk"} and engine.remembered.triggered == {} and _by_light(engine) == []
    fake_ha.set("binary_sensor.meeting", "off")
    walked = await _chapters(engine, at(4, 0, day=23), at(4, 2, day=23))
    assert [(c, s) for _, c, s in walked] == [("overnight", [CLOUDY]), ("late", [LATE]), ("late", [])]
    assert engine.remembered.triggered == {f"{D}|late": at(4, 1, day=23).isoformat()}


# ----------------------------------------------------------------------------------------------- asking a hold


async def _a_meeting_evening(tmp_path, name: str, light_lux: float | None) -> list[tuple]:
    """An engine of its own: Daytime holds while the meeting is on, Dusk with `light_lux`. The meeting is off (the hold's
    sensor clear) from 17:30 with the light bright (900 lx: not past 40), and on again from 18:00 to 20:30. Every minute from
    17:30 to 20:40: what each tick sent, `released`, the chapter and the chapter hold."""
    eng, ha, _ = _fresh(tmp_path, name)
    _fixed_clock(eng, ha)
    _dusk_day(eng, ha, dusk(light_lux))
    await _meeting_holds_daytime(eng, ha)
    ha.set("binary_sensor.meeting", "off")
    out = []
    for when in _minutes(at(17, 30), at(20, 40)):
        ha.set("binary_sensor.meeting", "on" if at(18, 0) <= when < at(20, 30) else "off")
        calls = await _tick(eng, when)
        st = eng.last_status
        out.append((when, _scenes(calls), dict(eng.remembered.released), _chapter(eng), st.chapter_hold and st.chapter_hold["chapter_id"]))
    assert eng.remembered.triggered == {} and _by_light(eng) == []
    await eng.stop()
    return out


async def test_asking_a_hold_records_nothing_when_nothing_starts_by_light(tmp_path):
    """The hold's sensor is clear at 17:45, in Dusk's window, while the light is not past the number: nothing starts by light,
    and nothing about the hold is recorded. The meeting is on again from 18:00: at the sun time the hold keeps Dusk waiting
    exactly as on the twin with no light level (every tick's calls, `released`, chapter and chapter hold), until 20:30."""
    by_light = await _a_meeting_evening(tmp_path, "a", 40)
    none = await _a_meeting_evening(tmp_path, "b", None)
    assert by_light == none
    seen = {when: (chapter, hold) for when, _, _, chapter, hold in by_light}
    assert seen[at(19, 45)] == ("daytime", "daytime") and seen[at(20, 30)] == ("dusk", None)


async def test_a_hold_that_would_let_go_lets_dusk_start_by_light_on_that_tick(engine, fake_ha):
    """Daytime holds while the meeting is on; the meeting is off and it is dark (30 lx) and trusted at 17:45: Dusk starts by
    light at 17:45, and the hold's release is recorded on that tick, once."""
    _dusk_day(engine, fake_ha)
    await _meeting_holds_daytime(engine, fake_ha)
    fake_ha.set("binary_sensor.meeting", "off")
    _lux(fake_ha, 30)
    before = len(_logged(engine, "'Daytime' hold"))  # (yesterday's Daytime let go at 09:00)
    walked = await _chapters(engine, at(17, 45), at(17, 50))
    assert [(w, c, s) for w, c, s in walked if s] == [(at(17, 45), "dusk", [DUSK_FADE])]
    assert engine.remembered.released[f"{D}|daytime"] == at(17, 45).isoformat() and engine.remembered.triggered == {
        f"{D}|dusk": at(17, 45).isoformat()
    }
    assert len(_logged(engine, "'Daytime' hold")) == before + 1 and len(_by_light(engine)) == 1


async def test_a_hold_that_holds_then_lets_go_lets_dusk_start_by_light(engine, fake_ha):
    """Dark and trusted from 17:45 with the meeting on: nothing is recorded or said. The meeting ends at 18:10: Dusk starts by
    light on that tick, the hold's release recorded with it, once. (Not a tick that skips a chapter: the hold kept only Dusk
    from starting, nothing between.)"""
    _dusk_day(engine, fake_ha)
    await _meeting_holds_daytime(engine, fake_ha)
    _lux(fake_ha, 30)
    before = len(_logged(engine, "'Daytime' hold"))  # (yesterday's Daytime let go at 09:00)
    walked = await _chapters(engine, at(17, 45), at(18, 9))
    assert {c for _, c, _ in walked} == {"daytime"} and engine.remembered.triggered == {} and _by_light(engine) == []
    assert f"{D}|daytime" not in engine.remembered.released and len(_logged(engine, "'Daytime' hold")) == before
    fake_ha.set("binary_sensor.meeting", "off")
    walked = await _chapters(engine, at(18, 10), at(18, 15))
    assert [(w, c, s) for w, c, s in walked if s] == [(at(18, 10), "dusk", [DUSK_FADE])]
    assert engine.remembered.released[f"{D}|daytime"] == at(18, 10).isoformat() and engine.remembered.triggered == {
        f"{D}|dusk": at(18, 10).isoformat()
    }
    assert len(_logged(engine, "'Daytime' hold")) == before + 1


@pytest.mark.parametrize(
    ("what", "meeting", "fields"),
    [("its sensor is clear", "off", {}), ("its hard end has passed", "on", {"latest": "17:30"}), ("it has ended", "on", {"end": clock("17:00")})],
)
async def test_asking_whether_a_hold_would_let_go_records_nothing(engine, fake_ha, what, meeting, fields):
    """`chapter_holds.release(…, ask=True)` gives the answer the hold pass would give (`what`: it lets go, at 17:45) and records,
    saves, logs and sends nothing; asked the usual way, the same answer is recorded."""
    _dusk_day(engine, fake_ha)
    await _meeting_holds_daytime(engine, fake_ha, **fields)
    fake_ha.set("binary_sensor.meeting", meeting)
    _freeze(engine, at(17, 45))
    row = next(r for r in engine.last_status.timeline if r.chapter_id == "daytime")
    ch = next(c for c in engine.rows.chapters_for(date(2026, 9, 22), engine.settings(), live=True) if c.id == "daytime")
    released, saved, said = dict(engine.remembered.released), copy.deepcopy(engine.store.get(KIND_RUNTIME, "state")), len(engine.events)
    asked = engine.chapter_holds.release(Moment(engine.settings(), at(17, 45)), date(2026, 9, 22), row, ch, at(17, 45), ask=True)
    assert asked[0] is False and asked[1] == at(17, 45)
    assert engine.remembered.released == released and engine.store.get(KIND_RUNTIME, "state") == saved and len(engine.events) == said
    assert engine.chapter_holds.release(Moment(engine.settings(), at(17, 45)), date(2026, 9, 22), row, ch, at(17, 45)) == asked
    assert engine.remembered.released[f"{D}|daytime"] == at(17, 45).isoformat() and len(engine.events) > said


# ----------------------------------------------------------------------------------------------- an end already due


def _asleep_ends_dusk(engine, fake_ha, earliest: str | None = None, light_lux: float | None = 40) -> None:
    """Dusk (by light below `light_lux`) ends when the building is asleep, from `earliest` (none: from its start)."""
    _dusk_day(engine, fake_ha, dusk(light_lux), end=ChapterStart(kind="asleep", earliest=earliest, latest="23:30" if earliest else None))
    s = engine.settings()
    s.asleep_entity = "binary_sensor.asleep"
    engine.save_settings(s)


async def test_a_chapter_does_not_start_by_light_while_its_end_is_already_due(engine, fake_ha):
    """Dusk ends when the building is asleep, with no earliest; the building is asleep and it is dark and trusted from 17:45.
    Dusk would start and end on the same tick: it does not start by light, nothing is said or recorded, Daytime stays current.
    The building wakes at 18:10: Dusk starts by light then, and is the chapter at the end of the tick."""
    _asleep_ends_dusk(engine, fake_ha)
    fake_ha.set("binary_sensor.asleep", "on")
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(18, 9))
    assert {c for _, c, _ in walked} == {"daytime"} and engine.daylight.reading.steady
    assert engine.remembered.triggered == {} and engine.remembered.ended == {} and _by_light(engine) == [] and _logged(engine, "ended by") == []
    fake_ha.set("binary_sensor.asleep", "off")
    walked = await _chapters(engine, at(18, 10), at(18, 15))
    assert [(w, c, s) for w, c, s in walked if s] == [(at(18, 10), "dusk", [DUSK_FADE])] and {c for _, c, _ in walked} == {"dusk"}
    assert engine.remembered.triggered == {f"{D}|dusk": at(18, 10).isoformat()} and engine.remembered.ended == {}


async def _asleep_all_evening(tmp_path, name: str, light_lux: float | None) -> list[tuple]:
    eng, ha, _ = _fresh(tmp_path, name)
    _fixed_clock(eng, ha)
    _asleep_ends_dusk(eng, ha, light_lux=light_lux)
    ha.set("binary_sensor.asleep", "on")
    _lux(ha, 30)
    out = []
    for when in _minutes(at(17, 30), at(22, 5)):
        said = len(eng.events)
        calls = await _tick(eng, when)
        msgs = [e["entry"]["message"] for e in eng.events[said:] if e.get("type") == "log"]
        out.append((when, calls, msgs, _chapter(eng), dict(eng.remembered.ended), copy.deepcopy(eng.look_on.record)))
    assert eng.remembered.triggered == {} and _by_light(eng) == []
    await eng.stop()
    return out


async def test_a_chapter_whose_end_stays_due_starts_at_its_sun_time_as_before(tmp_path):
    """The building never wakes: Dusk never starts by light; from its sun time on, every tick (calls, Activity, chapter,
    `ended`, `applied`) is as on the twin with no light level."""
    by_light = await _asleep_all_evening(tmp_path, "a", 40)
    none = await _asleep_all_evening(tmp_path, "b", None)
    sun_at = datetime.fromisoformat(SUN_TIME).replace(tzinfo=FIXED)
    assert [x for x in by_light if x[0] >= sun_at] == [x for x in none if x[0] >= sun_at]
    assert {x[3] for x in by_light if x[0] < sun_at} == {"daytime"}


async def test_an_end_with_its_earliest_still_to_come_does_not_keep_a_start_by_light_back(engine, fake_ha):
    """Dusk ends when the building is asleep from 21:00 (after its sun time: the same day's); asleep already. Dusk starts by
    light at 17:45 and ends at 21:00 as usual."""
    _asleep_ends_dusk(engine, fake_ha, earliest="21:00")
    fake_ha.set("binary_sensor.asleep", "on")
    _lux(fake_ha, 30)
    walked = await _chapters(engine, at(17, 30), at(21, 5), step=5)
    assert _started_at(walked, "dusk") == at(17, 45) and engine.remembered.ended == {f"{D}|dusk": at(21, 0).isoformat()}
    assert {c for w, c, _ in walked if w >= at(21, 0)} == {None}


def _told(engine, now, asleep) -> Today:
    """What the end step is told of the day by a tick at `now`: no default, today's or yesterday's."""
    nothing = engine.defaults.pick_from(None, None, lambda: None)
    return Today(Moment(engine.settings(), now), asleep, nothing, None, nothing, engine.defaults.default_for)


async def test_asking_whether_an_end_would_come_records_nothing(engine, fake_ha):
    """`ends.arm(…, ask=True)` answers as the end step would (the building is asleep: Dusk's end would come) and changes
    nothing: `ended`, the row, the saved runtime and Activity are as they were."""
    _asleep_ends_dusk(engine, fake_ha)
    fake_ha.set("binary_sensor.asleep", "on")
    await _tick(engine, at(17, 0))
    row = copy.deepcopy(next(r for r in engine.last_status.timeline if r.chapter_id == "dusk"))
    ch = next(c for c in engine.rows.chapters_for(date(2026, 9, 22), engine.settings(), live=True) if c.id == "dusk")
    before, saved, said = row.model_dump(), copy.deepcopy(engine.store.get(KIND_RUNTIME, "state")), len(engine.events)
    assert engine.ends.arm(_told(engine, at(17, 45), True), date(2026, 9, 22), row, ch, None, ask=True) is True
    assert (
        row.model_dump() == before
        and engine.remembered.ended == {}
        and engine.store.get(KIND_RUNTIME, "state") == saved
        and len(engine.events) == said
    )
    assert engine.ends.arm(_told(engine, at(17, 45), False), date(2026, 9, 22), row, ch, None, ask=True) is False


# ----------------------------------------------------------------------------------------------- an ask writes nothing


def _plain(value, seen: dict[int, object] | None = None, depth: int = 0):
    """A value as plain data, for comparing an engine's state before and after: containers and models by their contents,
    any other object by its attributes (each object once; what holds no data of its own, a lock or a task, by its type).

    `seen` keeps each object it has met, by its id: one made on the way (a `model_dump`) and let go gives its id to the next."""
    seen = {} if seen is None else seen
    if value is None or isinstance(value, (bool, int, float, str, bytes, date, datetime, timedelta)):
        return value
    if id(value) in seen or depth > 12:
        return ("seen", type(value).__name__)
    seen[id(value)] = value
    if isinstance(value, dict):
        return {repr(k): _plain(v, seen, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v, seen, depth + 1) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(repr(v) for v in value)
    if hasattr(value, "model_dump"):
        return _plain(value.model_dump(), seen, depth + 1)
    if hasattr(value, "__dict__") and not callable(value):
        return {"type": type(value).__name__, **{k: _plain(v, seen, depth + 1) for k, v in vars(value).items()}}
    return ("type", type(value).__name__)


def _everything(engine) -> dict:
    """Every attribute of the engine, public and private, as plain data, and everything in its store."""
    out = {k: _plain(v) for k, v in vars(engine).items() if k != "store"}
    out["store"] = [tuple(r) for r in engine.store._conn.execute("SELECT kind, id, body FROM docs ORDER BY kind, id").fetchall()]
    out["store_log"] = engine.store._conn.execute("SELECT COUNT(*) FROM log").fetchone()[0]
    return out


def _differences(before: dict, after: dict) -> dict:
    return {k: (before.get(k), after.get(k)) for k in before.keys() | after.keys() if before.get(k) != after.get(k)}


@pytest.mark.parametrize(
    ("meeting", "fields", "due", "expect"),
    [
        ("on", {}, (17, 45), True),
        ("off", {}, (17, 45), False),
        ("on", {"latest": "17:30"}, (17, 45), False),
        ("on", {"end": clock("17:00")}, (17, 45), False),
        ("on", {}, (19, 0), False),
    ],
    ids=["holds", "sensor clear", "hard end passed", "chapter ended", "next not due"],
)
async def test_asking_a_hold_changes_no_state_of_the_engine(engine, fake_ha, meeting, fields, due, expect):
    """Each answer `chapter_holds.release(…, ask=True)` can give leaves every attribute of the engine and its store as they were."""
    _dusk_day(engine, fake_ha)
    await _meeting_holds_daytime(engine, fake_ha, **fields)
    fake_ha.set("binary_sensor.meeting", meeting)
    await _tick(engine, at(17, 0))
    _freeze(engine, at(17, 45))
    row = next(r for r in engine.last_status.timeline if r.chapter_id == "daytime")
    ch = next(c for c in engine.rows.chapters_for(date(2026, 9, 22), engine.settings(), live=True) if c.id == "daytime")
    before = _everything(engine)
    asked = engine.chapter_holds.release(Moment(engine.settings(), at(17, 45)), date(2026, 9, 22), row, ch, at(*due), ask=True)
    assert asked[0] is expect and _differences(before, _everything(engine)) == {}


@pytest.mark.parametrize(
    ("end", "asleep", "now", "expect"),
    [
        (ChapterStart(kind="asleep"), True, (17, 45), True),
        (ChapterStart(kind="asleep"), False, (17, 45), False),
        (ChapterStart(kind="asleep", earliest="21:00", latest="23:30"), True, (17, 45), False),
        (ChapterStart(kind="asleep", earliest="20:00", latest="20:30"), False, (20, 45), True),
        (ChapterStart(kind="sensor", entity_id="binary_sensor.door", to_state="on"), None, (17, 45), True),
        (ChapterStart(kind="motion"), None, (17, 45), True),
        (ChapterStart(kind="motion"), None, (17, 45), False),
    ],
    ids=["asleep", "awake", "earliest ahead", "hard end passed", "sensor", "motion quiet", "motion on"],
)
async def test_asking_an_end_changes_no_state_of_the_engine(engine, fake_ha, end, asleep, now, expect):
    """Each answer `ends.arm(…, ask=True)` can give, a motion end with its sensor on included (the time motion was last seen
    is not remembered), leaves every attribute of the engine and its store as they were."""
    _dusk_day(engine, fake_ha, end=end, motion_entity="binary_sensor.dusk_motion")
    s = engine.settings()
    s.asleep_entity = "binary_sensor.asleep"
    engine.save_settings(s)
    fake_ha.set("binary_sensor.door", "on")
    fake_ha.set("binary_sensor.dusk_motion", "off" if expect or end.kind != "motion" else "on", _age_s=3600)
    await _tick(engine, at(17, 0))
    row = next(r for r in engine.last_status.timeline if r.chapter_id == "dusk")
    ch = next(c for c in engine.rows.chapters_for(date(2026, 9, 22), engine.settings(), live=True) if c.id == "dusk")
    before = _everything(engine)
    assert engine.ends.arm(_told(engine, at(*now), asleep), date(2026, 9, 22), row, ch, None, ask=True) is expect
    assert _differences(before, _everything(engine)) == {}


async def _motion_evening(tmp_path, monkeypatch, name: str, light_lux: float | None) -> list[tuple]:
    """Dusk (by light below `light_lux`, or with none) has its own motion sensor and ends when motion has gone quiet for 5
    minutes; Daytime holds while the meeting is on, until 20:00. Dark from 17:45; Dusk's motion is on until 19:58. Every
    minute from 17:30 to 20:10: the calls, `ended` and the chapter."""
    eng, ha, _ = _fresh(tmp_path, name)
    _fixed_clock(eng, ha)
    monkeypatch.setattr(engine_module.time, "time", lambda: eng.now().timestamp())  # (motion is timed by the engine's clock)
    _dusk_day(eng, ha, dusk(light_lux), end=ChapterStart(kind="motion"), motion_entity="binary_sensor.dusk_motion", motion_hold_minutes=5)
    await _meeting_holds_daytime(eng, ha)
    ha.set("binary_sensor.dusk_motion", "on")
    _lux(ha, 30)
    out = []
    for when in _minutes(at(17, 30), at(20, 10)):
        if when == at(19, 58):
            ha.set("binary_sensor.dusk_motion", "off")
        if when == at(20, 0):
            ha.set("binary_sensor.meeting", "off")
        calls = await _tick(eng, when)
        out.append((when, calls, dict(eng.remembered.ended), _chapter(eng)))
    assert eng.remembered.triggered == {} and _by_light(eng) == []
    await eng.stop()
    return out


async def test_asking_a_motion_end_does_not_change_a_later_end(tmp_path, monkeypatch):
    """Dusk's motion end is asked on every tick of its window while Daytime's hold keeps it waiting; the hold lets go at 20:00,
    with motion quiet only since 19:58. From then on, every tick is as on the twin with no light level: Dusk starts at 20:00
    and runs on (an ask that remembered the motion it saw would have ended it at once)."""
    by_light = await _motion_evening(tmp_path, monkeypatch, "a", 40)
    none = await _motion_evening(tmp_path, monkeypatch, "b", None)
    assert [x for x in by_light if x[0] >= at(20, 0)] == [x for x in none if x[0] >= at(20, 0)]
    assert {x[3] for x in by_light if x[0] >= at(20, 0)} == {"dusk"} and by_light[-1][2] == {}


# ----------------------------------------------------------------------------------------------- a report within the smoothing time


async def _reporting(engine, fake_ha, reports, start: datetime, end: datetime) -> list[tuple[datetime, str | None, list]]:
    """Tick every minute from `start` to `end`. The sensor says 20 lx (dark for Dusk's 40) at each time in `reports` and nothing
    in between, so each tick reads its last report at that report's age. Each tick's time, the chapter after it and the scenes
    it sent."""
    out = []
    for when in _minutes(start, end):
        last = max(r for r in reports if r <= when)
        _lux(fake_ha, 20, age_s=(when - last).total_seconds())
        calls = await _tick(engine, when)
        out.append((when, _chapter(engine), _scenes(calls)))
    return out


async def test_a_sensor_silent_since_before_the_window_starts_nothing_by_light(engine, fake_ha):
    """The simulation's storm: 20 lx every minute, then nothing from 16:15, half an hour before the window opens (16:43). At the
    window's first tick the last report is 29 minutes old: inside the stale time, so the sky still reads it live and steady and
    its median is 20 lx, but it was not made within the smoothing time (15 minutes), so nothing starts by light. Dusk starts at
    its sun time, as with no light level."""
    _dusk_day(engine, fake_ha)
    walked = await _reporting(engine, fake_ha, list(_minutes(at(15, 30), at(16, 15))), at(16, 0), at(16, 44))
    reading = engine.daylight.reading
    assert reading.sensor == "live" and reading.steady and reading.smoothed == 20 and not reading.fresh
    walked += await _reporting(engine, fake_ha, [at(16, 15)], at(16, 45), at(19, 45))
    assert _started_at(walked, "dusk") == at(19, 44)
    assert engine.remembered.triggered == {} and _by_light(engine) == []


async def test_a_sensor_silent_for_less_than_the_smoothing_time_can_still_start_it(engine, fake_ha):
    """The strip that is left: 20 lx every minute, then nothing from 16:34. At the window's first tick (16:44) the last report
    is 10 minutes old, within the smoothing time, so Dusk starts by light there, on a sensor that has said nothing for 10
    minutes. Past the smoothing time it could not have."""
    _dusk_day(engine, fake_ha)
    walked = await _reporting(engine, fake_ha, list(_minutes(at(15, 30), at(16, 34))), at(16, 0), at(16, 46))
    assert _started_at(walked, "dusk") == at(16, 44)
    assert engine.remembered.triggered == {f"{D}|dusk": at(16, 44).isoformat()} and len(_by_light(engine)) == 1


@pytest.mark.parametrize(
    ("silent_from", "starts"),
    [((17, 20), (17, 30)), ((17, 10), (19, 44))],
    ids=["10 minutes silent when the hold lets go", "20 minutes silent when the hold lets go"],
)
async def test_a_sensor_that_goes_silent_in_the_window_is_trusted_only_for_the_smoothing_time(engine, fake_ha, silent_from, starts):
    """Inside the window, dark and steady, Dusk is kept waiting by Daytime's hold while the meeting is on; the sensor goes
    silent, and the meeting ends at 17:30. With the last report 10 minutes old then, Dusk starts by light at 17:30; with it
    20 minutes old, nothing starts by light (though the sky still reads it live), and Dusk starts at its sun time."""
    _dusk_day(engine, fake_ha)
    await _meeting_holds_daytime(engine, fake_ha)
    reports = list(_minutes(at(15, 30), at(*silent_from)))
    walked = await _reporting(engine, fake_ha, reports, at(16, 0), at(17, 29))
    assert {c for _, c, _ in walked} == {"daytime"}
    fake_ha.set("binary_sensor.meeting", "off")
    walked += await _reporting(engine, fake_ha, reports, at(17, 30), at(19, 45))
    assert _started_at(walked, "dusk") == at(*starts)
    assert len(_by_light(engine)) == (1 if starts == (17, 30) else 0)


async def test_a_slow_sensor_starts_it_only_within_the_smoothing_time_after_a_report(engine, fake_ha):
    """A sensor that reports every 20 minutes (always inside the stale time, so live and steady), dark each time: at 16:45,
    25, 05 past the hour. At the window's first tick (16:44) its last report is 19 minutes old, so nothing starts; the report
    at 16:45 starts Dusk by light, on that tick."""
    _dusk_day(engine, fake_ha)
    reports = list(_minutes(at(15, 45), at(19, 45), step=20))
    walked = await _reporting(engine, fake_ha, reports, at(16, 0), at(16, 44))
    assert engine.daylight.reading.steady and not engine.daylight.reading.fresh and _chapter(engine) == "daytime"
    walked += await _reporting(engine, fake_ha, reports, at(16, 45), at(16, 46))
    assert _started_at(walked, "dusk") == at(16, 45)
    assert engine.remembered.triggered == {f"{D}|dusk": at(16, 45).isoformat()}


async def test_a_sensor_that_goes_quiet_in_the_stretch_is_believed_for_a_judging_time(engine, fake_ha):
    """Inside the stretch: bright (900 lx) every minute until 16:59, then one report of 5 lx at 17:00, then nothing. Cadence
    samples the last value on every tick and believes it for one judging time (15 minutes) after the report, so the median of
    the last 15 minutes' readings turns dark at 17:07 and Dusk starts by light there, on a report 7 minutes old. (The manual
    says so: a sensor's last word is believed for one judging time.)"""
    _dusk_day(engine, fake_ha)
    walked = []
    for when in _minutes(at(16, 0), at(17, 20)):
        if when < at(17, 0):
            _lux(fake_ha, 900)
        else:
            _lux(fake_ha, 5, age_s=(when - at(17, 0)).total_seconds())
        await _tick(engine, when)
        walked.append((when, _chapter(engine), []))
    assert _started_at(walked, "dusk") == at(17, 7)
    assert _by_light(engine) == ["'Dusk' started by light: 5 lx (the sun time was 19:43)"]


@pytest.mark.parametrize(("silent_from", "starts"), [((16, 20), (16, 44)), ((16, 10), (19, 44))], ids=["24 minutes", "34 minutes"])
async def test_with_smoothing_off_the_stale_time_is_the_limit(engine, fake_ha, silent_from, starts):
    """Smoothing off (0 minutes): a report within the stale time (30 minutes) is trusted. Silent from 16:20, the last report is
    24 minutes old at the window's first tick and Dusk starts by light there; silent from 16:10 it is 34 minutes old, and Dusk
    starts at its sun time."""
    _dusk_day(engine, fake_ha)
    s = engine.settings()
    s.sky.smooth_minutes = 0
    engine.save_settings(s)
    walked = await _reporting(engine, fake_ha, list(_minutes(at(15, 30), at(*silent_from))), at(16, 0), at(19, 45))
    assert _started_at(walked, "dusk") == at(*starts)
    assert len(_by_light(engine)) == (1 if starts == (16, 44) else 0)
