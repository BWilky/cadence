"""The Cadence engine: decides which chapter and variant the building should be in, and applies it. What notices people changing
things by hand is in `by_hand/`."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Iterable
from datetime import date, datetime
from functools import partial
from typing import Any

from ..config import Options
from ..ha.client import HAClient
from ..migrate import CURRENT as SETTINGS_SCHEMA
from ..migrate import migrate_music, migrate_settings
from ..models import (
    CadenceScene,
    DayPlan,
    EngineStatus,
    LampGroup,
    LampScene,
    Settings,
    Template,
)
from ..services import commands
from ..store import KIND_LAMP_GROUP, KIND_LAMP_SCENE, KIND_PLAN, KIND_SCENE, KIND_SETTINGS, KIND_TEMPLATE, Store
from ..storylines import (
    KIND_STORYLINE,
    MAIN,
    StorylineStore,
    SwitchedByHand,
    scoped,
)
from .actions import LUTRON_FADE_FINISHED, LUTRON_FADE_RELEASED, Executor
from .by_hand.hold import Hold
from .by_hand.keypad_changes import KeypadChanges
from .by_hand.lamp_changes import LampChanges
from .by_hand.look_watch import LookWatch
from .by_hand.put_back import PutBack
from .by_hand.telling import ChangeTelling
from .day.calendars import CalendarReader
from .day.choices import Choices
from .day.conditions import DayConditions
from .day.decision import DayDecision
from .day.defaults import DayDefaults
from .day.fixed_day import FixedDay
from .day.plan_edits import is_empty
from .day.rows import DayRows
from .day.rules_today import RulesToday
from .day.settled import Settled, Settling
from .day.template_change import TemplateChange
from .daylight import Daylight
from .ha_scenes import HASceneSync
from .hands import HAND_EVENTS, HandWatch
from .kept import Kept
from .lamp_runner import LampRunner, _night_of
from .mirror import LampSceneMirror
from .overlays.away import AwayMode
from .overlays.only_occupied import OnlyOccupied
from .overlays.overlays import Counts, Overlays
from .overlays.switch import Switch
from .place import Place
from .publish import COMMAND_EVENT, Publisher
from .registries import Registries
from .reporting.activity import Activity
from .reporting.day_journal import DayJournal, band
from .reporting.days_ahead import DaysAhead
from .reporting.posting import Posting
from .reporting.status import Status
from .reporting.template_runs import TemplateRuns
from .sending.after_outage import AfterOutage
from .sending.by_request import ByRequest
from .sending.chapter_music import ChapterMusic
from .sending.fade_off import FadeOff
from .sending.lamp_night import LampNight
from .sending.look_back import LookBack
from .sending.look_lamps import LookLamps
from .sending.look_on import LookOn
from .sending.look_wanted import LookWanted, Wanted
from .sending.next_look import Chosen, NextLook
from .sending.sender import Sender
from .sending.unsent import Unsent
from .sensors import Sensors
from .ties import Asks, Tells
from .timetable.chapter_holds import ChapterHolds
from .timetable.ends import Ends
from .timetable.found import Found
from .timetable.gaps import Gaps
from .timetable.remembered import Remembered
from .timetable.starts import Starts
from .timetable.timetable import Timetable
from .today import Moment, Start
from .wakes import Wakes

log = logging.getLogger(__name__)


def _tagged(emit: Callable[[dict], Any], storyline: str) -> Callable[[dict], Any]:
    """`emit`, with every message saying which storyline it is for."""
    return lambda message: emit({**message, "storyline": storyline})


class Engine:
    def __init__(
        self,
        ha: HAClient,
        store: Store | StorylineStore,
        opts: Options,
        emit: Callable[[dict], Any],
        storyline: str = MAIN,
        *,
        lock: asyncio.Lock | None = None,
        wake: asyncio.Event | None = None,
        scene_sync: HASceneSync | None = None,
        switches: SwitchedByHand | None = None,
        others: Callable[[], Iterable[Engine]] | None = None,
    ) -> None:
        # The engine sees only its own storyline's documents; main's view is the plain store, and main's messages are
        # sent as they always were.
        store = scoped(store, storyline)
        if storyline != MAIN:
            emit = _tagged(emit, storyline)
        self.ha = ha
        self.store = store
        self.storyline = storyline
        self.primary = storyline == MAIN  # says the lines about the whole site, and runs what is done once for it
        self._removed = False  # its storyline was removed (`leave`): it sends, writes and says nothing any more
        self._listening: list[Callable[[], Any]] = []  # takes each of its listeners off again
        self.opts = opts
        self.emit = emit
        self.activity = Activity(store, lambda message: self.emit(message))  # asked for each time: `leave` puts an end to it
        music_notes: list[str] = []
        if self.primary:  # once for the site: a storyline made after these migrations has no older documents
            migrate_settings(store)
            music_notes = migrate_music(store)  # music saved inside looks moves to the chapters; told to Activity below
        self.exec = Executor(ha, store, self.is_dry_run, emit)
        # The last seconds of what Home Assistant did, to tell a wall control from a change made through it. Told of
        # every call the executor makes, by the context id Home Assistant answers.
        self.hands = HandWatch()
        self.exec.on_call = self.hands.note_own
        self.registries = Registries(ha, lambda *said: self.activity.log(*said), says=self.primary)
        # The lamps of the look: bursts, checks and lamps changed by hand. Every change to what it keeps is saved.
        # What it sends is logged as the executor's actions are.
        self.lamps = LampRunner(
            ha,
            lambda level, message, detail=None: self.activity.log(level, "action", message, detail),
            self.is_dry_run,
            self.lamp_groups,
            lambda: self.kept.save(),
        )
        self.lamps.on_call = self.hands.note_own  # its sends are Cadence's own, as the executor's are
        self.lamps.keeps_whose = lambda: self.outage.sees_to_left_alone(self.settings())
        self.lamps.holds_words = lambda: self.outage.may_be_set_right()
        # The lamp scenes mirrored as Home Assistant scenes (`engine/mirror.py`). The engines of a site share the sync, as they
        # share the lock; a lone engine has its own.
        self.ha_scenes = scene_sync or HASceneSync(ha, lambda level, message, detail=None: self.activity.log(level, "system", message, detail))
        self.mirror = LampSceneMirror(
            self.store,
            self.ha_scenes,
            lambda level, kind, message, detail=None: self.activity.log(level, kind, message, detail),
            self.lamp_groups,
            self.lamp_scenes,
        )
        # The named conditions switched by hand, by date: the site's, shared by its engines as the lock is (a lone engine has
        # its own). Read from the store once, when first asked for; a change made through any engine is in it at once.
        self.switches = switches if switches is not None else SwitchedByHand(self.store.base, self.activity.log)
        # The site's other engines, asked for when Away, which is the site's, is added or sent to (a lone engine: none).
        self.others: Callable[[], Iterable[Engine]] = others or (lambda: ())
        self._wake = wake if wake is not None else asyncio.Event()  # shared, when given, by the engines of one site
        self._task: asyncio.Task | None = None
        self._stop = False
        self._lock = lock if lock is not None else asyncio.Lock()

        # Runtime state (persisted lightly so a restart doesn't re-fire the current chapter)
        rt = Kept.read(store)
        # The parts, and what they may ask the engine and tell it (`ties.py`). Asked of the engine each time, so that what stands in for
        # one of its functions counts there too. First what decides the day (`day/`), then what notices a person changing the lights.
        ask = Asks(
            now=lambda: self.now(),
            clock=lambda: time.time(),
            settings=lambda: self.settings(),
            scenes=lambda: self.scenes(),
            dry_run=lambda: self.is_dry_run(),
            chapter=lambda: self.timetable.chapter,
            applied=lambda: self.look_on.record,
            why_not=lambda: self.overlays.why_not(),
            plan=lambda day: self.plan(day),
            templates=lambda: self.templates(),
            away_look=lambda: self.away_mode.look(),
            lamp_groups=lambda: self.lamp_groups(),
            lamp_scenes=lambda: self.lamp_scenes(),
            monotonic=lambda: self.monotonic(),
        )
        tell = Tells(
            log=lambda *said: self.activity.log(*said),
            event=lambda type, **fields: self.day_journal.event(type, **fields),
            save=lambda: self.kept.save(),
            wake=lambda: self.wake(),
        )
        self.place = place = Place(rt.get("place"), tell)
        self.daylight = Daylight(
            rt.get("sky"), ha, ask, tell, place, sensor_said=lambda reading, now: self.day_journal.sky_sensor(reading, now)
        )
        self.look_on = LookOn(rt.get("applied"), rt.get("transition"), tell)
        self.sensors = Sensors(ha, ask.clock)
        self.calendars = CalendarReader(
            ha, ask, tell, place, choices_read=lambda: self.choices.reads_calendar
        )
        self.conditions = DayConditions(ha, self.switches, self.sensors, self.calendars)
        self.choices = Choices(ask, place, self.calendars, self.conditions)
        self.decision = DayDecision(store, ask, place, self.calendars, self.conditions)
        self.defaults = DayDefaults(store, ask, tell, self.decision)
        self.remembered = Remembered(rt, lambda day: self.chapter_music.prune(day))
        self.rows = DayRows(ask, place, self.sensors, self.choices, self.decision, self.remembered)
        self.rules_today = RulesToday(
            rt,
            ha,
            store,
            ask,
            tell,
            place,
            calendars=self.calendars,
            conditions=self.conditions,
            decision=self.decision,
            defaults=self.defaults,
            rows=self.rows,
            save_plan=lambda plan: self.save_plan(plan),
        )
        self.fixed_day = FixedDay(rt.get("calendar_says"), ha, ask, tell, place, self.conditions, self.decision, self.defaults)
        self.template_change = TemplateChange(
            ask,
            tell,
            exec=self.exec,
            lock=self._lock,
            decision=self.decision,
            rules_today=self.rules_today,
            defaults=self.defaults,
            save_plan=lambda plan: self.save_plan(plan),
            say_template=lambda after, when: self.day_journal.say_template(after, when),
            off_words=lambda: self.switch.words() if self.switch.paused is not None else None,
            tick=lambda: self.tick(),
        )

        def let_go() -> None:
            """A manual hold begins: the lights are someone's now. No look is sent again after an outage, and what is under way stops."""
            self.outage.let_go()
            self.sender.stop_fades()

        self.hold = Hold(
            rt.get("hold"),
            rt.get("dry_hold"),
            ask,
            tell,
            status=lambda: self.last_status,
            tz=place.tz,
            own_dry_run=self._own_dry_run,
            let_go=let_go,
            rename_event=lambda before, reason: self.day_journal.rename_hold(before, reason),
        )
        self.outage = AfterOutage(ha, store, ask, tell, lamps=self.lamps, look_on=self.look_on)
        self.look_back = LookBack(ha, place, lamps=self.lamps, hold=self.hold, outage=self.outage, look_on=self.look_on)
        self.look_watch = LookWatch(ask, ha, self.exec, self.lamps, self.hands)
        self.look_lamps = LookLamps(ask, tell, self.choices)
        self.chapter_music = ChapterMusic(
            rt.get("music_failed"),
            ask,
            tell,
            exec=self.exec,
            choices=self.choices,
            remembered=self.remembered,
            look_on=self.look_on,
        )
        self.fade_off = FadeOff(
            ha,
            ask,
            tell,
            exec=self.exec,
            lamps=self.lamps,
            look_watch=self.look_watch,
            look_on=self.look_on,
            look_lamps=self.look_lamps,
        )
        self.telling = ChangeTelling(rt.get("hand"), ask, tell, ha, self.lamps)
        self.put_back = PutBack(
            ask,
            tell,
            ha=ha,
            exec=self.exec,
            lamps=self.lamps,
            watch=self.hands,
            look_watch=self.look_watch,
            registries=self.registries,
            hold=self.hold,
            telling=self.telling,
            lock=self._lock,
            judging=lambda: self.keypad_changes.judging_now() or self.lamp_changes.judging_now(),
            fade=lambda: self.look_on.transition,
            fade_over=self.look_on.fade_over,
        )
        self.keypad_changes = KeypadChanges(
            ask,
            tell,
            exec=self.exec,
            watch=self.hands,
            look_watch=self.look_watch,
            registries=self.registries,
            hold=self.hold,
            put_back=self.put_back,
            telling=self.telling,
            touched=lambda entity_id, lamp: self.only_occupied.touched_in_fade_off(entity_id, lamp),
            arrived=lambda: self.only_occupied.arrived(),
            off_scene=lambda: self.only_occupied.off_scene,
        )
        self.exec.on_fades = self.keypad_changes.fades_changed
        self.lamp_changes = LampChanges(
            ask,
            tell,
            exec=self.exec,
            lamps=self.lamps,
            watch=self.hands,
            registries=self.registries,
            hold=self.hold,
            put_back=self.put_back,
            telling=self.telling,
            touched=lambda entity_id, lamp: self.only_occupied.touched_in_fade_off(entity_id, lamp),
            ha_scenes=self.ha_scenes,
            lamp_scenes=self.lamp_scenes,
            lamp_groups=self.lamp_groups,
        )
        self.lamps.judges_by_hand = self.lamp_changes.puts_back
        self.switch = Switch(
            rt.get("pause"),
            ask,
            tell,
            place,
            lock=self._lock,
            rows=self.rows,
            decision=self.decision,
            look_on=self.look_on,
            storyline_name=lambda: self.storyline_name(),
            others=lambda: self.others(),
            stop_fades=lambda: self.sender.stop_fades(),
            drop_waiting_music=lambda: self.exec.drop_waiting_music(),
            put_look_back=self.look_back.put_back,
        )
        # What runs at this moment (`timetable/`).
        self.chapter_holds = ChapterHolds(tell, place, self.sensors, self.rows, self.remembered)
        self.ends = Ends(ask, tell, place, self.sensors, self.rows, self.remembered)
        self.starts = Starts(
            ha,
            ask,
            tell,
            place,
            sensors=self.sensors,
            rows=self.rows,
            remembered=self.remembered,
            chapter_holds=self.chapter_holds,
            ends=self.ends,
            last_tick=lambda: self.last_status.now if self.last_status is not None else None,
        )
        self.gaps = Gaps(ask, place, self.defaults, self.ends, chapter_on=lambda: self.timetable.chapter_on)
        self.timetable = Timetable(
            ha,
            ask,
            tell,
            place,
            defaults=self.defaults,
            rows=self.rows,
            chapter_holds=self.chapter_holds,
            ends=self.ends,
            starts=self.starts,
            gaps=self.gaps,
            hold=self.hold,
            put_back=self.put_back,
            reading=lambda: self.daylight.reading,
        )
        self.lamps.load(rt.get("lamps"))
        if self.lamps.night is None:
            self.lamps.night = _night_of((self.look_on.record or {}).get("date"))  # a real date only
        self.day_journal = DayJournal(store, ask, tell, primary=self.primary, sky_down=self.daylight.sky.sun_leads)
        self.only_occupied = OnlyOccupied(
            rt.get("presence"),
            ha,
            ask,
            tell,
            sensors=self.sensors,
            lamps=self.lamps,
            hold=self.hold,
            look_on=self.look_on,
            look_watch=self.look_watch,
            look_lamps=self.look_lamps,
            fade_off=self.fade_off,
            day_journal=self.day_journal,
        )
        self.sender = Sender(
            ask,
            tell,
            exec=self.exec,
            lamps=self.lamps,
            look_watch=self.look_watch,
            look_on=self.look_on,
            look_lamps=self.look_lamps,
            chapter_music=self.chapter_music,
            outage=self.outage,
            only_occupied=self.only_occupied,
        )
        self.lamp_night = LampNight(place, self.lamps, self.look_lamps)
        self.by_request = ByRequest(
            ask,
            tell,
            lock=self._lock,
            exec=self.exec,
            lamps=self.lamps,
            rows=self.rows,
            choices=self.choices,
            timetable=self.timetable,
            chapter_holds=self.chapter_holds,
            remembered=self.remembered,
            hold=self.hold,
            only_occupied=self.only_occupied,
            look_watch=self.look_watch,
            look_on=self.look_on,
            look_lamps=self.look_lamps,
            sender=self.sender,
            sky_ctx=lambda: self.daylight.context(self.daylight.sky.state),
            put_look_back=self.look_back.put_back,
        )
        self.away_mode = AwayMode(
            rt.get("away"),
            ha,
            store,
            ask,
            tell,
            place,
            primary=self.primary,
            sensors=self.sensors,
            decision=self.decision,
            switch=self.switch,
            only_occupied=self.only_occupied,
            day_journal=self.day_journal,
        )
        self.kept = Kept(
            store,
            look_on=self.look_on,
            hold=self.hold,
            telling=self.telling,
            remembered=self.remembered,
            rules_today=self.rules_today,
            fixed_day=self.fixed_day,
            switch=self.switch,
            chapter_music=self.chapter_music,
            only_occupied=self.only_occupied,
            away_mode=self.away_mode,
            lamps=self.lamps,
            daylight=self.daylight,
            place=place,
        )
        self.overlays = Overlays(
            ha,
            decision=self.decision,
            switch=self.switch,
            hold=self.hold,
            only_occupied=self.only_occupied,
            away_mode=self.away_mode,
            look_on=self.look_on,
            ticked=lambda: self.last_status is not None,
            fading_out=lambda: self.timetable.fading_out(),
        )
        self.look_wanted = LookWanted(
            ha,
            sensors=self.sensors,
            daylight=self.daylight,
            choices=self.choices,
            timetable=self.timetable,
            chapter_holds=self.chapter_holds,
            ends=self.ends,
            switch=self.switch,
            hold=self.hold,
            away_mode=self.away_mode,
            look_on=self.look_on,
        )
        self.unsent = Unsent(
            ha,
            tell,
            rows=self.rows,
            defaults=self.defaults,
            switch=self.switch,
            hold=self.hold,
            only_occupied=self.only_occupied,
            lamp_night=self.lamp_night,
            look_on=self.look_on,
        )
        self.next_look = NextLook(
            ha,
            tell,
            choices=self.choices,
            chapter_music=self.chapter_music,
            ends=self.ends,
            hold=self.hold,
            keypad_changes=self.keypad_changes,
            away_mode=self.away_mode,
            outage=self.outage,
            look_on=self.look_on,
            look_back=self.look_back,
        )
        self.settling = Settling(
            store,
            exec=self.exec,
            rules_today=self.rules_today,
            decision=self.decision,
            rows=self.rows,
            choices=self.choices,
            fixed_day=self.fixed_day,
            switch=self.switch,
            away_mode=self.away_mode,
            overlays=self.overlays,
            look_on=self.look_on,
            day_journal=self.day_journal,
            last_status=lambda: self.last_status,
        )
        self.template_runs = TemplateRuns(store, ask, tell, self.decision, self.day_journal)
        self.days_ahead = DaysAhead(
            ask,
            place,
            calendars=self.calendars,
            conditions=self.conditions,
            decision=self.decision,
            defaults=self.defaults,
            rows=self.rows,
            away_on=self.away_mode.runs_on,
            away_days=self.away_mode.days,
            others=lambda: (eng.days_ahead for eng in self.others()),
            storyline=storyline,
            storyline_name=lambda: self.storyline_name(),
        )
        self.last_status: EngineStatus | None = None
        self.publisher = Publisher(ha)
        self.status = Status(
            ha,
            ask,
            place,
            sensors=self.sensors,
            decision=self.decision,
            look_watch=self.look_watch,
            overlays=self.overlays,
            telling=self.telling,
            day_journal=self.day_journal,
            days_ahead=self.days_ahead,
            sky=lambda: self.daylight.reading,
            fading_out=lambda: self.timetable.fading_out(),
            chapter_hold=lambda: self.chapter_holds.active,
            away_period=self.away_mode.period_of,
        )
        self.posting = Posting(
            ha,
            ask,
            self.publisher,
            self.daylight.sky,
            self.days_ahead,
            reading=lambda: self.daylight.reading,
            light=lambda: self.daylight.context(self.daylight.sky.state)["light"],
            outlook=lambda s: self.template_outlook(s),
            storyline=storyline,
            storyline_name=lambda: self.storyline_name(),
        )
        self.running: set[str] | None = None  # the storylines the site built an engine for; None: not built by a site
        self.last_command: dict | None = None  # result of the latest cadence_command, mirrored on sensor.cadence_status
        self.show_request: dict | None = None  # last "show the card" request, mirrored on sensor.cadence_status
        self.command_tasks: set[asyncio.Task] = set()
        self.wakes = Wakes(
            ask,
            tell,
            hands=self.hands,
            sensors=self.sensors,
            rows=self.rows,
            timetable=self.timetable,
            look_watch=self.look_watch,
            keypad_changes=self.keypad_changes,
            lamp_changes=self.lamp_changes,
            only_occupied=self.only_occupied,
            away_mode=self.away_mode,
        )
        # Last, so that an engine that cannot be built leaves no listener behind.
        self.switches.heard.append(self.days_ahead.stale)
        self._listening += [
            partial(self.switches.heard.remove, self.days_ahead.stale),
            self.ha.on_state(self.wakes.heard),
            self.ha.on_connection(self.on_connection),
            self.ha.on_event(COMMAND_EVENT, lambda event: commands.heard(self, event)),
            self.ha.on_event(LUTRON_FADE_FINISHED, lambda ev: self.exec.lutron_finished(ev.get("data") or {})),
            self.ha.on_event(LUTRON_FADE_RELEASED, self.keypad_changes.lutron_released),
            self.ha.on_event(HAND_EVENTS[0], self.hands.note_call),  # call_service
            *(self.ha.on_event(started, self.hands.note_started) for started in HAND_EVENTS[1:]),  # automation_triggered, script_started
        ]
        for note in music_notes:  # the upgrade that moved music from the looks to the chapters, said once
            self.activity.log("info", "music", note)

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._task = asyncio.create_task(self.run(), name="cadence-engine")

    async def stop(self) -> None:
        self._stop = True
        self._wake.set()
        self.exec.cancel_all_fades()
        self.lamps.shutdown()  # keeps a lamp fade's saved plan for the restart, whatever is saved on the way out
        try:
            self.outage.stopping()
        except Exception:  # noqa: BLE001 — the store may be what failed: everything below still stops
            log.warning("the time Cadence was last there could not be kept", exc_info=True)
        mirroring = list(self.mirror.tasks)  # a site's engines stop together: the shared chain ends with the first
        for task in mirroring:
            task.cancel()  # the reconcile at the next start-up catches up
        await asyncio.gather(*mirroring, return_exceptions=True)
        # A change by hand still being judged keeps the hold it began, with its first reason, and the hold is said.
        # A change waiting to be put back is dropped, and said: nothing is sent for it, now or after the restart.
        self.put_back.say_wait_dropped()
        judging = [
            t
            for t in (self.keypad_changes.task, *self.look_watch.tasks, *self.put_back.tasks, *self.lamp_changes.judging)
            if t is not None and t.get_loop() is asyncio.get_running_loop()
        ]
        unjudged = [lamp for t, lamp in self.lamp_changes.judging.items() if not t.done()]  # (they stay marked by hand)
        for task in judging:
            task.cancel()
        await asyncio.gather(*judging, return_exceptions=True)
        self.lamp_changes.say_unjudged(unjudged)
        pending, self.keypad_changes.pending = self.keypad_changes.pending, None
        if pending is not None:  # (a task cancelled before its first step never reaches its own `finally`)
            self.keypad_changes.say_unsaid(pending)
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        await self.publisher.mark_unavailable()

    async def leave(self) -> None:
        """Stop this engine alone: its storyline is being removed while the site runs on (`Site.remove`, which holds the
        site's lock). Unlike `stop`, it touches nothing the storylines share: of the site's mirror jobs only its own are
        cancelled, and it stops listening to Home Assistant and to the switches by hand. Nothing is sent, so its lights
        stay as they are, and nothing is said of what is dropped; its entities are taken out of Home Assistant.

        Everything up to the first wait happens at once, so nothing else runs between the storyline's documents going and
        the engine letting go. From there it is carried through even when whoever waits for it is cancelled (a web request, at
        a server closing down): they hear of their cancel once the entities are out. What still holds the engine afterwards (a
        web request that was waiting for the lock) finds that it sends nothing (`is_dry_run`), writes nothing (the closed view)
        and tells the pages nothing."""
        self._stop = self._removed = True
        self.store.close()
        self.emit = self.exec.emit = lambda message: None
        self.others = lambda: ()
        while self._listening:
            self._listening.pop()()
        self.put_back.wait = self.keypad_changes.pending = None  # a change waiting or being judged is dropped, and not said
        self.publisher.close()
        under_way = self._under_way()
        self.lamps.shutdown()
        for task in under_way:
            task.cancel()  # one waiting for the lock lets go of its place: nothing here waits for the lock's holder

        async def let_go() -> None:
            await asyncio.gather(*under_way, return_exceptions=True)
            await self.publisher.remove()

        letting_go = asyncio.create_task(let_go(), name="cadence-leave")
        cancelled: asyncio.CancelledError | None = None
        while not letting_go.done():
            try:
                await asyncio.wait([letting_go])  # (a cancel ends this wait alone, not the task)
            except asyncio.CancelledError as exc:
                cancelled = exc
        if cancelled is not None:
            raise cancelled
        letting_go.result()

    def _under_way(self) -> list[asyncio.Task]:
        """Every task of this engine's own not done yet, whatever began it; none of another storyline's."""
        loop = asyncio.get_running_loop()
        tasks = [
            self._task,
            self.keypad_changes.task,
            *self.look_watch.tasks,
            *self.put_back.tasks,
            *self.lamp_changes.judging,
            *self.registries.tasks,
            *self.command_tasks,
            *self.mirror.own,
            *self.exec.tasks(),
            *self.lamps.tasks(),
        ]
        return [t for t in tasks if t is not None and not t.done() and t.get_loop() is loop]

    def wake(self) -> None:
        self._wake.set()

    # ------------------------------------------------------------------ config access
    def settings(self) -> Settings:
        raw = self.store.get(KIND_SETTINGS, "main")
        return Settings(**raw) if raw else Settings()

    def save_settings(self, s: Settings) -> None:
        # Settings are always written in today's shape: a body still marked with an older schema_version (a page left
        # open from before an upgrade) would otherwise have the migration run over it again at the next start.
        s.schema_version = SETTINGS_SCHEMA
        self.store.put(KIND_SETTINGS, "main", s.model_dump())
        self.daylight.sky.cfg = s.sky
        self.days_ahead.every_stale()  # (what is the whole site's in them counts in every storyline)
        self.wake()

    def storyline_name(self) -> str:
        """What this storyline is called: the site's name for `main`, another's own name."""
        if self.primary:
            return self.settings().site_name
        doc = self.store.base.get(KIND_STORYLINE, self.storyline) or {}
        return doc.get("name") or self.storyline

    def scenes(self) -> dict[str, CadenceScene]:
        return {d["id"]: CadenceScene(**d) for d in self.store.list(KIND_SCENE)}

    def lamp_groups(self) -> list[LampGroup]:
        return [LampGroup(**d) for d in self.store.list(KIND_LAMP_GROUP)]

    def lamp_scenes(self) -> dict[str, LampScene]:
        return {d["id"]: LampScene(**d) for d in self.store.list(KIND_LAMP_SCENE)}

    def templates(self) -> dict[str, Template]:
        return {d["id"]: Template(**d) for d in self.store.list(KIND_TEMPLATE)}

    def plan(self, day: date) -> DayPlan | None:
        raw = self.store.get(KIND_PLAN, day.isoformat())
        return DayPlan.model_validate(raw) if raw else None  # (what is no document at all is a ValidationError too)

    def is_dry_run(self) -> bool:
        """Whether nothing may be sent: the add-on's switch or the site's is on, or, for another storyline than the first
        (which has none of its own), this storyline's. An engine whose storyline was removed never sends again."""
        return bool(self._removed or self.opts.dry_run or self.settings().dry_run) or self._own_dry_run()

    def _own_dry_run(self) -> bool:
        """Whether this storyline is in the dry run of its own. The first one has none, and its document is not asked."""
        return not self.primary and bool((self.store.base.get(KIND_STORYLINE, self.storyline) or {}).get("dry_run"))

    def now(self) -> datetime:
        return datetime.now(self.place.tz())

    def monotonic(self) -> float:
        """Seconds by a clock that nothing puts forward or back, to tell when the host's was (`AfterOutage`)."""
        return time.monotonic()

    # ------------------------------------------------------------------ HA events
    def on_connection(self, up: bool) -> None:
        self.publisher.reset()  # state-only entities vanish when Home Assistant restarts: post them again
        self.exec.forget_lutron_fades()
        if up:
            self.hands.connected()  # what Home Assistant did while Cadence was away is not known
            self.registries.forget()
            self.registries.read_soon()
            try:
                self.lamps.resume()  # a lamp fade saved before a restart, or under way across a reconnect, carries on
            except Exception:  # noqa: BLE001 — the lamps must never stop the engine from starting
                log.warning("the lamp fade could not be resumed", exc_info=True)
            if self.primary:  # every storyline's scenes, once for the site
                self.mirror.all()  # changed while Cadence was away, or made by scene.create: lost with a restart
        # A Lutron fade is forgotten with the rest (at start-up too: none is tracked across a restart); a lamp fade
        # carries on, and the transition with it.
        if self.look_on.transition and not self.lamps.fading:
            self.look_on.transition = None
            self.kept.save()
        if up:
            cfg = self.ha.config or {}
            self.day_journal.live = True  # the clock reads local time from here on: the journal can record
            self.place.learn(cfg)
            self.outage.connected(self.now())  # (the building's place is known from here on: nothing is judged before it is)
            if self.primary:  # one connection for the whole site: said once
                tzname, lat, lon = cfg.get("time_zone") or "UTC", cfg.get("latitude"), cfg.get("longitude")
                self.activity.log("info", "system", f"Connected to Home Assistant ({tzname}, {lat}, {lon})")
            # The coming days are worked out again with the calendars Home Assistant now answers for: a list made while
            # it was away reads calendar-rule days as the default.
            self.days_ahead.stale()
        elif self.primary:
            self.activity.log("warning", "system", "Lost connection to Home Assistant")
        self.wake()

    # ------------------------------------------------------------------ the look that is on, and changes by hand (`by_hand/`)
    async def end_dry_run(self) -> None:
        """This storyline's own dry run is about to be switched off (`Site.change`, which holds the lock): a manual hold begun
        in it ends first, as nothing real was being held. One begun before it stays. A tick follows while nothing can be
        sent yet: a look that changed under the hold counts as on from it, as every look of a dry run does, and is not sent
        by the first tick after."""
        if not self.hold.in_dry_run():
            return
        self.hold.release("released: it began in the dry run, which is over")
        try:
            await self.tick()
        except Exception:  # noqa: BLE001 — the dry run ends all the same
            log.exception("the last tick of a dry run failed (storyline %s)", self.storyline)

    # ------------------------------------------------------------------ helpers
    # ------------------------------------------------------------------ main loop
    async def run(self) -> None:
        self.activity.log("info", "system", f"Cadence engine starting (dry run: {self.is_dry_run()})")
        while not self._stop:
            # Cleared before the tick, not after: a sensor that changes while the tick runs must start the
            # next one at once, not after the idle wait (someone walking into a dark building is waiting).
            self._wake.clear()
            try:
                async with self._lock:
                    await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("engine tick failed")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=max(5, self.settings().tick_seconds))
            except TimeoutError:
                pass

    def template_outlook(self, s: Settings) -> dict[str, dict]:
        """What changing today to each template would mean, for whoever is about to: whether it runs only when occupied, so that
        nothing comes on until somebody is there."""
        # (no warning of a template that cannot run so: today's tick gives it)
        return {tid: {"occupied_only": self.only_occupied.check(t, None, s)[0] is not None} for tid, t in self.templates().items()}

    async def tick(self) -> None:
        """One look at the building: where it should be now, and what to send for that. Under the site's lock."""
        start = self._begins()  # the time and the settings, the same until the tick is over
        await self.calendars.refresh(start.moment)  # waits: Home Assistant's calendars, when it is time

        # Where the building should be
        day = self.settling.settle(start)  # its template: the rules, the switch, Away
        self.daylight.read(start.moment)  # how light it is
        found = self.timetable.what_runs(start.moment, day.tmpl, day.plan, day.chapters)  # the chapter that runs, and the next
        counts = self.overlays.counting(day, found)  # whose day says "only when occupied"
        day = self.settling.first_decision(day, found, counts)  # a day a rule has just taken may need its look sent
        self._note(day, found)  # the journal, and which template ran

        # What it should look like
        stands = await self.overlays.step(day, found, counts)  # waits: empty, in use, or fading off (which it sends)
        wanted = self.look_wanted.find(day, found, counts, stands)  # the look for the light and for whoever is there
        waits = self.unsent.count(day, found, counts, stands, wanted)  # what counts as on though nothing is sent

        # What is sent
        chosen = self.next_look.choose(start, day, found, stands, wanted, waits)  # what goes out, and why; or nothing
        if chosen.send is not None:
            await self.sender.send(chosen.send)  # waits: the keypad scenes, the lamps, the music

        self._carry_on(start, found, wanted, chosen)  # the lamps, and the lights to watch
        self._report(start, day, found, counts, wanted)  # the status, the pages, Home Assistant

    def _begins(self) -> Start:
        """The time, the settings and the change asked for, taken once; what the last tick left for one tick only is forgotten."""
        moment, mono = Moment(self.settings(), self.now()), self.monotonic()
        self.daylight.sky.cfg = moment.s.sky  # (before the calendars are waited for: settings saved meanwhile put their own there)
        connected = self.ha.connected.is_set()
        swap = self.template_change.take()
        self.ends.quiet_act = None
        self.day_journal.failed_now = False
        return Start(moment, mono, connected, swap)

    def _note(self, day: Settled, found: Found) -> None:
        """What runs, noted in the day journal and in the record of the templates' runs."""
        away, paused = self.away_mode.record is not None, self.switch.paused is not None
        self.day_journal.detect(found.today, found.run, day.tmpl, away=away, paused=paused, started_by=self.starts.started_by)
        self.starts.started_by = {}
        # The swap as away left it: a change "from the next chapter" has its template chosen, not yet running.
        waits = bool(day.swap and day.swap.get("when") == "next_chapter")
        self.template_runs.note(found.today, found.run, day.tmpl, day.plan, paused=paused, waits=waits)

    def _carry_on(self, start: Start, found: Found, wanted: Wanted, chosen: Chosen) -> None:
        """After what was sent: who was seen, the outage, the lights to watch, the lamps, and the music the running row shows."""
        run = found.run
        self.next_look.last_sighting = wanted.seen  # (not before: whoever came on a tick that broke while sending has still just come on the next)
        self.outage.dealt_with(chosen.here)
        if self.look_watch.unwatched:
            look_on = (run.day, run.row.chapter_id, wanted.key, run.chapter.reevaluate) if run is not None else None
            self.look_watch.take_up(start.connected, look_on)
        # Cadence is running the look: a lamp that comes back is sent its level. (The hold as it is now: one can begin while the
        # look is being sent.)
        self.lamps.running = wanted.can_apply and not self.hold.active and not chosen.judging and wanted.in_use
        try:
            self.lamps.ensure_stepping()  # a fade resumed at start-up, before the event loop ran, steps from the first tick
            self.lamps.catch_up()
            self.lamps.say_kept_back()
        except Exception:  # noqa: BLE001 — the lamps must never stop the tick
            log.warning("the lamp fade could not be carried on", exc_info=True)

        if run is not None and not run.carried:
            # The running chapter's row shows the music that was started for it: a condition on a sensor may no
            # longer hold, and the music does not change while the chapter runs. While the chapter's music has not
            # run (Cadence switched off, an empty building, a template change that kept what was playing), the row keeps
            # the music Cadence would run now.
            on, music = self.look_on.music_on(), run.chapter.music
            if on.get("ran") and on.get("key") == f"{run.day.isoformat()}|{run.row.chapter_id}" and music:
                ran = next((c for c in music.choices if c.id == on.get("choice")), None)
                if ran or on.get("choice") is None:
                    run.row.music = self.choices.music_rows(run.chapter, ran)
                    run.row.music_name = self.choices.music_name(ran)
        self.chapter_music.mark_failed(start.moment.day, found.chapters)

    def _report(self, start: Start, day: Settled, found: Found, counts: Counts, wanted: Wanted) -> None:
        """The status as this tick leaves the building, told to the pages and to Home Assistant; and what is kept at a tick's end."""
        run, s, today, now = found.run, start.moment.s, start.moment.day, start.moment.now
        if self.look_on.transition and now >= datetime.fromisoformat(self.look_on.transition["until"]):
            self.look_on.transition = None
            self.kept.save()
        left_in = band(
            run.row if run is not None else None,
            away=self.away_mode.record,
            paused=self.switch.paused is not None,
            presence=self.only_occupied.record,
            fading_out=self.timetable.fading_out(),
            held=self.hold.active,
        )
        self.last_status = self.status.make(
            found,
            run,
            wanted.variant,
            tmpl=day.tmpl,
            motion=wanted.motion,
            motion_entity=wanted.motion_entity,
            occupied=counts.occupied,
            occupied_reason=counts.occupied_reason,
            held=wanted.held,
            transition=self.look_on.transition,
            left_in=left_in,
        )
        # The running chapter's own minimum stay, for the tracker's next reading (the tracker runs before the tick
        # knows which chapter is current, so a new chapter's stay counts from the tick after it came on).
        self.daylight.stay = run.chapter.pace.stay_minutes if run is not None and run.chapter.pace else None
        self.days_ahead.step(today, s, now)
        self.emit({"type": "status", "status": self.last_status.model_dump()})
        self.posting.post(self.last_status, s, day.plan, show=self.show_request, last_command=self.last_command)
        if start.connected and self.ha.connected.is_set() and self.place.known():
            self.outage.note_alive(s)
        if not self.ha.connected.is_set() or self.outage.resend is not None:
            self.outage.note_up(s)
        if self.place.known():  # (else the date may not be the building's yet)
            self.calendars.tidy(today)
            self.rules_today.keep_judged_on(s)

    async def first_status(self) -> EngineStatus | None:
        """The latest status. When nothing has looked at the building yet (a start, or a storyline just added) it is worked out
        now, under the lock: one tick at a time, the site's own passes included."""
        if self.last_status is None:
            async with self._lock:
                if self.last_status is None:  # (unless a tick ran while this waited)
                    await self.tick()
        return self.last_status

    # ------------------------------------------------------------------ swapping today's template
    def save_plan(self, plan: DayPlan) -> None:
        if is_empty(plan):
            self.store.delete(KIND_PLAN, plan.date)
        else:
            self.store.put(KIND_PLAN, plan.date, plan.model_dump())
        self.days_ahead.stale()
