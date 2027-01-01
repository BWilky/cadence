"""What a person asks to be sent now: a look applied by hand, a chapter started early and the way back, a scene tried."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

from ...models import CadenceScene
from ..by_hand.hold import Hold
from ..by_hand.look_watch import LookWatch
from ..day.choices import Choices
from ..day.rows import DayRows
from ..overlays.only_occupied import OnlyOccupied
from ..schedule import still_to_come
from ..ties import Asks, Tells
from ..timetable.found import Found
from ..timetable.remembered import Remembered
from ..timetable.starts import Starts
from ..timetable.timetable import Timetable
from ..today import ByHand, Moment
from .actions import Executor
from .lamp_runner import LampRunner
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
        starts: Starts,
        remembered: Remembered,
        hold: Hold,
        only_occupied: OnlyOccupied,
        look_watch: LookWatch,
        look_on: LookOn,
        look_lamps: LookLamps,
        sender: Sender,
        sky_ctx: Callable[[], dict],
        put_look_back: Callable[[Literal["chapter"] | None], None],
        tick_sends: Callable[[], bool],
        tick: Callable[[], Awaitable[None]],
    ) -> None:
        self.ask = ask
        self.tell = tell
        self.lock = lock  # the engine's own: a look by hand waits for the tick, as the tick does for it
        self.exec = exec
        self.lamps = lamps
        self.rows = rows
        self.choices = choices
        self.timetable = timetable
        self.starts = starts
        self.remembered = remembered
        self.hold = hold
        self.only_occupied = only_occupied
        self.look_watch = look_watch
        self.look_on = look_on
        self.look_lamps = look_lamps
        self.sender = sender
        self.sky_ctx = sky_ctx  # the light level, as the looks read it
        self.put_look_back = put_look_back  # `LookBack.put_back`: None, nothing is put back
        self.tick_sends = tick_sends  # whether a tick sends a look at all: Cadence is on, and Home Assistant is there
        self.tick = tick
        self.waiting: ByHand | None = None  # what the next tick is to send; None once it has it

    async def look(
        self, chapter_id: str | None, variant_key: str | None, *, fade_minutes: float = 0, music: str = "run", music_when: str | None = None
    ) -> tuple[bool, str]:
        """Apply a look by hand: whether it was, and in words what came of it (none when there is nothing to
        apply). With no chapter named, or the id of the one running, it goes to the chapter running at this moment
        (`timetable.what_runs`), with its row and its day: after midnight that can be yesterday's, though today has one of the same id.
        The id of one of today's still to come starts that one early (`remembered.early`)."""
        async with self.lock:
            moment = Moment(self.ask.settings(), self.ask.now())
            found = self._what_runs(moment)
            new = bool(chapter_id) and (found.run is None or chapter_id != found.run.chapter.id)
            if new:
                if (why := self._start_early(chapter_id, found, moment)) is not None:
                    return False, why
                found = self._what_runs(moment)
            run = found.run
            if run is None:
                return False, ""
            self.hold.release("released by manual apply", "other")
            self.put_look_back(None)  # the look picked by hand stands: no look put back after a Resume just before it
            if self.only_occupied.record:
                # A look applied by hand counts as someone being there: the timeout starts from now.
                self.only_occupied.in_use(moment.now, "a look was applied by hand")
            if run.row.by == "hand" and not variant_key and self.tick_sends():
                self.waiting = ByHand(fade_minutes * 60, music, music_when, new)
                try:
                    await self.tick()  # it alone knows who is there, so the look is the one the chapter wants
                finally:
                    self.waiting = None
            else:
                ctx = {**self.sky_ctx(), "motion": True if self.only_occupied.record else None, "asleep": None, "occupied": None}
                variant = self.choices.look(run.chapter, variant_key or run.row.forced_variant, ctx, run.day, moment.s)
                # Picking one of the chapter's looks is a change of look: the music is left alone if it is this chapter's that is on.
                music = "once" if variant_key else music
                fade = fade_minutes * 60
                send = Send(
                    found.today, run, variant, entering_chapter=True, ctx=ctx, manual=True, fade_seconds_override=fade,
                    music=music, music_when=music_when,
                )
                await self.sender.send(send)
                self.tell.wake()
            fading = f", fading over {fade_minutes:g} min" if fade_minutes else ""
            return True, (f"{run.chapter.name} started early" if new else "Applied") + fading

    def _what_runs(self, moment: Moment) -> Found:
        return self.timetable.what_runs(moment, *self.rows.resolve(moment.day, moment.s, live=True))

    def _start_early(self, chapter_id: str, found: Found, moment: Moment) -> str | None:
        """Start a chapter of today before its time. Returns None, or why it cannot be in words (none when today has no such chapter)."""
        row = next((r for r in found.chapters if r.chapter_id == chapter_id), None)
        if row is None:
            return ""
        if row not in still_to_come(found.chapters, moment.now):
            return f"'{row.name}' is not one of today's chapters still to come"
        self.remembered.prune(moment.day)
        self.remembered.early[self.rows.key(moment.day, chapter_id)] = moment.now.isoformat()
        self.starts.started_by[chapter_id] = "hand"
        self.tell.save()
        self.tell.log("info", "chapter", f"'{row.name}' started early")
        return None

    def take(self) -> ByHand | None:
        """The look that waits, for the tick that sends it."""
        by_hand, self.waiting = self.waiting, None
        return by_hand

    async def back_to_schedule(self) -> tuple[bool, str]:
        """What was started early today was not: the chapter the schedule has now comes on, at once."""
        async with self.lock:
            if not self.remembered.forget_early(self.ask.now().date()):
                return False, "Nothing was started early today"
            self.tell.save()
            self.tell.log("info", "chapter", "Back to schedule")
            self.put_look_back("chapter")
            await self.tick()
            return True, "Back to schedule"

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
