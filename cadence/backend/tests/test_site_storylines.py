"""A storyline is added, changed and removed while Cadence runs: what appears, what goes, and what the storylines that
remain never notice."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api.routes import build_router
from cadence.config import Options
from cadence.engine.applied import look_key
from cadence.engine.by_hand import hands
from cadence.engine.by_hand.hands import HandChange
from cadence.engine.reporting.days_ahead import DaysAhead
from cadence.engine.reporting.journal import Journal
from cadence.engine.sending import lamp_runner
from cadence.engine.site import Site, UnknownStoryline
from cadence.ha.client import HAError
from cadence.models import (
    STORYLINE_FIELDS,
    LampColour,
    LampGroup,
    LampLevel,
    LampScene,
    MusicAction,
    NamedCondition,
    RuleCondition,
    Settings,
    Storyline,
)
from cadence.seed import load_seed
from cadence.services import commands, lamp_editing
from cadence.store import Store
from cadence.storylines import forget_storyline, new_storyline_id, scoped

from .conftest import FakeHA, quick_lamp_checks
from .test_engine import _configure, _freeze

ZONE = "Etc/GMT+7"  # a fixed clock: no time here depends on the machine's time-zone data
NINE = datetime(2026, 9, 22, 9, 0, tzinfo=ZoneInfo(ZONE))
FIRST = ("sensor.cadence_status", "sensor.cadence_chapter", "sensor.cadence_days", "sensor.cadence_sky")
EXTERIOR = tuple(e.replace("cadence_", "cadence_exterior_") for e in FIRST)
X_NIGHT = ("scene", "turn_on", {"entity_id": "scene.x_night"}, None)


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    quick_lamp_checks(monkeypatch)
    monkeypatch.setattr(hands, "SETTLE_S", 0.05)
    monkeypatch.setattr(hands, "BLIND_S", 0)


# ----------------------------------------------------------------------------- the building


def _home(fake_ha: FakeHA) -> FakeHA:
    fake_ha.config["time_zone"] = ZONE
    return fake_ha


def _site(store, fake_ha, tmp_path, *, connect: bool = True, dry_run: bool = False) -> Site:
    """A site with the starter set-up and one storyline, at nine in the morning, as the add-on builds it."""
    _home(fake_ha)
    if not connect:
        fake_ha.connected.clear()
    load_seed(store, "starter")
    events: list[dict] = []
    site = Site(fake_ha, store, Options(dry_run=dry_run, data_dir=tmp_path), events.append)  # type: ignore[arg-type]
    site.events = events  # type: ignore[attr-defined]
    _configure(site.main, fake_ha)
    if connect:
        _connect(fake_ha)
    _at(site, NINE)
    return site


def _connect(fake_ha) -> None:
    """Home Assistant answers: every listener is told, as the client tells them."""
    fake_ha.connected.set()
    for cb in list(fake_ha._conn):
        cb(True)


def _at(site, when: datetime) -> None:
    for eng in site.engines.values():
        _freeze(eng, when)


async def _exterior(site, fake_ha, *, live: bool = True, **chapter):
    """Add "Exterior" and give it a day: a chapter 'Night' from 00:00 whose look is the keypad scene scene.x_night (LED
    switch.led_x_night) and the lamp scene 'x_glow' on light.x_porch. Live: its own dry run is switched off."""
    made = await site.add("Exterior")
    eng = site.engine(made.id)
    fake_ha.lamp("light.x_porch")
    fake_ha.set("switch.led_x_night", "off")
    lamp_editing.save_lamp_group(eng, LampGroup(id="x_lamps", name="Porch lamps", entities=["light.x_porch"]))
    lamp_editing.save_lamp_scene(eng, _glow("x_glow", "light.x_porch"))
    links = [{"entity_id": "scene.x_night", "led_entity": "switch.led_x_night"}]
    eng.store.put("scene", "x_night", {"id": "x_night", "name": "Night", "ha_scenes": links, "lamp_scene_ids": ["x_glow"]})
    night = {
        "id": "night",
        "name": "Night",
        "start": {"kind": "clock", "time": "00:00"},
        "variants": [{"key": "on", "label": "On", "scene_ids": ["x_night"]}],
        **chapter,
    }
    eng.store.put("template", "x_day", {"id": "x_day", "name": "Exterior day", "chapters": [night]})
    s = eng.settings()
    s.default_template_id = "x_day"
    eng.save_settings(s)
    if live:
        await site.change(made.id, dry_run=False)
    _at(site, NINE)
    return eng


def _glow(scene_id: str, lamp: str, brightness: int = 60) -> LampScene:
    return LampScene(id=scene_id, name=scene_id, tone=LampColour(kelvin=2700), levels={lamp: LampLevel(brightness=brightness)})


async def _until(true, what: str = "", limit: float = 20) -> None:
    """Wait until `true()` holds, however long the machine takes; an error after `limit` seconds."""
    end = time.monotonic() + limit
    while not true():
        assert time.monotonic() < end, f"never came: {what or true}"
        await asyncio.sleep(0.002)


async def _pass(site, n: int = 1) -> None:
    """`n` passes of the site's loop, and what they started in the background."""
    for _ in range(n):
        await site.tick_all()
    await asyncio.sleep(0.02)


def _posts(fake_ha, entities) -> list[str]:
    return [json.dumps(p, sort_keys=True) for p in getattr(fake_ha, "posted", []) if p[0] in entities]


def _held(store, sid: str) -> set[tuple[str, str]]:
    """Every document of the storyline's, whatever its kind: found by reading the whole table."""
    rows = store._conn.execute("SELECT kind, id, body FROM docs").fetchall()
    return {
        (r["kind"], r["id"])
        for r in rows
        if (r["kind"], r["id"]) == ("storyline", sid) or r["kind"].endswith(f":{sid}") or json.loads(r["body"]).get("storyline_id") == sid
    }


def _everything(store) -> list[tuple]:
    return [tuple(r) for r in store._conn.execute("SELECT kind, id, body FROM docs ORDER BY kind, id").fetchall()]


def _said(store, about: str = 'Storyline "') -> list[dict]:
    return [row for row in reversed(store.recent_log(500)) if row["message"].startswith(about)]


def _told(site) -> int:
    """How often the open pages were told that the list of storylines changed."""
    return sum(1 for m in site.events if m == {"type": "storylines"})


# ----------------------------------------------------------------------------- ids


@pytest.mark.parametrize(
    ("name", "taken", "sid"),
    [
        ("Exterior", (), "exterior"),
        ("Car park, north", (), "car_park_north"),
        ("Main", (), "main_2"),  # never the first storyline's
        ("Été!", (), "t"),
        ("灯", (), "storyline"),
        ("  ", (), "storyline"),
        ("Exterior", ("exterior",), "exterior_2"),
        ("Exterior", ("exterior", "exterior_2"), "exterior_3"),
        ("x" * 50, (), "x" * 32),
        ("x" * 50, ("x" * 32,), "x" * 30 + "_2"),
        ("a" * 31 + " b", (), "a" * 31),  # cut at 32, and no underscore left hanging
    ],
)
def test_an_id_is_made_from_the_name(name, taken, sid):
    assert new_storyline_id(name, taken) == sid
    assert Storyline(id=sid, name=name).id == sid


# ----------------------------------------------------------------------------- adding


