"""Shared chapters: one list of chapters per storyline, which templates and days place on the day.

A template stores each place as `{id, ref, enabled, start, hold}`; the store view joins the shared chapter in when a
template or plan is read and strips it out when one is written. `migrate_chapters` turns the chapters kept inside
templates and coming days into shared ones without the building seeing anything.
"""

from __future__ import annotations

import asyncio
import copy
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from cadence.chapters import MISSING_NAME, PLACE_FIELDS, SHARED_FIELDS, join, promote, strip, users
from cadence.config import Options
from cadence.engine.schedule import resolve_day
from cadence.engine.site import Site
from cadence.migrate import lift_chapter_music, migrate_chapters
from cadence.models import Chapter, ChapterDef, ChapterHold, ChapterMusic, ChapterStart, MusicAction, Settings, Template, Variant
from cadence.seed import load_seed
from cadence.services import planner
from cadence.storylines import scoped

from .conftest import make_engine
from .test_engine import TZ, _configure, _freeze

DEFAULT_LOOK = {"key": "default", "label": "Default", "when": {}, "scene_ids": ["day_sunny"], "note": ""}


def _def(id_: str = "c1", name: str = "Morning", **kw) -> dict:
    return ChapterDef(id=id_, name=name, variants=[Variant(**DEFAULT_LOOK)], **kw).model_dump()


def _place(id_: str, ref: str, time: str = "08:00") -> dict:
    return {"id": id_, "ref": ref, "enabled": True, "start": {"kind": "clock", "time": time}, "hold": None}


def _inline(id_: str, name: str, time: str = "08:00", **kw) -> dict:
    kw.setdefault("variants", [Variant(**DEFAULT_LOOK)])
    return Chapter(id=id_, name=name, start=ChapterStart(kind="clock", time=time), **kw).model_dump()


def _chapter_docs(view) -> list[dict]:
    return view.list("chapter")


# ----------------------------------------------------------------------------- join and strip


def test_join_fills_a_use_from_its_chapter():
    doc = {"id": "t", "name": "Day", "chapters": [{"id": "a", "ref": "c1", "enabled": True, "start": {"kind": "clock", "time": "08:00"}}]}
    before = copy.deepcopy(doc)
    joined = join(doc, {"c1": {"id": "c1", "name": "Morning", "fade_minutes": 20, "variants": [DEFAULT_LOOK]}})
    ch = joined["chapters"][0]
    assert ch["name"] == "Morning"
    assert ch["fade_minutes"] == 20
    assert ch["id"] == "a"
    assert ch["start"]["time"] == "08:00"
    assert doc == before
    t = Template(**joined)
    assert t.chapters[0].ref == "c1" and t.chapters[0].variants[0].scene_ids == ["day_sunny"]


def test_join_leaves_inline_chapters_alone():
    inline = _inline("coffee", "Coffee Bar", fade_minutes=20)
    doc = {"id": "t", "name": "Day", "chapters": [inline]}
    assert join(doc, {"c1": _def()})["chapters"][0] == inline


async def test_a_missing_chapter_loads_and_sends_nothing(engine, fake_ha):
    _configure(engine, fake_ha)
    engine.store.put("template", "lost", {"id": "lost", "name": "Lost", "chapters": [_place("a", "gone", "00:00")]})
    t = Template(**engine.store.get("template", "lost"))
    assert t.chapters[0].name == MISSING_NAME
    s = engine.settings()
    s.default_template_id = "lost"
    engine.save_settings(s)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()
    assert not [c for c in fake_ha.calls if c[:2] == ("scene", "turn_on")]
    assert engine.last_status.chapter["name"] == MISSING_NAME  # it really ran the template whose chapter is gone


def test_a_chapter_that_does_not_read_is_missing(engine):
    engine.store.put("chapter", "c1", {**_def(), "variants": "x"})
    engine.store.put("template", "t1", {"id": "t1", "name": "Day", "chapters": [_place("a", "c1")]})
    t = Template(**engine.store.get("template", "t1"))
    assert t.chapters[0].name == MISSING_NAME
    assert engine.templates()["t1"].chapters[0].name == MISSING_NAME


