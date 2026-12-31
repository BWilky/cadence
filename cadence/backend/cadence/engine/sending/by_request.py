"""What a person asks to be sent now: a look applied by hand, a scene tried."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from ...models import CadenceScene
from ..actions import Executor
from ..by_hand.hold import Hold
from ..by_hand.look_watch import LookWatch
from ..day.choices import Choices
from ..day.rows import DayRows
from ..lamp_runner import LampRunner
from ..overlays.only_occupied import OnlyOccupied
from ..schedule import add_days
from ..ties import Asks, Tells
from ..timetable.chapter_holds import ChapterHolds
from ..timetable.found import Running
from ..timetable.remembered import Remembered
from ..timetable.timetable import Timetable
from ..today import Moment
from .look_lamps import LookLamps
from .look_on import LookOn
from .sender import Send, Sender


class ByRequest:
    def __init__(
        self,
        ask: Asks,
        tell: Tells,
        *,
        lock: asyncio.Lock,
        exec: Executor,
        lamps: LampRunner,
        rows: DayRows,
        choices: Choices,
        timetable: Timetable,
        chapter_holds: ChapterHolds,
        remembered: Remembered,
        hold: Hold,
        only_occupied: OnlyOccupied,
        look_watch: LookWatch,
        look_on: LookOn,
        look_lamps: LookLamps,
        sender: Sender,
        sky_ctx: Callable[[], dict],
        put_look_back: Callable[[None], None],
    ) -> None:
        self.ask = ask
        self.tell = tell
        self.lock = lock  # the engine's own: a look by hand waits for the tick, as the tick does for it
        self.exec = exec
        self.lamps = lamps
        self.rows = rows
        self.choices = choices
        self.timetable = timetable
        self.chapter_holds = chapter_holds
        self.remembered = remembered
        self.hold = hold
        self.only_occupied = only_occupied
        self.look_watch = look_watch
        self.look_on = look_on
        self.look_lamps = look_lamps
        self.sender = sender
        self.sky_ctx = sky_ctx  # the light level, as the looks read it
        self.put_look_back = put_look_back  # `Engine._put_look_back`: None, nothing is put back

    async def look(self, chapter_id: str | None, variant_key: str | None) -> bool:
        """Apply a look by hand. With no chapter named, or the id of the one running, it goes to the chapter running at this
        moment (`timetable.what_runs`), with its row and its day: after midnight that can be yesterday's, though today has one of the
        same id. Any other id is one of today's. False: there is nothing to apply."""
        async with self.lock:
            moment = Moment(self.ask.settings(), self.ask.now())
            day, s, now = moment.day, moment.s, moment.now
            found = self.timetable.what_runs(moment, *self.rows.resolve(day, s, live=True))
            run = self.timetable.running
            if chapter_id and (run is None or chapter_id != run.chapter.id):
                run = self._named(chapter_id, moment)
            if run is None:
                return False
            self.hold.release("released by manual apply", "other")
            self.put_look_back(None)  # the look picked by hand stands: no look put back after a Resume just before it
            if self.only_occupied.record:
                # A look applied by hand counts as someone being there: the timeout starts from now.
                self.only_occupied.in_use(now, "a look was applied by hand")
            ctx = {**self.sky_ctx(), "motion": True if self.only_occupied.record else None, "asleep": None, "occupied": None}
            variant = self.choices.look(run.chapter, variant_key or run.row.forced_variant, ctx, run.day, s)
            # Starting a chapter by hand starts its music too (and tries again music that was refused). Picking one of
            # its looks is a change of look: the music is left alone if it is this chapter's that is on.
            music = "once" if variant_key else "run"
            await self.sender.send(Send(found.today, run, variant, entering_chapter=True, ctx=ctx, manual=True, music=music))
            self.tell.wake()
            return True

    def _named(self, chapter_id: str, moment: Moment) -> Running | None:
        """The chapter of today a person named, as it runs once started by hand; what that remembers of a waiting one too. None:
        today has none of that id."""
        day, s, now = moment.day, moment.s, moment.now
        # (The default is not started by hand while a chapter runs: its id is not among the day's chapters.)
        tmpl, _, chapters = self.rows.resolve(day, s, live=True)
        row = next((r for r in chapters if r.chapter_id == chapter_id), None)
        ch = next((c for c in self.rows.chapters_for(day, s, live=True) if c.id == chapter_id), None)
        run = Running(ch, row, day, carried=False, of_the_night=False) if row is not None and ch is not None else None
        if run is not None and run.row.pending_condition:
            # Manually starting a waiting chapter counts as its trigger and releases any hold on it.
            if run.row.held_by and self.chapter_holds.active:
                hday = day if self.chapter_holds.active["chapter_id"] in {c.id for c in tmpl.chapters} else add_days(day, -1)
                self.remembered.released[self.rows.key(hday, self.chapter_holds.active["chapter_id"])] = now.isoformat()
            else:
                self.remembered.triggered[self.rows.key(day, chapter_id)] = now.isoformat()
            run.row.start = now.isoformat()
        return run

    async def try_scene(self, scene: CadenceScene) -> None:
        """Fire one Cadence Scene right now, outside the schedule (respects dry run)."""
        self.tell.log("info", "scene", f"Test: firing '{scene.name}'", {"scene_id": scene.id, "dry_run": self.ask.dry_run()})
        await self.exec.stop_lutron_fades()
        if self.look_on.transition:
            self.look_on.transition = None
            self.tell.save()
        try:
            with self.exec.deliberate():  # as the scene's own press below
                self.lamps.try_now(self.look_lamps.targets([scene]))
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the rest of the test
            self.look_lamps.broke(exc)
        with self.exec.deliberate():  # someone's press: a change it makes is theirs, not a look Cadence applied
            leds = await self.exec.apply_scene(scene)
        until = self.ask.clock() + self.ask.settings().override_grace_seconds
        self.look_watch.expect_too(leds, until)
        self.tell.wake()
