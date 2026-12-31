"""Documents saved by an earlier version still load after a field has been removed.

0.12 took out the app's Tablet page and with it the tablet zones in settings and the glow levels on
each scene. A building upgraded from 0.11 has both in its database.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from cadence import migrate as migrate_module
from cadence.engine.engine import KIND_LAMP_GROUP, KIND_PLAN, KIND_SCENE, KIND_SETTINGS
from cadence.models import LampGroup
from cadence.services import planner
from cadence.store import KIND_RUNTIME

from .conftest import make_engine
from .test_engine import TZ, _configure, _freeze


async def test_settings_and_scenes_saved_with_tablet_zones_still_load(engine, store, fake_ha, tmp_path):
    _configure(engine, fake_ha)
    settings = store.get(KIND_SETTINGS, "main")
    settings["zones"] = [{"id": "porch", "name": "Porch", "entity_id": "light.porch"}]
    store.put(KIND_SETTINGS, "main", settings)
    scene = store.get(KIND_SCENE, "day_sunny")
    scene["zone_levels"] = {"porch": 40}
    store.put(KIND_SCENE, "day_sunny", scene)

    engine = make_engine(store, fake_ha, tmp_path)  # a restart on the upgraded add-on
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()

    assert engine.last_status.variant["key"] == "sunny"
    assert ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None) in fake_ha.calls
    assert "zones" not in engine.last_status.model_dump()
    engine.save_settings(engine.settings())  # the next save drops what nothing reads any more
    assert "zones" not in store.get(KIND_SETTINGS, "main")


async def test_a_template_saved_before_chapters_were_shared_still_runs(engine, store, fake_ha, tmp_path):
    _configure(engine, fake_ha)
    template = store.get("template", "standard_day")
    for ch in template["chapters"]:
        ch.pop("ref", None)  # 0.19 and before: every chapter written out in full, no shared chapter to point to
    store.put("template", "standard_day", template)

    engine = make_engine(store, fake_ha, tmp_path)  # a restart on the upgraded add-on
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()

    assert engine.last_status.chapter["name"] == "Daytime"
    assert ("scene", "turn_on", {"entity_id": "scene.day_sunny"}, None) in fake_ha.calls
    assert store.get("template", "standard_day") == template  # starting the engine does not share the chapters
    assert store.list("chapter") == []


def test_a_chapter_from_before_the_hand_setting_loads_as_hold():
    from cadence.models import Chapter, ChapterDef

    assert Chapter(id="a", name="Morning").on_hand_change == "hold"
    assert ChapterDef(id="a", name="Morning").on_hand_change == "hold"


def test_a_chapter_from_before_hold_for_loads_with_sixty_minutes():
    from cadence.models import Chapter, ChapterDef, ManualHold

    assert Chapter(id="a", name="Morning").hold_minutes == 60
    assert ChapterDef(id="a", name="Morning").hold_minutes == 60
    assert ManualHold(active=True, until="2026-09-22T09:30:00-07:00").timed is False  # a hold from before: not timed


def test_a_lamp_group_from_before_left_alone_loads(engine, store):
    store.put(KIND_LAMP_GROUP, "lounge", {"id": "lounge", "name": "Lounge", "entities": ["light.a"], "min_percent": 10})
    assert [g.leave_alone for g in engine.lamp_groups()] == [False]
    assert LampGroup(**store.get(KIND_LAMP_GROUP, "lounge")).leave_alone is False


def test_a_template_a_plan_and_a_place_from_before_load():
    from cadence.models import Chapter, DayPlan, Template

    place = {"id": "a", "ref": "c", "enabled": True, "start": {"kind": "clock", "time": "08:00"}}
    template = Template(**{"id": "t", "name": "T", "chapters": [place]})
    assert (template.default_chapter, template.unnamed_lamps, template.chapters[0].end) == (None, "leave", None)
    plan = DayPlan(**{"date": "2026-09-22", "chapters": [{"id": "a", "name": "A"}]})
    assert (plan.default_chapter, plan.unnamed_lamps, plan.chapters[0].end) == (None, None, None)
    assert Chapter(id="a", name="A").end is None


def test_a_start_from_before_has_no_light_level():
    from cadence.models import Chapter, ChapterOverride, ChapterStart

    for old in ({"kind": "clock", "time": "08:00"}, {"kind": "sun", "sun_event": "sunset"}, {"kind": "asleep", "earliest": "21:00"}):
        start = ChapterStart(**old)
        assert (start.light_lux, start.light_not_before) == (None, None)
        assert not {"light_lux", "light_not_before"} & start.model_fields_set
    place = Chapter(**{"id": "a", "name": "A", "start": {"kind": "sun", "sun_event": "dusk"}, "end": {"kind": "clock", "time": "22:00"}})
    assert (place.start.light_lux, place.start.light_not_before, place.end.light_lux) == (None, None, None)
    over = ChapterOverride(**{"chapter_id": "a", "start": {"kind": "sun", "sun_event": "dusk"}})
    assert (over.start.light_lux, over.start.light_not_before) == (None, None)


def test_a_start_from_before_loads_unmarked():
    from cadence.models import Chapter, ChapterOverride, ChapterStart, ResolvedChapter

    for old in ({"kind": "clock", "time": "08:00"}, {"kind": "sun", "sun_event": "sunrise"}, {"kind": "asleep", "earliest": "21:00"}):
        assert ChapterStart(**old).after_midnight is False
    assert Chapter(**{"id": "a", "name": "A", "start": {"kind": "clock", "time": "01:00"}}).start.after_midnight is False
    assert ChapterOverride(**{"chapter_id": "a", "start": {"kind": "clock", "time": "01:00"}}).start.after_midnight is False
    row = ResolvedChapter(**{"chapter_id": "a", "name": "A", "kind": "clock", "start": None, "nominal": "2026-09-22T08:00:00+00:00"})
    assert (row.day, row.tail) == (None, False)


def test_a_start_from_before_quiet_ends_loads_with_no_minutes():
    from cadence.models import Chapter, ChapterStart

    for old in ({"kind": "clock", "time": "08:00"}, {"kind": "motion", "latest": "23:00"}, {"kind": "sensor", "entity_id": "binary_sensor.a"}):
        start = ChapterStart(**old)
        assert start.quiet_minutes is None
        assert "quiet_minutes" not in start.model_dump()  # and is stored as it was: the key is there only when it says something
    place = Chapter(**{"id": "a", "name": "A", "start": {"kind": "clock", "time": "18:30"}, "end": {"kind": "motion", "latest": "23:00"}})
    dumped = place.model_dump()
    assert "quiet_minutes" not in dumped["start"] and "quiet_minutes" not in dumped["end"]


def test_a_document_from_before_named_conditions_loads_with_empty_lists(store, engine):
    from cadence.models import ChapterDef, RuleCondition, Settings, TemplateRule, Variant, VariantCondition

    stored = store.get(KIND_SETTINGS, "main")
    stored.pop("named_conditions", None)  # 0.25 never wrote the key
    settings = Settings(**stored)
    assert settings.named_conditions == []
    assert VariantCondition(**{"sky": ["dark"]}).conditions == [] and not VariantCondition(**{"sky": ["dark"]}).is_empty()
    assert VariantCondition(**{}).is_empty()
    assert Variant(key="a", label="A", when={}).when.is_empty()  # a default look stays a default
    assert ChapterDef(id="c", name="C", variants=[{"key": "a", "label": "A", "when": {"occupied": True}}]).variants[0].when.conditions == []
    assert RuleCondition(**{"kind": "weekday", "weekdays": [1]}).condition_id is None
    assert TemplateRule(id="r", name="R", conditions=[{"kind": "calendar"}]).conditions[0].condition_id is None
    assert not VariantCondition(conditions=[RuleCondition(kind="named", condition_id="x")]).is_empty()  # only conditions: not a default


async def test_starting_on_a_0_25_document_does_not_rewrite_it(engine, store, fake_ha, tmp_path):
    _configure(engine, fake_ha)
    settings = store.get(KIND_SETTINGS, "main")
    settings.pop("named_conditions", None)
    store.put(KIND_SETTINGS, "main", settings)
    template = store.get("template", "standard_day")
    before = (settings, template)

    engine = make_engine(store, fake_ha, tmp_path)  # a restart on the upgraded add-on
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=TZ))
    await engine.tick()

    assert engine.settings().named_conditions == []
    assert (store.get(KIND_SETTINGS, "main"), store.get("template", "standard_day")) == before


def test_a_named_condition_from_before_the_words_loads_with_none(store, engine):
    settings = store.get(KIND_SETTINGS, "main")
    old = {"id": "group_in", "name": "Group in", "description": "", "conditions": [{"kind": "calendar", "terms": ["group"]}], "by_hand": False}
    settings["named_conditions"] = [old]  # as 0.28.0 wrote it
    store.put(KIND_SETTINGS, "main", settings)
    (loaded,) = engine.settings().named_conditions
    assert (loaded.on_words, loaded.off_words) == ([], [])
    assert store.get(KIND_SETTINGS, "main")["named_conditions"] == [old]


@pytest.mark.parametrize(
    ("source", "windows", "entity", "override", "paused"),
    [
        ("schedule", {str(d): [{"start": "06:00", "end": "23:30"}] for d in range(7)}, None, "none", False),
        ("either", {}, "input_boolean.cadence", "on", False),
        ("always", {}, None, "off", True),
    ],
    ids=["hours", "entity", "off today"],
)
async def test_documents_of_0_30_load(engine, store, fake_ha, tmp_path, monkeypatch, source, windows, entity, override, paused):
    """0.30.0 had auto mode, and is updated while a chapter is on: its settings, a rule, a planned day, the runtime record and the
    journal, each with auto mode's fields. (What is said of it, and that nothing stays: `test_upgrade_from_auto_mode.py`.)"""
    _configure(engine, fake_ha)
    nine = datetime(2026, 9, 22, 9, 0, tzinfo=TZ)
    _freeze(engine, nine)
    planner.set_occupied(engine, nine.date(), True)
    await engine.tick()
    assert fake_ha.calls
    settings = store.get(KIND_SETTINGS, "main")
    sundays = [{"kind": "weekday", "weekdays": [6]}]
    rule = {"id": "closed", "name": "Closed", "enabled": True, "template_id": None, "conditions": sundays, "auto": "off"}
    settings.update(schema_version=2, auto_source=source, auto_schedule={"windows": windows}, auto_entity=entity, rules=[rule])
    store.put(KIND_SETTINGS, "main", settings)
    hours = {"auto": "windows", "auto_windows": [{"start": "10:00", "end": "11:00"}]}
    store.put(KIND_PLAN, "2026-09-22", {**store.get(KIND_PLAN, "2026-09-22"), **hours})
    store.put(KIND_RUNTIME, "state", {**store.get(KIND_RUNTIME, "state"), "auto_override": override, "auto_override_date": "2026-09-22"})
    journal = store.get(KIND_RUNTIME, "journal")
    events = [*journal["events"], {"t": "2026-09-22T08:00:00-07:00", "type": "auto", "on": True, "why": "schedule window", "band": "lit"}]
    store.put(KIND_RUNTIME, "journal", {**journal, "events": events, "marks": {**journal["marks"], "auto": True}})
    fake_ha.calls.clear()

    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return nine.astimezone(tz)

    monkeypatch.setattr(migrate_module, "datetime", Now)
    again = make_engine(store, fake_ha, tmp_path)  # the first start of the version after it
    _freeze(again, nine)
    await again.tick()

    assert again.last_status.chapter["name"] == "Daytime" and again.last_status.occupied is True
    assert [e["type"] for e in again.last_status.events] == [e["type"] for e in journal["events"]] + ["pause" if paused else "state"]
    assert (again.switch.paused is not None) is paused
    assert fake_ha.calls == []  # the look was on, and stays as it is
    assert [(r.id, r.template_id) for r in again.settings().rules] == [("closed", None)]