def test_music_is_not_lifted_into_a_use_of_a_shared_chapter():
    scenes = {"day_sunny": {"id": "day_sunny", "name": "Sunny", "music": [{"kind": "play", "entity_id": "media_player.bar"}]}}
    place = {**_place("a", "c1"), "variants": [copy.deepcopy(DEFAULT_LOOK)]}
    before = copy.deepcopy(place)
    assert lift_chapter_music(place, scenes) is False
    assert place == before
    written_out = {k: v for k, v in copy.deepcopy(place).items() if k != "ref"}
    assert lift_chapter_music(written_out, scenes) is True  # the same chapter without a ref would take the music


def test_strip_keeps_only_the_place():
    shared = {f: v for f, v in _def().items() if f in SHARED_FIELDS}
    used = {**_place("a", "c1"), "end": None, "music_now": False, **shared}  # a place now holds an end too, and when its music changes
    inline = _inline("b", "Evening")
    doc = {"id": "t", "name": "Day", "chapters": [used, inline]}
    before = copy.deepcopy(doc)
    out = strip(doc)
    assert set(out["chapters"][0]) == set(PLACE_FIELDS)
    assert out["chapters"][0] == {**_place("a", "c1"), "end": None, "music_now": False}
    assert out["chapters"][1] == inline
    assert doc == before


# ----------------------------------------------------------------------------- the store view


def test_view_joins_on_read_and_strips_on_write(engine):
    engine.store.put("chapter", "c1", _def())
    joined = {f: v for f, v in _def().items() if f in SHARED_FIELDS}
    engine.store.put("template", "t1", {"id": "t1", "name": "Day", "chapters": [{**_place("a", "c1"), **joined}]})
    got = engine.store.get("template", "t1")["chapters"][0]
    assert got["name"] == "Morning" and got["variants"][0]["scene_ids"] == ["day_sunny"]
    listed = next(t for t in engine.store.list("template") if t["id"] == "t1")["chapters"][0]
    assert listed == got
    stored = engine.store.base.get("template", "t1")["chapters"][0]
    assert set(stored) <= set(PLACE_FIELDS)
    assert stored == _place("a", "c1")


def test_view_reads_no_chapters_for_inline_templates(engine, monkeypatch):
    base = engine.store.base
    real = base.list
    kinds: list[str] = []

    def recording(kind):
        kinds.append(kind)
        return real(kind)

    monkeypatch.setattr(base, "list", recording)
    assert engine.store.list("template")
    assert "chapter" not in kinds


def test_a_change_to_a_chapter_reaches_every_template(engine):
    engine.store.put("chapter", "c1", _def(fade_minutes=10))
    engine.store.put("template", "t1", {"id": "t1", "name": "One", "chapters": [_place("a", "c1")]})
    engine.store.put("template", "t2", {"id": "t2", "name": "Two", "chapters": [_place("b", "c1", "09:00")]})
    engine.store.put("chapter", "c1", _def(fade_minutes=35))
    assert engine.store.get("template", "t1")["chapters"][0]["fade_minutes"] == 35
    assert engine.store.get("template", "t2")["chapters"][0]["fade_minutes"] == 35


def test_plans_are_joined_too(engine):
    engine.store.put("chapter", "c1", _def())
    engine.store.put("plan", "2026-09-22", {"date": "2026-09-22", "chapters": [_place("own_1", "c1")]})
    engine.store.put("plan", "2026-09-23", {"date": "2026-09-23", "template_id": "standard_day", "chapters": None})
    plan = engine.plan(date(2026, 9, 22))
    assert plan.chapters[0].name == "Morning" and plan.chapters[0].id == "own_1"
    assert engine.plan(date(2026, 9, 23)).chapters is None


# ----------------------------------------------------------------------------- promote


