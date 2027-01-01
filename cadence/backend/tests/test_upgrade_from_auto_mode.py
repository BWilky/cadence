"""The upgrade to 0.31.0, which has no auto mode: Cadence drives unless it is switched off. What 0.30.0 stored of auto mode is taken
out of every storyline's documents at the first start, said once in that storyline's Activity, and nowhere to be found afterwards. An
old page, card or script that still sends it is answered as anybody who sends what Cadence does not know.

The documents here are as 0.30.0 wrote them: today's models say the rest of each, and auto mode's fields are written out."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import cadence
from cadence import migrate as migrate_module
from cadence.api.routes import build_router
from cadence.config import Options
from cadence.engine.engine import KIND_PLAN, KIND_SETTINGS
from cadence.engine.reporting.publish import CHAPTER_ENTITY, STATUS_ENTITY
from cadence.engine.site import Site
from cadence.migrate import CURRENT, migrate_settings
from cadence.models import DayPlan, Settings, TemplateDecision, TemplateRule
from cadence.services import commands
from cadence.store import KIND_RUNTIME, Store
from cadence.storylines import scoped

from .test_engine import _configure, _freeze
from .test_publish import _last, _settle

ZONE = "Etc/GMT+7"
NOW = datetime(2026, 12, 30, 5, 0, tzinfo=UTC)  # 22:00 on the 29th in the building
TODAY = "2026-12-29"
HOURS = {"windows": {str(day): [{"start": "06:00", "end": "23:30"}] for day in range(7)}}
NO_HOURS = {"windows": {}}
MONDAYS = {"windows": {"0": [{"start": "06:00", "end": "09:00"}, {"start": "17:00", "end": "22:00"}], "1": []}}
SWITCH = "Cadence has one switch now: on, off, or off for the rest of today."
NOTHING_TO_GO_BY = (
    "Auto mode had nothing to go by here, so by itself it never switched this storyline on. Cadence now drives its lights all day."
)


# ------------------------------------------------------------------------------------- what 0.30.0 left


def _auto(source: str = "either", hours: dict = NO_HOURS, entity: str | None = None) -> dict:
    return {"auto_source": source, "auto_schedule": hours, "auto_entity": entity}


def _rule(rid: str, name: str, auto: str = "default") -> dict:
    return {**TemplateRule(id=rid, name=name).model_dump(), "auto": auto}


def _day(day: str, auto: str = "default", hours: list | None = None, **fields) -> dict:
    return {**DayPlan(date=day, notes="as planned").model_dump(), "auto": auto, "auto_windows": hours or [], **fields}


def _state(override: str = "none", on: str | None = None, **fields) -> dict:
    """The runtime record, as far as the upgrade and a start read it."""
    place = {"time_zone": ZONE, "latitude": 49.0, "longitude": -123.5, "elevation": 20}
    today = {"auto_override": override, "auto_override_date": on}
    return {"applied": None, "hold": None, **today, "triggered": {}, "released": {}, "place": place, **fields}


def _journal(*events: dict, **marks) -> dict:
    return {"date": TODAY, "events": list(events), "dropped": 0, "marks": {"day": TODAY, "band": "lit", "auto": True, **marks}}


def _event(type: str, hhmm: str, **fields) -> dict:
    return {"t": f"{TODAY}T{hhmm}:00-07:00", "type": type, "band": "lit", **fields}


def _storyline(store: Store, sid: str, name: str, auto: dict, **own) -> None:
    settings = {"rules": [], "resend_after_minutes": 10, **own, **auto}
    store.put("storyline", sid, {"id": sid, "name": name, "color": None, "order": 1, "settings": settings})
    store.put(f"runtime:{sid}", "state", _state())


def _left_by_0_30(store: Store) -> None:
    """Four storylines: the first by hours, one that always drove, one by hours and a switch, and one with nothing to go by, whose document
    says nothing of auto mode (made by hand): its view must not take the first one's hours for its own."""
    rules = [_rule("closed", "Closed Mondays", "off"), _rule("group", "Groups"), _rule("open", "Open house", "on")]
    site = {**Settings().model_dump(), "schema_version": 2, "site_name": "Example Hall", "rules": rules}
    store.put(KIND_SETTINGS, "main", {**site, **_auto("schedule", HOURS)})
    decided = {"template_id": None, "rule_id": "closed", "rule_name": "Closed Mondays", "at": f"{TODAY}T00:00:00-07:00"}
    closed = TemplateDecision(**decided, set={"occupied": False, "auto": "off", "note": "Closed"}).model_dump()
    store.put(KIND_PLAN, "2026-12-27", _day("2026-12-27", "off"))
    store.put(KIND_PLAN, TODAY, _day(TODAY, "off", decision=closed, occupied=False))
    store.put(KIND_PLAN, "2027-01-02", _day("2027-01-02", "windows", [{"start": "10:00", "end": "12:00"}]))
    store.put(KIND_PLAN, "2027-01-03", _day("2027-01-03"))
    store.put(KIND_RUNTIME, "state", _state("on", TODAY))
    went_off, came_on = _event("auto", "19:00", on=False, why="outside schedule"), _event("auto", "20:00", on=True, why="always on")
    store.put(KIND_RUNTIME, "journal", _journal(_event("chapter", "18:30", name="Evening"), went_off, came_on))
    _storyline(store, "exterior", "Exterior", _auto("always"))
    _storyline(store, "garden", "Garden", _auto("either", MONDAYS, "input_boolean.garden"), rules=[_rule("lit", "Lit garden", "on")])
    store.put("plan:garden", "2026-12-31", _day("2026-12-31", "on"))
    _storyline(store, "cabins", "Cabins", {})


