"""The record behind the Templates table's "Last ran" column: when each template ran, and what picked it."""

from __future__ import annotations

from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from cadence.api import routes
from cadence.config import Options
from cadence.engine.engine import KIND_TEMPLATE
from cadence.engine.site import Site
from cadence.models import Chapter, ChapterStart, Template, TemplateRun, Variant
from cadence.seed import load_seed
from cadence.services import commands

from .conftest import make_engine
from .test_away import SENSOR as AWAY_SENSOR
from .test_away import _setup as _away_setup
from .test_engine import TZ, _configure, _events, _freeze, _rules_setup, _security_template
from .test_presence import _setup as _presence_setup
from .test_storylines import _storyline
from .test_template_command import _swap, _templates

D = "2026-09-22"


def at(h, m=0, day=22):
    return datetime(2026, 9, day, h, m, tzinfo=TZ)


def _late_template(engine, tid="late", start="07:00"):
    """One chapter at `start`, made the default: before it, yesterday's chapter is carried over."""
    engine.store.put(
        KIND_TEMPLATE,
        tid,
        Template(
            id=tid,
            name="Late",
            chapters=[
                Chapter(
                    id="only",
                    name="Only",
                    start=ChapterStart(kind="clock", time=start),
                    variants=[Variant(key="on", label="On", scene_ids=["evening_dark"])],
                )
            ],
        ).model_dump(),
    )
    s = engine.settings()
    s.default_template_id = tid
    engine.save_settings(s)


async def _late_run(engine, fake_ha):
    _configure(engine, fake_ha)
    _late_template(engine)
    _freeze(engine, at(6))
    await engine.tick()
    _freeze(engine, at(7, 0))
    await engine.tick()


async def test_a_run_is_recorded_when_the_first_chapter_comes_on(engine, fake_ha):
    _configure(engine, fake_ha)
    _late_template(engine)
    _freeze(engine, at(6))
    await engine.tick()
    assert engine.template_runs.by_template.get("late") is None
    _freeze(engine, at(7, 0))
    await engine.tick()
    assert engine.template_runs.by_template["late"] == [{"date": D, "at": at(7).isoformat(), "via": "default", "why": "", "rule_id": None}]


async def test_the_same_day_and_trigger_is_recorded_once(engine, fake_ha):
    await _late_run(engine, fake_ha)
    for h in (9, 15):
        _freeze(engine, at(h))
        await engine.tick()
    assert len(engine.template_runs.by_template["late"]) == 1
    assert engine.template_runs.by_template["late"][0]["at"] == at(7).isoformat()


async def test_a_new_day_adds_a_run_at_the_front(engine, fake_ha):
    await _late_run(engine, fake_ha)
    _freeze(engine, at(7, 0, day=23))
    await engine.tick()
    runs = engine.template_runs.by_template["late"]
    assert [r["date"] for r in runs] == ["2026-09-23", D]


async def test_no_run_while_cadence_is_off(engine, fake_ha):
    _configure(engine, fake_ha)
    await engine.switch.off()
    _freeze(engine, at(9))
    await engine.tick()
    assert engine.template_runs.by_template == {}