def test_promote_makes_one_chapter_of_equals(store):
    view = scoped(store)
    hold = ChapterHold(entity_id="binary_sensor.motion").model_dump()
    view.put("template", "t1", {"id": "t1", "name": "One", "chapters": [_inline("am", "Daytime", "08:30", fade_minutes=20)]})
    second = _inline("pm", "Daytime", "13:15", fade_minutes=20)
    second["hold"] = hold
    view.put("template", "t2", {"id": "t2", "name": "Two", "chapters": [second]})
    migrate_chapters(view)
    one = store.get("template", "t1")["chapters"][0]
    two = store.get("template", "t2")["chapters"][0]
    assert one["ref"] and one["ref"] == two["ref"]
    assert len(_chapter_docs(view)) == 1
    assert (one["id"], one["start"]["time"], one["hold"]) == ("am", "08:30", None)
    assert (two["id"], two["start"]["time"], two["hold"]) == ("pm", "13:15", hold)


def _coffee_days(view) -> dict:
    music = ChapterMusic(plays=[MusicAction(kind="play", entity_id="media_player.bar")])
    busy = {"id": "busy_day", "name": "Busy day", "chapters": [_inline("coffee", "Coffee", "06:45", music=music)]}
    quiet = {"id": "quiet_day", "name": "Quiet day", "chapters": [_inline("coffee", "Coffee", "07:00")]}
    view.put("template", "busy_day", busy)
    view.put("template", "quiet_day", quiet)
    return quiet


def test_promote_keeps_two_different_chapters_with_one_name(store):
    view = scoped(store)
    _coffee_days(view)
    notes = migrate_chapters(view)
    names = sorted(d["name"] for d in _chapter_docs(view))
    assert names == ["Coffee", "Coffee (Quiet day)"]
    assert "Two different chapters were both called 'Coffee': the one in Quiet day is now 'Coffee (Quiet day)'" in notes

    view.put(
        "template",
        "nights",
        {"id": "nights", "name": "Nights", "chapters": [_inline("n1", "Night", "21:00"), _inline("n2", "Night", "23:00", fade_minutes=5)]},
    )
    notes = migrate_chapters(view)
    assert sorted(d["name"] for d in _chapter_docs(view) if d["name"].startswith("Night")) == ["Night", "Night (2)"]
    assert "Two different chapters were both called 'Night': the one in Nights is now 'Night (2)'" in notes


def test_promote_keeps_names_apart(store):
    view = scoped(store)
    view.put("template", "t1", {"id": "t1", "name": "One", "chapters": [_inline("a", "Morning"), _inline("b", "Breakfast")]})
    migrate_chapters(view)
    assert sorted(d["name"] for d in _chapter_docs(view)) == ["Breakfast", "Morning"]


def test_promote_finds_a_renamed_chapter_again(store):
    view = scoped(store)
    quiet = _coffee_days(view)
    migrate_chapters(view)
    count = len(_chapter_docs(view))
    view.put("template", "quiet_day", quiet)  # the pre-upgrade document, put back
    doc = view.get("template", "quiet_day")
    notes = promote(view, doc, "Quiet day")
    assert len(_chapter_docs(view)) == count
    assert notes == []
    assert doc["chapters"][0]["ref"] == next(d["id"] for d in _chapter_docs(view) if d["name"] == "Coffee (Quiet day)")


def test_promote_keeps_an_owners_own_bracketed_name_apart(store):
    view = scoped(store)
    coffee = _inline("coffee", "Coffee Bar", "06:45", fade_minutes=20)
    view.put("template", "aaa_first", {"id": "aaa_first", "name": "First", "chapters": [{**coffee, "id": "c_a", "name": "Coffee Bar (weekend)"}]})
    view.put("template", "standard_day", {"id": "standard_day", "name": "Standard day", "chapters": [coffee]})
    notes = migrate_chapters(view)
    assert sorted(d["name"] for d in _chapter_docs(view)) == ["Coffee Bar", "Coffee Bar (weekend)"]
    assert view.get("template", "aaa_first")["chapters"][0]["name"] == "Coffee Bar (weekend)"
    assert view.get("template", "standard_day")["chapters"][0]["name"] == "Coffee Bar"
    assert not [n for n in notes if n.startswith("Two different chapters")]


