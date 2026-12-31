"""Cadence's one switch: used, judged and said in words. How long "off" lasts is `pause.py`'s."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import date, datetime
from typing import Any, Literal

from pydantic import ValidationError

from ...models import ResolvedChapter, Settings
from ..day.decision import DayDecision
from ..day.rows import DayRows
from ..pause import SWITCH_MODES, SWITCHED_OFF, Paused, ends_at, fixed_changes
from ..place import Place
from ..schedule import add_days
from ..sending.look_on import LookOn
from ..ties import Asks, Tells
from ..today import Moment


class Switch:
    def __init__(
        self,
        stored: Any,
        ask: Asks,
        tell: Tells,
        place: Place,
        *,
        lock: asyncio.Lock,
        rows: DayRows,
        decision: DayDecision,
        look_on: LookOn,
        storyline_name: Callable[[], str],
        others: Callable[[], Iterable[Any]],
        stop_fades: Callable[[], None],
        drop_waiting_music: Callable[[], None],
        put_look_back: Callable[[Literal["look", "chapter"]], None],
    ) -> None:
        self.ask = ask
        self.tell = tell
        self.place = place
        self._lock = lock  # the tick's
        self.rows = rows
        self.decision = decision
        self.look_on = look_on
        self.storyline_name = storyline_name
        self.others = others  # the site's other engines that run
        self.stop_fades = stop_fades  # Cadence lets go of the lights: what it has under way stops
        self.drop_waiting_music = drop_waiting_music
        self.put_look_back = put_look_back  # the next tick puts the look back at once ("chapter": also that of one started since)
        # Whether Cadence is switched off, and until when: the one answer, which everything that asks reads. None: it is on. Judged once a
        # tick, before any step asks (`judge`), and as the switch is used (`off`, `on`), which waits for a tick under way.
        self.paused: Paused | None = Paused.read(stored)

    def stored(self) -> dict | None:
        """As the runtime record keeps it. None: Cadence is on."""
        return self.paused.stored() if self.paused is not None else None

    def shown(self, moment: Moment) -> dict | None:
        return self.paused.shown() if self.paused is not None else None

    def stops(self) -> str | None:
        return SWITCHED_OFF if self.paused is not None else None

    async def use(self, mode: Any, who: str | None = None) -> tuple[bool, str]:
        """Cadence's one switch, as the command `switch` and the app use it: `mode` (`SWITCH_MODES`) names how Cadence is then to be,
        and the answer says how it is. `who` is a person's Home Assistant account. (A script's `on` and `off` written without quotes
        reach here as true and false, and are taken as on and off.)"""
        given = ("on" if mode else "off") if isinstance(mode, bool) else str(mode or "").strip().lower()
        if given not in SWITCH_MODES:
            message = f"mode must be on, off or off_today, not {mode!r}"
            self.tell.log("warning", "command", f"Cadence was not switched: {message}", {"mode": mode, "user_id": who})
            return False, message
        if given == "on":
            await self.on(who)
        else:
            await self.off(today=given == "off_today", who=who)
        return True, self.words()

    def words(self) -> str:
        """How the switch stands, as whoever asks is told: "Cadence is off until 06:46", and "Cadence is off for Exterior until 06:46" on
        a site with more than one storyline that runs, where each has a switch of its own. It is never the storyline that is off: its
        lights stay as they are. (Activity names none: its lines are kept and shown for each storyline.)"""
        whose = f" for {self.storyline_name()}" if list(self.others()) else ""
        if self.paused is None:
            return f"Cadence is on{whose}"
        return f"Cadence is off{whose}{self.paused.till}"

    async def off(self, today: bool = False, who: str | None = None) -> None:
        """Cadence is off from now, until somebody switches it on, or with `today` for the rest of today. It then sends nothing that
        nobody asks for; what it has under way stops, as under a manual hold, and the clock goes on. Off already, in the other way:
        only that changes.

        It waits for a tick under way (the lock), so that a tick has one answer from beginning to end, and what that tick has only
        just begun is stopped with the rest."""
        async with self._lock:
            was = self.paused
            if was is not None and was.today == today:
                return
            off = Paused(since=self.ask.now(), today=today)  # (the rest of today counts from now, however long it has been off)
            self.paused = replace(off, until=self._until(off, self.ask.settings()))
            if was is None:
                self.stop_fades()
                self.drop_waiting_music()
                if self.look_on.record:
                    self.look_on.record.pop("closing", None)  # a fade-out to the default beneath stops too: the chapter runs on
            self._switched(who)

    async def on(self, who: str | None = None) -> None:
        """Cadence is on again, and the look that is right now goes out at once on the next tick connected to Home Assistant, by the
        path a person's Resume takes, with its limits. It waits for a tick under way, as `off` does."""
        async with self._lock:
            if self.paused is not None:
                self.paused = None
                self.put_look_back("chapter")
                self._switched(who)

    def _switched(self, who: str | None) -> None:
        self.tell.save()
        self.tell.log("info", "switch", f"Cadence switched {self.paused.off if self.paused is not None else 'on'}", {"user_id": who})
        self.tell.wake()

    def judge(self, moment: Moment, rows: list[ResolvedChapter]) -> None:
        """Judge whether Cadence is still switched off at this moment (`paused`), once a tick, before any step of it asks: "for the
        rest of today" is over once its time has come, and says so. That time is worked out anew each time, since tomorrow's template
        can still change. `rows` are today's own."""
        if self.paused is None:
            return
        until = self._until(self.paused, moment.s, {moment.day: rows})
        if until is None or moment.now < until:
            self.paused = replace(self.paused, until=until)
            return
        self.paused = None
        self.put_look_back("look")
        self.tell.save()
        self.tell.log("info", "switch", "Cadence is back on")

    def _until(self, off: Paused, s: Settings, known: dict[date, list[ResolvedChapter]] | None = None) -> datetime | None:
        """When Cadence, switched off so, comes back on by itself. None: it does not. By the days' own chapters, never the Away
        template's; `known` are the rows of a day worked out already (`rows.resolve`, not `live`)."""
        if not off.today:
            return None
        day = off.since.astimezone(self.place.tz()).date()
        days = (add_days(day, -1), day, add_days(day, 1))
        before, that_day, after = (known[d] if known and d in known else self._own_rows(d, s) for d in days)
        changes = fixed_changes(that_day, before, day, self.place.tz()), fixed_changes(after, that_day, add_days(day, 1), self.place.tz())
        return ends_at(off.since, *changes, self.place.tz())

    def _own_rows(self, day: date, s: Settings) -> list[ResolvedChapter]:
        """A day's own chapters. A day whose template or plan cannot be read has none, as a default that cannot be read is none: nothing
        fixed is known of it. (That it cannot be read is said when that day comes.) Only the reading may fail so."""
        try:
            template, plan = self.decision.template_for(day, s), self.ask.plan(day)
        except ValidationError:
            return []
        return self.rows.rows_of(day, template, plan, s)
