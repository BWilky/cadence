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
from cadence.services import away_periods, commands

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
    store.put("storyline", "exterior", {"id": "exterior", "name": "Exterior", "settings": {}})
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
        assert site.engine(sid).away_mode.record.state == "visit"
        await fake_ha.fire(SENSOR[sid], "off")
    fake_ha.calls.clear()


# ----------------------------------------------------------------------------- whom a period covers
async def test_a_period_leaves_a_storyline_with_no_away_template_as_it_was(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "main")
    ext = site.engine("exterior")
    assert await _pass(site, fake_ha) == ["scene.exterior_day", "scene.main_day"]
    before = ext.look_on.record
    assert away_periods.away_add(site.main, *DAYS)[0]
    assert await _pass(site, fake_ha) == ["scene.main_away"]
    for minutes in (1, 20, 600):
        _at(site, NINE + timedelta(minutes=minutes))
        assert await _pass(site, fake_ha) == []
    assert site.main.away_mode.record.state == "away" and ext.away_mode.record is None and ext.look_on.record == before
    assert ext.last_status.template_name == "exterior day" and ext.last_status.away["active"] is False
    assert _said(store, "exterior") == []


async def test_a_period_covers_every_storyline_set_up_for_it(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "main", "exterior")
    await _pass(site)
    assert away_periods.away_add(site.main, *DAYS)[0]
    assert await _pass(site, fake_ha) == ["scene.exterior_away", "scene.main_away"]
    ext = site.engine("exterior")
    await fake_ha.fire(SENSOR["exterior"], "on")  # someone at the drive: only the exterior has a visit
    assert await _pass(site, fake_ha) == ["scene.exterior_day"]
    assert (site.main.away_mode.record.state, ext.away_mode.record.state) == ("away", "visit")
    assert _said(store, "exterior")[0] == "Away until Sep 30 → away lights"


async def test_a_period_can_cover_only_the_second(store, fake_ha, tmp_path):
    """The first keeps the warning it has today, and says the period, which is the site's; the second goes to its away
    lights."""
    site = _two(store, fake_ha, tmp_path, "exterior")
    await _pass(site)
    assert away_periods.away_add(site.engine("exterior"), *DAYS)[0]
    assert await _pass(site, fake_ha) == ["scene.exterior_away"]
    await _pass(site)
    assert site.main.away_mode.record is None
    assert _said(store) == ["Away is on until Sep 30", "Away is scheduled but no Away template is chosen; it is not running"]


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
    assert away_periods.away_add(site.main, *DAYS)[0]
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
    assert await commands.handle(ext, {"command": "away", "action": "add", "start": DAYS[0], "end": DAYS[1]})
    assert ext.last_command["message"] == "Away is on until Sep 30"
    assert await _pass(site, fake_ha) == ["scene.main_away"]
    assert ext.away_mode.record is None and site.main.away_mode.record.state == "away"


@pytest.mark.parametrize("sid", ["main", "exterior"])
async def test_what_is_said_of_a_period_is_the_sites_whichever_page_asked(store, fake_ha, tmp_path, sid):
    """Added, taken out again and ended early: in the first storyline's log, once. What each does for it is in its own."""
    site = _two(store, fake_ha, tmp_path, "main", "exterior")
    await _pass(site)
    eng = site.engine(sid)
    assert away_periods.away_add(eng, "2026-10-04", "2026-10-06")[0]
    assert away_periods.away_remove(eng, store.list("away")[0]["id"])[0]
    assert away_periods.away_add(eng, *DAYS)[0]
    await _pass(site)
    assert away_periods.away_end(eng)[0]
    await _pass(site)
    over = "Away ended: the period is over"
    own = {
        name: ["Away until Sep 30 → away lights", f"Away → '{name}_away_on' · On", over, f"Away ended → '{name}_day_on' · On"]
        for name in ("main", "exterior")
    }
    periods = ["Away from Oct 4 to Oct 6", "Away period Oct 4 to Oct 6 removed", "Away is on until Sep 30"]
    assert _said(store, "exterior") == own["exterior"]
    assert _said(store) == [*periods, *own["main"][:2], "Away ended early", *own["main"][2:]]