def test_promote_finds_a_numbered_chapter_again(store):
    view = scoped(store)
    nights = {"id": "nights", "name": "Nights", "chapters": [_inline("n1", "Night", "21:00"), _inline("n2", "Night", "23:00", fade_minutes=5)]}
    view.put("template", "nights", copy.deepcopy(nights))
    migrate_chapters(view)
    count = len(_chapter_docs(view))
    view.put("template", "nights", copy.deepcopy(nights))  # the pre-upgrade document, put back
    doc = view.get("template", "nights")
    assert promote(view, doc, "Nights") == []
    assert len(_chapter_docs(view)) == count
    assert doc["chapters"][1]["ref"] == next(d["id"] for d in _chapter_docs(view) if d["name"] == "Night (2)")


def test_promote_finds_a_chapter_renamed_after_a_date_again(store):
    view = scoped(store)
    view.put("chapter", "c1", _def("c1", "Morning"))
    view.put("chapter", "c2", _def("c2", "Morning (2026-09-22)", fade_minutes=5))
    doc = {"date": "2026-09-30", "chapters": [_inline("own_1", "Morning", fade_minutes=5)]}
    assert promote(view, doc, "2026-09-30") == []
    assert doc["chapters"][0]["ref"] == "c2"


def test_promote_finds_a_chapter_renamed_after_another_template_again(store):
    view = scoped(store)
    _coffee_days(view)  # Busy day's Coffee keeps the name; Quiet day's becomes "Coffee (Quiet day)"
    migrate_chapters(view)
    count = len(_chapter_docs(view))
    holiday = {"id": "holiday", "name": "Holiday", "chapters": [_inline("coffee", "Coffee", "08:00")]}  # Quiet day's Coffee
    assert promote(view, holiday, "Holiday") == []
    assert len(_chapter_docs(view)) == count
    assert holiday["chapters"][0]["ref"] == next(d["id"] for d in _chapter_docs(view) if d["name"] == "Coffee (Quiet day)")


# ----------------------------------------------------------------------------- migrate_chapters


def test_migration_is_safe_to_run_twice(engine):
    notes = migrate_chapters(engine.store)
    assert notes and notes[0].startswith("Chapters are now shared: ")
    for t in engine.store.base.list("template"):
        assert all(ch.get("ref") for ch in t["chapters"])
    templates = json.dumps(engine.store.base.list("template"))
    chapters = json.dumps(engine.store.base.list("chapter"))
    assert migrate_chapters(engine.store) == []
    assert json.dumps(engine.store.base.list("template")) == templates
    assert json.dumps(engine.store.base.list("chapter")) == chapters


async def test_migration_keeps_the_running_chapter(engine, store, fake_ha, tmp_path):
    _configure(engine, fake_ha)
    when = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)
    _freeze(engine, when)
    await engine.tick()
    assert ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None) in fake_ha.calls
    n = len(fake_ha.calls)
    applied = copy.deepcopy(engine.look_on.record)

    assert migrate_chapters(engine.store)
    assert all(ch.get("ref") for ch in store.get("template", "standard_day")["chapters"])
    await engine.tick()
    assert len(fake_ha.calls) == n
    assert engine.look_on.record["chapter_id"] == applied["chapter_id"]

    again = make_engine(store, fake_ha, tmp_path)  # a restart on the upgraded add-on
    _freeze(again, when)
    await again.tick()
    assert not [c for c in fake_ha.calls[n:] if c[:2] == ("scene", "turn_on")]
    assert again.look_on.record["chapter_id"] == applied["chapter_id"]


# ---- the upgrade on a running building, as `main.py` drives it: an engine ticks on chapters written out in full, then
# the add-on restarts on 0.20 (a new `Site` on the same store, `share_chapters`, the first ticks). The building must
# see nothing: no service call, and the same applied look, music and runtime records.

APPLIED = ("date", "chapter_id", "variant_key", "music")
RUNTIME = ("triggered", "released", "music_failed")


async def _two_ticks(engine) -> None:
    await engine.tick()
    await asyncio.sleep(0.05)  # the music starts in a task of its own
    await engine.tick()


