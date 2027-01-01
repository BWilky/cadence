"""A storyline that always drives does what it did before auto mode was taken out.

`data/as_always_0_30.json` is a record of seven runs, made while Cadence still had auto mode (0.30.0 with the first changes
towards 0.31.0, at e41b959). Three are the whole days below, four are in `test_as_always.py`: two storylines over four days each, a
site with a second storyline beside its first, and a day whose rules change and set more than the template. In every one auto mode
is "always" and nothing else of it is used: no hours of a day's own, no choice of a rule's, no switching off. The tests run them
again and compare them with the record step by step.

The three days run on the starter seed: the seed's own template; a template with a carry-over, a start waiting on a sensor, a
start waiting for the building to be asleep, a chapter hold and looks that follow the sky; and that template run only when the
building is occupied. None has a default or a chapter that ends. Each day ticks every 15 minutes from 00:00 to 03:00 the next
morning, with a sensor start, a manual hold, a look applied by hand with no chapter named, a restart, a change of sky with
motion, a chapter hold and the building falling asleep on the way.

What is written down of each step (`Run.write`): the calls sent, the Activity lines, `applied`, the manual hold, the journal, the
stored runtime record, settings, planned days and template runs, the whole status, and every entity posted to Home Assistant. Of
a second storyline, what it keeps and what is stored of it are written apart (`beside`), its own document among them. A field
that is as the step before left it is not written, and of one that is not, what changed (`_change`). Nothing is dropped: `_whole`
puts each step together again, and whole steps are compared. The record holds everything as it was, auto mode's own fields too.
What the comparison leaves out, and what it reads as one, is `LEFT_OUT` and `READ_AS_ONE` below and nothing else. One thing is
replaced as it is written: the status entity's `version`, by `"<version>"`. It is the installed package's: it says which release
ran, not what it did.

How it was recorded: that code checked out in a worktree outside this repository, this folder's files copied into its
`cadence/backend/tests`, and there `CADENCE_RECORD_AS_BEFORE=1 python -m pytest tests/test_as_before.py tests/test_as_always.py`
with `PYTHONPATH` set to that worktree's `cadence/backend`. It prints the `cadence` package it imported; check it is the
worktree's. Done again it gives the same bytes: a run goes by one clock, which stands still until the run moves it (`Clock`), and
nothing in it is left to chance. The record must not be made again on code without auto mode, whatever fails here: it would then
hold what Cadence does, no longer what it did. The recorder refuses once the setting is gone.

Until then the three days were held to a record of their own, made on 0.22.0 (`as_before_0_22.json`), also with auto mode "always".
The code this record was made on still ran them exactly as that one had them, so what is recorded of them here is what 0.22.0 did,
and the status, what else is stored and the sky's entity besides. The old one had become a duplicate that said less, and was
retired."""

import asyncio
import json
import os
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import cadence
from cadence.engine import engine as engine_module
from cadence.engine.by_hand.hands import HandWatch
from cadence.engine.engine import KIND_PLAN, KIND_SETTINGS, KIND_TEMPLATE, Engine
from cadence.models import Chapter, ChapterHold, ChapterStart, PresenceConfig, Settings, Template, Variant, VariantCondition
from cadence.seed import load_seed
from cadence.store import KIND_RUNTIME, Store
from cadence.storylines import KIND_STORYLINE

from . import conftest
from .conftest import FakeHA, make_engine, press, without_what_came_since
from .test_engine import TZ, _configure

RECORD = Path(__file__).parent / "data" / "as_always_0_30.json"
DAYS = {"seed": (False, False), "late": (True, False), "late_occupied": (True, True)}
VERSION = "<version>"  # the status entity's `version`: which release ran, normalised

# ------------------------------------------------------------------------------------- what is not compared as it was recorded
#
# This is the whole of it, for this record and for the two other tests that hold a site to what was recorded of it with auto mode
# there (`test_carried_day.py`, `test_conditions_reported_as_before.py`). Auto mode goes, and with it what is posted, shown to the
# pages and stored of it. Everything else has to be as it was. What changes while Cadence is switched off is not here: no run
# switches it off, so a `paused`, an event or a mark for it that turned up would be a difference. A place is the way to it through a
# whole step (`_whole`), with `[]` for every entry of a list; where a step has no such place there is nothing to do.

