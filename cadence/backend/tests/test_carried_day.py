"""Yesterday's last chapter, still running after midnight. It is carried into a day that has a chapter to take over from it, or
until its own end when it has one, also into a day with no chapters. One with an end keeps its own day's occupancy settings
until it ends; and the status says which template it is from and until when it can run.

`data/carried_no_end_0_29.json` is a record of two days run on 0.29.0 (`main` at a1fbefa), a Vacant day and the Occupied day
after it, whose chapters have no end: what must not change. It was recorded as `test_as_before.py`'s docstring says, with
`python -m pytest tests/test_carried_day.py -k post_and_send`, when this file imported nothing newer than 0.29.0. It does now: the
comparison, which is that file's. The record holds auto mode's fields, which 0.31.0 takes out: it is as it was made, and what
the comparison leaves out of it and reads as one is that file's one list."""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import cadence
from cadence.engine.engine import KIND_PLAN, Engine
from cadence.engine.reporting.publish import SKY_ENTITY, STATUS_ENTITY
from cadence.models import CarryOver, ChapterStart, RuleCondition, TemplateRule, Variant, VariantCondition
from cadence.seed import load_seed
from cadence.services import day_views
from cadence.store import KIND_RUNTIME

from .conftest import make_engine
from .test_after_midnight import LATE, _scene, marked
from .test_as_before import VERSION, _change, _json, compare, recording
from .test_chapter_ends import CLOUDY, EVENING, SUNNY, _ch, _chapter, _logged, _tick, clock
from .test_default_chapter import _def, _plan, _tmpl
from .test_presence import _block
from .test_presence import _setup as _presence_setup
from .test_publish import _last, _settle

ZONE = ZoneInfo("Etc/GMT+7")
DAY, DAY2 = "2026-09-22", "2026-09-23"
DOOR = "binary_sensor.door"
GOLDEN = Path(__file__).parent / "data" / "carried_no_end_0_29.json"

AT_ONE = clock("01:00")
WAITS_UNTIL_ONE = ChapterStart(kind="sensor", entity_id=DOOR, to_state="off", earliest="00:30", latest="01:00")  # (the door stays on)
ALL_OFF = {"scene": "scene.all_off", "duration": 600}  # (the fade-off of a building that has been quiet for 15 minutes)
STOPPED = "Run only when occupied stopped: the day no longer runs only when occupied"
ENDS = pytest.mark.parametrize("end", [AT_ONE, WAITS_UNTIL_ONE], ids=["a fixed end", "a waiting end"])


IN_AND_OUT = [
    Variant(key="in", label="In", when=VariantCondition(occupied=True), scene_ids=["day_sunny"]),
    Variant(key="out", label="Out", scene_ids=["evening_dark"]),
]


def at(hhmm: str, day: int = 22) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 9, day, h, m, tzinfo=ZONE)


@pytest.fixture
def site(store, fake_ha, tmp_path) -> Engine:
    """A site in a fixed zone, with someone on its sensor and no template for a day that is given none."""
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    e = make_engine(store, fake_ha, tmp_path)
    _presence_setup(e, fake_ha, at("17:00"), led="off", sensor="on")
    fake_ha.set(DOOR, "on")
    s = e.settings()
    s.default_template_id = None
    e.save_settings(s)
    return e


def _evening(e: Engine, end: ChapterStart | None, *more, name: str = "Occupied", **kw) -> None:
    """The 22nd runs the template `name`: Evening from 18:00 (scene.evening) with that end, and `more`."""
    _tmpl(e, _ch("evening", clock("18:00"), "evening_dark", end=end), *more, default=None, tid=name.lower(), name=name, **kw)
    _plan(e, DAY, template_id=name.lower())


def _next_day(e: Engine, *chapters, default: str | None = None, name: str = "Vacant", **kw) -> None:
    """The 23rd runs the template `name`, with those chapters and that default."""
    _tmpl(e, *chapters, default=default, tid=name.lower(), name=name, **kw)
    _plan(e, DAY2, template_id=name.lower())


# --------------------------------------------------------------------------------------------- whose occupancy settings