async def _upgrade_while_running(store, fake_ha, tmp_path, setup=None, *, hold: bool = False):
    """Run the starter day, every chapter with music, at 09:00 today (the upgrade moves days from two days ago on, by
    the clock), with `setup(engine, day)` done first; then restart as the upgrade does. Returns the engine after the
    upgrade."""
    load_seed(store, "starter")
    t = store.get("template", "standard_day")
    for ch in t["chapters"]:
        ch["music"] = {"plays": [{"kind": "play", "entity_id": "media_player.bar", "label": ch["name"]}], "setup": [], "choices": []}
    store.put("template", "standard_day", t)
    before = make_engine(store, fake_ha, tmp_path)
    _configure(before, fake_ha)
    when = datetime.now(TZ).replace(hour=9, minute=0, second=0, microsecond=0)
    if setup:
        setup(before, when.date())
    _freeze(before, when)
    await _two_ticks(before)
    if hold:
        before.hold.begin("test")
        before.kept.save()
    assert ("media_player", "media_play", {"entity_id": "media_player.bar"}, None) in fake_ha.calls  # the music is on
    assert not any(ch.get("ref") for ch in store.get("template", "standard_day")["chapters"])
    n, applied, runtime = len(fake_ha.calls), copy.deepcopy(before.look_on.record), copy.deepcopy(store.get("runtime", "state"))
    assert applied["music"]

    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    site.share_chapters()
    after = site.main
    after.on_connection(True)
    _freeze(after, when)
    await _two_ticks(after)

    assert all(ch.get("ref") for ch in store.get("template", "standard_day")["chapters"])  # the upgrade did run
    assert fake_ha.calls[n:] == []
    assert {k: after.look_on.record.get(k) for k in APPLIED} == {k: applied.get(k) for k in APPLIED}
    stored = store.get("runtime", "state")
    assert {k: stored.get(k) for k in RUNTIME} == {k: runtime.get(k) for k in RUNTIME}
    return after


async def test_the_upgrade_keeps_a_running_chapter_and_its_music(store, fake_ha, tmp_path):
    after = await _upgrade_while_running(store, fake_ha, tmp_path)
    assert after.look_on.record["chapter_id"] == "daytime_am"


async def test_the_upgrade_keeps_a_manual_hold(store, fake_ha, tmp_path):
    after = await _upgrade_while_running(store, fake_ha, tmp_path, hold=True)
    assert after.hold.active


def _detached_with_a_forced_look(engine, day: date) -> None:
    planner.detach_day(engine, day)
    raw = engine.store.get("plan", day.isoformat())
    raw["chapter_overrides"] = [{"chapter_id": "daytime_am", "variant_key": "cloudy"}]
    next(ch for ch in raw["chapters"] if ch["id"] == "meal_lunch")["fade_minutes"] = 3  # the owner changed this day's copy
    engine.store.put("plan", day.isoformat(), raw)


async def test_the_upgrade_keeps_a_detached_day_with_a_forced_look(store, fake_ha, tmp_path):
    after = await _upgrade_while_running(store, fake_ha, tmp_path, _detached_with_a_forced_look)
    assert after.look_on.record["variant_key"] == "cloudy"
    day = after.look_on.record["date"]
    plan, template = store.get("plan", day), store.get("template", "standard_day")
    assert all(ch.get("ref") for ch in plan["chapters"])
    refs = {ch["id"]: ch["ref"] for ch in template["chapters"]}
    own = next(ch for ch in plan["chapters"] if ch["id"] == "meal_lunch")
    assert own["ref"] != refs["meal_lunch"]
    assert after.store.get("chapter", own["ref"])["fade_minutes"] == 3
    assert all(ch["ref"] == refs[ch["id"]] for ch in plan["chapters"] if ch["id"] != "meal_lunch")


def _extras_and_a_moved_start(engine, day: date) -> None:
    t = engine.store.get("template", "standard_day")
    extra = copy.deepcopy(next(ch for ch in t["chapters"] if ch["id"] == "meal_lunch"))
    extra["id"], extra["start"] = "extra_1", {"kind": "clock", "time": "08:45"}
    moved = {"chapter_id": "daytime_am", "start": {"kind": "clock", "time": "08:00"}}
    engine.store.put("plan", day.isoformat(), {"date": day.isoformat(), "extra_chapters": [extra], "chapter_overrides": [moved]})