# Left out, whatever is there: the place, and why.
LEFT_OUT = {
    # The seven attributes posted (the first also on the chapter's entity), and the two on each template a card can choose.
    "posted[].attributes.auto_active": "whether Cadence drives: it does unless switched off, and then `paused` is posted",
    "posted[].attributes.auto_reason": "why it drives or does not: one reason is left, the switch",
    "posted[].attributes.auto_override": "on or off for today: the switch takes its place",
    "posted[].attributes.auto_mode": "whether the day went by its hours: there are none",
    "posted[].attributes.auto_source": "the setting goes",
    "posted[].attributes.auto_entity": "the setting goes",
    "posted[].attributes.auto_windows": "the day's hours: there are none",
    "posted[].attributes.templates[].auto_now": "whether Cadence would drive on that template: on any",
    "posted[].attributes.templates[].auto_at": "from when it would: there are no hours to wait for",
    # On the status the pages read, and on each day the Planner is given (no run here asks for those, another test does).
    "status.auto_active": "as posted",
    "status.auto_reason": "as posted",
    "status.auto_override": "as posted",
    "days[].auto_mode": "as posted",
    "days[].auto_windows": "as posted",
    # Stored: in the runtime record, the journal, the settings and the planned days.
    "saved.auto_override": "on or off for today: the switch is stored as `pause`, and only while Cadence is off",
    "saved.auto_override_date": "the day that was for",
    "journal.marks.auto": "whether it drove when the journal last looked: what the event was told from",
    "settings.auto_source": "the setting goes",
    "settings.auto_schedule": "the setting goes",
    "settings.auto_entity": "the setting goes",
    "settings.rules[].auto": "a rule's own choice, which goes: every rule here says `default`",
    "settings.schema_version": "the shape the settings are stored in: the upgrade counts it up, whatever Cadence does",
    "plans[].auto": "a day's own choice, which goes: every day here says `default`",
    "plans[].auto_windows": "a day's own hours, which go: no day here has any",
}
# Read as one: at the place, the first word is the second's old name. Any other word there is compared as it is.
READ_AS_ONE = {
    "posted[].state": ("auto", "running"),  # the status entity's state while Cadence drives (no other entity here says either)
    "journal.events[].type": ("auto", "pause"),  # the journal's event for driving no longer, or again: as kept,
    "status.events[].type": ("auto", "pause"),  # as the pages read it,
    "posted[].attributes.events[].type": ("auto", "pause"),  # and as posted
}


def _holders(step: dict, place: str) -> tuple[list[dict], str]:
    """Each dict of a whole step that has the key a place ends in, and that key."""
    *way, key = place.split(".")
    found: list = [step]
    for part in way:
        name = part.removesuffix("[]")
        found = [d[name] for d in found if d.get(name)]
        if part != name:
            found = [entry for entries in found for entry in entries]
    return [d for d in found if key in d], key


def as_compared(step: dict) -> dict:
    """A whole step with what is left out taken out, and what is read as one under its new name. The step itself is changed: what it
    shares with the next one is then as it should be already, and a second time changes nothing."""
    for place in LEFT_OUT:
        holders, key = _holders(step, place)
        for d in holders:
            del d[key]
    for place, (old, new) in READ_AS_ONE.items():
        holders, key = _holders(step, place)
        for d in holders:
            if d[key] == old:
                d[key] = new
    return step


# ------------------------------------------------------------------------------------- written down, put together, compared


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


def _changed(before, change):
    """`_change` undone: what there was `before`, with the change made to it."""
    if change == "same":
        return before
    if "is" in change:
        return change["is"]
    return {k: v for k, v in {**before, **change["set"]}.items() if k not in change.get("gone", ())}


# What a step holds of a storyline as it stands then, not only what happened in it: written when it changed. `storyline` is the
# document of a second one, without the settings in it: those are its `settings`.
STANDING = ("applied", "hold", "journal", "saved", "settings", "storyline", "plans", "runs", "status")


def _whole(steps: list[dict]) -> Iterator[dict]:
    """Each step in full, from what was written of it and of those before, as it is compared (`as_compared`)."""
    standing: dict[str, Any] = {}
    beside: dict[str, Any] = {}
    posts: dict[str, dict] = {}
    for step in steps:
        for stands, written in ((standing, step), (beside, step.get("beside", {}))):
            stands.update({field: _changed(stands.get(field), written[field]) for field in STANDING if field in written})
        posted = []
        for eid, *post in step.get("posted", []):
            if post != ["same"]:
                state, change = post
                posts[eid] = {"entity": eid, "state": state, "attributes": _changed(posts.get(eid, {}).get("attributes"), change)}
            posted.append(posts[eid])
        whole = as_compared({"calls": [], "activity": [], **step, **standing, "posted": posted})
        yield {**whole, "beside": as_compared({**beside})}


def _differences(was, now, place: str = "") -> Iterator[str]:
    """Where two whole steps differ, down to the entry, with what is there in each."""
    if was == now:
        return
    if isinstance(was, dict) and isinstance(now, dict):
        for key in sorted(was.keys() | now.keys()):
            if key not in was:
                yield f"{place}.{key}: was not there, is {now[key]!r}"
            elif key not in now:
                yield f"{place}.{key}: was {was[key]!r}, is not there"
            else:
                yield from _differences(was[key], now[key], f"{place}.{key}")
    elif isinstance(was, list) and isinstance(now, list) and len(was) == len(now):
        for i, (a, b) in enumerate(zip(was, now, strict=True)):
            yield from _differences(a, b, f"{place}[{i}]")
    else:
        yield f"{place}: was {was!r}, is {now!r}"