@ENDS
async def test_an_evening_from_a_day_that_runs_only_when_occupied_keeps_that_after_midnight(site, end):
    _evening(site, end, name="Vacant", presence=_block())
    _next_day(site, _ch("coffee", clock("06:45")), name="Occupied")
    assert EVENING in await _tick(site, at("18:00"))
    for when in (at("23:59"), at("00:00", 23), at("00:05", 23), at("00:59", 23)):
        assert await _tick(site, when) == [] and site.last_status.presence["state"] == "in_use", when
    assert _logged(site, STOPPED) == []
    assert await _tick(site, at("01:00", 23)) == [] and _chapter(site) is None and site.last_status.presence is None
    assert _logged(site, STOPPED) == [STOPPED]


@ENDS
async def test_an_evening_from_an_occupied_day_is_not_emptied_by_a_vacant_day_at_midnight(site, end):
    """Nobody is on the sensor all night: the Vacant day's quiet time (15 minutes) starts when Evening has ended."""
    _evening(site, end)
    _next_day(site, _ch("coffee", clock("06:45")), presence=_block())
    assert EVENING in await _tick(site, at("18:00"))
    await site.ha.fire("binary_sensor.motion", "off")
    for when in (at("23:59"), at("00:00", 23), at("00:20", 23), at("00:59", 23)):
        assert await _tick(site, when) == [] and _chapter(site) == "evening" and site.last_status.presence is None, when
    assert await _tick(site, at("01:00", 23)) == [] and _chapter(site) is None and site.last_status.presence["state"] == "in_use"
    assert [c[3] for c in await _tick(site, at("01:15", 23))] == [ALL_OFF]


async def test_the_occupied_answer_is_yesterdays_while_yesterdays_chapter_runs(site):
    _tmpl(site, _ch("evening", clock("18:00"), variants=IN_AND_OUT, end=AT_ONE), default=None, tid="vacant", name="Vacant")
    _plan(site, DAY, template_id="vacant", occupied=False)
    _next_day(site, _ch("coffee", clock("06:45")), name="Occupied")
    assert EVENING in await _tick(site, at("18:00"))
    for when in (at("23:59"), at("00:00", 23), at("00:59", 23)):
        assert await _tick(site, when) == [] and site.look_on.record["variant_key"] == "out", when
        assert (site.last_status.occupied, site.last_status.occupied_reason) == (False, "forced_off"), when
    await _tick(site, at("01:00", 23))
    assert (site.last_status.occupied, site.last_status.occupied_reason) == (True, "template")


@pytest.mark.parametrize("on", ["evening", "default:night"])
@pytest.mark.parametrize("first", ["Vacant", "Occupied"])
async def test_what_has_no_end_takes_the_new_days_occupancy_settings_at_midnight(site, first, on):
    """As in 0.29.0. Evening with no end; or Evening ended at 23:00 and its day's default, which has none, runs on. From a Vacant
    day into an Occupied one the lights stay; the other way round the building, empty, fades off after the quiet time."""
    _def(site)
    vacant_first = first == "Vacant"
    evening = _ch("evening", clock("18:00"), "evening_dark", end=None if on == "evening" else clock("23:00"))
    default = None if on == "evening" else "night"
    _tmpl(site, evening, default=default, tid=first.lower(), name=first, presence=_block() if vacant_first else None)
    _plan(site, DAY, template_id=first.lower(), occupied=not vacant_first)
    _next_day(site, _ch("coffee", clock("06:45")), name="Occupied" if vacant_first else "Vacant", presence=None if vacant_first else _block())
    _plan(site, DAY2, template_id="occupied" if vacant_first else "vacant", occupied=vacant_first)
    await _tick(site, at("18:00"))
    await _tick(site, at("23:00"))
    await _tick(site, at("23:59"))
    await site.ha.fire("binary_sensor.motion", "off")
    assert (site.last_status.presence is not None, site.last_status.occupied) == (vacant_first, not vacant_first)
    assert await _tick(site, at("00:00", 23)) == [] and _chapter(site) == on
    assert (site.last_status.presence is not None, site.last_status.occupied) == (not vacant_first, vacant_first)
    assert _logged(site, STOPPED) == ([STOPPED] if vacant_first else [])
    assert [c[3] for c in await _tick(site, at("00:15", 23))] == ([] if vacant_first else [ALL_OFF]) and _chapter(site) == on