async def test_the_upgrade_keeps_a_day_with_extra_chapters(store, fake_ha, tmp_path):
    after = await _upgrade_while_running(store, fake_ha, tmp_path, _extras_and_a_moved_start)
    assert after.look_on.record["chapter_id"] == "extra_1"
    plan = store.get("plan", after.look_on.record["date"])
    meal = next(ch for ch in store.get("template", "standard_day")["chapters"] if ch["id"] == "meal_lunch")
    assert plan["extra_chapters"][0]["ref"] == meal["ref"]  # the same chapter as the template's lunch
    assert plan["chapter_overrides"][0]["start"]["time"] == "08:00"


def _two_templates(store) -> None:
    load_seed(store, "starter")
    t = store.get("template", "standard_day")
    weekend = copy.deepcopy(t)
    weekend["id"], weekend["name"] = "weekend", "Weekend"
    weekend["chapters"][1]["fade_minutes"] = 3
    store.put("template", "weekend", weekend)


def _shared(store) -> tuple[dict, dict]:
    chapters = {d["id"]: d["name"] for d in store.list("chapter")}
    refs = {(t["id"], ch["id"]): ch["ref"] for t in store.list("template") for ch in t["chapters"]}
    return chapters, refs


def test_an_upgrade_stopped_half_way_ends_as_a_clean_one(tmp_path):
    from cadence.store import Store

    def fresh(name: str) -> Store:
        s = Store(tmp_path / f"{name}.db")
        _two_templates(s)
        return s

    clean = fresh("clean")
    migrate_chapters(scoped(clean))
    want = _shared(clean)
    assert len(want[0]) > 1 and all(want[1].values())

    # stopped after the chapter documents were written, before any template was
    chapters_only = fresh("chapters_only")
    view = scoped(chapters_only)
    for t in view.list("template"):
        promote(view, copy.deepcopy(t), t["name"])
    assert all(not ch.get("ref") for t in chapters_only.list("template") for ch in t["chapters"])
    migrate_chapters(view)
    assert _shared(chapters_only) == want

    # stopped after the first template was written, before the second
    one_template = fresh("one_template")
    view = scoped(one_template)
    first = view.list("template")[0]
    promote(view, first, first["name"])
    view.put("template", first["id"], first)
    migrate_chapters(view)
    assert _shared(one_template) == want

    for s in (clean, chapters_only, one_template):
        s.close()


def test_migration_moves_coming_days_and_leaves_old_ones(engine):
    today = date(2026, 9, 22)
    old, coming = (today - timedelta(days=10)).isoformat(), (today + timedelta(days=1)).isoformat()
    for day in (old, coming):
        engine.store.put("plan", day, {"date": day, "chapters": [_inline("own_1", "Own morning")]})
    migrate_chapters(engine.store, today)
    assert not engine.store.base.get("plan", old)["chapters"][0].get("ref")
    assert engine.store.base.get("plan", coming)["chapters"][0]["ref"]
    assert engine.plan(date.fromisoformat(old)).chapters[0].name == "Own morning"
    assert engine.plan(date.fromisoformat(coming)).chapters[0].name == "Own morning"


def test_migration_never_raises_on_an_odd_document(engine):
    engine.store.put("template", "aa_string", {"id": "aa_string", "name": "String", "chapters": "not a list"})
    odd = _inline("odd", "Odd")
    odd["fade_minutes"] = "x"
    engine.store.put("template", "ab_odd", {"id": "ab_odd", "name": "Odd", "chapters": [odd]})
    notes = migrate_chapters(engine.store)
    assert any("Odd" in n for n in notes)
    assert all(ch.get("ref") for ch in engine.store.base.get("template", "standard_day")["chapters"])
    assert engine.store.base.get("template", "ab_odd")["chapters"][0] == odd
    assert engine.store.base.get("template", "aa_string")["chapters"] == "not a list"


def test_chapters_are_per_storyline(engine, store):
    ext = scoped(store, "ext")
    ext.put("chapter", "c_ext", _def("c_ext", "Porch glow"))
    assert [d["id"] for d in engine.store.list("chapter")] == []
    assert [d["id"] for d in ext.list("chapter")] == ["c_ext"]
    engine.store.put("template", "t1", {"id": "t1", "name": "Day", "chapters": [_place("a", "c_ext")]})
    assert engine.store.get("template", "t1")["chapters"][0]["name"] == MISSING_NAME


