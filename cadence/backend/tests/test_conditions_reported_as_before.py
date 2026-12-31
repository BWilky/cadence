"""A site with no named condition posts and answers exactly as before named conditions were reported (8ad565f).

A day and a night of ticks on a site with calendars and rules on a calendar, a sensor and dates, with a booking added,
the sensor changing and a calendar left out of Home Assistant's answer for a while. Compared with what 8ad565f did:
every entity posted (the status, the chapter and the days; the status's `version` left out, it names the release), the
Planner's days (`GET /api/days`, without the two keys this release adds, which are asserted on their own), three rule
previews, every Activity line and the number of calendar calls. `AS_BEFORE` was recorded by running `_trace` in a
`git archive 8ad565f cadence/backend` export with this file copied in, `PYTHONPATH` set to the export's backend. Since 0.29.0
one of the Planner's days differs: the Monday before the site's first tick, which no rule took, is "default" there, no longer
what the rules would say of it now ("Weekdays · Monday"); and Activity has two lines more, for the one calendar of two that is
left out: that it could not be read, and that it is being read again. Since 0.31.0 what is hashed is the trace without auto
mode's fields, which that release takes out, by the one list of `test_as_before.py` (`_without_auto_mode`). The hash was made
again for that while they were still there, from a trace that gave the old hash with them. It must not be made again without them."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta

import pytest

from cadence.engine.reporting.publish import SKY_ENTITY
from cadence.models import TemplateRule
from cadence.seed import load_seed

from .conftest import make_engine
from .test_as_before import as_compared
from .test_rejudge import BOOKED, DAY, GUESTS, NORTH, SOUTH, WEEKDAYS, _booking, _cal, _client, _sensor, _site, _tick

NEW_KEYS = ("conditions", "open_until")
AS_BEFORE = {"posts": 7, "calls": 12, "lines": 9, "views": 23, "sha256": "cb9177a672389c2de74d3dafee92f2fa7f2f3af23ccd5f03f1b47daa69019c34"}


@pytest.fixture
def eng(store, fake_ha, tmp_path):
    load_seed(store, "starter")
    fake_ha.config["time_zone"] = "Etc/GMT+7"
    return make_engine(store, fake_ha, tmp_path)


def _without_auto_mode(trace: dict) -> dict:
    """The trace as it is compared: what `test_as_before.py` leaves out left out of its posts, its days and their plans, and what
    it reads as one read so. `as_compared` changes what it is given: the days and the plans it gets are the trace's own, each plan
    the one inside its day, so what goes from them there is gone from the trace."""
    trace = json.loads(json.dumps(trace, default=str))
    posted = [{"entity": eid, "state": state, "attributes": attrs} for eid, state, attrs in trace["posts"]]
    as_compared({"posted": posted, "days": trace["views"], "plans": [d["plan"] for d in trace["views"] if d["plan"]]})
    return {**trace, "posts": [[p["entity"], p["state"], p["attributes"]] for p in posted]}


def _summary(trace: dict) -> dict:
    blob = json.dumps(trace, sort_keys=True, default=str)
    return {
        "posts": len(trace["posts"]),
        "calls": trace["calls"],
        "lines": len(trace["lines"]),
        "views": len(trace["views"]),
        "sha256": hashlib.sha256(blob.encode()).hexdigest(),
    }


async def _trace(eng, fake_ha) -> tuple[dict, list]:
    """What the site posts, answers and says over the day; and the new keys of every day view, apart."""
    _site(eng, BOOKED, GUESTS, WEEKDAYS)
    c = _client(eng)
    views: list = []
    added: list = []
    previews: list = []

    def look(first, last) -> None:
        r = c.get("/api/days", params={"start": first.isoformat(), "end": last.isoformat()})
        for d in r.json():
            added.append({k: d.get(k) for k in NEW_KEYS})
            views.append({k: v for k, v in d.items() if k not in NEW_KEYS})

    def preview(*conditions) -> None:
        rule = TemplateRule(id="r", name="R", template_id="vacant", conditions=list(conditions))
        end = (DAY + timedelta(days=6)).isoformat()
        previews.append(c.post("/api/rules/preview", json={"rule": rule.model_dump(), "start": DAY.isoformat(), "end": end}).json())

    await _tick(eng, DAY, 0, 5)
    look(DAY - timedelta(days=1), DAY + timedelta(days=9))
    await _tick(eng, DAY, 9, 0)
    _booking(fake_ha, DAY + timedelta(days=2), "Group visit")
    fake_ha.unanswered_calendars.add(SOUTH)
    eng.calendars.calendar_cache.clear()
    await _tick(eng, DAY, 10, 0)
    look(DAY, DAY + timedelta(days=4))
    preview(_cal())
    preview(_sensor())
    preview(_cal(calendars=(SOUTH,)), _sensor())
    eng.ha.set("input_boolean.guests", "on", 0)
    await _tick(eng, DAY, 11, 30)
    look(DAY, DAY + timedelta(days=2))
    fake_ha.unanswered_calendars.discard(SOUTH)
    _booking(fake_ha, DAY, "Late booking", calendar=NORTH)
    eng.calendars.calendar_cache.clear()
    await _tick(eng, DAY, 12, 30)
    await _tick(eng, DAY, 23, 59)
    await _tick(eng, DAY + timedelta(days=1), 0, 5)
    look(DAY, DAY + timedelta(days=3))
    told = [p for p in fake_ha.posted if p[0] != SKY_ENTITY]  # (an entity 8ad565f did not have)
    posts = [[eid, state, {k: v for k, v in attrs.items() if k != "version"}] for eid, state, attrs in told]
    lines = [[e["level"], e["kind"], e["message"]] for e in reversed(eng.store.recent_log(1000))]
    calls = sum(1 for x in fake_ha.calls if x[:2] == ("calendar", "get_events"))
    return {"posts": posts, "calls": calls, "lines": lines, "views": views, "previews": previews}, added


async def test_a_site_with_no_named_condition_posts_and_answers_as_before(eng, fake_ha):
    trace, added = await _trace(eng, fake_ha)
    assert _summary(_without_auto_mode(trace)) == AS_BEFORE
    assert all(a["conditions"] in (None, []) for a in added)  # (None at 8ad565f, where the key did not exist)
    assert all("holds" not in d for p in trace["posts"] if p[0] == "sensor.cadence_days" for d in p[2]["days"])