async def test_no_run_before_home_assistant_connects(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    eng = make_engine(store, fake_ha, tmp_path, connect=False)
    _configure(eng, fake_ha)
    _freeze(eng, at(9))
    await eng.tick()
    assert eng.template_runs.by_template == {}


async def test_a_rule_taking_the_day_records_the_rule(engine, fake_ha):
    _rules_setup(engine, fake_ha)
    _events(engine, D, "Arrow camp week")
    _freeze(engine, at(9))
    await engine.tick()
    run = engine.template_runs.by_template["standard_day"][0]
    assert run["via"] == "rule" and run["rule_id"] == "camp" and run["why"].startswith("Camp")
    assert "vacant" not in engine.template_runs.by_template


async def test_a_template_replaced_before_its_chapter_came_on_has_no_run(engine, fake_ha):
    _configure(engine, fake_ha)
    _late_template(engine)
    _freeze(engine, at(6))
    await engine.tick()
    await commands.handle(engine, {"command": "template", "template_id": "standard_day"})
    _freeze(engine, at(7))
    await engine.tick()
    assert "late" not in engine.template_runs.by_template
    assert engine.template_runs.by_template["standard_day"][0]["via"] == "chosen"


async def test_a_choice_by_hand_records_chosen(engine, fake_ha):
    _templates(engine, fake_ha)
    await engine.tick()
    await commands.handle(engine, _swap())
    await engine.tick()
    assert engine.template_runs.by_template["occupied"][0]["via"] == "chosen"
    assert engine.template_runs.by_template["standard_day"][0]["via"] == "default"


async def test_a_change_from_the_next_chapter_records_at_the_next_chapter(engine, fake_ha):
    _templates(engine, fake_ha)
    await engine.tick()
    await commands.handle(engine, _swap(when="next_chapter"))
    await engine.tick()
    assert "occupied" not in engine.template_runs.by_template
    _freeze(engine, at(11, 45))
    await engine.tick()
    assert engine.template_runs.by_template["occupied"][0]["at"] == at(11, 45).isoformat()


async def test_away_records_the_away_template(engine, fake_ha):
    _away_setup(engine, fake_ha)
    await engine.tick()
    run = engine.template_runs.by_template["away"][0]
    assert run["via"] == "away" and run["date"] == D


async def test_away_visit_away_in_one_day_is_one_run_each(engine, fake_ha):
    _away_setup(engine, fake_ha)
    await engine.tick()
    await fake_ha.fire(AWAY_SENSOR, "on")
    await engine.tick()
    await commands.handle(engine, {"command": "away", "action": "now"})
    await engine.tick()
    _freeze(engine, at(9, 30))
    await engine.tick()
    assert len(engine.template_runs.by_template["away"]) == 1
    assert len(engine.template_runs.by_template["standard_day"]) == 1


async def test_an_empty_occupied_only_day_is_a_run(engine, fake_ha):
    _presence_setup(engine, fake_ha)
    await engine.tick()
    assert engine.only_occupied.record.state == "empty"
    assert engine.template_runs.by_template["standard_day"][0]["date"] == D


async def test_dry_run_still_records(engine, fake_ha):
    _configure(engine, fake_ha)
    s = engine.settings()
    s.dry_run = True
    engine.save_settings(s)
    _freeze(engine, at(9))
    await engine.tick()
    assert "standard_day" in engine.template_runs.by_template


async def test_runs_are_capped(engine, fake_ha):
    _configure(engine, fake_ha)
    _late_template(engine)
    for d in range(1, 26):
        _freeze(engine, datetime(2026, 9, d, 8, tzinfo=TZ))
        await engine.tick()
    runs = engine.template_runs.by_template["late"]
    assert len(runs) == 20
    assert runs[0]["date"] == "2026-09-25" and runs[-1]["date"] == "2026-09-06"


async def test_runs_survive_a_restart(engine, fake_ha, store, tmp_path):
    await _late_run(engine, fake_ha)
    again = make_engine(store, fake_ha, tmp_path)
    assert again.template_runs.by_template == engine.template_runs.by_template
    _freeze(again, at(7, 0))
    await again.tick()
    assert again.template_runs.by_template == engine.template_runs.by_template


async def test_a_broken_runs_document_is_read_as_empty(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    store.put("runtime", "template_runs", {"standard_day": "nonsense", "x": [1, 2]})
    engine = make_engine(store, fake_ha, tmp_path)
    _configure(engine, fake_ha)
    _freeze(engine, at(9))
    await engine.tick()
    assert engine.template_runs.by_template["standard_day"][0]["date"] == D
    assert "x" not in engine.template_runs.by_template or engine.template_runs.by_template["x"] == []


async def test_a_second_storyline_keeps_its_own_runs(engine, store, fake_ha, tmp_path):
    _configure(engine, fake_ha)
    ext = _storyline(store, fake_ha, tmp_path)
    _freeze(engine, at(9))
    _freeze(ext, at(9))
    await engine.tick()
    await ext.tick()
    assert set(ext.template_runs.by_template) == {"x_day"}
    assert "x_day" not in engine.template_runs.by_template
    assert set(store.get("runtime:exterior", "template_runs")) == {"x_day"}


async def test_a_failure_while_recording_does_not_stop_the_tick(engine, fake_ha, monkeypatch):
    _configure(engine, fake_ha)

    def boom(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(engine.template_runs, "add", boom)
    _freeze(engine, at(9))
    await engine.tick()
    await engine.tick()
    assert engine.look_on.record
    rows = [r for r in engine.store.recent_log(50) if "template run" in r["message"]]
    assert len(rows) == 1


async def test_a_failing_store_does_not_stop_the_tick(engine, fake_ha, monkeypatch):
    """The runs document cannot be written, nor the activity log line that says so: the look still goes out.
    (Only that line fails: a log that refuses every line stops the tick in `apply` too, recording or not.)"""
    _configure(engine, fake_ha)
    put, write_log = engine.store.put, engine.store.log

    def put_but_runs(kind, id_, body):
        if (kind, id_) == ("runtime", "template_runs"):
            raise RuntimeError("disk full")
        put(kind, id_, body)

    def log_but_runs(level, kind, *a, **k):
        if kind == "runs":
            raise RuntimeError("disk full")
        return write_log(level, kind, *a, **k)

    monkeypatch.setattr(engine.store, "put", put_but_runs)
    monkeypatch.setattr(engine.store, "log", log_but_runs)
    _freeze(engine, at(9))
    await engine.tick()
    await engine.tick()
    assert engine.look_on.record and engine.look_on.record["date"] == D and engine.look_on.record["chapter_id"] == "daytime_am"


async def test_forget_runs(engine, fake_ha, store, tmp_path):
    _configure(engine, fake_ha)
    _freeze(engine, at(9))
    await engine.tick()
    assert "standard_day" in engine.template_runs.by_template
    engine.template_runs.forget("standard_day")
    again = make_engine(store, fake_ha, tmp_path)
    assert "standard_day" not in engine.template_runs.by_template and "standard_day" not in again.template_runs.by_template


def _client(engine) -> TestClient:
    app = FastAPI()
    app.include_router(routes.build_router(engine))
    return TestClient(app)


async def test_the_api_returns_the_runs(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, at(9))
    await engine.tick()
    r = _client(engine).get("/api/template-runs")
    assert r.status_code == 200
    assert r.json() == engine.template_runs.by_template
    assert set(r.json()["standard_day"][0]) == {"date", "at", "via", "why", "rule_id"}


async def test_the_api_returns_a_storylines_own_runs(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    _storyline(store, fake_ha, tmp_path)
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    for eng in site.engines.values():
        eng._on_connection(True)
        _freeze(eng, at(9))
    _configure(site.main, fake_ha)
    for eng in site.engines.values():
        await eng.tick()
    app = FastAPI()
    app.include_router(routes.build_router(site))
    c = TestClient(app)
    assert c.get("/api/template-runs", params={"storyline": "exterior"}).json().keys() == {"x_day"}
    assert "x_day" not in c.get("/api/template-runs").json()
    assert c.get("/api/template-runs", params={"storyline": "nowhere"}).status_code == 404


def test_deleting_a_template_forgets_its_runs(engine):
    _security_template(engine, "spare", "Spare")
    engine.template_runs.add("spare", TemplateRun(date=D, at=at(9).isoformat(), via="chosen"))
    c = _client(engine)
    assert "spare" in c.get("/api/template-runs").json()
    r = c.delete("/api/templates/spare")
    assert r.status_code == 200 and r.json() == {"deleted": True}
    assert "spare" not in c.get("/api/template-runs").json()


def test_a_refused_delete_keeps_the_runs(engine):
    engine.template_runs.add("standard_day", TemplateRun(date=D, at=at(9).isoformat(), via="default"))
    c = _client(engine)
    assert c.delete("/api/templates/standard_day").status_code == 409
    assert "standard_day" in c.get("/api/template-runs").json()