def test_resolved_chapter_carries_its_ref():
    joined = join({"id": "t", "name": "Day", "chapters": [_place("a", "c1")]}, {"c1": _def()})
    day = date(2026, 9, 22)
    out = resolve_day(day, Template(**joined), None, Settings(), ZoneInfo("America/Vancouver"), None)
    assert out[0].ref == "c1"
    inline = resolve_day(day, Template(id="t", name="Day", chapters=[Chapter(**_inline("b", "Evening"))]), None, Settings(), TZ, None)
    assert inline[0].ref is None


def test_users_names_templates_and_coming_days(engine):
    engine.store.put("chapter", "c1", _def())
    engine.store.put("chapter", "c2", _def("c2", "Evening"))
    engine.store.put("template", "t1", {"id": "t1", "name": "Quiet day", "chapters": [_place("a", "c1"), _place("b", "c1", "09:00")]})
    engine.store.put("template", "t2", {"id": "t2", "name": "Busy day", "chapters": [_place("a", "c2")]})
    for day in ("2026-05-31", "2026-06-01", "2026-06-10"):
        engine.store.put("plan", day, {"date": day, "chapters": [_place("own_1", "c1")]})
    engine.store.put("plan", "2026-06-11", {"date": "2026-06-11", "chapters": [_place("own_1", "c2")]})
    assert users(engine.store, "c1", "2026-06-01") == (["Quiet day"], ["2026-06-01", "2026-06-10"])


def test_the_site_shares_each_storylines_chapters(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    store.put("storyline", "ext", {"id": "ext", "name": "Exterior"})
    ext = scoped(store, "ext")
    # the same chapter id as one of main's: the two storylines' lists are kept apart
    ext.put("template", "porch", {"id": "porch", "name": "Porch", "chapters": [_inline("nightlight_early", "Porch glow", "19:00")]})
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    site.share_chapters()
    assert all(ch.get("ref") for ch in store.get("template", "standard_day")["chapters"])
    porch = ext.get("template", "porch")["chapters"][0]
    assert porch["ref"] == "nightlight_early_2" and porch["name"] == "Porch glow"
    assert [d["id"] for d in ext.list("chapter")] == ["nightlight_early_2"]
    said = [(e.get("storyline"), e["message"]) for e in store.recent_log()]
    assert any(s == "ext" and m.startswith("Chapters are now shared: 1") for s, m in said)
    assert any(not s and m.startswith("Chapters are now shared: 9") for s, m in said)


def test_a_day_given_its_own_chapters_takes_the_templates_default(engine, fake_ha):
    _configure(engine, fake_ha)
    tmpl = engine.store.get("template", "standard_day")
    engine.store.put("template", "standard_day", {**tmpl, "default_chapter": "night", "unnamed_lamps": "default"})
    first, second = date(2026, 9, 22), date(2026, 9, 23)
    plan = planner.detach_day(engine, first)
    assert (plan.default_chapter, plan.unnamed_lamps) == ("night", "default")
    assert engine.store.get("plan", first.isoformat())["default_chapter"] == "night"
    out = planner.copy_day(engine, first, [second])
    assert (out[0].default_chapter, out[0].unnamed_lamps) == ("night", "default")
    # a copy of a day that has its own default takes that one
    own = engine.plan(first)
    own.default_chapter, own.unnamed_lamps = "dusk", "leave"
    engine.store.put("plan", first.isoformat(), own.model_dump())
    third = date(2026, 9, 24)
    out = planner.copy_day(engine, first, [third])
    assert (out[0].default_chapter, out[0].unnamed_lamps) == ("dusk", "leave")
    own = engine.plan(first)
    own.notes = "a wedding"  # (a day with notes is kept by the reset, so what the reset clears can be seen)
    engine.store.put("plan", first.isoformat(), own.model_dump())
    planner.reset_day(engine, first)  # back on the template: the day's own copies go
    kept = engine.plan(first)
    assert kept is not None and kept.notes == "a wedding"
    assert (kept.default_chapter, kept.unnamed_lamps) == (None, None)