def compare(name: str, recorded: list[dict], steps: list[dict]) -> None:
    """Fail at the first step that is not as recorded, but for `LEFT_OUT`, `READ_AS_ONE` and `conftest.CAME_SINCE`, and say what differs in it."""
    assert [step["at"] for step in steps] == [step["at"] for step in recorded]
    for was, now in zip(_whole(recorded), _whole(without_what_came_since(steps)), strict=True):
        found = list(_differences(was, now))
        assert not found, f"{name} at {was['at']}:\n" + "\n".join(found)


def recording() -> bool:
    """Whether the environment asks for a record to be made, not compared with. Refused on code without auto mode."""
    asked = bool(os.environ.get("CADENCE_RECORD_AS_BEFORE"))
    assert not asked or "auto_source" in Settings.model_fields, "auto mode is gone: this would record what Cadence does, not what it did"
    return asked


def held_to_the_record(name: str, steps: list[dict]) -> None:
    """Compare a run with the record of it, step by step. Or make that record, when asked to."""
    if recording():
        runs = json.loads(RECORD.read_text()) if RECORD.exists() else {}
        RECORD.write_text(json.dumps({**runs, name: steps}, sort_keys=True, separators=(",", ":")) + "\n")
        print(f"recorded {name}: {len(steps)} steps, from {cadence.__file__}")
        return
    compare(name, json.loads(RECORD.read_text())[name], steps)


# ------------------------------------------------------------------------------------- a run


class Clock:
    """The one clock of a run. It stands still until the run moves it, and everything goes by it: the engine, the modules that
    read `time`, the stamps of Home Assistant's states, and the event loop, so that a task that sleeps wakes once the run has
    moved past its time and not after so many real seconds."""

    def __init__(self, monkeypatch, when: datetime) -> None:
        self.when = when
        clock = self

        class Now(datetime):
            @classmethod
            def now(cls, tz):
                return clock.when.astimezone(tz)

        for module in (engine_module, conftest):
            monkeypatch.setattr(module, "datetime", Now)
        monkeypatch.setattr(time, "time", self.seconds)
        monkeypatch.setattr(time, "monotonic", self.seconds)
        monkeypatch.setattr(HandWatch.__init__, "__defaults__", (self.seconds,))  # (it took `time.time` when it was defined)

    def seconds(self) -> float:
        return self.when.timestamp()


def _standing(eng: Engine) -> dict:
    """What an engine keeps, what is stored of its storyline, and its status (`STANDING`). Of a second storyline its own document is
    read as it is stored, not through its view, which fills in the site's settings: those are the first one's."""
    own = {"settings": eng.store.get(KIND_SETTINGS, "main")}
    if not eng.primary:
        doc = eng.store.base.get(KIND_STORYLINE, eng.storyline)
        own = {"settings": doc.pop("settings"), "storyline": doc}
    return {
        "applied": eng.look_on.record,
        "hold": eng.hold.record.model_dump(),
        "journal": eng.day_journal.record.dump(),
        "saved": eng.store.get(KIND_RUNTIME, "state"),
        **own,
        "plans": eng.store.list(KIND_PLAN),
        "runs": eng.store.get(KIND_RUNTIME, "template_runs"),
        "status": eng.last_status.model_dump(),
    }


def deaf(eng: Engine) -> None:
    """The engine's process is gone: it hears nothing of Home Assistant any more."""
    while eng._listening:
        eng._listening.pop()()


