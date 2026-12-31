"""The calendars: read from Home Assistant, and what they said of a day, a calendar that cannot be read as it last said."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import NamedTuple

from ...ha.client import HAClient
from ...models import RuleCondition, Settings
from ..place import Place
from ..rules import Events, event_days, rules_read_calendar
from ..schedule import add_days, at
from ..ties import Asks, Tells
from ..today import Moment

DAYS_AHEAD = 28  # the coming days on sensor.cadence_days, from tomorrow
RETRY_UNREAD_S = 60  # a calendar not read, that a condition reads, is asked for again at most this often (per engine)
LAST_KNOWN = "as last known: the calendar could not be read"  # beside a reason that rests on what `CalendarReader.last_read` kept
LAST_KNOWN_HOURS = 48  # what a calendar last said counts for this long after it was read

Calendars = Mapping[str, list[dict] | None] | None  # one day by calendar: its events, or None when not read; None: none was


class LastRead(NamedTuple):
    """What a calendar last said of a day."""

    when: datetime
    events: list[dict]  # []: read, with none


class DayRead(NamedTuple):
    """One day's calendars, as `CalendarReader.day_read` gives them."""

    now: Calendars  # as read in the last 15 minutes
    known: Calendars  # the same, and in place of one not read what it last said, while that counts (`LAST_KNOWN_HOURS`)
    last: Calendars = None  # what each last said, while that counts: only to know what a pick there leaves untold in `now` (`picked`)