def _away_days(fake_ha, entity: str) -> list[str]:
    """The days inside an away period, as the entity of the coming days was last posted."""
    posted = [attrs for eid, _, attrs in fake_ha.posted if eid == entity]
    return [d["date"] for d in posted[-1]["days"] if d["away"]]


@pytest.mark.parametrize("sid", ["main", "exterior"])
async def test_a_period_is_in_every_storylines_coming_days_at_once(store, fake_ha, tmp_path, sid):
    """On the next pass, with not a second gone by, whichever page it was added, removed or ended from."""
    site = _two(store, fake_ha, tmp_path, "main", "exterior")
    days = ("sensor.cadence_days", "sensor.cadence_exterior_days")
    eng = site.engine(sid)

    async def seen() -> list[list[str]]:
        await _pass(site)
        await asyncio.gather(*(e.publisher._task for e in site.engines.values() if e.publisher._task))
        return [_away_days(fake_ha, entity) for entity in days]

    assert await seen() == [[], []]
    away_periods.away_add(eng, "2026-10-04", "2026-10-06")
    assert await seen() == [["2026-10-04", "2026-10-05", "2026-10-06"]] * 2
    away_periods.away_remove(eng, store.list("away")[0]["id"])
    assert await seen() == [[], []]
    away_periods.away_add(eng, "2026-09-22", "2026-09-24")
    assert await seen() == [["2026-09-23", "2026-09-24"]] * 2
    away_periods.away_end(eng)
    assert await seen() == [[], []]


async def test_days_of_its_own_are_still_said_of_a_storyline_that_is_set_up(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "main")
    site.main.store.put("plan", "2026-09-25", {"date": "2026-09-25", "template_id": "main_day"})
    ok, message = away_periods.away_add(site.main, *DAYS)
    assert ok and message.startswith("Away is on until Sep 30. 1 day in it has a hand-picked template or chapters")


@pytest.mark.parametrize("sid", ["main", "exterior"])
async def test_with_no_storyline_set_up_a_period_is_refused_as_before(store, fake_ha, tmp_path, sid):
    site = _two(store, fake_ha, tmp_path)
    refused = "Away mode is not set up yet (no Away template is chosen). Set it up in Cadence under Settings → Away mode."
    assert away_periods.away_add(site.engine(sid), *DAYS) == (False, refused)
    assert store.list("away") == []


async def test_a_storyline_whose_set_up_cannot_be_read_does_not_count(store, fake_ha, tmp_path):
    """Its trouble is its own: the first is answered as before."""
    site = _two(store, fake_ha, tmp_path, "exterior")
    ext = site.engine("exterior")
    ext.store.put("template", "exterior_away", {"id": "exterior_away", "name": "Away", "chapters": "none"})
    ok, message = away_periods.away_add(site.main, *DAYS)
    assert not ok and message.startswith("Away mode is not set up yet (no Away template is chosen)")


async def test_a_storyline_that_was_removed_no_longer_counts(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "exterior")
    ext = site.engine("exterior")
    assert [e.storyline for e in site.main.others()] == ["exterior"] and [e.storyline for e in ext.others()] == ["main"]
    await site.remove("exterior")
    assert list(site.main.others()) == [] and list(ext.others()) == []
    assert not away_periods.away_add(site.main, *DAYS)[0]