SAID = {
    "main": [
        f"Auto mode is gone: Cadence now drives all day. Removed here: hours on 7 days. {SWITCH}",
        f"These days lose their own auto mode choice and will run: {TODAY}, 2027-01-02",
        "These rules no longer switch auto mode: Closed Mondays, Open house",
    ],
    "garden": [
        f"Auto mode is gone: Cadence now drives all day. Removed here: hours on 1 day, the switch input_boolean.garden. {SWITCH}",
        "These days lose their own auto mode choice and will run: 2026-12-31",
        "These rules no longer switch auto mode: Lit garden",
    ],
    "cabins": [NOTHING_TO_GO_BY],
}


@pytest.fixture(autouse=True)
def _it_is_now(monkeypatch):
    """The upgrade's clock, for a start."""

    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)

    monkeypatch.setattr(migrate_module, "datetime", Now)


def _start(store: Store, fake_ha, tmp_path) -> Site:
    fake_ha.config["time_zone"] = ZONE
    return Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]


def _said(store: Store) -> dict[str, list[str]]:
    """What each storyline's Activity says, oldest first."""
    out: dict[str, list[str]] = {}
    for line in reversed(store.recent_log(1000)):
        out.setdefault(line.get("storyline", "main"), []).append(line["message"])
    return out


def _documents(store: Store) -> dict[tuple[str, str], dict]:
    return {(kind, key): doc for kind in store.kinds() for key, doc in store.keyed(kind)}


def _of_auto_mode(documents: object) -> list[str]:
    """Every word of auto mode's in stored documents: its keys, and the event and the mark `auto`."""
    return re.findall(r'"auto[_a-z]*"', json.dumps(documents, default=lambda d: d.__dict__))


# ------------------------------------------------------------------------------------- what is said, and once


def test_the_upgrade_says_once_what_it_removed_for_each_storyline(store, fake_ha, tmp_path):
    _left_by_0_30(store)
    _start(store, fake_ha, tmp_path)
    assert _said(store) == SAID
    assert {(line["level"], line["kind"]) for line in store.recent_log(100)} == {("info", "system")}
    after = _documents(store)
    _start(store, fake_ha, tmp_path)
    assert _said(store) == SAID and _documents(store) == after


def _gone(what: str) -> str:
    return f"Auto mode is gone: Cadence now drives all day. Removed here: {what}. {SWITCH}"