async def test_the_status_says_when_what_runs_is_yesterdays_and_only_then(site):
    """Both days run the one template, so each chapter's id is on both. Evening is yesterday's until its end at 00:30, and so are
    the default in the gap after it and Late, marked at 01:00; the default from 03:00 on is the new day's."""
    _def(site)
    evening = _ch("evening", clock("18:00"), "evening_dark", end=clock("00:30"))
    late = _ch("late", marked(kind="clock", time="01:00"), "day_sunny", end=clock("03:00"))
    _tmpl(site, evening, late, default="night", tid="every", name="Every day")
    for day in (DAY, DAY2):
        _plan(site, day, template_id="every")
    said = []
    for when in (at("17:00"), at("18:00"), at("00:00", 23), at("00:30", 23), at("01:00", 23), at("03:00", 23), at("18:00", 23)):
        await _tick(site, when)
        said.append((_chapter(site), site.last_status.model_dump().get("carried")))
    before, yesterdays, after = said[:2], said[2:5], said[5:]
    assert before == [("default:night", None), ("evening", None)]
    assert yesterdays == [("evening", True), ("default:night", True), ("late", True)]
    assert after == [("default:night", None), ("evening", None)]


# A known and accepted sequence, which stage 4 (one overlay for occupancy) rebuilds: on a night with a chapter after midnight the
# occupancy settings go from today's to yesterday's and back. The default in a gap has no end of its own, so it takes the new
# day's at 00:00, as in 0.29.0; the chapter after midnight has one, so it is its own day's until it ends. The two tests below
# hold it as it is, so that a change to it is a decision and not an accident.


def _night_with_a_gap(e: Engine, **day2) -> None:
    """The 22nd, Occupied: Evening until 23:00, the default Night (scene.day_cloudy) in the gap, and Late, marked at 01:00, until
    03:00. The 23rd, Vacant: Coffee at 06:45, with no default, and `day2`."""
    _def(e)
    _scene(e, e.ha, "late_glow", "late")
    late = _ch("late", marked(kind="clock", time="01:00"), "late_glow", end=clock("03:00"))
    _tmpl(e, _ch("evening", clock("18:00"), "evening_dark", end=clock("23:00")), late, default="night", tid="occupied", name="Occupied")
    _next_day(e, _ch("coffee", clock("06:45")), **day2)


async def test_the_gap_before_a_chapter_after_midnight_goes_by_the_new_days_occupancy_settings(site):
    """Nobody is on the sensor from 23:30. In the gap the Vacant day's quiet time (15 minutes) runs out and the building is faded
    off; Late comes on all the same, as its day does not run only when occupied; from its end the Vacant day's settings count again."""
    _night_with_a_gap(site, presence=_block())
    _plan(site, DAY, template_id="occupied")
    await _tick(site, at("18:00"))
    await _tick(site, at("23:00"))
    await _tick(site, at("23:30"))
    await site.ha.fire("binary_sensor.motion", "off")
    found = []
    for when in ("00:00", "00:14", "00:15", "00:59", "01:00", "02:59", "03:00"):
        sent = await _tick(site, at(when, 23))
        presence = site.last_status.presence
        found.append((when, _chapter(site), presence["state"] if presence else None, sent))
    assert found == [
        ("00:00", "default:night", "in_use", []),  # today's: only when occupied
        ("00:14", "default:night", "in_use", []),
        ("00:15", "default:night", "fading_off", [("lutron_scene_fade", "fade_to_scene", None, ALL_OFF)]),
        ("00:59", "default:night", "empty", [("scene", "turn_on", {"entity_id": "scene.all_off"}, None)]),
        ("01:00", "late", None, [LATE]),  # yesterday's: not
        ("02:59", "late", None, []),
        ("03:00", None, "in_use", []),  # today's again
    ]