# ----------------------------------------------------------------------------- "Go to away lights now", and the end
@pytest.mark.parametrize("sid", ["main", "exterior"])
async def test_now_from_either_reaches_both_visits(store, fake_ha, tmp_path, sid):
    site = _two(store, fake_ha, tmp_path, "main", "exterior")
    away_periods.away_add(site.main, *DAYS)
    await _pass(site)
    await _visits(site, fake_ha, "main", "exterior")
    assert await commands.handle(site.engine(sid), {"command": "away", "action": "now"})
    assert site.engine(sid).last_command["message"] == "Going to the away lights"
    await _pass(site)
    assert _looks(fake_ha.calls) == ["scene.exterior_away", "scene.main_away"]
    for eng in site.engines.values():
        assert eng.away_mode.record.state in ("returning", "away") and eng.away_mode.record.exit_until  # its sensor is ignored while they walk out


@pytest.mark.parametrize("covered", [("main",), ("main", "exterior")])
async def test_now_reaches_the_one_visit_there_is(store, fake_ha, tmp_path, covered):
    """Asked from the second storyline, which is on its away lights or not covered at all."""
    site = _two(store, fake_ha, tmp_path, *covered)
    _cover(site.main, "main", fade_back_minutes=10)
    away_periods.away_add(site.main, *DAYS)
    await _pass(site)
    ext = site.engine("exterior")
    assert await away_periods.away_go(ext) == (True, "Already on the away lights")
    await _visits(site, fake_ha, "main")
    assert await away_periods.away_go(ext) == (True, "Going to the away lights over 10 min")  # the minutes of the one that acts
    assert site.main.away_mode._go and not ext.away_mode._go
    await _pass(site)
    assert site.main.away_mode.record.state == "returning"


async def test_now_with_no_period_is_refused_as_before(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "main", "exterior")
    await _pass(site)
    for eng in site.engines.values():
        assert await away_periods.away_go(eng) == (False, "Away mode is not on")


@pytest.mark.parametrize("sid", ["main", "exterior"])
async def test_the_end_from_either_ends_both(store, fake_ha, tmp_path, sid):
    site = _two(store, fake_ha, tmp_path, "main", "exterior")
    away_periods.away_add(site.main, *DAYS)
    await _pass(site)
    fake_ha.calls.clear()
    assert await commands.handle(site.engine(sid), {"command": "away", "action": "end"})
    await _pass(site)
    assert _looks(fake_ha.calls) == ["scene.exterior_day", "scene.main_day"]
    assert all(eng.away_mode.record is None for eng in site.engines.values()) and store.list("away") == []


async def test_the_end_from_a_storyline_that_is_not_covered(store, fake_ha, tmp_path):
    site = _two(store, fake_ha, tmp_path, "main")
    away_periods.away_add(site.main, *DAYS)
    await _pass(site)
    assert await commands.handle(site.engine("exterior"), {"command": "away", "action": "end"})
    assert await _pass(site, fake_ha) == ["scene.main_day"] and site.main.away_mode.record is None


# ----------------------------------------------------------------------------- the first storyline alone
async def test_a_lone_storyline_says_and_does_what_it_did(store, fake_ha, tmp_path):
    fake_ha.config["time_zone"] = ZONE
    load_seed(store, "starter")
    eng = make_engine(store, fake_ha, tmp_path)
    _configure(eng, fake_ha)
    fake_ha.set(SENSOR["main"], "off", _age_s=7200)
    _day(eng, "main", away=False)
    _freeze(eng, NINE)
    assert await away_periods.away_go(eng) == (False, "Away mode is not on")
    ok, message = away_periods.away_add(eng, *DAYS)
    assert not ok and message.startswith("Away mode is not set up yet (no Away template is chosen)")
    store.put("away", "p", {"id": "p", "start": DAYS[0], "end": DAYS[1], "note": "", "created_at": NINE.isoformat(), "created_by": None})
    await eng.tick()  # a period with nothing set up (added before the template was taken out)
    await eng.tick()
    _cover(eng, "main")
    await eng.tick()
    assert await away_periods.away_go(eng) == (True, "Already on the away lights")
    await fake_ha.fire(SENSOR["main"], "on")
    await eng.tick()
    assert await away_periods.away_go(eng) == (True, "Going to the away lights")
    await eng.tick()
    assert away_periods.away_end(eng) == (True, "Away ended")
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