@pytest.mark.parametrize(
    ("auto", "says"),
    [
        # by its hours alone: the switch counted for nothing
        (_auto("schedule"), [NOTHING_TO_GO_BY]),
        (_auto("schedule", HOURS), [_gone("hours on 7 days")]),
        (_auto("schedule", entity="switch.a"), [_gone("the switch switch.a"), NOTHING_TO_GO_BY]),
        (_auto("schedule", HOURS, "switch.a"), [_gone("hours on 7 days, the switch switch.a")]),
        # by the switch alone: the hours did
        (_auto("entity"), [NOTHING_TO_GO_BY]),
        (_auto("entity", MONDAYS), [_gone("hours on 1 day"), NOTHING_TO_GO_BY]),
        (_auto("entity", entity="switch.a"), [_gone("the switch switch.a")]),
        (_auto("entity", MONDAYS, "switch.a"), [_gone("hours on 1 day, the switch switch.a")]),
        # by whichever there was
        (_auto("either"), [NOTHING_TO_GO_BY]),
        (_auto("either", MONDAYS), [_gone("hours on 1 day")]),
        (_auto("either", entity="switch.a"), [_gone("the switch switch.a")]),
        (_auto("either", HOURS, "switch.a"), [_gone("hours on 7 days, the switch switch.a")]),
        # whatever there was: what it passed over is somebody's too, and gone
        (_auto("always"), []),
        (_auto("always", MONDAYS), [_gone("hours on 1 day")]),
        (_auto("always", entity="switch.a"), [_gone("the switch switch.a")]),
        (_auto("always", HOURS, "switch.a"), [_gone("hours on 7 days, the switch switch.a")]),
        # one that does not say went by whichever there was
        ({}, [NOTHING_TO_GO_BY]),
        ({"auto_schedule": HOURS}, [_gone("hours on 7 days")]),
    ],
)
def test_what_a_storyline_is_told_goes_by_what_it_had(store, auto, says):
    store.put(KIND_SETTINGS, "main", {"schema_version": 2, **auto})
    assert migrate_settings(store, NOW) is True
    assert _said(store) == ({"main": says} if says else {})


def test_the_upgrade_names_every_day_and_rule_that_loses_its_choice(store):
    """Of the days, today and those to come: one that is over runs no more. The date is the building's: in UTC it is the 30th."""
    _left_by_0_30(store)
    migrate_settings(store, NOW)
    said = _said(store)
    assert [said[sid][1:] for sid in ("main", "garden")] == [SAID["main"][1:], SAID["garden"][1:]]
    # and nothing else of a day or a rule is touched
    day = store.get(KIND_PLAN, TODAY)
    assert (day["occupied"], day["notes"], day["decision"]["rule_id"]) == (False, "as planned", "closed")
    assert day["decision"]["set"] == {"occupied": False, "note": "Closed"}
    assert [(r["id"], r["name"], r["enabled"]) for r in store.get(KIND_SETTINGS, "main")["rules"]] == [
        ("closed", "Closed Mondays", True),
        ("group", "Groups", True),
        ("open", "Open house", True),
    ]


def test_a_storyline_that_always_drove_is_told_nothing(store, fake_ha, tmp_path):
    _left_by_0_30(store)
    _start(store, fake_ha, tmp_path)
    assert "exterior" not in _said(store)
    assert scoped(store, "exterior").get(KIND_SETTINGS, "main")["resend_after_minutes"] == 10  # its own settings are as they were


# ------------------------------------------------------------------------------------- what was in force


@pytest.mark.parametrize(
    ("override", "day", "paused"),
    [
        ("off", TODAY, True),
        ("off", "2026-12-28", False),  # yesterday's: it was over
        ("off", "2026-12-30", False),  # (the date in UTC, not the building's)
        ("off", None, False),
        ("on", TODAY, False),  # Cadence drives anyway
        ("none", TODAY, False),
    ],
)
def test_off_today_in_force_at_the_upgrade_is_still_off(store, fake_ha, tmp_path, override, day, paused):
    _left_by_0_30(store)
    store.put(KIND_RUNTIME, "state", _state(override, day))
    site = _start(store, fake_ha, tmp_path)
    if not paused:
        assert site.main.switch.paused is None and "pause" not in store.get(KIND_RUNTIME, "state")
        return
    since = NOW.astimezone(ZoneInfo(ZONE))
    assert (site.main.switch.paused.since, site.main.switch.paused.today) == (since, True)  # it comes back by itself, as it was to
    assert store.get(KIND_RUNTIME, "state")["pause"] == {"since": since.isoformat(), "today": True}
    assert all(eng.switch.paused is None for eng in site.engines.values() if eng is not site.main)  # each storyline has its own


async def test_a_second_storyline_off_today_is_still_off_and_comes_back(store, fake_ha, tmp_path):
    _left_by_0_30(store)
    store.put("runtime:garden", "state", _state("off", TODAY))
    site = _start(store, fake_ha, tmp_path)
    garden = site.engines["garden"]
    garden.on_connection(True)
    assert site.main.switch.paused is None and garden.switch.paused is not None
    _freeze(garden, NOW.astimezone(ZoneInfo(ZONE)))
    await garden.tick()
    assert garden.last_status.paused == {"since": "2026-12-29T22:00:00-07:00", "until": "2026-12-30T00:00:00-07:00"}
    _freeze(garden, datetime(2026, 12, 30, 0, 0, tzinfo=ZoneInfo(ZONE)))  # (it has no chapter: nothing fixed in the morning)
    await garden.tick()
    assert garden.switch.paused is None


