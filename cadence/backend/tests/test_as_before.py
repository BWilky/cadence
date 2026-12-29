"""A building whose templates have no default and no ends runs exactly as it did on 0.22.0.

`data/as_before_0_22.json` is a record of three whole days run on 0.22.0 (`main` at c0bcada), on the starter seed:
the seed's own template; a template with a carry-over, a start waiting on a sensor, a start waiting for the building to
be asleep, a chapter hold and looks that follow the sky; and that template run only when the building is occupied. Each
day ticks every 15 minutes from 00:00 to 03:00 the next morning, with a sensor start, a manual hold, a look applied by
hand with no chapter named, a restart, a change of sky with motion, a chapter hold and the building falling asleep on
the way. This test runs the same days on this release and compares them step by step: the calls sent, the Activity
lines written, `applied`, the journal, the saved runtime record, the manual hold and the entities posted to Home
Assistant.

What is normalised: two things. The status entity's `version` attribute is written as `"<version>"` in what is recorded
and in what is compared. It is the installed package's version (`cadence.__version__`, read from the package metadata),
which says which release ran, not what it did: it differs between the release recorded and the one tested, and with how
the package was installed (an editable install keeps the version it was installed at). And the sky's entity
(`sensor.cadence_sky`), which 0.22.0 did not have, is left out of what is posted. Nothing else differs between two runs of
the same code, or between 0.22.0 and this release. The record is compact JSON, so tuples read as lists and times
as ISO text. To keep it small, `applied`, the manual hold, the journal, the saved record and each entity's attributes
are written as what changed since the step before (`_change`): `"same"`, `{"is": value}`, or for a dict `{"set": the
keys added or changed, "gone": the keys removed}`. Nothing is dropped: each step can be rebuilt from the steps before
it, and both sides of the comparison are written the same way.

To record it again (only from a release that is to be the new "before"): check that release out in a worktree outside
this repository, copy this file and the data folder into its `cadence/backend/tests`, and run there
`CADENCE_RECORD_AS_BEFORE=1 python -m pytest tests/test_as_before.py` with `PYTHONPATH` set to that worktree's
`cadence/backend`. The test prints the `cadence` package it imported; check it is the worktree's."""

import asyncio
import copy
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import cadence
from cadence.engine import hands
from cadence.engine.engine import KIND_RUNTIME, KIND_TEMPLATE
from cadence.engine.publish import SKY_ENTITY, STATUS_ENTITY
from cadence.models import Chapter, ChapterHold, ChapterStart, PresenceConfig, Template, Variant, VariantCondition
from cadence.seed import load_seed
from cadence.store import Store

from .conftest import FakeHA, make_engine
from .test_engine import TZ, _configure, _freeze

GOLDEN = Path(__file__).parent / "data" / "as_before_0_22.json"
DAYS = {"seed": (False, False), "late": (True, False), "late_occupied": (True, True)}
VERSION = "<version>"  # the status entity's `version`: which release ran, normalised


def at(h: int, m: int = 0, day: int = 22) -> datetime:
    return datetime(2026, 9, day, h, m, tzinfo=TZ)


def clock(hhmm: str) -> ChapterStart:
    return ChapterStart(kind="clock", time=hhmm)


def _ch(cid: str, start: ChapterStart, scene: str = "day_sunny", **fields) -> Chapter:
    variants = fields.pop("variants", None) or [Variant(key="on", label="On", scene_ids=[scene])]
    return Chapter(id=cid, name=cid.capitalize(), start=start, variants=variants, **fields)


def _fresh(tmp_path: Path, name: str):
    store = Store(tmp_path / f"{name}.db")
    load_seed(store, "starter")
    ha = FakeHA()
    ha.set("sun.sun", "above_horizon", elevation=30.0)
    ha.set("sensor.lux", "500", device_class="illuminance")
    ha.set("binary_sensor.motion", "off", _age_s=3600)
    for led in ("switch.led_day_sunny", "switch.led_day_cloudy", "switch.led_evening"):
        ha.set(led, "off")
    ha.set("binary_sensor.asleep", "off")
    ha.set("binary_sensor.occ", "off", _age_s=3600)
    ha.set("binary_sensor.lounge", "off")
    eng = make_engine(store, ha, tmp_path)
    _configure(eng, ha)
    s = eng.settings()
    s.asleep_entity = "binary_sensor.asleep"
    eng.save_settings(s)
    return eng, ha, store


def _late_day(engine, occupied: bool) -> None:
    """No 00:00 chapter (yesterday's last is carried over), a start waiting on a sensor, one waiting for the building to be
    asleep, a chapter hold and looks that follow the sky; when `occupied`, run only while the building is occupied."""
    sky = [
        Variant(key="sunny", label="Sunny", when=VariantCondition(sky=["sunny"]), scene_ids=["day_sunny"]),
        Variant(key="cloudy", label="Cloudy", scene_ids=["day_cloudy"]),
    ]
    chapters = [
        _ch("morning", clock("07:00"), variants=sky, fade_minutes=20, motion_entity="binary_sensor.motion"),
        _ch("coffee", ChapterStart(kind="sensor", entity_id="binary_sensor.occ", earliest="08:00", latest="09:00"), "day_cloudy"),
        _ch("evening", clock("18:00"), "evening_dark", hold=ChapterHold(entity_id="binary_sensor.lounge", latest="01:30")),
        _ch("late", ChapterStart(kind="asleep", earliest="21:00", latest="01:00"), "day_cloudy"),
    ]
    kw = {}
    if occupied:
        kw["presence"] = PresenceConfig(
            enabled=True, sensor="binary_sensor.occ", off_scene_id="all_off", timeouts=[{"start": "00:00", "minutes": 30}]
        )
    engine.store.put(KIND_TEMPLATE, "standard_day", Template(id="standard_day", name="Late", chapters=chapters, **kw).model_dump())