@pytest.mark.parametrize("why", ["rule", "template"])
async def test_the_occupied_reason_is_the_nights_own_while_its_chapter_after_midnight_runs(site, why):
    """No day here runs only when occupied. The 22nd has its template by a rule, or by hand; the 23rd by default. Only the reason
    on the status differs between the two: what is sent is the same."""
    _night_with_a_gap(site)
    site.store.delete(KIND_PLAN, DAY2)
    s = site.settings()
    s.default_template_id = "vacant"
    if why == "rule":
        s.rules = [TemplateRule(id="tue", name="Tuesdays", template_id="occupied", conditions=[RuleCondition(kind="weekday", weekdays=[1])])]
    else:
        _plan(site, DAY, template_id="occupied")
    site.save_settings(s)
    await _tick(site, at("10:00"))
    found = []
    for when in (at("18:00"), at("23:00"), at("00:00", 23), at("00:59", 23), at("01:00", 23), at("02:59", 23), at("03:00", 23), at("06:45", 23)):
        sent = await _tick(site, when)
        found.append((when.strftime("%H:%M"), _chapter(site), site.last_status.occupied, site.last_status.occupied_reason, sent))
    assert found == [
        ("18:00", "evening", True, why, [EVENING]),
        ("23:00", "default:night", True, why, [CLOUDY]),
        ("00:00", "default:night", True, "template", []),  # today's
        ("00:59", "default:night", True, "template", []),
        ("01:00", "late", True, why, [LATE]),  # yesterday's
        ("02:59", "late", True, why, []),
        ("03:00", None, True, "template", []),  # today's again
        ("06:45", "coffee", True, "template", [SUNNY]),
    ]


# ------------------------------------------------------------------------------------------ into a day with no chapters


@ENDS
@pytest.mark.parametrize("day2", [None, {"chapters": []}], ids=["no template", "a day of its own with nothing in it"])
async def test_a_chapter_with_an_end_carries_into_a_day_with_no_template(site, end, day2):
    _evening(site, end)
    if day2 is not None:
        _plan(site, DAY2, **day2)
    assert EVENING in await _tick(site, at("18:00"))
    for when in (at("23:59"), at("00:00", 23), at("00:59", 23)):
        assert await _tick(site, when) == [] and _chapter(site) == "evening", when
    assert site.look_on.record["date"] == DAY and site.last_status.carry_over.until == at("01:00", 23).isoformat()
    for when in ("01:00", "01:01", "09:00", "23:59"):
        assert await _tick(site, at(when, 23)) == [] and _chapter(site) is None and site.last_status.beneath is None, when
    assert not site.lamps.running


@ENDS
@pytest.mark.parametrize("chapters", [[], [_ch("morning", clock("07:00"), enabled=False)]], ids=["none", "one, switched off"])
async def test_a_chapter_with_an_end_carries_into_a_day_whose_template_has_only_a_default(site, end, chapters):
    _def(site)  # Night: scene.day_cloudy
    _evening(site, end)
    _next_day(site, *chapters, default="night")
    assert EVENING in await _tick(site, at("18:00"))
    for when in (at("23:59"), at("00:00", 23), at("00:59", 23)):
        assert await _tick(site, when) == [] and _chapter(site) == "evening", when
    assert site.last_status.carry_over.until == at("01:00", 23).isoformat()
    assert await _tick(site, at("01:00", 23)) == [CLOUDY] and _chapter(site) == "default:night"
    assert site.look_on.record["date"] == DAY2 and site.last_status.chapter["start"] == at("01:00", 23).isoformat()
    assert await _tick(site, at("23:59", 23)) == [] and _chapter(site) == "default:night"


async def test_a_chapter_with_an_end_carries_into_such_a_day_on_a_night_with_a_chapter_after_midnight(site):
    """The night's own step carries by the same rule: Evening until 00:30, a gap with nothing in it, and Late, marked at 02:00."""
    _scene(site, site.ha, "late_glow", "late")
    _evening(site, clock("00:30"), _ch("late", marked(kind="clock", time="02:00"), "late_glow", end=clock("03:00")))
    await _tick(site, at("18:00"))
    found = []
    for when in ("00:00", "00:29", "00:30", "01:59", "02:00", "03:00"):
        await _tick(site, at(when, 23))
        carry = site.last_status.carry_over
        found.append((when, _chapter(site), carry.until[11:16] if carry and _chapter(site) else None))
    assert found == [
        ("00:00", "evening", "00:30"),
        ("00:29", "evening", "00:30"),
        ("00:30", None, None),
        ("01:59", None, None),
        ("02:00", "late", "03:00"),
        ("03:00", None, None),
    ]