def test_the_journal_keeps_todays_other_events(store, fake_ha, tmp_path):
    _left_by_0_30(store)
    site = _start(store, fake_ha, tmp_path)
    record = site.main.day_journal.record
    assert [e["type"] for e in record.events] == ["chapter"] and record.marks == {"day": TODAY, "band": "lit"}


# ------------------------------------------------------------------------------------- once, and whole


def test_a_store_already_upgraded_is_not_touched(store, fake_ha, tmp_path):
    _left_by_0_30(store)
    raw = {**store.get(KIND_SETTINGS, "main"), "schema_version": CURRENT}
    store.put(KIND_SETTINGS, "main", raw)
    before = _documents(store)
    assert CURRENT == 3 and migrate_settings(store, NOW) is False
    assert _documents(store) == before and _said(store) == {}


def test_the_next_version_does_not_run_this_step_again(store, monkeypatch):
    """Run on a store without auto mode it would find nothing to go by, and tell every storyline so."""
    _left_by_0_30(store)
    migrate_settings(store, NOW)
    before = _documents(store)
    monkeypatch.setattr(migrate_module, "CURRENT", 4)
    assert migrate_settings(store, NOW) is True
    before[(KIND_SETTINGS, "main")]["schema_version"] = 4
    assert _documents(store) == before and _said(store) == SAID


def test_only_what_holds_something_of_it_is_written_and_where_it_was(store, monkeypatch):
    _left_by_0_30(store)
    store.put(KIND_PLAN, "2027-01-04", DayPlan(date="2027-01-04").model_dump())  # saved since: nothing of auto mode in it
    store.put(KIND_PLAN, "2027-01-08", _day("2027-01-09", "off"))  # it names another day than the one it is stored for
    written: list[tuple[str, str]] = []
    put = Store.put
    monkeypatch.setattr(Store, "put", lambda self, kind, key, doc: (written.append((kind, key)), put(self, kind, key, doc)))
    migrate_settings(store, NOW)
    days = [key for kind, key in written if kind == KIND_PLAN]
    assert days == ["2026-12-27", TODAY, "2027-01-02", "2027-01-03", "2027-01-08"]
    assert store.get(KIND_PLAN, "2027-01-09") is None and "auto" not in store.get(KIND_PLAN, "2027-01-08")
    assert SAID["main"][1] + ", 2027-01-08" in _said(store)["main"]
    assert ("runtime:garden", "journal") not in written  # (there is none)


def _writes(monkeypatch, fail_at: int | None = None) -> list[str]:
    """Counts what is written to a store, documents and Activity lines, and fails at one of them."""
    made: list[str] = []
    for name in ("put", "log"):
        write = getattr(Store, name)

        def counted(self, kind, *args, _write=write, **kwargs):
            made.append(kind)
            if len(made) == fail_at:
                raise OSError("the add-on was stopped")
            return _write(self, kind, *args, **kwargs)

        monkeypatch.setattr(Store, name, counted)
    return made


def test_an_upgrade_stopped_half_way_ends_as_a_clean_one_and_says_it_once(tmp_path, monkeypatch):
    clean = Store(tmp_path / "clean.db")
    _left_by_0_30(clean)
    with monkeypatch.context() as counting:
        made = _writes(counting)
        migrate_settings(clean, NOW)
        writes = len(made)
    assert writes > 15
    for stop in range(1, writes + 1):
        path = tmp_path / f"stopped_{stop}.db"
        store = Store(path)
        _left_by_0_30(store)
        before = _documents(store)
        with monkeypatch.context() as stopping:
            _writes(stopping, stop)
            with pytest.raises(OSError):
                migrate_settings(store, NOW)
        store.close()
        store = Store(path)  # the next start
        assert _documents(store) == before and _said(store) == {}, stop  # it had not begun
        migrate_settings(store, NOW)
        assert _documents(store) == _documents(clean) and _said(store) == SAID, stop
        store.close()
    clean.close()


