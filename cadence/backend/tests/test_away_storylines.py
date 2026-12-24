"""Away across storylines: the periods are the site's, and one covers each storyline whose own Away set-up has a template. A
storyline with none runs as usual through it and says nothing; a period is added, ended and "Go to away lights now" is asked
from any storyline's page."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from cadence.config import Options
from cadence.engine.site import Site
from cadence.models import AwayConfig
from cadence.seed import load_seed

from .conftest import make_engine
from .test_engine import _configure, _freeze

ZONE = "Etc/GMT+7"  # a fixed clock: no time here depends on the machine's time-zone data
NINE = datetime(2026, 9, 22, 9, 0, tzinfo=ZoneInfo(ZONE))
DAYS = ("2026-09-20", "2026-09-30")
SENSOR = {"main": "binary_sensor.hall", "exterior": "binary_sensor.drive"}


def _chapter(cid: str, scene: str) -> dict:
    start, look = {"kind": "clock", "time": "00:00"}, {"key": "on", "label": "On", "scene_ids": [scene]}
    return {"id": cid, "name": cid, "start": start, "fade_minutes": 0, "variants": [look]}


def _day(eng, sid: str, *, away: bool) -> None:
    """The storyline's day: one chapter whose look is scene.<sid>_day, and the template (one chapter, scene.<sid>_away) that
    `away` sets it up for Away with: its own sensor, 15 quiet minutes, the away lights back at once."""
    for kind in ("day", "away"):
        links = [{"entity_id": f"scene.{sid}_{kind}"}]
        eng.store.put("scene", f"{sid}_{kind}", {"id": f"{sid}_{kind}", "name": kind, "ha_scenes": links})
        chapter = _chapter(f"{sid}_{kind}_on", f"{sid}_{kind}")
        eng.store.put("template", f"{sid}_{kind}", {"id": f"{sid}_{kind}", "name": f"{sid} {kind}", "chapters": [chapter]})
    s = eng.settings()
    s.default_template_id = f"{sid}_day"
    eng.save_settings(s)
    if away:
        _cover(eng, sid)


def _cover(eng, sid: str, **over) -> None:
    s = eng.settings()
    cfg = {"template_id": f"{sid}_away", "sensor": SENSOR[sid], "timeouts": [{"start": "00:00", "minutes": 15}], "fade_back_minutes": 0}
    s.away = AwayConfig(**{**cfg, **over})
    eng.save_settings(s)


def _two(store, fake_ha, tmp_path, *covered: str) -> Site:
    """The first storyline and "Exterior", both running their day; those in `covered` are set up for Away."""
    fake_ha.config["time_zone"] = ZONE
    load_seed(store, "starter")
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior", "settings": {"auto_source": "always"}})
    site = Site(fake_ha, store, Options(dry_run=False, data_dir=tmp_path), lambda e: None)  # type: ignore[arg-type]
    _configure(site.main, fake_ha)
    for sid, eng in site.engines.items():
        eng._on_connection(True)
        fake_ha.set(SENSOR[sid], "off", _age_s=7200)
        _day(eng, sid, away=sid in covered)
    _at(site, NINE)
    return site


def _at(site, when: datetime) -> None:
    for eng in site.engines.values():
        _freeze(eng, when)


async def _pass(site, fake_ha=None) -> list[tuple]:
    """One pass of the site, and the looks it sent, by name."""
    n = len(fake_ha.calls) if fake_ha else 0
    await site.tick_all()
    await asyncio.sleep(0.01)
    return _looks(fake_ha.calls[n:]) if fake_ha else []


def _looks(calls: list[tuple]) -> list[str]:
    return sorted(c[2]["entity_id"] for c in calls if c[:2] == ("scene", "turn_on"))


def _said(store, sid: str = "main") -> list[str]:
    """What Activity says of Away, oldest first, for one storyline (a line of the first storyline names none)."""
    rows = [r for r in reversed(store.recent_log(500)) if r["kind"] == "away" or r["message"].startswith(("Away", "Back to away"))]
    return [r["message"] for r in rows if (r.get("storyline") or "main") == sid]


async def _visits(site, fake_ha, *sids: str) -> None:
    """Someone is seen by the sensors of these storylines."""
    for sid in sids:
        await fake_ha.fire(SENSOR[sid], "on")
    await _pass(site)
    for sid in sids:
        assert site.engine(sid).away.state == "visit"
        await fake_ha.fire(SENSOR[sid], "off")
    fake_ha.calls.clear()


# ----------------------------------------------------------------------------- whom a period covers
async def test_a_period_leaves_a_storyline_with_no_away_template_as_it_was(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "main")
    ext = site.engine("exterior")
    assert await _pass(site, fake_ha) == ["scene.exterior_day", "scene.main_day"]
    before = ext.applied
    assert site.main.away_add(*DAYS)[0]
    assert await _pass(site, fake_ha) == ["scene.main_away"]
    for minutes in (1, 20, 600):
        _at(site, NINE + timedelta(minutes=minutes))
        assert await _pass(site, fake_ha) == []
    assert site.main.away.state == "away" and ext.away is None and ext.applied == before
    assert ext.last_status.template_name == "exterior day" and ext.last_status.away["active"] is False
    assert _said(store, "exterior") == []


async def test_a_period_covers_every_storyline_set_up_for_it(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "main", "exterior")
    await _pass(site)
    assert site.main.away_add(*DAYS)[0]
    assert await _pass(site, fake_ha) == ["scene.exterior_away", "scene.main_away"]
    ext = site.engine("exterior")
    await fake_ha.fire(SENSOR["exterior"], "on")  # someone at the drive: only the exterior has a visit
    assert await _pass(site, fake_ha) == ["scene.exterior_day"]
    assert (site.main.away.state, ext.away.state) == ("away", "visit")
    assert _said(store, "exterior")[0] == "Away until Sep 30 → away lights"


async def test_a_period_can_cover_only_the_second(store, fake_ha, tmp_path):
    """The first keeps the warning it has today; the second goes to its away lights."""
    site = _two(store, fake_ha, tmp_path, "exterior")
    await _pass(site)
    assert site.engine("exterior").away_add(*DAYS)[0]
    assert await _pass(site, fake_ha) == ["scene.exterior_away"]
    await _pass(site)
    assert site.main.away is None
    assert _said(store) == ["Away is scheduled but no Away template is chosen; it is not running"]


@pytest.mark.parametrize(
    ("over", "problem"),
    [
        ({"sensor": None}, "no sensor is chosen"),
        ({"template_id": "gone"}, "the Away template no longer exists"),
    ],
)
async def test_a_storyline_with_a_template_and_no_more_warns(store, fake_ha, tmp_path, over, problem):
    site = _two(store, fake_ha, tmp_path, "main")
    _cover(site.engine("exterior"), "exterior", **over)
    assert site.main.away_add(*DAYS)[0]
    await _pass(site)
    await _pass(site)
    assert _said(store, "exterior") == [f"Away is scheduled but {problem}; it is not running"]


# ----------------------------------------------------------------------------- adding a period
async def test_a_period_is_added_from_a_storyline_that_is_not_set_up(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "main")
    ext = site.engine("exterior")
    # Days of its own in the period: what the answer says of the away lights on such days is not true of this storyline.
    ext.store.put("plan", "2026-09-25", {"date": "2026-09-25", "template_id": "exterior_day"})
    await _pass(site)
    fake_ha.calls.clear()
    assert await ext.handle_command({"command": "away", "action": "add", "start": DAYS[0], "end": DAYS[1]})
    assert ext.last_command["message"] == "Away is on until Sep 30"
    assert await _pass(site, fake_ha) == ["scene.main_away"]
    assert ext.away is None and site.main.away.state == "away"


async def test_days_of_its_own_are_still_said_of_a_storyline_that_is_set_up(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "main")
    site.main.store.put("plan", "2026-09-25", {"date": "2026-09-25", "template_id": "main_day"})
    ok, message = site.main.away_add(*DAYS)
    assert ok and message.startswith("Away is on until Sep 30. 1 day in it has a hand-picked template or chapters")


@pytest.mark.parametrize("sid", ["main", "exterior"])
async def test_with_no_storyline_set_up_a_period_is_refused_as_before(store, fake_ha, tmp_path, sid):
    site = _two(store, fake_ha, tmp_path)
    refused = "Away mode is not set up yet (no Away template is chosen). Set it up in Cadence under Settings → Away mode."
    assert site.engine(sid).away_add(*DAYS) == (False, refused)
    assert store.list("away") == []


async def test_a_storyline_whose_set_up_cannot_be_read_does_not_count(store, fake_ha, tmp_path):
    """Its trouble is its own: the first is answered as before."""
    site = _two(store, fake_ha, tmp_path, "exterior")
    ext = site.engine("exterior")
    ext.store.put("template", "exterior_away", {"id": "exterior_away", "name": "Away", "chapters": "none"})
    ok, message = site.main.away_add(*DAYS)
    assert not ok and message.startswith("Away mode is not set up yet (no Away template is chosen)")


async def test_a_storyline_that_was_removed_no_longer_counts(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "exterior")
    ext = site.engine("exterior")
    assert [e.storyline for e in site.main.others()] == ["exterior"] and [e.storyline for e in ext.others()] == ["main"]
    await site.remove("exterior")
    assert list(site.main.others()) == [] and list(ext.others()) == []
    assert not site.main.away_add(*DAYS)[0]


# ----------------------------------------------------------------------------- "Go to away lights now", and the end
@pytest.mark.parametrize("sid", ["main", "exterior"])
async def test_now_from_either_reaches_both_visits(store, fake_ha, tmp_path, sid):
    site = _two(store, fake_ha, tmp_path, "main", "exterior")
    site.main.away_add(*DAYS)
    await _pass(site)
    await _visits(site, fake_ha, "main", "exterior")
    assert await site.engine(sid).handle_command({"command": "away", "action": "now"})
    assert site.engine(sid).last_command["message"] == "Going to the away lights"
    await _pass(site)
    assert _looks(fake_ha.calls) == ["scene.exterior_away", "scene.main_away"]
    for eng in site.engines.values():
        assert eng.away.state in ("returning", "away") and eng.away.exit_until  # its sensor is ignored while they walk out


@pytest.mark.parametrize("covered", [("main",), ("main", "exterior")])
async def test_now_reaches_the_one_visit_there_is(store, fake_ha, tmp_path, covered):
    """Asked from the second storyline, which is on its away lights or not covered at all."""
    site = _two(store, fake_ha, tmp_path, *covered)
    _cover(site.main, "main", fade_back_minutes=10)
    site.main.away_add(*DAYS)
    await _pass(site)
    ext = site.engine("exterior")
    assert await ext.away_go() == (True, "Already on the away lights")
    await _visits(site, fake_ha, "main")
    assert await ext.away_go() == (True, "Going to the away lights over 10 min")  # the minutes of the one that acts
    assert site.main._away_go and not ext._away_go
    await _pass(site)
    assert site.main.away.state == "returning"


async def test_now_with_no_period_is_refused_as_before(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "main", "exterior")
    await _pass(site)
    for eng in site.engines.values():
        assert await eng.away_go() == (False, "Away mode is not on")


@pytest.mark.parametrize("sid", ["main", "exterior"])
async def test_the_end_from_either_ends_both(store, fake_ha, tmp_path, sid):
    site = _two(store, fake_ha, tmp_path, "main", "exterior")
    site.main.away_add(*DAYS)
    await _pass(site)
    fake_ha.calls.clear()
    assert await site.engine(sid).handle_command({"command": "away", "action": "end"})
    await _pass(site)
    assert _looks(fake_ha.calls) == ["scene.exterior_day", "scene.main_day"]
    assert all(eng.away is None for eng in site.engines.values()) and store.list("away") == []


async def test_the_end_from_a_storyline_that_is_not_covered(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "main")
    site.main.away_add(*DAYS)
    await _pass(site)
    assert await site.engine("exterior").handle_command({"command": "away", "action": "end"})
    assert await _pass(site, fake_ha) == ["scene.main_day"] and site.main.away is None


# ----------------------------------------------------------------------------- the first storyline alone
async def test_a_lone_storyline_says_and_does_what_it_did(store, fake_ha, tmp_path):
    fake_ha.config["time_zone"] = ZONE
    load_seed(store, "starter")
    eng = make_engine(store, fake_ha, tmp_path)
    _configure(eng, fake_ha)
    fake_ha.set(SENSOR["main"], "off", _age_s=7200)
    _day(eng, "main", away=False)
    _freeze(eng, NINE)
    assert await eng.away_go() == (False, "Away mode is not on")
    ok, message = eng.away_add(*DAYS)
    assert not ok and message.startswith("Away mode is not set up yet (no Away template is chosen)")
    store.put("away", "p", {"id": "p", "start": DAYS[0], "end": DAYS[1], "note": "", "created_at": NINE.isoformat(), "created_by": None})
    await eng.tick()  # a period with nothing set up (added before the template was taken out)
    await eng.tick()
    _cover(eng, "main")
    await eng.tick()
    assert await eng.away_go() == (True, "Already on the away lights")
    await fake_ha.fire(SENSOR["main"], "on")
    await eng.tick()
    assert await eng.away_go() == (True, "Going to the away lights")
    await eng.tick()
    assert eng.away_end() == (True, "Away ended")
    await eng.tick()
    assert _said(store) == [
        "Away is scheduled but no Away template is chosen; it is not running",
        "Away until Sep 30 → away lights",
        "Away → 'main_away_on' · On",
        "Away: someone is here (binary_sensor.hall)",
        "Going to the away lights now, as asked",
        "Back to away lights → 'main_away_on' · On",
        "Away ended early",
        "Away ended: the period is over",
        "Away ended → 'main_day_on' · On",
    ]