@pytest.mark.parametrize("default", [None, "night"], ids=["no template", "only a default"])
async def test_a_chapter_with_no_end_is_not_carried_into_either(site, default):
    _def(site)
    _evening(site, None)
    if default:
        _next_day(site, default=default)
    await _tick(site, at("18:00"))
    assert await _tick(site, at("23:59")) == [] and _chapter(site) == "evening"
    assert await _tick(site, at("00:00", 23)) == ([CLOUDY] if default else [])
    for when in ("00:00", "00:30", "12:00"):
        await _tick(site, at(when, 23))
        assert _chapter(site) == ("default:night" if default else None) and site.last_status.carry_over is None, when


@pytest.mark.parametrize("late", [False, True], ids=["", "a chapter after midnight too"])
async def test_a_chapter_with_no_end_is_carried_all_day_into_a_template_whose_chapters_are_all_switched_off(site, late):
    """As in 0.29.0, and only where that template picks no default (above). The Planner draws it so too."""
    _evening(site, None, *([_ch("late", marked(kind="clock", time="02:00"), end=clock("03:00"), enabled=False)] if late else []))
    _next_day(site, _ch("morning", clock("07:00"), enabled=False))
    await _tick(site, at("18:00"))
    for when in ("00:00", "07:00", "23:59"):
        assert await _tick(site, at(when, 23)) == [] and _chapter(site) == "evening", when
    assert site.last_status.carry_over.until is None and await _drawn(site) == ("evening", None)


# ------------------------------------------------------------------------------------------------- what the status says


async def test_the_carry_over_names_yesterdays_template_and_the_latest_time(site):
    lobby = "binary_sensor.lobby"
    site.ha.set(lobby, "on")
    _evening(site, ChapterStart(kind="quiet", entity_id=lobby, quiet_minutes=15, earliest="21:00", latest="04:00"))
    _next_day(site, _ch("coffee", clock("06:45")))
    await _tick(site, at("18:00"))
    assert site.last_status.carry_over is None
    await _tick(site, at("00:30", 23))
    status = site.last_status
    assert _chapter(site) == "evening" and status.template_name == "Vacant"
    assert (status.carry_over.template, status.carry_over.template_id) == ("Occupied", "occupied")
    assert status.carry_over.until == f"{DAY2}T04:00:00-07:00"
    await _tick(site, at("06:45", 23))  # today's own chapter: nothing is carried any more
    assert _chapter(site) == "coffee" and "template" not in site.last_status.carry_over.model_dump()


async def test_the_carry_over_runs_until_todays_first_chapter_when_the_latest_time_is_after_it(site):
    _evening(site, WAITS_UNTIL_ONE.model_copy(update={"latest": "09:00"}))
    _next_day(site, _ch("coffee", clock("06:45")))
    await _tick(site, at("18:00"))
    await _tick(site, at("00:35", 23))
    assert _chapter(site) == "evening" and site.last_status.carry_over.until == at("06:45", 23).isoformat()


async def test_the_template_it_is_from_is_not_posted(site):
    _evening(site, AT_ONE)
    _next_day(site, _ch("coffee", clock("06:45")))
    await _tick(site, at("18:00"))
    await _tick(site, at("00:30", 23))
    await _settle()
    assert site.last_status.carry_over.template == "Occupied"
    posted = _last(site.ha, STATUS_ENTITY)[2]["carry_over"]
    assert posted == {"chapter_id": "evening", "name": "Evening", "color": None, "until": at("01:00", 23).isoformat()}


def test_a_carry_over_with_no_template_dumps_as_before():
    carried = {"chapter_id": "evening", "name": "Evening", "color": None, "until": at("06:45", 23).isoformat()}
    assert CarryOver(**carried).model_dump() == carried
    named = {**carried, "template": "Occupied", "template_id": "occupied"}
    assert CarryOver(**named).model_dump() == named


# ------------------------------------------------------------------------------------------------- what the Planner draws


async def _drawn(e: Engine) -> tuple[str, str | None] | None:
    """What the Planner draws carried into the 23rd: the chapter, and until when."""
    (view,) = await day_views.day_views(e, date(2026, 9, 23), date(2026, 9, 23))
    return (view.carry_over.chapter_id, view.carry_over.until) if view.carry_over else None