def test_a_stored_value_that_makes_no_sense_stops_nothing(store, fake_ha, tmp_path):
    _left_by_0_30(store)
    raw = store.get(KIND_SETTINGS, "main")
    store.put(KIND_SETTINGS, "main", {**raw, "auto_source": ["always"], "auto_schedule": "always", "auto_entity": ["a"]})
    store.put(KIND_PLAN, "2027-01-04", {"auto": "off"})  # a day that does not say which, one that says it oddly, one that is none
    store.put(KIND_PLAN, "2027-01-06", {"date": 20270106, "auto": "off"})
    store.put(KIND_PLAN, "2027-01-07", ["what"])
    store.put(KIND_PLAN, "2027-01-05", _day("2027-01-05", decision={**store.get(KIND_PLAN, TODAY)["decision"], "set": {"auto": "on"}}))
    store.put(KIND_RUNTIME, "state", _state("off", TODAY, place={"time_zone": "Nowhere/Nohow"}))
    store.put(KIND_RUNTIME, "journal", {"events": "none", "marks": None})
    store.put("runtime:garden", "journal", ["what"])
    store.put("storyline", "gone", {"id": "elsewhere", "settings": "none"})  # no storyline: it is not run
    site = _start(store, fake_ha, tmp_path)
    assert site.main.switch.paused is None and store.get(KIND_SETTINGS, "main")["schema_version"] == CURRENT  # (in UTC, today is the 30th)
    assert store.get(KIND_PLAN, "2027-01-05")["decision"]["set"] == {}


def test_a_settings_file_put_back_from_before_is_upgraded_again(store, fake_ha, tmp_path):
    _left_by_0_30(store)
    old = store.get(KIND_SETTINGS, "main")
    _start(store, fake_ha, tmp_path)
    store.put(KIND_SETTINGS, "main", old)
    _start(store, fake_ha, tmp_path)
    assert _stored_words(store) == [] and store.get(KIND_SETTINGS, "main")["schema_version"] == CURRENT
    hours, _, rules = SAID["main"]
    assert _said(store) == {
        "main": [*SAID["main"], hours, rules],  # they were there again; the days are its own documents, and were not
        "exterior": [NOTHING_TO_GO_BY],  # known, and accepted: that it always drove was in its own document, and went the first time
        "garden": [*SAID["garden"], NOTHING_TO_GO_BY],
        "cabins": [NOTHING_TO_GO_BY, NOTHING_TO_GO_BY],
    }


# ------------------------------------------------------------------------------------- nothing of it is stored


def _client(site) -> TestClient:
    app = FastAPI()
    app.include_router(build_router(site))
    return TestClient(app)


def _stored_words(store: Store) -> list[str]:
    return _of_auto_mode([[*key, doc] for key, doc in _documents(store).items()])


def test_nothing_of_auto_mode_is_stored_after_the_upgrade_or_after_an_old_pages_save(store, fake_ha, tmp_path):
    _left_by_0_30(store)
    assert len(_stored_words(store)) > 30
    site = _start(store, fake_ha, tmp_path)
    assert _stored_words(store) == []
    c = _client(site)
    for sid in ("main", "garden"):
        where = {"storyline": sid}
        page = c.get("/api/settings", params=where).json()
        assert not _of_auto_mode(page)
        page.update(_auto("schedule", HOURS, "switch.old"), rules=[_rule("closed", "Closed Mondays", "off")])
        assert c.put("/api/settings", json=page, params=where).status_code == 200
        assert c.put(f"/api/plans/{TODAY}", json=_day(TODAY, "windows", [{"start": "10:00", "end": "12:00"}]), params=where).status_code == 200
        assert _stored_words(store) == []


def test_a_page_from_before_saves_settings_a_day_and_a_rule_without_harm(store, fake_ha, tmp_path):
    _left_by_0_30(store)
    c = _client(_start(store, fake_ha, tmp_path))
    page = {**c.get("/api/settings").json(), "site_name": "New Hall", **_auto("schedule", HOURS)}
    page["rules"] = [{**_rule("closed", "Closed on Mondays", "off"), "set_occupied": False}]
    answer = c.put("/api/settings", json=page)
    assert answer.status_code == 200 and not _of_auto_mode(answer.json())
    (rule,) = c.get("/api/settings").json()["rules"]
    assert (rule["name"], rule["set_occupied"], c.get("/api/settings").json()["site_name"]) == ("Closed on Mondays", False, "New Hall")
    answer = c.put("/api/plans/2027-01-05", json=_day("2027-01-05", "off", notes="Quiet", occupied=True))
    assert answer.status_code == 200 and not _of_auto_mode(answer.json())
    stored = store.get(KIND_PLAN, "2027-01-05")
    assert (stored["notes"], stored["occupied"]) == ("Quiet", True)


