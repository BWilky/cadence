"""The day's events: recorded as they happen, a chapter, a template or the switch noticed as it changes, and each stamped as the tick
that saw it ends. What they are kept in is `journal.py`."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

from ...models import AwayRuntime, PresenceRuntime, ResolvedChapter, Template
from ...store import KIND_RUNTIME
from ...storylines import StorylineStore
from ..journal import REPEAT_SECONDS, Journal
from ..sky import SkyReading
from ..ties import Asks, Tells
from ..today import Today

if TYPE_CHECKING:
    from ..timetable.found import Running

log = logging.getLogger(__name__)


def minutes(m: float | None) -> float | int | None:
    """Minutes for the day journal: a whole number as an int (15, not 15.0), a fraction as it is."""
    return int(m) if m is not None and float(m).is_integer() else m


def _same_chapter(seen: Any, running: list | None) -> bool:
    """Whether the journal's chapter mark `seen` is the `running` one ([source day, id, name, colour]). A mark
    stored before the name and colour were part of it ("day|id") is compared on day and id alone, so the
    upgrade itself is not a chapter change."""
    if isinstance(seen, str) and running is not None:
        return seen == f"{running[0]}|{running[1]}"
    return seen == running


def band(
    current: ResolvedChapter | None,
    *,
    away: AwayRuntime | None,
    paused: bool,
    presence: PresenceRuntime | None,
    fading_out: bool,
    held: bool,
) -> str:
    """The state the building is in from now on, as the day journal stamps it."""
    if away:
        if away.state == "visit":
            return "hold" if held else "lit"
        return "fading" if away.state == "returning" else "away"
    if paused or current is None:
        return "off"
    if presence and presence.state == "empty":
        return "empty"
    if presence and presence.state == "fading_off":
        return "fading"
    if fading_out:
        return "fading"
    return "hold" if held else "lit"


class DayJournal:
    def __init__(self, store: StorylineStore, ask: Asks, tell: Tells, *, primary: bool, sky_down: bool) -> None:
        self.store = store
        self.ask = ask
        self.tell = tell
        self.primary = primary  # says the lines about the whole site
        # Today's events for the activity timeline, and what the engine last saw.
        self.record = Journal.load(store.get(KIND_RUNTIME, "journal"))
        self.saved = self.record.dump()
        # Nothing is recorded until Home Assistant has connected. On a first start the clock reads UTC until then (no
        # `place` is saved yet), and a tick would roll the journal to the wrong day and mark the wrong chapter.
        self.live = False
        self.failed: str | None = None  # why the journal last failed, logged once
        self.failed_now = False  # it failed during the tick under way
        self.first = True  # the next tick that records is the first since start-up
        self.sensor_back: dict[str, datetime] = {}  # sensor -> when it came back, while the journal still has it down
        # The light sensor was offline at the last reading, as Activity last said. What was said before a restart is not said again, and
        # there is no false "back".
        self.sky_down = sky_down

    def save(self) -> None:
        raw = self.record.dump()
        if raw != self.saved:
            self.store.put(KIND_RUNTIME, "journal", raw)
            self.saved = raw

    def broke(self, exc: Exception) -> None:
        """The journal failed: log it once, with the traceback, and let the building carry on. Call from an except."""
        self.failed_now = True
        why = f"{type(exc).__name__}: {exc}"
        if self.failed != why:
            self.failed = why
            log.warning("the day journal failed; the lights carry on without it", exc_info=True)

    def event(self, type: str, **fields) -> None:
        """Record an event in today's journal. The next tick stamps it with the band it leaves the building in.
        Nothing is recorded before Home Assistant has connected, and a journal that fails never stops the caller."""
        if not self.live:
            return
        try:
            now = self.ask.now()
            self.record.roll(now.date().isoformat())
            self.record.add(now, type, **fields)
            self.save()
        except Exception as exc:  # noqa: BLE001 — the journal is a record; it must never stop the lights
            self.broke(exc)

    def sensor_trouble(self, which: str, down: bool, now: datetime) -> None:
        """Journal a sensor's trouble from its first drop until it has been steady again for a minute, so a
        flapping sensor is one `down` and one `back`. `marks["sensor_<which>"]` is set while the journal has it down."""
        if not self.live:
            return
        key, marks = f"sensor_{which}", self.record.marks
        if down:
            self.sensor_back.pop(which, None)
            if not marks.get(key):
                marks[key] = True
                self.event("sensor", which=which, down=True)
            return
        if not marks.get(key):
            return
        since = self.sensor_back.setdefault(which, now)
        if (now - since).total_seconds() >= REPEAT_SECONDS:
            del self.sensor_back[which]
            del marks[key]
            self.event("sensor", which=which, down=False)

    def sky_sensor(self, reading: SkyReading, now: datetime) -> None:
        """Say once each way when the light sensor goes offline and comes back, and journal it as the other sensors are.
        Offline means the sun is being followed: a dropout still inside the wait (`waiting`) says nothing, so one that
        ends before the wait is over writes no line either way."""
        if reading.sensor == "waiting":
            return  # neither down nor back: the mark and the journal stay as they are
        down = reading.sensor == "offline"
        if down != self.sky_down:
            self.sky_down = down
            if self.primary and down:  # one light sensor for the whole site: only the primary engine says it
                self.tell.log("warning", "sky", "light sensor offline, following the sun")
            elif self.primary and reading.sensor == "live":
                self.tell.log("info", "sky", "light sensor back")
        self.sensor_trouble("sky", down, now)

    def detect(self, t: Today, run: Running | None, tmpl: Template | None, *, away: bool, paused: bool, started_by: dict[str, str]) -> None:
        """Record chapter, template and switch changes against what the journal last saw. The marks are stored,
        so a restart compares with what was seen before it, and a chapter that started while Cadence was stopped
        is recorded then. Only a journal that has never taken note (a new one, or the first run of this version)
        records nothing the first time. A new day's own template is not a change, nor is Away swapping templates.
        The new day is told from `marks["day"]`, not from the roll: an event recorded between midnight and the
        day's first tick has already rolled the journal."""
        if not self.live:
            return
        try:
            m, today = self.record.marks, t.day.isoformat()
            self.record.roll(today)
            new_day = m.get("day") != today
            # The running chapter as a heading shows it: a swap to a copy with the same ids, or a rename, is a change.
            row = run.row if run is not None else None
            chapter = [run.day.isoformat(), row.chapter_id, row.name, row.color] if run is not None else None
            template = tmpl.id if tmpl else None
            if m.get("day"):
                if row is not None and not _same_chapter(m.get("chapter"), chapter):
                    self.event("chapter", id=row.chapter_id, name=row.name, color=row.color, by=started_by.get(row.chapter_id))
                if tmpl and template != m.get("template") and not (away or m.get("away") or new_day):
                    self.event("template", name=tmpl.name)
                if paused != bool(m.get("paused")):
                    self.event("pause", off=paused)
            m.update(day=today, chapter=chapter, template=template, away=away)
            if paused:
                m["paused"] = True  # (a mark only while it is)
            else:
                m.pop("paused", None)
        except Exception as exc:  # noqa: BLE001 — the journal is a record; it must never stop the lights
            self.broke(exc)

    def close(self, now: datetime, band: str) -> tuple[list[dict], int]:
        """The end of a tick: the events not stamped yet get the `band` it leaves the building in. Answers the day's events for the
        status, and how many older ones the cap removed.
        The day starts with an event, and so does every start-up (once Home Assistant has connected). Before
        then the journal is left as it was stored, and the status shows it as it is."""
        events: list[dict] = []
        dropped = 0
        try:
            if self.live:
                self.record.settle(now, band, force=self.first or not self.record.events)
                self.first = False
                self.save()
        except Exception as exc:  # noqa: BLE001 — the journal is a record; it must never stop the lights
            self.broke(exc)
        try:
            events, dropped = self.record.published(), self.record.dropped
        except Exception as exc:  # noqa: BLE001
            self.broke(exc)
        if not self.failed_now:
            self.failed = None  # working again: a new failure is logged
        return events, dropped

    def rename_hold(self, before: str | None, reason: str) -> None:
        """The day journal's `hold` event of the hold in force, begun with the reason `before`, says `reason` from now on."""
        try:
            event = next((e for e in reversed(self.record.events) if e.get("type") == "hold"), None)
            if event is not None and event.get("reason") == before:
                event["reason"] = reason
                self.save()
        except Exception as exc:  # noqa: BLE001 — the journal is a record; it must never stop the lights
            self.broke(exc)

    def say_template(self, after: Template | None, when: str) -> None:
        """A template change, recorded in the day journal with how it comes in; the mark keeps the tick from recording it again."""
        if after and self.live:
            self.event("template", name=after.name, when=when)
            self.record.marks["template"] = after.id