async def test_a_storyline_is_added_while_the_site_runs(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    await _pass(site)
    made = await site.add("  Exterior ", "#123456")
    assert (made.id, made.name, made.color, made.order, made.dry_run) == ("exterior", "Exterior", "#123456", 1, True)
    assert made.settings == {"resend_after_minutes": 10}
    assert Storyline(**store.get("storyline", "exterior")) == made
    assert list(site.engines) == ["main", "exterior"] and site.main.running == {"main", "exterior"}
    assert [s.id for s in site.storylines()] == ["main", "exterior"]
    ext = site.engine("exterior")
    assert ext.lock is site.main.lock and ext._wake is site.main._wake and ext.ha_scenes is site.main.ha_scenes
    assert ext.switches is site.switches
    assert ext.templates() == {} and str(ext.place.tz()) == ZONE and ext.place.where["time_zone"] == ZONE
    assert ext.settings().resend_after_minutes == 10
    _at(site, NINE)
    await _pass(site)
    assert ext.last_status is not None and ext.last_status.chapter is None and ext.last_status.dry_run is True
    assert {json.loads(p)[0] for p in _posts(fake_ha, EXTERIOR)} == set(EXTERIOR)
    assert [(r["message"], r["level"], r["kind"], r.get("storyline")) for r in _said(store)] == [
        ('Storyline "Exterior" added (dry run)', "info", "system", None)
    ]
    assert _told(site) == 1
    assert (await site.add("Cabins")).order == 2


async def test_a_new_storyline_changes_nothing_of_the_firsts(tmp_path):
    """The same three hours, with and without a storyline added on the way: what the first posts, sends and stores is the same."""

    async def morning(name: str, *, add: bool) -> tuple:
        store, fake_ha = Store(tmp_path / f"{name}.db"), FakeHA()
        fake_ha.set("sun.sun", "above_horizon", elevation=30.0)
        fake_ha.set("sensor.lux", "500", device_class="illuminance")
        site = _site(store, fake_ha, tmp_path)
        for step in range(12):
            _at(site, NINE + timedelta(minutes=15 * step))
            await _pass(site)
            if add and step == 3:
                await site.add("Exterior")
        if add:
            assert _posts(fake_ha, EXTERIOR)
        for eng in site.engines.values():
            eng.lamps.stop_all()
        kept = [(k, i, b) for k, i, b in _everything(store) if (k, i) not in _held(store, "exterior")]
        store.close()
        return _posts(fake_ha, FIRST), fake_ha.calls, kept

    alone, beside = await morning("alone", add=False), await morning("beside", add=True)
    assert len(alone[0]) > 3 and alone[1]
    assert beside == alone


async def _switched(site, eng) -> list[str]:
    """What a storyline's switch answers, by the command and by the route, and a template changed today while it is off."""
    app = FastAPI()
    app.include_router(build_router(site))
    page, said = TestClient(app), []
    for mode in ("off", "off_today", "on"):
        assert await commands.handle(eng, {"command": "switch", "mode": mode})
        answer = page.post("/api/engine/switch", json={"mode": mode}, params={"storyline": eng.storyline}).json()
        assert answer == {"ok": True, "message": eng.last_command["message"]}
        said.append(answer["message"])
    await eng.switch.off(today=True)
    said.append((await eng.template_change.ask({"template_id": eng.settings().default_template_id}))[1].partition(" (saved, ")[2])
    await eng.switch.on()
    return said


async def test_the_switchs_answers_name_the_storyline_when_the_site_has_more_than_one(store, fake_ha, tmp_path):
    """Each has a switch of its own: "Cadence is off" would leave open whose, and "Exterior is off" would say that its lights are.
    Activity says Cadence as ever: it is kept for each."""

    def of(whose: str = "") -> list[str]:  # (both run a template with a chapter at 00:00)
        off, today = f"Cadence is off{whose}", f"Cadence is off{whose} until 00:00"
        return [off, today, f"Cadence is on{whose}", f"{today})"]

    site = _site(store, fake_ha, tmp_path)
    s = site.main.settings()
    s.site_name = "Example Hall"
    site.main.save_settings(s)
    assert await _switched(site, site.main) == of()  # one storyline: whatever the site is called
    ext = await _exterior(site, fake_ha)
    assert await _switched(site, ext) == of(" for Exterior") and await _switched(site, site.main) == of(" for Example Hall")
    await site.change("exterior", name="Outside")
    assert await _switched(site, ext) == of(" for Outside")
    lines = {line["message"] for line in store.recent_log(500) if line["kind"] == "switch"}
    assert lines == {"Cadence switched off", "Cadence switched off until 00:00", "Cadence switched on"}
    await site.remove("exterior")
    assert await _switched(site, site.main) == of()


async def test_a_storyline_added_while_home_assistant_is_away(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path, connect=False)
    site.main.place._restore({"time_zone": ZONE, "latitude": 49.0, "longitude": -123.0, "elevation": 20})  # saved before the restart
    await site.add("Exterior")
    ext = site.engine("exterior")
    assert str(ext.place.tz()) == ZONE and ext.place.sun() is not None and ext.place.where == site.main.place.where
    assert store.get("runtime:exterior", "state")["place"] == site.main.place.where  # for a restart before Home Assistant is back
    assert not ext.day_journal.live
    _at(site, NINE)
    await _pass(site)
    assert not _posts(fake_ha, EXTERIOR)
    _connect(fake_ha)
    assert ext.day_journal.live
    await _pass(site)
    assert {json.loads(p)[0] for p in _posts(fake_ha, EXTERIOR)} == set(EXTERIOR)


async def test_a_storyline_added_on_a_first_start_waits_for_the_place(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path, connect=False)
    assert site.main.place.where is None
    await site.add("Exterior")
    ext = site.engine("exterior")
    await _pass(site)
    assert ext.place.where is None
    _connect(fake_ha)
    assert ext.place.where["time_zone"] == ZONE


async def test_names_that_are_refused(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    assert (await site.add("Main")).id == "main_2"
    assert (await site.add("灯")).id == "storyline"
    await site.add("Exterior")
    for name in ("Exterior", " exterior", "EXTERIOR ", site.main.settings().site_name.upper()):
        with pytest.raises(ValueError, match="already a storyline called"):
            await site.add(name)
    for name in ("", "   "):
        with pytest.raises(ValueError, match="needs a name"):
            await site.add(name)
    assert list(site.engines) == ["main", "main_2", "storyline", "exterior"] and _told(site) == 3
    assert (await site.add("Exterior!")).id == "exterior_2"  # another name, whose id is taken


async def test_an_id_of_a_storyline_that_is_not_run_is_not_used_again(store, fake_ha, tmp_path):
    store.put("storyline", "exterior", {"id": "exterior"})  # it has no name, so it is not run: it keeps its id
    site = _site(store, fake_ha, tmp_path)
    assert (await site.add("Exterior")).id == "exterior_2"
    assert store.get("storyline", "exterior") == {"id": "exterior"}


@pytest.mark.parametrize(
    ("kind", "key", "doc"),
    [
        ("scene", "x_old", {"id": "x_old", "name": "Old", "storyline_id": "exterior"}),
        ("chapter", "x_old", {"id": "x_old", "name": "Old", "storyline_id": "exterior"}),
        ("plan:exterior", "2026-09-22", {"date": "2026-09-22"}),
        ("runtime:exterior", "state", {"triggered": {}}),
    ],
)
async def test_an_id_that_still_has_a_document_is_not_used_again(store, fake_ha, tmp_path, kind, key, doc):
    """What a storyline taken out by hand left behind: a new one never finds it."""
    store.put(kind, key, doc)
    site = _site(store, fake_ha, tmp_path)
    made = await site.add("Exterior")
    assert made.id == "exterior_2" and set(site.contents(made.id).values()) == {0}
    assert store.get(kind, key) == doc
    await site.remove(made.id)
    assert store.get(kind, key) == doc
    assert (await site.add("Exterior")).id == "exterior_2"  # an id whose documents all went is free again


@pytest.mark.parametrize("fails", ["the line", "the pages"])
async def test_a_storyline_that_was_added_is_not_reported_as_failed(store, fake_ha, tmp_path, caplog, fails):
    """It runs, but Activity cannot be written, or a page cannot be told: the caller still hears that it was added."""
    site = _site(store, fake_ha, tmp_path, connect=False)  # (a connection would wake the loop by itself)
    if fails == "the line":
        store._conn.execute("CREATE TRIGGER full BEFORE INSERT ON log BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    else:

        def broken(_message) -> None:
            raise RuntimeError("no pages")

        site.emit = broken
    site._wake.clear()
    made = await site.add("Exterior")
    assert made.id == "exterior" and site.engine("exterior").storyline == "exterior" and site.main.running == {"main", "exterior"}
    assert Storyline(**store.get("storyline", "exterior")) == made
    assert site._wake.is_set() and not site._lock.locked()
    assert _told(site) == (1 if fails == "the line" else 0)
    assert [r for r in caplog.records if r.levelname == "ERROR" and "exterior" in r.getMessage()]  # it is not lost either


async def test_a_storyline_that_can_neither_be_built_nor_taken_out_again_says_why_and_can_be_removed(store, fake_ha, tmp_path, monkeypatch):
    site = _site(store, fake_ha, tmp_path)
    before = _everything(store)

    def broken(*_args):
        raise RuntimeError("it could not be built")

    store._conn.execute("CREATE TRIGGER full BEFORE DELETE ON docs BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    with monkeypatch.context() as m:
        m.setattr(DaysAhead, "stale", broken)  # (the last thing a connection does)
        with pytest.raises(RuntimeError, match="it could not be built"):  # not the rollback's own error
            await site.add("Exterior")
    assert list(site.engines) == ["main"] and store.get("storyline", "exterior") and not site._lock.locked()
    assert [(s.id, why) for s, why in site.left_out()] == [("exterior", "it could not be built")] and _told(site) == 1
    store._conn.execute("DROP TRIGGER full")
    await site.remove("exterior")
    assert _everything(store) == before and site.left_out() == []
    assert (await site.add("Exterior")).id == "exterior"


async def test_an_engine_that_cannot_be_stopped_is_taken_out_of_the_store_all_the_same(store, fake_ha, tmp_path, monkeypatch):
    from cadence.engine import engine as engine_mod

    site = _site(store, fake_ha, tmp_path)
    before = _everything(store)

    def broken(*_args):
        raise RuntimeError("it could not be connected")

    async def stuck(_self):
        raise RuntimeError("nor stopped")

    with monkeypatch.context() as m:
        m.setattr(DaysAhead, "stale", broken)
        m.setattr(engine_mod.Engine, "leave", stuck)
        with pytest.raises(RuntimeError, match="it could not be connected"):
            await site.add("Exterior")
    assert store.get("storyline", "exterior") is None and _everything(store) == before and site.left_out() == []


@pytest.mark.parametrize("fails", ["building", "connecting"])
async def test_a_storyline_that_cannot_be_built_is_taken_out_again(store, fake_ha, tmp_path, monkeypatch, fails):
    site = _site(store, fake_ha, tmp_path)
    before, heard, listening = _everything(store), len(site.switches.heard), _listening(fake_ha)

    def broken(*_args):
        raise RuntimeError("no")

    with monkeypatch.context() as m:
        if fails == "building":
            m.setattr(Journal, "load", broken)
        else:
            m.setattr(DaysAhead, "stale", broken)  # (the last thing a connection does)
        with pytest.raises(RuntimeError, match="no"):
            await site.add("Exterior")
    assert _everything(store) == before and list(site.engines) == ["main"] and site.main.running == {"main"}
    assert _said(store) == [] and _told(site) == 0 and not site._lock.locked()
    assert len(site.switches.heard) == heard and _listening(fake_ha) == listening
    assert (await site.add("Exterior")).id == "exterior"


def _listening(fake_ha) -> tuple:
    return len(fake_ha._listeners), len(fake_ha._conn), {k: len(v) for k, v in fake_ha._events.items()}


# ----------------------------------------------------------------------------- changing


async def test_the_first_storyline_is_renamed_as_the_site(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    before = site.main.settings()
    was = before.site_name
    out = await site.change("main", name=" Lodge ")
    assert (out.id, out.name) == ("main", "Lodge")
    after = site.main.settings()
    assert after.site_name == "Lodge" and after == before.model_copy(update={"site_name": "Lodge"})
    assert store.list("storyline") == []
    assert [r["message"] for r in _said(store)] == [f'Storyline "{was}" renamed to "Lodge"'] and _told(site) == 1
    for asked in ({"color": "#fff"}, {"dry_run": True}, {"dry_run": False}, {"name": "Barn", "dry_run": True}):
        with pytest.raises(ValueError, match="first storyline"):
            await site.change("main", **asked)
    with pytest.raises(ValueError, match="first storyline"):
        await site.remove("main")
    with pytest.raises(ValueError, match="first storyline"):
        site.contents("main")
    assert site.main.settings() == after and _told(site) == 1


async def test_a_storyline_is_renamed_coloured_and_goes_live(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha, live=False)
    await _pass(site)
    told, settings = _told(site), store.get("storyline", "exterior")["settings"]
    site._wake.clear()
    out = await site.change("exterior", name="Outside", color="#00aa00", dry_run=False)
    assert site._wake.is_set()  # the status says so at once, not at the next pass
    assert (out.id, out.name, out.color, out.dry_run) == ("exterior", "Outside", "#00aa00", False)
    assert Storyline(**store.get("storyline", "exterior")) == out and out.settings == settings
    assert _told(site) == told + 1
    assert [r["message"] for r in _said(store)][1:] == ['Storyline "Exterior" renamed to "Outside"', 'Storyline "Outside": dry run off']
    assert all("storyline" not in r for r in _said(store))  # in the first storyline's log
    await _pass(site)
    names = {eid: attrs["friendly_name"] for eid, _, attrs in fake_ha.posted}
    assert [names[e] for e in EXTERIOR] == [f"Cadence{what} (Outside)" for what in ("", " chapter", " days", " sky")]
    await site.change("exterior", dry_run=True)
    assert _said(store)[-1]["message"] == 'Storyline "Outside": dry run on'
    ext.save_settings(ext.settings())  # a Settings save keeps what is not a setting
    assert Storyline(**store.get("storyline", "exterior")).dry_run is True
    told, rows = _told(site), len(store.recent_log(500))
    await site.change("exterior", color="#0000aa")  # a colour is not said in Activity
    assert _told(site) == told + 1 and len(store.recent_log(500)) == rows
    await site.change("exterior", name="Outside", color="#0000aa", dry_run=True)  # nothing changed: nothing said
    assert _told(site) == told + 1 and len(store.recent_log(500)) == rows


async def test_a_name_another_storyline_has_is_refused_on_a_change(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    await site.add("Exterior")
    await site.add("Cabins")
    stored = _everything(store)
    for sid, name in (("exterior", "CABINS"), ("main", "Exterior "), ("exterior", site.main.settings().site_name), ("exterior", " "), ("main", "")):
        with pytest.raises(ValueError):
            await site.change(sid, name=name, **({"dry_run": False} if sid != "main" else {}))
    assert _everything(store) == stored
    assert (await site.change("exterior", name="EXTERIOR")).name == "EXTERIOR"  # its own name, written another way
    for asked in (site.change("nowhere", name="X"), site.remove("nowhere")):
        with pytest.raises(UnknownStoryline):
            await asked
    with pytest.raises(UnknownStoryline):
        site.contents("nowhere")


async def test_a_colour_is_written_one_way_or_there_is_none(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    for color in ("green", "#0a0", "#00aa0", "#00aa000", "00aa00", "#00aa0g", " ", "#00aa00\n", "#00aa00;x"):
        with pytest.raises(ValueError, match="^A colour looks like #7fb1d6$"):
            await site.add("Exterior", color)
    assert store.list("storyline") == []
    assert (await site.add("Exterior", "")).color is None and store.get("storyline", "exterior")["color"] is None
    assert (await site.change("exterior", color="#7FB1d6")).color == "#7FB1d6"
    stored = _everything(store)
    with pytest.raises(ValueError, match="A colour looks like"):
        await site.change("exterior", name="Outside", color="blue")  # and nothing else of it is kept
    assert _everything(store) == stored
    assert (await site.change("exterior", name="Outside")).color == "#7FB1d6"
    told = _told(site)
    assert (await site.change("exterior", color="")).color is None and store.get("storyline", "exterior")["color"] is None
    assert _told(site) == told + 1


@pytest.mark.parametrize("sid", ["main", "exterior"])
async def test_a_setting_of_the_whole_site_counts_in_every_storylines_coming_days_at_once(store, fake_ha, tmp_path, sid):
    """A condition named in Settings, opened from either storyline: both name it on its days with the next pass, with not a
    second gone by."""
    site = _site(store, fake_ha, tmp_path)
    await _exterior(site, fake_ha)

    async def holds() -> list[list[str]]:
        await _pass(site)
        last = [[attrs for eid, _, attrs in fake_ha.posted if eid == entity][-1] for entity in (FIRST[2], EXTERIOR[2])]
        return [[d["date"] for d in attrs["days"][:7] if d.get("holds") == ["Midweek"]] for attrs in last]

    assert await holds() == [[], []]
    eng = site.engine(sid)
    s = eng.settings()
    midweek = [RuleCondition(kind="weekday", weekdays=[2])]
    s.named_conditions = [NamedCondition(id="midweek", name="Midweek", conditions=midweek)]
    eng.save_settings(s)
    assert await holds() == [["2026-09-23"]] * 2


async def test_a_name_has_a_length(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    longest = "é" * 60
    assert (await site.add(f"  {longest}  ")).name == longest
    for asked in (site.add("x" * 61), site.change(site.storylines()[1].id, name="x" * 61), site.change("main", name="x" * 61)):
        with pytest.raises(ValueError, match="^A name can be at most 60 characters$"):
            await asked
    assert [s.name for s in site.storylines()] == [site.main.settings().site_name, longest]


async def test_a_storylines_own_dry_run_stops_it_alone(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha, live=False)
    assert ext.is_dry_run() and not site.main.is_dry_run() and not site.is_dry_run()
    await _pass(site)
    await ext.lamps.settle()
    sent = {c[2]["entity_id"] for c in fake_ha.calls if c[:2] == ("scene", "turn_on")}
    assert sent == {"scene.day_sunny"} and fake_ha.state("light.x_porch") == "off"  # the first's look goes out, the exterior's does not
    said = [r["message"] for r in store.recent_log(500) if r.get("storyline") == "exterior"]
    assert any("DRY RUN" in m and "scene.x_night" in m for m in said)
    # Switched off, it sends nothing at that moment, nor on the ticks after: the look comes with the next chapter, or by hand.
    fake_ha.calls.clear()
    await site.change("exterior", dry_run=False)
    assert not ext.is_dry_run()
    await _pass(site, 3)
    assert fake_ha.calls == []
    assert await ext.by_request.look(None, None) is True
    await ext.lamps.settle()
    assert X_NIGHT in fake_ha.calls and fake_ha.is_on("light.x_porch")
    # The site's own switch still stops both, and so does the add-on's.
    s = site.main.settings()
    s.dry_run = True
    site.main.save_settings(s)
    assert site.main.is_dry_run() and ext.is_dry_run()
    s.dry_run = False
    site.main.save_settings(s)
    assert not site.main.is_dry_run() and not ext.is_dry_run()
    ext.opts.dry_run = True
    assert site.main.is_dry_run() and ext.is_dry_run()


LOOKS = [{"key": "on", "label": "On", "scene_ids": ["x_night"]}, {"key": "late", "label": "Late", "when": {"motion": True}, "scene_ids": ["x_late"]}]
GONE_LIVE = "Manual hold released: it began in the dry run, which is over"


async def _held_by_another(site, fake_ha, ext) -> None:
    """The exterior's look is up, then another automation, still running, switches its keypad light off: a hold begins."""
    await _pass(site)
    await fake_ha.fire("switch.led_x_night", "on")
    ext.look_watch.expected_leds.clear()
    ext.look_watch.active_leds.add("switch.led_x_night")
    await fake_ha.fire("switch.led_x_night", "off")
    await _until(lambda: ext.keypad_changes.pending is None, "the change judged")
    assert ext.hold.active
    await ext.lamps.settle()
    fake_ha.calls.clear()


def _of(store, sid: str, text: str) -> list[str]:
    """The lines of Activity with `text` in the log of `sid` ("" for the first storyline)."""
    return [r["message"] for r in reversed(store.recent_log(500)) if (r.get("storyline") or "") == sid and text in r["message"]]


async def _hour_away(site, fake_ha) -> None:
    """The connection to Home Assistant is lost for an hour, and one pass is made once it is back."""
    fake_ha.connected.clear()
    for cb in list(fake_ha._conn):
        cb(False)
    _at(site, NINE + timedelta(hours=1))
    _connect(fake_ha)
    await _pass(site)


@pytest.mark.parametrize("restarted", [False, True])
async def test_a_hold_begun_in_a_storylines_dry_run_ends_with_it(store, fake_ha, tmp_path, restarted):
    """Nothing real was being held, and held on it would have kept the look from going out after an outage. Nothing is
    sent as it ends."""
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha, live=False)
    await _held_by_another(site, fake_ha, ext)
    if restarted:
        await site.stop()
        fake_ha._conn.clear()
        fake_ha._listeners.clear()
        site = _site(store, fake_ha, tmp_path)
        ext = site.engine("exterior")
        await _pass(site)
        fake_ha.calls.clear()
        assert ext.hold.active
    await site.change("exterior", dry_run=False)
    assert not ext.hold.active and "dry_hold" not in store.get("runtime:exterior", "state")
    await _pass(site, 3)
    assert fake_ha.calls == []
    assert _of(store, "exterior", "Manual hold") == [GONE_LIVE] and _of(store, "", "Manual hold") == []
    await _hour_away(site, fake_ha)
    await ext.lamps.settle()
    assert _of(store, "exterior", "Back after") == ["Back after 60 minutes: 'Night' · On"]
    assert X_NIGHT in fake_ha.calls and fake_ha.is_on("light.x_porch")
    await site.stop()


async def test_a_look_that_changed_under_that_hold_is_not_sent_as_it_ends(store, fake_ha, tmp_path):
    """Another look is wanted by now. The last tick of the dry run takes it as on, as the dry run does with every look."""
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha, live=False, variants=LOOKS, reevaluate=True)
    ext.store.put("scene", "x_late", {"id": "x_late", "name": "Late", "ha_scenes": [{"entity_id": "scene.x_late"}]})
    await _held_by_another(site, fake_ha, ext)
    wanted = ext.choices.look
    ext.choices.look = lambda ch, forced, ctx, *a: wanted(ch, "late", ctx, *a)  # type: ignore[method-assign]
    await _pass(site)
    assert ext.look_on.record["variant_key"] == "on"  # the hold keeps it out
    await site.change("exterior", dry_run=False)
    assert not ext.hold.active and ext.look_on.record["variant_key"] == "late"
    await _pass(site, 3)
    assert fake_ha.calls == []
    assert _of(store, "exterior", "Variant change") == ["Variant change → 'Night' · Late"]
    await site.stop()


async def test_a_dry_run_ends_even_when_its_last_tick_fails(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha, live=False)
    await _held_by_another(site, fake_ha, ext)

    async def broken() -> None:
        raise RuntimeError("no")

    ext.tick = broken  # type: ignore[method-assign]
    assert (await site.change("exterior", dry_run=False)).dry_run is False
    assert not ext.hold.active and not ext.is_dry_run()
    await site.stop()


async def test_every_other_hold_stays_when_a_dry_run_goes_off(store, fake_ha, tmp_path):
    """One begun live, before the storyline's dry run; one begun in the site's dry run; and none ends for a change that is refused, nor
    for any other change."""
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha)
    await _held_by_another(site, fake_ha, ext)
    await site.change("exterior", dry_run=True)
    await site.change("exterior", dry_run=False)
    assert ext.hold.active and _of(store, "exterior", "Manual hold") == []
    ext.hold.release("released by code")

    s = site.main.settings()
    s.dry_run = True
    site.main.save_settings(s)
    await _held_by_another(site, fake_ha, ext)
    site.main.hold.begin("the lights were changed")
    s.dry_run = False
    site.main.save_settings(s)
    await site.change("exterior", dry_run=False)
    await _pass(site)
    assert ext.hold.active and site.main.hold.active
    ext.hold.release("released by code")

    await site.change("exterior", dry_run=True)
    await _held_by_another(site, fake_ha, ext)
    with pytest.raises(ValueError, match="A colour looks like"):
        await site.change("exterior", color="blue", dry_run=False)
    await site.change("exterior", name="Outside")
    await site.change("exterior", dry_run=True)
    assert ext.hold.active and ext.is_dry_run()
    await site.stop()


async def test_settings_saved_while_a_dry_run_ends_are_kept(store, fake_ha, tmp_path):
    """Its last tick waits, and the storyline's settings are in the document the switch is in."""
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha, live=False)
    await _held_by_another(site, fake_ha, ext)
    tick = ext.tick

    async def saved_meanwhile() -> None:
        s = ext.settings()
        s.override_grace_seconds = 77
        ext.save_settings(s)
        await tick()

    ext.tick = saved_meanwhile  # type: ignore[method-assign]
    await site.change("exterior", dry_run=False)
    assert ext.settings().override_grace_seconds == 77 and not ext.is_dry_run()
    await site.stop()


def test_the_first_storylines_document_is_never_asked_for_a_dry_run(store, fake_ha, tmp_path):
    """A hand-written document for the first storyline is not used, its dry run no more than the rest."""
    store.put("storyline", "main", {"id": "main", "name": "Mine", "dry_run": True})
    assert not _site(store, fake_ha, tmp_path).main.is_dry_run()


# ----------------------------------------------------------------------------- what a storyline holds, and removing it


async def test_contents_counts_what_goes(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    await site.add("Cabins")
    assert site.contents("cabins") == {"templates": 0, "chapters": 0, "scenes": 0, "lamp_groups": 0, "lamp_scenes": 0, "days": 0}
    ext = await _exterior(site, fake_ha)
    ext.store.put("chapter", "x_late", {"id": "x_late", "name": "Late"})
    lamp_editing.save_lamp_scene(ext, _glow("x_dim", "light.x_porch", 10))
    for day in ("2026-09-23", "2026-09-24", "2026-09-25"):
        ext.store.put("plan", day, {"date": day, "template_id": "x_day"})
    assert site.contents("exterior") == {"templates": 1, "chapters": 1, "scenes": 1, "lamp_groups": 1, "lamp_scenes": 2, "days": 3}


async def test_a_removal_takes_every_document_of_that_storyline_and_none_of_anothers(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha)
    cabins = site.engine((await site.add("Cabins")).id)
    for eng, sid in ((site.main, "m"), (ext, "x"), (cabins, "c")):
        eng.store.put("chapter", f"{sid}_late", {"id": f"{sid}_late", "name": "Late"})
        eng.store.put("plan", "2026-09-23", {"date": "2026-09-23", "notes": sid})
        eng.store.put("template", f"{sid}_two", {"id": f"{sid}_two", "name": "Two", "chapters": []})
    lamp_editing.save_lamp_group(cabins, LampGroup(id="c_lamps", name="Cabin lamps", entities=["light.c_door"]))
    _at(site, NINE)
    await _pass(site)
    await ext.mirror.mirrored()
    kinds = {kind for kind, _ in _held(store, "exterior")}
    assert kinds == {"storyline", "scene", "template", "lamp_group", "lamp_scene", "chapter", "plan:exterior", "runtime:exterior"}
    going, before, lines = _held(store, "exterior"), _everything(store), len(store.recent_log(500))
    posted, ticked = len(fake_ha.posted), ext.last_status
    await site.remove("exterior")
    assert _everything(store) == [row for row in before if row[:2] not in going]
    assert _held(store, "exterior") == set() and _held(store, "cabins")
    assert list(site.engines) == ["main", "cabins"] and site.main.running == {"main", "cabins"}
    with pytest.raises(UnknownStoryline):
        site.engine("exterior")
    parts = "2 templates, 1 chapter, 1 scene, 1 lamp group, 1 lamp scene, 1 planned day"
    assert _said(store)[-1]["message"] == f'Storyline "Exterior" removed, with {parts}'
    assert "storyline" not in _said(store)[-1] and len(store.recent_log(500)) == lines + 1  # its own lines are kept
    assert ticked is not None
    # Its four entities are taken out of Home Assistant, not left there as unavailable.
    assert [c[:2] for c in fake_ha.rest_calls if c[1].startswith("/states/")] == [("DELETE", f"/states/{e}") for e in EXTERIOR]
    assert not [p for p in fake_ha.posted[posted:] if p[0] in EXTERIOR]
    assert set(fake_ha.made) & set(EXTERIOR) == set() and set(FIRST) <= set(fake_ha.made)


async def test_a_storyline_left_out_at_the_start_can_be_removed(store, fake_ha, tmp_path):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior", "settings": {"rules": 5}})  # its settings do not read
    store.put("storyline", "cabins", {"id": "cabins", "name": "Cabins", "order": 1})
    store.put("storyline", "foo", {"id": "bar", "name": "Bar"})  # no storyline at all: it has no part in this
    view = scoped(store, "exterior")
    view.put("scene", "x_night", {"id": "x_night", "name": "Night"})
    view.put("plan", "2026-09-22", {"date": "2026-09-22"})
    view.put("runtime", "state", {"applied": None})
    site = _site(store, fake_ha, tmp_path)
    assert list(site.engines) == ["main", "cabins"] and [s.id for s in site.storylines()] == ["main", "cabins"]
    assert [(s.id, s.name, why) for s, why in site.left_out()] == [("exterior", "Exterior", site.skipped["exterior"])]
    assert site.contents("exterior") == {"templates": 0, "chapters": 0, "scenes": 1, "lamp_groups": 0, "lamp_scenes": 0, "days": 1}
    before, going = _everything(store), _held(store, "exterior")
    await site.remove("exterior")
    assert len(going) == 4 and _everything(store) == [row for row in before if row[:2] not in going]
    assert _said(store)[-1]["message"] == 'Storyline "Exterior" removed, with 1 scene, 1 planned day' and _told(site) == 1
    assert site.left_out() == [] and set(site.skipped) == {"foo"} and list(site.engines) == ["main", "cabins"]
    for asked in ("exterior", "foo", "bar"):
        with pytest.raises(UnknownStoryline):
            site.contents(asked)
        with pytest.raises(UnknownStoryline):
            await site.remove(asked)
    assert store.get("storyline", "foo") and (await site.add("Exterior")).id == "exterior"


async def test_the_removal_line_leaves_out_what_was_not_there(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    ext = site.engine((await site.add("Exterior")).id)
    for n in (1, 2):
        ext.store.put("template", f"x{n}", {"id": f"x{n}", "name": "T", "chapters": []})
    told = _told(site)
    await site.remove("exterior")
    assert _said(store)[-1]["message"] == 'Storyline "Exterior" removed, with 2 templates' and _told(site) == told + 1
    await site.add("Cabins")
    await site.remove("cabins")
    assert _said(store)[-1]["message"] == 'Storyline "Cabins" removed'


async def test_a_removal_that_the_store_refuses_leaves_the_storyline_running(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha)
    await _pass(site)
    store._conn.execute("CREATE TRIGGER full BEFORE DELETE ON docs WHEN OLD.kind = 'runtime:exterior' BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    before = _everything(store)
    with pytest.raises(Exception, match="disk full"):
        await site.remove("exterior")
    assert _everything(store) == before and site.engine("exterior") is ext and site.main.running == {"main", "exterior"}
    await ext.switch.off()  # it still writes, and still hears
    assert "pause" in store.get("runtime:exterior", "state")
    assert ext.wakes.heard in fake_ha._listeners and not site._lock.locked()


async def test_an_activity_line_that_cannot_be_written_leaves_no_engine_behind(store, fake_ha, tmp_path):
    """The documents go but the line saying so cannot be written (a full disk): the engine has left all the same."""
    site = _site(store, fake_ha, tmp_path)
    listening = _listening(fake_ha)
    ext = await _exterior(site, fake_ha)
    await _pass(site)
    store._conn.execute("CREATE TRIGGER full BEFORE INSERT ON log BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    with pytest.raises(Exception, match="disk full"):
        await site.remove("exterior")
    ext.kept.save()
    assert list(site.engines) == ["main"] and _held(store, "exterior") == set() and _listening(fake_ha) == listening
    assert not site._lock.locked()


def test_forgetting_a_storyline_is_all_or_nothing(store):
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior"})
    for sid, prefix in (("main", "m"), ("exterior", "x")):
        view = scoped(store, sid)
        for kind in ("scene", "template", "lamp_group", "lamp_scene", "chapter"):
            view.put(kind, f"{prefix}_{kind}", {"id": f"{prefix}_{kind}", "name": "N"})
        view.put("plan", "2026-09-22", {"date": "2026-09-22"})
        view.put("runtime", "state", {"applied": None})
    before = _everything(store)

    def kinds():
        yield "plan"
        raise RuntimeError("half-way")

    with pytest.raises(RuntimeError, match="half-way"):
        store.forget_storyline("exterior", ["scene", "template"], kinds())
    assert _everything(store) == before
    store.put("away", "a1", {"id": "a1"})  # (what is written next commits: nothing of the failed one goes with it)
    assert _held(store, "exterior") == {(k, i) for k, i, _ in before} & _held(store, "exterior") and len(_held(store, "exterior")) == 8
    forget_storyline(store, "exterior")
    assert _held(store, "exterior") == set()
    assert {(k, i) for k, i, _ in _everything(store)} == {(k, i) for k, i, _ in before if not (k, i)[1].startswith(("x_", "exterior"))} - {
        ("plan:exterior", "2026-09-22"),
        ("runtime:exterior", "state"),
    } | {("away", "a1")}


# ----------------------------------------------------------------------------- what was under way


async def _busy(site, fake_ha, monkeypatch):
    """The exterior's look landed, with its lamps in a fade of ten minutes that has stepped, and looks many times a second for
    the next step: the fade's clock moves only while this waits, so it is never over before the test is."""
    monkeypatch.setattr(lamp_runner, "STEP_EVERY_S", 0.01)
    monkeypatch.setattr(lamp_runner, "STEP_MIN_S", 0.0)
    ext = await _exterior(site, fake_ha, fade_minutes=10, on_hand_change="put_back")
    fade_time = [time.time()]
    ext.lamps.clock = lambda: fade_time[0]
    await _pass(site)
    steps = len(fake_ha.calls)

    def stepped() -> bool:
        fade_time[0] += 0.5
        return len(fake_ha.calls) > steps + 1

    await _until(stepped, "a step of the lamp fade")
    await fake_ha.fire("switch.led_x_night", "on")  # the look landed
    for led in list(ext.look_watch.expected_leds):
        ext.look_watch.expected_leds[led] = (ext.look_watch.expected_leds[led][0], time.time() - 1)
    return ext


async def test_a_removal_stops_everything_under_way(store, fake_ha, tmp_path, monkeypatch):
    """The exterior goes in the middle of everything: a lamp fade stepping, a change by hand being judged, a restore's
    landing check waiting, music about to start, a volume fade, and a command waiting for the lock. Each of them would go on
    for longer than the test may take, so none is over by itself, and what ended did so because of the removal."""
    site = _site(store, fake_ha, tmp_path)
    ext = await _busy(site, fake_ha, monkeypatch)
    monkeypatch.setattr(hands, "SETTLE_S", 600)
    await fake_ha.fire("switch.led_x_night", "off")  # at the wall
    change = HandChange(lights=[("light.x_wall", "off")], scene=None, source="wall", by=None, known=True)
    w = {"change": change, "names": {}, "look": look_key(ext.look_on.record), "holds": ext.hold.begun, "lamps": set()}
    until = time.time() + 600
    ext.put_back._check_landing(w, {"switch.led_x_night"}, until)
    ext.look_watch.expected_leds["switch.led_x_night"] = ("on", until)
    ext.exec.start_fade("media_player.porch", 0.0, 1.0, 600)
    ext.exec.schedule_music(MusicAction(kind="play", entity_id="media_player.porch", delay_seconds=600))
    await _until(
        lambda: ext.lamps.fading and ext.keypad_changes.task and ext.put_back.landing and ext.exec._delayed and ext.exec.active_fades, "all at once"
    )
    await site._lock.acquire()  # a tick holds the lock, the removal waits for it, and a command waits behind the removal
    removing = asyncio.create_task(site.remove("exterior"))
    await asyncio.sleep(0)
    await fake_ha.emit_event("cadence_command", {"command": "template", "template_id": "x_day", "storyline": "exterior"})
    await asyncio.sleep(0)
    dropped = [*ext.command_tasks, ext.keypad_changes.task, ext.put_back.landing, *ext.exec.tasks(), ext.lamps._stepper]
    assert ext.command_tasks and len(dropped) >= 6
    site._lock.release()
    await asyncio.wait_for(removing, 20)  # it does not wait for what waits for its lock
    assert all(t.cancelled() for t in dropped)
    calls, posts, lines, said = len(fake_ha.calls), len(fake_ha.posted), store.recent_log(500), len(site.events)

    def left_running() -> set:
        return asyncio.all_tasks() - {asyncio.current_task()} - set(site.main.mirror.tasks) - {site.main.publisher._task}

    assert left_running() == set()  # so nothing can come of any of it later, however long one waits
    ext.kept.save()  # a straggler: it writes nothing, says nothing and sends nothing
    ext.activity.log("info", "system", "still here")
    for _ in range(10):
        await site.tick_all()
        await ext.tick()
    ext.day_journal.save()
    ext.template_runs.save()
    ext.save_settings(ext.settings())
    await ext.by_request.look(None, None)
    await site.main.mirror.mirrored()
    await _until(lambda: left_running() == set(), "the end of what those started")  # (nor did they start anything that stays)
    assert fake_ha.calls[calls:] == [] and not [p for p in fake_ha.posted[posts:] if p[0] in EXTERIOR]
    assert _held(store, "exterior") == set() and store.recent_log(500) == lines
    assert not [m for m in site.events[said:] if m.get("storyline") == "exterior"]
    assert ext._under_way() == []  # and the ticks started nothing again (the lamp fade's stepping, say)
    # Nothing of what was dropped was said: not the hold, not the restore, not the fades.
    assert not [r for r in lines if r["kind"] == "override" and r.get("storyline") == "exterior"]
    assert not [r for r in lines if "cancelled" in r["message"]]


async def test_a_press_on_a_page_waiting_when_its_storyline_goes_sends_nothing(store, fake_ha, tmp_path):
    """A web request already has its engine when the removal takes the lock: it goes on once the storyline is gone, with
    the storyline's own dry run, on until then, no longer there to be read."""
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha, live=False)
    await _pass(site)
    await site._lock.acquire()
    removing = asyncio.create_task(site.remove("exterior"))
    await asyncio.sleep(0)
    scene = ext.scenes()["x_night"]
    pressing = asyncio.create_task(ext.by_request.look(None, None))
    await asyncio.sleep(0)
    fake_ha.calls.clear()
    site._lock.release()
    await asyncio.gather(removing, pressing)
    await ext.by_request.try_scene(scene)
    lamp_editing.save_lamp_group(ext, LampGroup(id="x_more", name="More", entities=["light.x_more"]))
    await asyncio.sleep(0.05)
    assert fake_ha.calls == [] and _held(store, "exterior") == set() and ext.is_dry_run()


@pytest.mark.parametrize("action", ["end", "add", "remove", "now", "nonsense"])
async def test_an_away_request_waiting_when_its_storyline_goes_does_and_says_nothing(store, fake_ha, tmp_path, action):
    """The period is the site's: a press on the page of the storyline being removed must neither end one, add one, nor say in
    the first storyline's Activity that it did."""
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha)
    await _pass(site)
    today = ext.now().date().isoformat()
    period = {"id": "p1", "start": today, "end": today, "note": "", "created_at": None, "created_by": None}
    store.put("away", "p1", period)
    await site._lock.acquire()
    removing = asyncio.create_task(site.remove("exterior"))
    await _until(lambda: site._lock._waiters, "the removal waiting for the lock")
    sent = {"command": "away", "action": action, "period_id": "p1", "days": 2}
    pressing = asyncio.create_task(commands.handle(ext, sent))
    await _until(lambda: len(site._lock._waiters) == 2, "the request waiting behind it")
    before = len(store.recent_log(1000))
    fake_ha.calls.clear()
    site._lock.release()
    _, ok = await asyncio.gather(removing, pressing)
    assert ok is False and ext.last_command["message"] == "This storyline was removed"
    assert store.list("away") == [period] and fake_ha.calls == []
    said = [e["message"] for e in store.recent_log(1000)[: len(store.recent_log(1000)) - before]]
    assert [m for m in said if not m.startswith('Storyline "')] == []


async def test_a_pass_that_had_begun_does_not_tick_a_storyline_that_went(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha)
    ticked: list[str] = []
    real = site.main.tick

    begun, go = asyncio.Event(), asyncio.Event()

    async def slow() -> None:
        begun.set()
        await go.wait()
        await real()

    async def counted() -> None:
        ticked.append("exterior")

    site.main.tick, ext.tick = slow, counted  # type: ignore[method-assign]
    passing = asyncio.create_task(site.tick_all())
    await asyncio.wait_for(begun.wait(), 20)
    removing = asyncio.create_task(site.remove("exterior"))
    await _until(lambda: site._lock._waiters, "the removal waiting for the lock")  # the pass has it, and gets to the exterior after
    go.set()
    await asyncio.wait_for(asyncio.gather(removing, passing), 20)
    assert ticked == [] and site.main.last_status is not None


async def test_a_state_change_during_the_removal_raises_nothing(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha)
    await _pass(site)
    await ext.lamps.settle()
    before, plain = _listening(fake_ha), fake_ha.rest
    heard: list[str] = []

    async def rest(method, path, json=None):
        heard.append(path)
        await fake_ha.fire("switch.led_x_night", "on")
        await fake_ha.fire("light.x_porch", "off")
        await fake_ha.emit_event("lutron_scene_fade_finished", {"job_id": "1"})
        await fake_ha.emit_event("cadence_command", {"command": "resume", "storyline": "cabins"})
        for cb in list(fake_ha._conn):
            cb(True)
        return await plain(method, path, json)

    fake_ha.rest = rest
    n = len(fake_ha.calls)
    await site.remove("exterior")
    fake_ha.rest = plain
    assert len([p for p in heard if p.startswith("/states/")]) == len(EXTERIOR)
    await asyncio.sleep(0.1)
    assert fake_ha.calls[n:] == [] and _held(store, "exterior") == set()
    after = _listening(fake_ha)
    assert after == (before[0] - 1, before[1] - 1, {k: n - 1 for k, n in before[2].items()})  # its listeners are off


async def test_home_assistant_refusing_the_removal_of_an_entity_is_passed_over(store, fake_ha, tmp_path, caplog):
    site = _site(store, fake_ha, tmp_path)
    await _exterior(site, fake_ha)
    await _pass(site)
    plain, tried = fake_ha.rest, []

    async def rest(method, path, json=None):
        if path.startswith("/states/"):
            tried.append(path)
            raise HAError("no", status=500)
        return await plain(method, path, json)

    fake_ha.rest = rest
    rows = len(store.recent_log(500))
    await site.remove("exterior")
    assert len(tried) == len(EXTERIOR) and "exterior" not in site.engines
    assert len(store.recent_log(500)) == rows + 1 and not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]


@pytest.mark.parametrize("lands", ["while its tasks end", "while a post ends", "while its entities go"])
async def test_a_removal_whose_request_is_cancelled_is_carried_through(store, fake_ha, tmp_path, lands):
    """The web request goes (a server closing down, say) in the middle of the removal: whoever cancelled it hears so, and the
    storyline's entities are out of Home Assistant all the same, with nothing posted after."""
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha)
    await _pass(site)
    await _until(lambda: set(EXTERIOR) <= set(fake_ha.made), "its entities")
    here, go = asyncio.Event(), asyncio.Event()

    async def slow_to_end() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            here.set()
            await go.wait()

    plain = fake_ha.rest

    async def slow_rest(method, path, json=None):
        if path.startswith("/states/"):
            here.set()
            await go.wait()
        return await plain(method, path, json)

    if lands == "while its tasks end":
        ext.command_tasks.add(asyncio.create_task(slow_to_end()))
    elif lands == "while a post ends":
        fake_ha.set_state = lambda *_args: slow_to_end()
        ext.publisher.update({EXTERIOR[0]: ("hold", {})})
    else:
        fake_ha.rest = slow_rest
    await asyncio.sleep(0)  # (what was just begun gets as far as its wait)
    posted = len(fake_ha.posted)
    removing = asyncio.create_task(site.remove("exterior"))
    await asyncio.wait_for(here.wait(), 20)
    ext.publisher.update({EXTERIOR[0]: ("running", {})})
    removing.cancel()
    await asyncio.sleep(0)
    go.set()
    await asyncio.wait([removing], timeout=20)
    assert removing.cancelled() and not site._lock.locked()
    assert not set(EXTERIOR) & set(fake_ha.made) and set(FIRST) <= set(fake_ha.made)
    assert ext.publisher._task.done() and fake_ha.posted[posted:] == []
    assert list(site.engines) == ["main"] and _held(store, "exterior") == set()
    assert _said(store)[-1]["message"].startswith('Storyline "Exterior" removed')


# ----------------------------------------------------------------------------- what the storylines share


def _real_scenes(fake_ha, *, held: asyncio.Event | None = None, until: str = "") -> dict:
    """Home Assistant's way with a posted scene configuration: it becomes a scene entity, a delete takes it away, and each
    call takes a moment. The first POST of a path that ends in `until` waits for `held`. Counts the calls under way together."""
    plain, seen = fake_ha.rest, {"now": 0, "most": 0, "waiting": asyncio.Event()}

    async def rest(method, path, json=None):
        if not path.startswith("/config/"):
            return await plain(method, path, json)
        seen["now"] += 1
        seen["most"] = max(seen["most"], seen["now"])
        try:
            await asyncio.sleep(0.002)
            if held is not None and method == "POST" and path.endswith(until):
                seen["waiting"].set()
                await held.wait()
            answer = await plain(method, path, json)
            if method == "POST":
                fake_ha.set("scene." + json["id"], "2026-01-01T00:00:00+00:00", id=json["id"])
            elif method == "DELETE":
                fake_ha.states.pop("scene." + path.rsplit("/", 1)[1], None)
            return answer
        finally:
            seen["now"] -= 1

    fake_ha.rest = rest
    return seen


async def test_a_removal_leaves_the_firsts_mirror_jobs_and_clears_its_own_scenes(store, fake_ha, tmp_path):
    held = asyncio.Event()
    site = _site(store, fake_ha, tmp_path)
    seen = _real_scenes(fake_ha, held=held, until="m_one")
    ext = await _exterior(site, fake_ha)
    await ext.mirror.mirrored()
    assert "scene.cadence_lamps_x_glow" in fake_ha.states
    fake_ha.lamp("light.m_lamp")
    lamp_editing.save_lamp_group(site.main, LampGroup(id="m_lamps", name="Lounge lamps", entities=["light.m_lamp"]))
    await site.main.mirror.mirrored()
    lamp_editing.save_lamp_scene(site.main, _glow("m_one", "light.m_lamp"))  # being written: Home Assistant is slow to answer
    await asyncio.wait_for(seen["waiting"].wait(), 1)
    lamp_editing.save_lamp_scene(ext, _glow("x_two", "light.x_porch"))  # waits for that one
    lamp_editing.save_lamp_scene(site.main, _glow("m_two", "light.m_lamp"))  # and waits for the exterior's
    own = set(ext.mirror.own)
    firsts = set(site.main.mirror.tasks) - own
    assert len(own) == 1 and len(firsts) == 2
    await site.remove("exterior")
    assert all(t.cancelled() for t in own) and not any(t.done() for t in firsts)
    await asyncio.sleep(0.02)
    assert not any(t.done() for t in firsts)  # the later one still waits its turn behind the first
    held.set()
    await site.main.mirror.mirrored()
    assert all(t.done() and not t.cancelled() and t.exception() is None for t in firsts) and seen["most"] == 1
    mirrored = {e for e in fake_ha.states if e.startswith("scene.cadence_lamps_")}
    assert mirrored == {"scene.cadence_lamps_m_one", "scene.cadence_lamps_m_two"}
    assert set(fake_ha.scene_configs) == {f"/config/scene/config/cadence_lamps_{i}" for i in ("m_one", "m_two")}


async def test_switches_by_hand_still_reach_the_storylines_that_remain(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha)
    cabins = site.engine((await site.add("Cabins")).id)
    _at(site, NINE)
    await _pass(site)
    assert len(site.switches.heard) == 3
    await site.remove("exterior")
    gone_made = ext.days_ahead.made
    assert site.main.days_ahead.made and cabins.days_ahead.made
    assert site.switches.switch("2026-09-22", "group_in", True, oldest="2026-09-15", known={"group_in"}) is True
    assert site.main.days_ahead.made is None and cabins.days_ahead.made is None and ext.days_ahead.made == gone_made
    assert len(site.switches.heard) == 2


async def test_a_removed_name_can_be_added_again_and_starts_empty(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    first = await _exterior(site, fake_ha)
    first.store.put("plan", "2026-09-22", {"date": "2026-09-22", "notes": "old"})
    await first.switch.off()
    await _pass(site)
    await site.remove("exterior")
    made = await site.add("Exterior")
    again = site.engine("exterior")
    assert made.id == "exterior" and made.dry_run is True and again is not first
    assert set(site.contents("exterior").values()) == {0} and again.switch.paused is None and again.look_on.record is None
    _at(site, NINE)
    first.kept.save()  # what is left of the old one cannot write into the new one's record
    await _pass(site, 2)
    assert "pause" not in store.get("runtime:exterior", "state")
    assert set(EXTERIOR) <= set(fake_ha.made)
    await _exterior_day_runs(site, again, fake_ha)


async def _exterior_day_runs(site, eng, fake_ha) -> None:
    """The storyline made again runs a day of its own."""
    eng.store.put("scene", "x_late", {"id": "x_late", "name": "Late", "ha_scenes": [{"entity_id": "scene.x_late"}]})
    looks = [{"key": "on", "label": "On", "scene_ids": ["x_late"]}]
    late = {"id": "late", "name": "Late", "start": {"kind": "clock", "time": "00:00"}, "variants": looks}
    eng.store.put("template", "x_day", {"id": "x_day", "name": "Day", "chapters": [late]})
    s = eng.settings()
    s.default_template_id = "x_day"
    eng.save_settings(s)
    await site.change("exterior", dry_run=False)
    await _pass(site)
    assert ("scene", "turn_on", {"entity_id": "scene.x_late"}, None) in fake_ha.calls


async def test_a_command_for_a_removed_storyline_is_answered_by_the_first(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    await site.add("Exterior")
    await site.remove("exterior")
    await fake_ha.emit_event("cadence_command", {"command": "switch", "mode": "off", "storyline": "exterior"})
    await asyncio.gather(*site.main.command_tasks)
    assert site.main.last_command["message"] == "Unknown storyline 'exterior'" and site.main.switch.paused is None


async def test_the_running_loop_takes_a_storyline_in_and_lets_it_go(store, fake_ha, tmp_path):
    site = _site(store, fake_ha, tmp_path)
    site.start()
    await asyncio.sleep(0.05)
    await site.add("Exterior")
    await asyncio.sleep(0.1)  # it is woken: well inside the loop's five seconds
    ext = site.engine("exterior")
    assert ext.last_status is not None and set(EXTERIOR) <= set(fake_ha.made)
    await asyncio.wait_for(site.remove("exterior"), 2)
    await asyncio.sleep(0.05)
    assert not set(EXTERIOR) & set(fake_ha.made)
    await site.stop()


async def test_stopping_the_site_is_as_before(store, fake_ha, tmp_path):
    """Every storyline that runs says it is unavailable, none is taken out, and every mirror job is cancelled; the one removed
    before is not heard of again."""
    site = _site(store, fake_ha, tmp_path)
    ext = await _exterior(site, fake_ha)
    await site.add("Cabins")
    _at(site, NINE)
    await _pass(site)
    await site.remove("exterior")
    await site.main.mirror.mirrored()
    started, plain = asyncio.Event(), fake_ha.rest

    async def hang(method, path, json=None):
        started.set()
        await asyncio.sleep(3600)

    fake_ha.rest = hang
    cabins = site.engine("cabins")
    fake_ha.lamp("light.c_door")
    lamp_editing.save_lamp_group(cabins, LampGroup(id="c_lamps", name="Cabin lamps", entities=["light.c_door"]))
    lamp_editing.save_lamp_scene(cabins, _glow("c_glow", "light.c_door"))
    await asyncio.wait_for(started.wait(), 1)
    fake_ha.rest_calls.clear()
    posted = len(fake_ha.posted)
    await asyncio.wait_for(site.stop(), 2)
    fake_ha.rest = plain
    gone = {eid for eid, state, _ in fake_ha.posted[posted:] if state == "unavailable"}
    assert gone == set(FIRST) | {e.replace("cadence_", "cadence_cabins_") for e in FIRST}
    assert fake_ha.rest_calls == [] and not site.main.mirror.tasks
    assert store.get("storyline", "cabins") and store.get("runtime:cabins", "state") and _held(store, "exterior") == set()
    assert ext.last_status is not None


# ----------------------------------------------------------------------------- the settings


def test_the_settings_gain_one_key_that_is_the_storylines_own(store):
    assert Settings().resend_after_minutes is None and "resend_after_minutes" in STORYLINE_FIELDS
    store.put("settings", "main", Settings(resend_after_minutes=5).model_dump())
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior", "settings": {"resend_after_minutes": 10}})
    store.put("storyline", "cabins", {"id": "cabins", "name": "Cabins"})
    assert scoped(store).get("settings", "main")["resend_after_minutes"] == 5
    assert Settings(**scoped(store, "exterior").get("settings", "main")).resend_after_minutes == 10
    assert Settings(**scoped(store, "cabins").get("settings", "main")).resend_after_minutes is None
    assert Storyline(**store.get("storyline", "cabins")).dry_run is False  # a document of 0.26.0 has no key: it runs as it did