# ------------------------------------------------------------------------------------- what is posted, and what is no longer known


async def test_no_auto_attribute_is_posted_and_the_state_word_is_running(engine, fake_ha):
    _configure(engine, fake_ha)
    _freeze(engine, datetime(2026, 9, 22, 9, 0, tzinfo=ZoneInfo("America/Vancouver")))
    engine.day_journal.live = True

    async def posted() -> tuple[str, str]:
        await engine.tick()
        await _settle()
        everything = {eid: (state, attrs) for eid, state, attrs in fake_ha.posted}
        assert {STATUS_ENTITY, CHAPTER_ENTITY} <= set(everything)
        assert _of_auto_mode(everything) == [] and _of_auto_mode(engine.last_status.model_dump()) == []
        templates = everything[STATUS_ENTITY][1]["templates"]
        assert templates and all("occupied_only" in t for t in templates)
        _, state, attrs = _last(fake_ha, STATUS_ENTITY)
        return state, attrs["icon"]

    assert await posted() == ("running", "mdi:robot-outline")
    engine.hold.begin("The lights were changed by hand")
    assert await posted() == ("hold", "mdi:hand-back-left-outline")
    await engine.switch.off()
    assert await posted() == ("off", "mdi:robot-off-outline")
    await engine.switch.on()
    engine.hold.release("over", "resume")
    assert await posted() == ("running", "mdi:robot-outline")
    engine.save_settings(engine.settings().model_copy(update={"default_template_id": None}))
    assert (await posted())[0] == "idle"


async def test_the_old_command_and_route_are_unknown(store, fake_ha, tmp_path):
    _left_by_0_30(store)
    site = _start(store, fake_ha, tmp_path)
    for mode in ("on", "off", "none"):
        assert not await commands.handle(site.main, {"command": "auto", "mode": mode})
        assert site.main.last_command["message"] == "Unknown command 'auto'" and site.main.switch.paused is None
    c = _client(site)
    old, unknown = (c.post(f"/api/engine/{name}", json={"mode": "off"}) for name in ("auto", "nonsense"))
    assert (old.status_code, old.json()) == (unknown.status_code, unknown.json()) == (404, {"detail": "Not Found"})
    assert site.main.switch.paused is None


# ------------------------------------------------------------------------------------- the owner's rule

NAMED = re.compile(r"auto_[a-z]+|auto[- ]mode|engine/auto|AutoBody|WeeklySchedule|TimeWindow|window_active", re.IGNORECASE)
WORD = re.compile(r"\bauto\b", re.IGNORECASE)
# The word alone has two other uses, here to the letter: how a template change, or a look by hand, deals with the music, and a named
# condition put back to its own rules. Whatever else a line says of `auto` is found.
OTHER_USES = (
    '"music": "auto"',
    "# music auto (and now: auto, without waiting for the song to end): when the new chapter's music",
    'swap["music"] in ("auto", "now")',
    'str(given("music") or "auto")',
    'music not in ("auto", "now", "keep", "restart")',
    'asked in ("auto", "now", "after_song")',
    "music must be auto, now, keep or restart",
    "`value`: on, off, or auto (back to its own rules)",
    '{"on": True, "off": False, "auto": None}',
    "value is missing: send on, off or auto",
    "value must be on, off or auto, not",
)


def test_the_code_names_auto_mode_only_where_it_strips_it():
    """"Every reference to auto mode leaves the code base; nothing is kept for old cards or for going back a version.\""""
    package = Path(cadence.__file__).parent
    files = [p for p in sorted(package.rglob("*")) if p.suffix in (".py", ".json") and "static" not in p.parts]
    assert len(files) > 30 and package / "seed_data" / "starter.json" in files
    found, used = [], set()
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            rest = line
            for use in OTHER_USES:
                if use in rest:
                    rest = rest.replace(use, "")
                    used.add(use)
            if NAMED.search(rest) or WORD.search(rest):
                found.append((path.name, number, line.strip()))
    assert used == set(OTHER_USES)  # (one that is no longer there would let the next line that has it through)
    assert {name for name, _, _ in found} == {"migrate.py"}, "\n".join(f"{n}:{i}: {line}" for n, i, line in found if n != "migrate.py")