def _json(value):
    return json.loads(json.dumps(value, default=str))


def _change(before, now):
    """`now` as what changed since `before`: "same"; for two dicts, the keys added or changed and the keys removed;
    otherwise the whole value."""
    if now == before:
        return "same"
    if isinstance(before, dict) and isinstance(now, dict):
        out: dict = {"set": {k: v for k, v in now.items() if k not in before or before[k] != v}}
        gone = sorted(k for k in before if k not in now)
        if gone:
            out["gone"] = gone
        return out
    return {"is": now}


async def _whole_day(tmp_path: Path, name: str, *, late: bool, occupied: bool) -> list[dict]:
    hands.forget_own()
    eng, ha, store = _fresh(tmp_path, name)
    if late:
        _late_day(eng, occupied)
    steps: list[dict] = []
    last: dict[str, object] = {}  # each field as the step before left it
    last_post: dict[str, list] = {}
    when = at(0, 0)
    while when <= at(3, 0, day=23):
        hhmm = when.strftime("%d %H:%M")
        said, ncalls, nposted = len(eng.events), len(ha.calls), len(getattr(ha, "posted", []))
        step: dict = {"at": when.isoformat()}
        if hhmm == "22 08:30":
            ha.set("binary_sensor.occ", "on")
        elif hhmm == "22 09:30":
            _freeze(eng, when)
            eng._begin_hold("The lights were changed by hand")
        elif hhmm == "22 11:00":
            _freeze(eng, when)
            step["apply_again"] = await eng.manual_apply(None, None)
        elif hhmm == "22 12:00":  # a restart
            await eng.stop()
            eng, said = make_engine(store, ha, tmp_path), 0
        elif hhmm == "22 14:00":
            ha.set("sensor.lux", "100", device_class="illuminance")
            await ha.fire("binary_sensor.motion", "on")
        elif hhmm == "22 20:00":
            ha.set("binary_sensor.lounge", "on")
        elif hhmm == "22 22:00":
            ha.set("binary_sensor.asleep", "on")
        elif hhmm == "22 23:30":
            ha.set("binary_sensor.lounge", "off")
            _freeze(eng, when)
            eng._begin_hold("The lights were changed by hand")
        _freeze(eng, when)
        await eng.tick()
        for _ in range(8):
            await asyncio.sleep(0)
        step["calls"] = ha.calls[ncalls:]
        logs = [e["entry"] for e in eng.events[said:] if e.get("type") == "log"]
        step["activity"] = [(e["level"], e["kind"], e["message"], e["detail"]) for e in logs]
        fields = {
            "applied": copy.deepcopy(eng.applied),
            "hold": eng.hold.model_dump(),
            "journal": eng.journal.dump(),
            "saved": store.get(KIND_RUNTIME, "state"),
        }
        for key, value in _json(fields).items():
            step[key] = _change(last.get(key), value)
            last[key] = value
        posted = []
        for eid, state, attrs in _json(getattr(ha, "posted", [])[nposted:]):
            if eid == SKY_ENTITY:
                continue  # an entity of its own that 0.22.0 did not have
            if eid == STATUS_ENTITY and isinstance(attrs, dict) and "version" in attrs:
                attrs["version"] = VERSION
            was = last_post.get(eid)
            posted.append([eid, "same"] if was == [state, attrs] else [eid, state, _change(was[1] if was else None, attrs)])
            last_post[eid] = [state, attrs]
        step["posted"] = posted
        steps.append(_json(step))
        when += timedelta(minutes=15)
    await eng.stop()
    return steps


async def _days(tmp_path: Path) -> dict[str, list[dict]]:
    return {name: await _whole_day(tmp_path, name, late=late, occupied=occupied) for name, (late, occupied) in DAYS.items()}


async def test_a_day_with_no_default_and_no_ends_runs_as_on_0_22(tmp_path):
    days = await _days(tmp_path)
    if os.environ.get("CADENCE_RECORD_AS_BEFORE"):
        print(f"recorded from {cadence.__file__}")
        GOLDEN.write_text(json.dumps(days, sort_keys=True, separators=(",", ":")) + "\n")
        return
    before = json.loads(GOLDEN.read_text())
    assert before.keys() == days.keys()
    for name, steps in days.items():
        assert len(steps) == len(before[name]), name
        for was, now in zip(before[name], steps, strict=True):
            for key in sorted(set(was) | set(now)):
                assert now.get(key) == was.get(key), f"{name} at {was['at']}: {key}"