@pytest.mark.parametrize("late", [False, True], ids=["", "a chapter after midnight too"])
@pytest.mark.parametrize("day2", ["no template", "only a default", "its one chapter switched off"])
@pytest.mark.parametrize("end, until", [(AT_ONE, "01:00"), (WAITS_UNTIL_ONE, "01:00"), (clock("23:00"), None), (None, None)])
async def test_the_planner_draws_what_is_carried_into_a_day_with_no_chapters(site, end, until, day2, late):
    """Until its end, or the latest time of one that waits; a chapter with no end, or whose end was before midnight, as ever: not."""
    _def(site)
    _evening(site, end, *([_ch("late", marked(kind="clock", time="02:00"), end=clock("03:00"))] if late else []))
    if day2 != "no template":
        _next_day(site, *([_ch("morning", clock("07:00"), enabled=False)] if "off" in day2 else []), default="night")
    await _tick(site, at("18:00"))
    assert await _drawn(site) == (("evening", at(until, 23).isoformat()) if until else None)


@pytest.mark.parametrize("end, until", [(None, "06:45"), (AT_ONE, "01:00")])
async def test_the_planner_draws_what_is_carried_into_a_day_with_a_chapter_as_before(site, end, until):
    _evening(site, end)
    _next_day(site, _ch("coffee", clock("06:45")))
    await _tick(site, at("18:00"))
    assert await _drawn(site) == ("evening", at(until, 23).isoformat())


# --------------------------------------------------------------------------------------------- a chapter with no end


async def _two_days(e: Engine) -> list[dict]:
    """From 18:00 on the Vacant day, which runs only when occupied and does not count as occupied, to 07:00 on the Occupied one,
    whose first chapter is Coffee at 06:45: what each tick sends, says, keeps, saves and posts, as `test_as_before.py` writes
    it. Someone is on the sensor all along, and Evening has a look for an occupied day."""
    _tmpl(e, _ch("evening", clock("18:00"), variants=IN_AND_OUT), default=None, tid="vacant", name="Vacant", presence=_block())
    _tmpl(e, _ch("coffee", clock("06:45"), "day_cloudy"), default=None, tid="occupied", name="Occupied")
    _plan(e, DAY, template_id="vacant", occupied=False)
    _plan(e, DAY2, template_id="occupied")
    steps: list[dict] = []
    last: dict[str, object] = {}
    last_post: dict[str, list] = {}
    when = at("18:00")
    while when <= at("07:00", 23):
        said, nposted = len(e.events), len(getattr(e.ha, "posted", []))
        step: dict = {"at": when.isoformat(), "calls": await _tick(e, when)}
        for _ in range(8):
            await asyncio.sleep(0)  # (the posts go out in a task of their own)
        step["activity"] = [x["entry"]["message"] for x in e.events[said:] if x.get("type") == "log"]
        fields = {
            "applied": e.look_on.record,
            "hold": e.hold.record.model_dump(),
            "journal": e.day_journal.record.dump(),
            "saved": e.store.get(KIND_RUNTIME, "state"),
        }
        for key, value in _json(fields).items():
            step[key] = _change(last.get(key), value)
            last[key] = value
        step["posted"] = []
        for eid, state, attrs in _json(getattr(e.ha, "posted", [])[nposted:]):
            if eid == SKY_ENTITY:
                continue  # an entity of its own that 0.29.0 did not have
            if eid == STATUS_ENTITY and "version" in attrs:
                attrs["version"] = VERSION
            was = last_post.get(eid)
            step["posted"].append([eid, state, _change(was[1] if was else None, attrs)])
            last_post[eid] = [state, attrs]
        steps.append(_json(step))
        when += timedelta(minutes=10 if at("23:30") <= when < at("00:30", 23) else 30)
    return steps


async def test_two_days_that_carry_a_chapter_with_no_end_post_and_send_as_before(site):
    now = await _two_days(site)
    if recording():
        print(f"recorded from {cadence.__file__}")
        GOLDEN.write_text(json.dumps(now, sort_keys=True, separators=(",", ":")) + "\n")
        return
    compare("two days", json.loads(GOLDEN.read_text()), now)
