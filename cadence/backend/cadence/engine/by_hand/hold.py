"""The manual hold: begun, named and released. While it is on, the lights are someone's and Cadence leaves them."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, tzinfo

from ...models import EngineStatus, ManualHold, hand_mode
from ..ties import Asks, Tells
from ..today import Moment


class Hold:
    def __init__(
        self,
        stored: dict | None,
        dry: str | None,
        ask: Asks,
        tell: Tells,
        *,
        status: Callable[[], EngineStatus | None],
        tz: Callable[[], tzinfo],
        own_dry_run: Callable[[], bool],
        let_go: Callable[[], None],
        rename_event: Callable[[str, str], None],
    ) -> None:
        self.ask = ask
        self.tell = tell
        self.status = status  # as the last tick left it: when the next chapter starts
        self.tz = tz
        self.own_dry_run = own_dry_run  # whether this storyline is in the dry run of its own
        self.let_go = let_go  # Cadence lets go of the lights: what it has under way stops
        self.rename_event = rename_event  # the day journal's event of the hold: (the reason it has, its new one)
        # As it is stored. Its reason is changed in place, so the last status, which holds the same object, shows it at once.
        self.record = ManualHold(**stored) if stored else ManualHold()
        # The `since` of the last hold begun in this storyline's own dry run, which ends with it (`Engine.end_dry_run`). Kept in
        # the runtime record while that hold is on; never for the first storyline, which has no dry run of its own.
        self.dry = dry
        self.begun = 0  # counts holds begun, so a wait knows that one began meanwhile, even one that has ended
        # When a hold begun now ends, while the running chapter can end before the next one starts: {"until": ISO, or None for
        # "when the chapter ends"}; None when it has no end (the hold lasts until the next chapter, as ever). Written by the
        # engine as it finds what runs, on a tick or at a press. Not saved.
        self.chapter_end: dict | None = None
        self.to_end: str | None = None  # the `since` of a hold announced "until the chapter ends". Not saved.

    def stored(self) -> dict:
        return self.record.model_dump()

    def stored_dry(self) -> str | None:
        """The `since` of the hold in force, when it began in this storyline's own dry run."""
        return self.dry if self.in_dry_run() else None

    def shown(self, moment: Moment) -> ManualHold:
        """Its part of the status: the record itself, never a copy, so that a reason given later shows at once."""
        return self.record

    @property
    def active(self) -> bool:
        return self.record.active

    @property
    def since(self) -> str | None:
        return self.record.since

    @property
    def until(self) -> str | None:
        return self.record.until

    @property
    def reason(self) -> str:
        return self.record.reason

    @property
    def timed(self) -> bool:
        return self.record.timed

    def begin(self, reason: str, *, by_hand: bool = True, said: bool = True) -> None:
        """Start a manual hold. One begun by a change by hand, on a chapter that holds for a set time, ends after the
        chapter's `hold_minutes` (`timed`); any other ends at the next chapter, or at the running chapter's end when that
        comes first (`until` is then the fixed end, or None while a waiting end can come first: "until the chapter ends").
        `said` False leaves the Activity line to whoever begins it (a change by hand is said once it is judged); the day
        journal's event is written now either way. The reason never says how long the hold lasts: the pages add its end."""
        if self.record.active:
            return
        self.begun += 1
        now = self.ask.now()
        ch = self.ask.chapter()
        timed = by_hand and hand_mode(ch) == "hold_for"
        to_end = False  # announced "until the chapter ends"
        if timed and ch is not None:
            until = (now + timedelta(minutes=ch.hold_minutes)).isoformat()
        else:
            nxt = self.status().next_chapter if self.status() else None
            until = nxt.get("at") if nxt else None
            ahead = self.chapter_end  # (only while the running chapter has an end)
            if ahead is not None:
                # As `timetable.what_runs` last found it: an end that has passed since (a change by hand just after it, before the next
                # tick) is not named. The hold is then announced as for a chapter with no end, past starts not named either.
                last = ahead["until"] or ahead.get("by")
                if last is None or datetime.fromisoformat(last) > now:
                    until, to_end = ahead["until"], ahead["until"] is None
                elif until is not None and datetime.fromisoformat(until) <= now:
                    until = None
        self.record = ManualHold(active=True, since=now.isoformat(), until=until, reason=reason, timed=timed)
        self.to_end = self.record.since if to_end else None
        self.dry = self.record.since if self.own_dry_run() else None
        self.let_go()
        self.tell.save()
        if said:
            self.tell.log("warning", "override", f"{reason[:1].upper()}{reason[1:]}: {self.words()}")
        self.tell.event("hold", reason=reason, until=datetime.fromisoformat(until).isoformat(timespec="seconds") if until else None)
        self.tell.wake()

    def set_reason(self, reason: str) -> None:
        """Give the hold in force its reason once the change that began it is known; the day journal's `hold` event
        for it carries the same words."""
        if not self.record.active or self.record.reason == reason:
            return
        before, self.record.reason = self.record.reason, reason
        self.tell.save()
        self.rename_event(before, reason)
        self.tell.wake()

    def release(self, reason: str = "released", why: str = "other") -> None:
        """End a manual hold. `why` is the day journal's code for what ended it (see the hold_released event)."""
        if self.record.active:
            self.tell.log("info", "override", f"Manual hold {reason}")
            self.tell.event("hold_released", why=why)
        self.record = ManualHold()
        self.tell.save()
        self.tell.wake()

    def in_dry_run(self) -> bool:
        """Whether a manual hold is in force that began in this storyline's own dry run."""
        return self.record.active and self.dry is not None and self.dry == self.record.since

    def words(self) -> str:
        """ "holding until HH:MM", or "holding until the next chapter" when the hold's end is not known ("holding until the
        chapter ends" for one begun while a waiting end could come first)."""
        until = self.record.until
        if until:
            try:
                end = datetime.fromisoformat(until)
                return f"holding until {(end.astimezone(self.tz()) if end.tzinfo else end).strftime('%H:%M')}"
            except ValueError:
                pass
        if self.to_end is not None and self.to_end == self.record.since:
            return "holding until the chapter ends"
        return "holding until the next chapter"