class CalendarReader:
    """`refresh` alone waits for Home Assistant in the tick; `day_read` alone gives what was read to whatever judges by it or shows it."""

    def __init__(self, ha: HAClient, ask: Asks, tell: Tells, place: Place, *, choices_read: Callable[[], bool]) -> None:
        self.ha = ha
        self.ask = ask
        self.tell = tell
        self.place = place
        self.choices_read = choices_read  # whether a look or a music choice this storyline judged reads a calendar
        # The calendars as last read, by day (YYYY-MM-DD): (when, {calendar: its events that day, or None when it was not read}).
        # Good for 15 minutes.
        self.calendar_cache: dict[str, tuple[float, dict[str, list[dict] | None]]] = {}
        # What each calendar last said of each day, by date and calendar (no key: never read, or longer ago than
        # `LAST_KNOWN_HOURS`): what counts in place of a calendar that cannot be read. In memory only: nothing of a calendar's
        # events is stored.
        self.last_read: dict[str, dict[str, LastRead]] = {}
        self.asked = False  # a condition that reads a calendar was judged on a day that calendar was not read for
        self.tried_at: datetime | None = None  # when the tick last asked for the calendars (`Asks.now`)
        self.out: set[str] = set()  # the calendars said to be out (a storyline with a calendar condition): say when they are back

    @contextlib.contextmanager
    def without_asking(self) -> Iterator[None]:
        """What is judged inside only reports: it leaves no wish to ask for a calendar again. (Where something fails inside, a wish it
        left stays.)"""
        asked = self.asked
        yield
        self.asked = asked

    async def refresh(self, moment: Moment) -> None:
        """Keep calendar events fresh from yesterday to the last of the coming days, so occupancy works without the
        planner open and calendar rules can decide sensor.cadence_days. One fetch for the lot when any day is stale (at
        once, every time: a day never read or past its 15 minutes, a new date, a failed call). Also, while a condition
        that reads a calendar was judged on a day of the stretch that calendar was not read for, again once a minute on
        this engine's clock (`RETRY_UNREAD_S` after its last call), so "cannot tell" ends within a minute of the calendar
        answering and a calendar gone for good costs a call a minute. A site that judges no such condition is asked for
        exactly as before."""
        day, s, now = moment.day, moment.s, moment.now
        if not s.calendars or not self.ha.connected.is_set():
            return
        days = [add_days(day, n) for n in range(-1, DAYS_AHEAD + 1)]
        cached = [self.cached(d) for d in days]
        if all(c is not None for c in cached):
            if not self.asked or not self.place.known() or not any(self.unread(c, s) for c in cached if c is not None):
                self.asked = False
                return
            last = self.tried_at
            if last is not None and 0 <= (now - last).total_seconds() < RETRY_UNREAD_S:
                return  # asked for under a minute ago: the wish is kept for a later tick
        self.asked = False
        self.tried_at = now
        await self.fetch(days[0], days[-1])

    async def fetch(self, start: date, end: date) -> dict[str, dict[str, list[dict] | None]]:
        """Pull events for [start, end] from every configured HA calendar: for each day, each calendar's events, or None
        for one that was not read (Home Assistant not connected, the call failed, the calendar left out of the answer, or
        its state unavailable or unknown). An event is on every local date it covers (`rules.event_days`). Each day is cached
        as read, and what each calendar that answered said of it kept (`last_read`); nothing is cached nor kept while Home
        Assistant is not connected, nor when the call fails."""
        s = self.ask.settings()
        days: list[str] = []
        d = start
        while d <= end:
            days.append(d.isoformat())
            d = add_days(d, 1)
        if not s.calendars:
            for k in days:
                self.calendar_cache[k] = (self.ask.clock(), {})
            return {k: {} for k in days}
        unread: dict[str, dict[str, list[dict] | None]] = {k: dict.fromkeys(s.calendars) for k in days}
        if not self.ha.connected.is_set():
            return unread
        start_dt = at(start, "00:00", self.place.tz())
        end_dt = at(add_days(end, 1), "00:00", self.place.tz())
        try:
            res = await self.ha.call_service(
                "calendar",
                "get_events",
                target={"entity_id": s.calendars},
                data={"start_date_time": start_dt.isoformat(), "end_date_time": end_dt.isoformat()},
                return_response=True,
            )
        except Exception as exc:  # noqa: BLE001
            if not self._reads_calendars(s):
                self.tell.log("warning", "calendar", f"calendar.get_events failed: {exc}")  # each time, as before
            elif not self.out.issuperset(s.calendars):
                self.out = set(s.calendars)
                self.tell.log("warning", "calendar", f"The calendars could not be read: {exc}")
            return unread
        resp = (res or {}).get("response") or {}
        got = self._by_day(resp, days)
        # Not read: a calendar Home Assistant left out of its answer (it leaves out one that is unavailable or missing),
        # and one whose state is unavailable or unknown, whatever it answered.
        silent = {cal for cal in s.calendars if cal not in resp or self.ha.state(cal) in ("unavailable", "unknown")}
        self._say_out(s, silent)
        out: dict[str, dict[str, list[dict] | None]] = {}
        when = self.ask.now().astimezone(UTC)
        for k, read in got.items():
            per: dict[str, list[dict] | None] = {cal: (None if cal in silent else evs) for cal, evs in read.items()}
            for cal in s.calendars:
                per.setdefault(cal, None)
            out[k] = per
            self.calendar_cache[k] = (self.ask.clock(), per)
            if self.place.known():  # (else the dates may not be the building's yet)
                self.last_read.setdefault(k, {}).update({cal: LastRead(when, evs) for cal, evs in per.items() if evs is not None})
        return out

    def _by_day(self, resp: dict, days: list[str]) -> dict[str, dict[str, list[dict]]]:
        """Home Assistant's answer by day: each calendar in it with its events of that day, on every local date an event covers."""
        got: dict[str, dict[str, list[dict]]] = {k: {} for k in days}
        for cal_id, body in resp.items():
            for read in got.values():
                read[cal_id] = []
            for ev in body.get("events") or []:
                st = ev.get("start") or ""
                en = ev.get("end") or ""
                covers = event_days(st, en, self.place.tz())
                if covers is None:
                    continue
                d, last = covers
                while d <= last:
                    k = d.isoformat()
                    if k in got:
                        got[k][cal_id].append(
                            {
                                "calendar": cal_id,
                                "summary": ev.get("summary"),
                                "start": st,
                                "end": en,
                                "all_day": len(st) == 10,
                                "location": ev.get("location"),
                                "description": ev.get("description"),
                            }
                        )
                    d = add_days(d, 1)
        return got

    def _say_out(self, s: Settings, silent: set[str]) -> None:
        """Once an outage each, in Activity: the calendars that a call which answered left out (`silent`), by a storyline that
        judges a calendar condition, and those that are back. When every one was out, by a call that failed or each said by itself,
        and some are back, that is said as one line; one that is still out then is said only when it is back too."""
        out = self.out.intersection(s.calendars)  # (one no longer set up is not back)
        if out and out == set(s.calendars) and silent < out:
            self.tell.log("info", "calendar", "The calendars are being read again")
        else:
            for cal in sorted(out - silent):
                self.tell.log("info", "calendar", f'The calendar "{cal}" is being read again')
        new = silent - out if self._reads_calendars(s) else set()
        for cal in sorted(new):
            self.tell.log("warning", "calendar", f'The calendar "{cal}" could not be read')
        self.out = (out & silent) | new

    def _reads_calendars(self, s: Settings) -> bool:
        """Whether this storyline judges a calendar condition: in an enabled rule (directly or in a named condition it uses),
        or in a music choice or a look it has judged."""
        return self.choices_read() or rules_read_calendar(s)

    def cached(self, day: date) -> dict[str, list[dict] | None] | None:
        """The day's calendars as last read (each one's events, or None when it was not read), or None when the day was
        not read in the last 15 minutes. (A stamp still to come, the host's clock having been put back since, is not fresh.)"""
        c = self.calendar_cache.get(day.isoformat())
        if c and 0 <= self.ask.clock() - c[0] < 900:
            return c[1]
        return None

    def read_at(self, day: date) -> float | None:
        """When the calendars were last read for `day` (the cache's stamp), or None when they never were."""
        c = self.calendar_cache.get(day.isoformat())
        return c[0] if c else None

    @staticmethod
    def unread(per: Mapping[str, list[dict] | None], s: Settings) -> set[str]:
        """The calendars set up now that were not read for the day (also one set up since it was read)."""
        return {cal for cal in s.calendars if per.get(cal) is None}

    def day_read(self, day: date, s: Settings, now: Calendars = None, *, connected_only: bool = False) -> DayRead:
        """The one reader of a day's calendars: whatever judges by them or shows them takes them from here, the events and the
        calendar picks among them alike. A calendar not read is taken as it last read, for `LAST_KNOWN_HOURS` (`known`). `now`: a
        read just made, in place of the cached one. `connected_only`: while Home Assistant is away no calendar is taken as read,
        nor as it last read, to say how today stands by its rules and conditions: what was read may no longer be so, nothing can
        be sent, and the first connected tick asks for them.
        On purpose the rule preview (`preview_rule`) goes by `now` for events: a day whose calendar cannot be read is shown so."""
        last = self.last_read.get(day.isoformat(), {})
        said = {cal: x.events for cal, x in last.items() if cal in s.calendars and self._still_counts(x.when)}  # (a read of now is in it)
        if connected_only and not self.ha.connected.is_set():
            return DayRead(None, None, said)
        now = self.cached(day) if now is None else now
        return DayRead(now, said if any((now or {}).get(cal) is None for cal in said) else now, said)

    def events(self, read: DayRead, s: Settings, conds: list[RuleCondition], *, known: bool = False) -> Events:
        """What the calendar conditions in `conds` are given of a day (`rules.Events`): of what was read now, or with `known` of
        that and what the calendars not read last said. With no calendar set up, an empty list. None: the day was not read at
        all. Every calendar set up was read: the one list of the day's events, in the order Home Assistant gave them.
        Otherwise, per calendar, its events or None when it was not read; a calendar a condition names that is no longer set up
        reads as no event. All as before. A calendar condition that reads a calendar not read now (one it lists, or any when it
        lists none) asks for the calendars again (`refresh`)."""
        if not s.calendars:
            return []
        reads = [c for c in conds if c.kind == "calendar"]
        unread = self.unread(read.now, s) if read.now is not None else set()
        if unread and any(not c.calendars or unread.intersection(c.calendars) for c in reads):
            self.asked = True
        per = read.known if known else read.now
        if per is None:
            return None
        if not self.unread(per, s):
            return [ev for evs in per.values() if evs for ev in evs]
        out = {cal: evs for cal, evs in per.items() if evs is not None or cal in s.calendars}
        for cal in s.calendars:
            out.setdefault(cal, None)
        for c in reads:
            for cal in c.calendars:
                out.setdefault(cal, [])
        return out

    def _still_counts(self, when: datetime) -> bool:
        """Whether what a calendar said at `when` still counts now. Not when that is still to come: the host's clock has been put
        back since, and how long ago it was cannot be told."""
        return timedelta(0) <= self.ask.now() - when <= timedelta(hours=LAST_KNOWN_HOURS)

    def tidy(self, day: date) -> None:
        """At the end of a tick: the days before yesterday, and what no longer counts, are dropped from `last_read`. Yesterday
        stays: its last chapter runs on past midnight, or starts after it, and its looks and music are judged for that day."""
        first = add_days(day, -1).isoformat()
        counts = {
            iso: {cal: said for cal, said in read.items() if self._still_counts(said.when)} for iso, read in self.last_read.items() if iso >= first
        }
        self.last_read = {iso: read for iso, read in counts.items() if read}