class Run:
    """An engine taken through its days a step at a time, and what each step did, written down."""

    beside: Engine | None = None  # the second storyline's engine, in a run of a site that has one

    def __init__(self, clock: Clock, eng: Engine, tmp_path: Path) -> None:
        self.clock, self.eng, self.ha, self.store, self.tmp_path = clock, eng, eng.ha, eng.store, tmp_path
        self.steps: list[dict] = []
        self._stood: dict[str, dict] = {"": {}, "beside": {}}  # what stood after the step before, of the storyline and of the second
        self._posts: dict[str, list] = {}  # likewise, what each entity was last posted as
        self._calls, self._posted, self._said = len(self.ha.calls), len(self._all_posted()), len(eng.events)

    def _all_posted(self) -> list[tuple]:
        return getattr(self.ha, "posted", [])

    def move(self, when: datetime) -> None:
        """The next step's time. The light sensor goes on reporting, as a real one does: its reading never gets old."""
        self.clock.when = when
        self.ha.states["sensor.lux"]["last_updated"] = when.isoformat()

    async def restart(self) -> None:
        """Stop, and start on what is stored. What the old engine says on its way out is this step's too."""
        old = self.eng
        await old.stop()
        deaf(old)
        self.eng = make_engine(self.store, self.ha, self.tmp_path)
        self.eng.events[:0] = old.events[self._said :]
        self._said = 0

    async def one_pass(self) -> None:
        await self.eng.tick()

    async def tick(self) -> None:
        await self.one_pass()
        for _ in range(20):
            await asyncio.sleep(0)  # (the posts go out in a task of their own)

    def sent(self) -> list[tuple]:
        """The calls of this step so far."""
        return self.ha.calls[self._calls :]

    def _changes(self, eng: Engine, whose: str = "") -> dict:
        """What stands otherwise in an engine's storyline than after the step before."""
        stood, now = self._stood[whose], _json(_standing(eng))
        self._stood[whose] = now
        changes = {field: _change(stood.get(field, ...), value) for field, value in now.items()}  # (`...`: no step yet)
        return {field: change for field, change in changes.items() if change != "same"}

    def write(self, **more) -> None:
        """Close the step: everything since the last one was closed, and `more`, what the run itself was answered."""
        step: dict = {"at": self.clock.when.isoformat(), **more}
        lines = [e["entry"] for e in self.eng.events[self._said :] if e.get("type") == "log"]
        # (a line of a second storyline's says whose it is)
        said = [(e["level"], e["kind"], e["message"], e["detail"], *([e["storyline"]] if "storyline" in e else [])) for e in lines]
        for field, happened in (("calls", self.sent()), ("activity", said)):
            if happened:
                step[field] = happened
        step.update(self._changes(self.eng))
        if self.beside is not None and (changes := self._changes(self.beside, "beside")):
            step["beside"] = changes
        posted = []
        for eid, state, attrs in _json(self._all_posted()[self._posted :]):
            if "version" in attrs:  # (a status entity)
                attrs["version"] = VERSION
            was = self._posts.get(eid)
            posted.append([eid, "same"] if was == [state, attrs] else [eid, state, _change(was[1] if was else None, attrs)])
            self._posts[eid] = [state, attrs]
        if posted:
            step["posted"] = posted
        self.steps.append(_json(step))
        self._calls, self._posted, self._said = len(self.ha.calls), len(self._all_posted()), len(self.eng.events)


# ------------------------------------------------------------------------------------- the three days


def at(h: int, m: int = 0, day: int = 22) -> datetime:
    return datetime(2026, 9, day, h, m, tzinfo=TZ)


def clock(hhmm: str) -> ChapterStart:
    return ChapterStart(kind="clock", time=hhmm)


def _ch(cid: str, start: ChapterStart, scene: str = "day_sunny", **fields) -> Chapter:
    variants = fields.pop("variants", None) or [Variant(key="on", label="On", scene_ids=[scene])]
    return Chapter(id=cid, name=cid.capitalize(), start=start, variants=variants, **fields)


def _fresh(tmp_path: Path, name: str) -> Engine:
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
    return eng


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


async def _whole_day(monkeypatch, tmp_path: Path, name: str, *, late: bool, occupied: bool) -> list[dict]:
    when = at(0, 0)
    run = Run(Clock(monkeypatch, when), _fresh(tmp_path, name), tmp_path)
    ha = run.ha
    if late:
        _late_day(run.eng, occupied)
    while when <= at(3, 0, day=23):
        run.move(when)
        hhmm = when.strftime("%d %H:%M")
        answer = {}
        if hhmm == "22 08:30":
            ha.set("binary_sensor.occ", "on")
        elif hhmm == "22 09:30":
            run.eng.hold.begin("The lights were changed by hand")
        elif hhmm == "22 11:00":
            answer["apply_again"] = await press(run.eng, None, None)
        elif hhmm == "22 12:00":
            await run.restart()
        elif hhmm == "22 14:00":
            ha.set("sensor.lux", "100", device_class="illuminance")
            await ha.fire("binary_sensor.motion", "on")
        elif hhmm == "22 20:00":
            ha.set("binary_sensor.lounge", "on")
        elif hhmm == "22 22:00":
            ha.set("binary_sensor.asleep", "on")
        elif hhmm == "22 23:30":
            ha.set("binary_sensor.lounge", "off")
            run.eng.hold.begin("The lights were changed by hand")
        await run.tick()
        run.write(**answer)
        when += timedelta(minutes=15)
    await run.eng.stop()
    return run.steps


async def test_a_day_with_no_default_and_no_ends_runs_as_on_0_22(monkeypatch, tmp_path):
    for name, (late, occupied) in DAYS.items():
        held_to_the_record(name, await _whole_day(monkeypatch, tmp_path, name, late=late, occupied=occupied))
