"""A chapter's own end: when it can come, whether it has, and the fade-out to the default beneath before it."""

from __future__ import annotations

import contextlib
from datetime import date, datetime, timedelta

from ...models import Chapter, ResolvedChapter, Settings
from ..applied import is_record_of
from ..day.rows import DayRows
from ..place import Place
from ..quiet import quiet_for, quiet_step
from ..schedule import add_days, at
from ..sensors import Sensors
from ..ties import Asks, Tells
from ..today import Moment, Today
from .found import Night
from .remembered import Remembered


class Ends:
    def __init__(self, ask: Asks, tell: Tells, place: Place, sensors: Sensors, rows: DayRows, remembered: Remembered) -> None:
        self.ask = ask
        self.tell = tell
        self.place = place
        self.sensors = sensors
        self.rows = rows
        self.remembered = remembered
        # What the running chapter's end "when the building is quiet" asks of this tick, beside ending it (`arm`): "close"
        # (begin the fade-out) or "reopen" (someone is here: bring the look back), and its sensor in words. The tick's apply
        # chain takes it, when something can be sent. Nothing is remembered by the asking: the fade-out's own memory is the
        # `closing` mark of the `applied` record (`Engine.apply`).
        self.quiet_act: tuple[str, str] | None = None

    def arm(
        self,
        t: Today,
        src: date,
        r: ResolvedChapter,
        ch: Chapter,
        night: Night | None,
        *,
        ask: bool = False,
    ) -> bool:
        """The running chapter's waiting end: from its `earliest` (from the chapter's start when it has none) it comes when
        its condition holds, or at its hard end (`end_latest`). `src` is the chapter's own day (yesterday's, for the
        chapter carried past midnight), and the end is remembered under that day's key, so a restart does not bring the
        chapter back. Asleep: the asleep sensor is on; sensor: it reads `to_state` (groups included); motion: the
        chapter's motion has gone quiet. A sensor that cannot be read ends nothing. Returns True when the end came.

        Quiet: the building has been quiet for the end's minutes, and the lights have then faded to the default beneath
        (`quiet_step` says what comes now; with no default, or slow fades off, there is nothing to fade to and it ends at once).
        That the fade-out is to begin, or the look to come back, is only handed to the tick (`quiet_act`), which sends when it
        can: until it has, the answer is the same on the next tick. The end is at the fade's own end. `night` is what the night's
        step found, for which default is beneath.

        `ask`: only answer whether the end would come now, by the same rules: nothing is remembered in `ended` or of the
        motion seen, changed on the row, handed on, saved or logged (a start by light asks before it starts, so as not to
        start a chapter that ends at once)."""
        end, s, now = ch.end, t.s, t.now
        if end is None or r.start is None:
            return False
        earliest = self.earliest(t.moment, r, src)
        latest = datetime.fromisoformat(r.end_latest) if r.end_latest else None
        late = latest is not None and now >= latest
        if end.kind == "quiet":
            seen, closing = self.sensors.seen(end.entity_id, s), self.closing(src, r.chapter_id)
            fade = self.fade_out_to(self.default_beneath(t, night)[0], s)
            act = quiet_step(now, earliest=earliest, latest=latest, quiet=quiet_for(end), fade=fade, on=seen.on, since=seen.since, closing=closing)
            if act in ("close", "reopen") and not ask:
                self.quiet_act = (act, self.sensors.seen_by(end.entity_id, s))
            if act != "end":
                return False
            came = closing[1] if closing is not None else latest if late else now
            how = "ended at its latest time" if late and closing is None else "ended: the building stayed quiet"
        else:
            if now < earliest:
                return False
            if end.kind == "asleep":
                cond = bool(t.asleep)
            elif end.kind == "motion":
                cond = self.sensors.motion(s, ch, ask=ask)[0] is False
            elif end.kind == "sensor":
                st = self.sensors.state(end.entity_id, s)
                cond = st is not None and st == end.to_state
            else:
                return False
            if not cond and not late:
                return False
            came = now if cond else latest
            what = end.kind if end.kind != "sensor" else f"{self.sensors.label(end.entity_id, s)} → {end.to_state}"
            how = f"ended by {what}" + ("" if cond else " (hard end reached)")
        if ask:
            return True
        came = max(came, datetime.fromisoformat(r.start))  # (a hard end passed before the chapter began: it ends as it begins)
        self.remembered.ended[self.rows.key(src, r.chapter_id)] = came.isoformat()
        r.end, r.end_pending = came.isoformat(), False
        self.tell.log("info", "chapter", f"'{r.name}' {how}")
        self.remembered.prune(t.day)
        self.tell.save()
        return True

    def closing(self, src: date, chapter_id: str) -> tuple[datetime, datetime] | None:
        """The fade-out under way of `src`'s chapter `chapter_id`, as (since, until): its look is the one `applied` says is on,
        and the lights are fading to the default beneath. None when it is not fading out."""
        if is_record_of(self.ask.applied(), src, chapter_id):
            with contextlib.suppress(KeyError, TypeError, ValueError):  # (no mark, or one that cannot be read)
                mark = self.ask.applied()["closing"]
                return datetime.fromisoformat(mark["since"]), datetime.fromisoformat(mark["until"])
        return None

    def end_first(self, moment: Moment, current: ResolvedChapter, src: date, nxt: ResolvedChapter | None) -> dict | None:
        """When a manual hold begun now ends, for a running chapter with an end: {"until": whichever comes first, its fixed
        end or the next chapter's start}; {"until": None} ("until the chapter ends") for a waiting end that can come first.
        A next chapter armed and waiting for its condition counts from its hard start (`latest`), as the sky's quiet time
        does: it has started by then at the latest; unless the running chapter has a chapter hold of its own, which can
        keep it back past that, so its hard start bounds nothing and the end is named. A next start already past otherwise
        (a chapter kept waiting by a hold) is not known, so it is never named. `by` is a waiting end's hard latest, when it
        has one: once that has passed, the end has come. None when the end has passed (the chapter is not running)."""
        now = moment.now
        nxt_at: str | None = None
        if nxt is not None:
            armed = nxt.start is None and now >= datetime.fromisoformat(nxt.nominal)
            nxt_at = nxt.latest if armed and current.hold is None else nxt.start or nxt.nominal
        if nxt_at is not None and datetime.fromisoformat(nxt_at) <= now:
            nxt_at = None
        if current.end is not None:
            end = datetime.fromisoformat(current.end)
            if end <= now:
                return None
            return {"until": nxt_at if nxt_at is not None and datetime.fromisoformat(nxt_at) < end else current.end}
        if nxt_at is not None and not self.comes_first(moment, current, src, nxt):
            return {"until": nxt_at}
        return {"until": None, **({"by": current.end_latest} if current.end_latest else {})}

    def comes_first(self, moment: Moment, current: ResolvedChapter, src: date, nxt: ResolvedChapter | None) -> bool:
        """Whether the running chapter's end can come before the next chapter starts. A fixed end: it is before the next
        start. A waiting end: its earliest moment (`earliest`) is."""
        if nxt is None:
            return True
        next_at = datetime.fromisoformat(nxt.start or nxt.nominal)
        if current.end is not None:
            return datetime.fromisoformat(current.end) < next_at
        return self.earliest(moment, current, src) < next_at

    def earliest(self, moment: Moment, current: ResolvedChapter, src: date) -> datetime:
        """The first moment the running chapter's waiting end can come: its `earliest`, as the schedule reads it (at or
        before the chapter's start, the next morning), else the chapter's start."""
        # (now, for a start still to come: a start by light asks about a row, `arm(ask=True)`, as if it started now)
        first = min(datetime.fromisoformat(current.start), moment.now) if current.start else moment.now
        ch = next((c for c in self.rows.chapters_for(src, moment.s, live=True) if c.id == current.chapter_id), None)
        if ch is not None and ch.end is not None and ch.end.earliest:
            earliest = at(self._base(src, current), ch.end.earliest, self.place.tz())
            if earliest <= datetime.fromisoformat(current.nominal):
                earliest += timedelta(days=1)
            first = max(first, earliest)
        return first

    @staticmethod
    def _base(src: date, r: ResolvedChapter) -> date:
        """The date a waiting end's `earliest` is read on, as the schedule reads it: the chapter's own day, or for a row
        marked after midnight the date its start falls on (the day after its own); at or before the start, the day after."""
        return datetime.fromisoformat(r.nominal).date() if r.tail else src

    @staticmethod
    def default_beneath(t: Today, night: Night | None) -> tuple[Chapter | None, date]:
        """The default that takes over if the running chapter ends now (None: nothing is beneath), and the day it is of: the
        night's own while a row of that night is still to come (`Night.owns`), else today."""
        if night is None or not night.owns:
            return t.dflt, t.day
        return t.ydflt, add_days(t.day, -1)

    @staticmethod
    def fade_out_to(beneath: Chapter | None, s: Settings) -> timedelta:
        """How long a fade-out to the default beneath takes: that default's own fade. Zero with none, or with slow fades off."""
        return timedelta(minutes=beneath.fade_minutes if beneath is not None and s.lutron_fade else 0)
