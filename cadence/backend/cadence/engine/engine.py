"""The Cadence engine: decides which chapter and variant the building should be in, and applies it. What notices people changing
things by hand is in `by_hand/`."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import partial
from typing import Any, Literal

from ..config import Options
from ..ha.client import HAClient
from ..migrate import CURRENT as SETTINGS_SCHEMA
from ..migrate import migrate_music, migrate_settings
from ..models import (
    CadenceScene,
    Chapter,
    DayPlan,
    EngineStatus,
    LampGroup,
    LampScene,
    ResolvedChapter,
    Settings,
    Template,
    Variant,
)
from ..services import commands
from ..store import KIND_LAMP_GROUP, KIND_LAMP_SCENE, KIND_PLAN, KIND_RUNTIME, KIND_SCENE, KIND_SETTINGS, KIND_TEMPLATE, Store
from ..storylines import (
    KIND_STORYLINE,
    MAIN,
    StorylineStore,
    SwitchedByHand,
    scoped,
)
from .actions import LUTRON_FADE_FINISHED, LUTRON_FADE_RELEASED, Executor
from .applied import is_record_of, look_sent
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
from .day.settled import Settled
from .day.template_change import Swap, TemplateChange
from .daylight import Daylight
from .ha_scenes import HASceneSync
from .hands import HAND_EVENTS, HandWatch
from .lamp_runner import LampRunner, _night_of
from .mirror import LampSceneMirror
from .overlays.away import AwayMode
from .overlays.only_occupied import LIGHTS_FOUND_ON, OnlyOccupied
from .overlays.overlays import Counts, Overlays, Stands
from .overlays.switch import Switch
from .place import Place
from .publish import COMMAND_EVENT, Publisher
from .quiet import quiet_for
from .registries import Registries
from .reporting.activity import Activity
from .reporting.day_journal import DayJournal, band, minutes
from .reporting.days_ahead import DaysAhead
from .reporting.posting import Posting
from .reporting.status import Status
from .reporting.template_runs import TemplateRuns
from .schedule import (
    add_days,
    has_own_end,
    lets_run,
    next_after,
)
from .sending.after_outage import AfterOutage
from .sending.by_request import ByRequest
from .sending.chapter_music import ChapterMusic
from .sending.fade_off import FadeOff
from .sending.lamp_night import LampNight
from .sending.look_lamps import LookLamps
from .sending.look_on import LookOn
from .sending.sender import Send, Sender
from .sensors import Sensors
from .ties import Asks, Tells
from .timetable.chapter_holds import ChapterHolds
from .timetable.ends import Ends
from .timetable.found import Found, Running
from .timetable.gaps import Gaps
from .timetable.remembered import Remembered
from .timetable.starts import Starts
from .timetable.timetable import Timetable
from .today import Moment, Start, Today
from .wakes import Wakes

log = logging.getLogger(__name__)


def _tagged(emit: Callable[[dict], Any], storyline: str) -> Callable[[dict], Any]:
    """`emit`, with every message saying which storyline it is for."""
    return lambda message: emit({**message, "storyline": storyline})


@dataclass(frozen=True)
class Wanted:
    """The look the running chapter is to have at this moment, and what it was chosen by."""

    variant: Variant | None
    ctx: dict  # what the look was chosen by: the light, motion, asleep, occupied
    held: str | None  # why the look keeps the light level it was chosen with, when that shows
    seen: bool | None  # whether someone is seen on the chapter's own sensor. None: it cannot tell, or a mode has its own idea of motion
    motion: bool | None  # what the look took for motion, and from which sensor
    motion_entity: str | None
    can_apply: bool  # a chapter runs, Cadence is on and Home Assistant is there
    in_use: bool  # not an empty building, nor one fading off
    about_it: bool  # the template change of this tick is about the chapter running
    swap_applies: bool  # ... and it applies now
    fading: bool  # the chapter is fading out to the default beneath, by the mark (`closing`) its record had then
    closing: dict | None
    quiet_act: str | None  # what the chapter's quiet end asks: "close" or "reopen", and who was seen
    seen_by: str | None

    @property
    def key(self) -> str | None:
        return self.variant.key if self.variant else None


@dataclass(frozen=True)
class Again:
    """Whether the look that is on is to go out again."""

    chapter_changed: bool  # it is another chapter's: the one running has its own look to come
    look: Variant | None  # the look to go back to
    why: str | None  # what Activity says before it. None: it does not go out again
    resumed: bool  # for a person's Resume: at once
    after_outage: bool
    at_once: bool  # a chapter that comes on goes at once


@dataclass(frozen=True)
class Chosen:
    """What goes out on a tick, and what held as it was chosen."""

    send: Send | None  # None: nothing does
    here: bool  # Home Assistant has been there since the tick began
    judging: bool  # a change by hand is being judged: to put back, or hold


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
            self._persist_runtime,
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
        # Whether the last tick to get through what it sends saw someone on the running chapter's motion sensor, for the look that
        # comes on at once for someone just seen. None: it could not tell, or there has been none since the start. Not saved.
        self._last_sighting: bool | None = None
        self._wake = wake if wake is not None else asyncio.Event()  # shared, when given, by the engines of one site
        self._task: asyncio.Task | None = None
        self._stop = False
        self._lock = lock if lock is not None else asyncio.Lock()

        # Runtime state (persisted lightly so a restart doesn't re-fire the current chapter)
        rt = store.get(KIND_RUNTIME, "state") or {}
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
            save=lambda: self._persist_runtime(),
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
            waiting=self._wait_for_tick,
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
            put_look_back=self._put_look_back,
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
            put_look_back=self._put_look_back,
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
        self._swap: Swap | None = None  # a template change waiting for the tick that carries it out
        # The next tick connected to Home Assistant puts the running chapter's look back at once: a person's Resume released a hold
        # (`resume_hold`), or Cadence came back on by itself ("look": a chapter that has started since comes on as at any chapter
        # change), or a person switched it on ("chapter": that one at once too, since it can have started hours ago). In memory
        # only: a restart before that tick loses it, and the lights stay as they are.
        self._resumed: Literal["look", "chapter"] | None = None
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

    def _persist_runtime(self) -> None:
        ended = {"ended": self.remembered.ended} if self.remembered.ended else {}  # (none: the record is as 0.22.0 wrote it)
        dry = {"dry_hold": self.hold.dry} if self.hold.in_dry_run() else {}
        off = {"pause": self.switch.stored()} if self.switch.paused is not None else {}  # (none: Cadence is on, as before)
        self.store.put(
            KIND_RUNTIME,
            "state",
            {
                "applied": self.look_on.record,
                "hold": self.hold.stored(),
                "hand": self.telling.hand_change,
                "triggered": self.remembered.triggered,
                "released": self.remembered.released,
                **ended,
                **self.rules_today.kept_switches(),
                **self.fixed_day.kept_words(),
                **self.rules_today.kept_judged_on(),
                **dry,
                **off,
                "music_failed": self.chapter_music.failed,
                "presence": self.only_occupied.stored(),
                "away": self.away_mode.stored(),
                "transition": self.look_on.transition,
                "lamps": self.lamps.dump(),
                "sky": self.daylight.sky.dump(),
                "place": self.place.where,
            },
        )
        self.daylight.saved = self.daylight.sky.dump()
        self.only_occupied.saved = self.only_occupied.record.last_activity if self.only_occupied.record else None
        self.away_mode.saved = self.away_mode.record.last_activity if self.away_mode.record else None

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
            self._persist_runtime()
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

    def resume_hold(self, reason: str) -> None:
        """A person's Resume (the `resume` command from Home Assistant and the cards, or the Now page): the hold ends as with
        `hold.release`, and the running chapter's look is put back at once on the next tick connected to Home Assistant,
        by the path a timed hold takes when its minutes are up, with its limits (that path keeps the chapter's fade). A
        release with no hold in force changes nothing, as before. It never waits for Home Assistant: the tick does the
        sending, as for a template change."""
        held = self.hold.active
        self.hold.release(reason, "resume")
        if held:
            self._put_look_back("look")

    def _put_look_back(self, how: Literal["look", "chapter"] | None) -> None:
        """The next tick connected to Home Assistant puts the look back (see `_resumed`). None: a look just picked by hand stands."""
        self._resumed = how

    # ------------------------------------------------------------------ helpers
    def _passes_for_the_one_on(self, t: Today, tmpl: Template | None, current: ResolvedChapter, *, lit_when_empty: bool) -> bool:
        """Whether the chapter that is current today, of a template a rule has just given the day where none had, would be
        taken for the one that counts as on though its look is not: nothing would be sent. It has that one's id, the template
        is another than the day ran, and that one was only noted (an empty building, never sent), or was sent and the
        building has emptied since, or uses another shared chapter (a duplicated template keeps the ids of its places). The
        same shared chapter already on is left on. The default beneath is no chapter of the template, and is left as it was.
        A chapter that waits for the next one (`deferred`: a template change "from the next chapter") goes on waiting.

        What the day ran is what the last tick ran, not always the default: after the Planner's Reset the same rule takes the
        day again. (No tick since a start: the default, as for any day no rule has.) `lit_when_empty`: the new day does not
        run only when occupied. One that does leaves an emptied building dark, and whoever comes in gets the look."""
        if tmpl is None or not is_record_of(self.look_on.record, t.day, current.chapter_id) or self.look_on.record.get("deferred"):
            return False
        ran = self.last_status.template_id if self.last_status is not None else t.s.default_template_id
        chapter = next((c for c in tmpl.chapters if c.id == current.chapter_id), None)
        if tmpl.id == ran or chapter is None:
            return False
        # (An emptied building that the new day leaves dark too is as it should be, when its look had been sent.)
        if not self.overlays.look_is_on(t.day, current.chapter_id) and (lit_when_empty or not look_sent(self.look_on.record)):
            return True
        raw = self.store.get(KIND_TEMPLATE, ran) if ran else None
        before = next((c for c in Template(**raw).chapters if c.id == chapter.id), None) if raw else None
        return before is not None and before.ref != chapter.ref

    def _sky_quiet(self, now: datetime, chapter: Chapter, nxt: ResolvedChapter | None, s: Settings, ends_at: str | None = None) -> str | None:
        """Why a change of light level must not move the lights right now, else None.
        "transition": a fade Cadence started on purpose is under way (a chapter's, a variant's, a template change's, the
        fade back to the away lights). Once it has landed the look follows the level as it then is, with no extra wait.
        "chapter_end": the next chapter can start within `quiet_end_minutes` (the chapter's own, if it has a pace of its
        own, else the building's), or within this chapter's fade if that is longer; or the running chapter stops being
        current within that time at a moment already known, `ends_at` (its fixed end, or another default taking over at
        midnight), whichever comes first. A waiting end is not known until it comes, and does not count.
        It comes up on the look for the level as it then is, so nothing is lost; a step now would only be a
        second change minutes before the first. A next chapter that is armed and waiting for its condition counts from
        its hard start (`latest`): it could start any moment, but a chapter waiting for motion all day must not keep the
        sky quiet all day. With no hard start, or while a chapter hold keeps this chapter on past the next one's start,
        the end is unknown and the rule does not apply."""
        if self.look_on.transition and now < datetime.fromisoformat(self.look_on.transition["until"]):
            return "transition"
        if self.away_mode.record and self.away_mode.record.state == "returning":
            return "transition"
        if ends_at is not None:  # (only for a chapter with a fixed end, or the default with another after it at midnight)
            quiet = chapter.pace.quiet_end_minutes if chapter.pace else s.sky.quiet_end_minutes
            if datetime.fromisoformat(ends_at) - now < timedelta(minutes=max(quiet, chapter.fade_minutes)):
                return "chapter_end"
        if nxt is not None and self.chapter_holds.active is None:
            armed = nxt.start is None and now >= datetime.fromisoformat(nxt.nominal)
            ends = nxt.latest if armed else nxt.start or nxt.nominal
            quiet = chapter.pace.quiet_end_minutes if chapter.pace else s.sky.quiet_end_minutes
            if ends and datetime.fromisoformat(ends) - now < timedelta(minutes=max(quiet, chapter.fade_minutes)):
                return "chapter_end"
        return None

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
        day = self._settle(start)  # its template: the rules, the switch, Away
        self.daylight.read(start.moment)  # how light it is
        found = self.timetable.what_runs(start.moment, day.tmpl, day.plan, day.chapters)  # the chapter that runs, and the next
        counts = self.overlays.counting(day, found)  # whose day says "only when occupied"
        day = self._first_decision(day, found, counts)  # a day a rule has just taken may need its look sent
        self._note(day, found)  # the journal, and which template ran

        # What it should look like
        stands = await self.overlays.step(day, found, counts)  # waits: empty, in use, or fading off (which it sends)
        wanted = self._find_wanted(day, found, counts, stands)  # the look for the light and for whoever is there
        waits = self._count_unsent(day, found, counts, stands, wanted)  # what counts as on though nothing is sent

        # What is sent
        chosen = self._choose(start, day, found, stands, wanted, waits)  # what goes out, and why; or nothing
        if chosen.send is not None:
            await self.sender.send(chosen.send)  # waits: the keypad scenes, the lamps, the music

        self._carry_on(start, found, wanted, chosen)  # the lamps, and the lights to watch
        self._report(start, day, found, counts, wanted)  # the status, the pages, Home Assistant

    def _begins(self) -> Start:
        """The time, the settings and the change asked for, taken once; what the last tick left for one tick only is forgotten."""
        moment, mono = Moment(self.settings(), self.now()), self.monotonic()
        self.daylight.sky.cfg = moment.s.sky  # (before the calendars are waited for: settings saved meanwhile put their own there)
        connected = self.ha.connected.is_set()
        swap, self._swap = self._swap, None
        self.ends.quiet_act = None
        self.day_journal.failed_now = False
        return Start(moment, mono, connected, swap)

    def _settle(self, start: Start) -> Settled:
        """The template the building runs now: what the rules say of the day, then the switch, then Away."""
        moment, swap = start.moment, start.swap
        day, s = moment.day, moment.s
        # A named condition switched by hand for today judges the day first, whatever the time (rule 15).
        comes = self.rules_today.switch_step(moment, swap["when"] if swap else None)
        taken = False
        if comes is None:
            taken = self.rules_today.scan(moment)
            if taken:
                self.exec.cancel_all_fades()
            else:
                comes = self.rules_today.judge_again(moment, swap["when"] if swap else None)
        if comes and swap is None:
            # Today's decision was replaced: the new template comes in as a template changed by hand does (`template_change.ask`),
            # from its next chapter today, or at once when it has none still to start today; a person's own change on this
            # tick keeps what they asked for.
            swap = self._rules_change(self.decision.template_for(day, s), comes)
        # Today's own chapters, now that the rules have had their say: what the building runs, unless it is on away lights (below).
        # From them it is judged whether Cadence is switched off, before anything asks.
        tmpl, plan, chapters = self.rows.resolve(day, s)
        self.switch.judge(moment, chapters)
        # Away mode: step the period first. It decides which template the building runs on right now.
        move = self.away_mode.step(moment)
        on_away = self.away_mode.look() is not None
        if move:
            if swap:
                swap["outcome"] = "away"
            swap = {"when": "now", "music": "auto", "changed": True, "away": True, **move}
        elif swap and on_away:
            swap["outcome"] = "away"  # the choice is saved; the away lights stay until someone is there
            swap = None
        if on_away:
            tmpl, plan, chapters = self.rows.resolve(day, s, live=True)
        self.choices.enrich_music(chapters, {c.id: c for c in self.rows.chapters_for(day, s, live=True)}, day, s)
        self.fixed_day.compare(moment, plan)  # (what the day runs is settled: what the calendar would now give is only said)
        return Settled(moment, tmpl, plan, chapters, swap, taken, on_away)

    def _first_decision(self, day: Settled, found: Found, counts: Counts) -> Settled:
        """The day as it was settled; with a template change when a rule has just taken it and nothing would be sent for that. A first
        decision needs none as a rule: its chapter comes on because it is another than the one on. One the tick could not tell from
        that comes in at once, by the change a replaced decision with nothing left to start makes."""
        if not day.taken or day.swap is not None or day.on_away or found.run is None or found.carried:
            return day
        if not self._passes_for_the_one_on(found.today, day.tmpl, found.run.row, lit_when_empty=counts.pcfg is None):
            return day
        return replace(day, swap=self._rules_change(day.tmpl, "now"))

    def _note(self, day: Settled, found: Found) -> None:
        """What runs, noted in the day journal and in the record of the templates' runs."""
        away, paused = self.away_mode.record is not None, self.switch.paused is not None
        self.day_journal.detect(found.today, found.run, day.tmpl, away=away, paused=paused, started_by=self.starts.started_by)
        self.starts.started_by = {}
        # The swap as away left it: a change "from the next chapter" has its template chosen, not yet running.
        waits = bool(day.swap and day.swap.get("when") == "next_chapter")
        self.template_runs.note(found.today, found.run, day.tmpl, day.plan, paused=paused, waits=waits)

    def _find_wanted(self, day: Settled, found: Found, counts: Counts, stands: Stands) -> Wanted:
        """The look for the light and for whoever is there. Only a question: nothing is said, saved or sent."""
        run, swap, s = found.run, day.swap, day.moment.s
        # Whether this tick's template change is about the chapter running. A change of today's template is not about one still
        # running from yesterday; a change Away makes is, whatever the hour: the building is moving to another template altogether.
        about_it = bool(swap and (not found.carried or swap.get("away")))
        can_apply = run is not None and self.switch.paused is None and self.ha.connected.is_set()
        swap_applies = about_it and can_apply and swap["when"] == "now"
        seen, motion, motion_entity = self._who_is_there(found, counts, stands, s)
        in_use = stands.presence is None or stands.presence.state == "in_use"
        fading = self.timetable.fading_out()
        closing = self.look_on.record["closing"] if fading else None
        # What this tick sends for the running chapter's end "when the building is quiet" (`ends.arm`): the fade-out to the default
        # beneath ("close"), or the look back ("reopen", with who was seen). Nothing beside another look that goes out: a
        # template change, someone who just walked in.
        quiet_act: str | None = None
        seen_by: str | None = None
        if can_apply and in_use and swap is None and not stands.pickup:
            quiet_act, seen_by = self._quiet_end_asks(run, fading)
        # The sky is held back: during a deliberate fade, or near the chapter's end, the running chapter's look keeps
        # the light level it was chosen with. Only the level: motion, asleep and occupied still change the look at once.
        # A look that is not on yet is not held: a new chapter, a template change, someone walking into an empty
        # building get the look for the sky as it is now, and so do a fade-out and a look that comes back from one.
        held: str | None = None
        if run is not None and not swap_applies and not stands.pickup and quiet_act is None:
            held = self._sky_held(found, day.moment)
        ctx = {**self.daylight.context(self.daylight.sky.state), "motion": motion, "asleep": found.today.asleep, "occupied": counts.occupied}
        live_ctx = ctx
        if held:
            ctx = {**ctx, **self.daylight.context(self.look_on.record["sky"])}
        variant = self.choices.look(run.chapter, run.row.forced_variant, ctx, run.day, s) if run is not None else None  # judged for its own day
        if held:
            # Now says "holding" only when it changes something people would see: the live level would choose another
            # look, and the building's lights are on (run only when occupied keeps them off while it is empty).
            live = self.choices.look(run.chapter, run.row.forced_variant, live_ctx, run.day, s)
            if (live.key if live else None) == (variant.key if variant else None) or not in_use:
                held = None
        return Wanted(
            variant=variant,
            ctx=ctx,
            held=held,
            seen=seen,
            motion=motion,
            motion_entity=motion_entity,
            can_apply=can_apply,
            in_use=in_use,
            about_it=about_it,
            swap_applies=swap_applies,
            fading=fading,
            closing=closing,
            quiet_act=quiet_act,
            seen_by=seen_by,
        )

    def _who_is_there(self, found: Found, counts: Counts, stands: Stands, s: Settings) -> tuple[bool | None, bool | None, str | None]:
        """What the looks take for motion: the building in use, or a visit, in the two modes; else whether someone is seen on the
        chapter's own sensor, which nobody asks in the modes (`seen`, the first, is None then, as when the sensor cannot tell). The
        last: the sensor asked."""
        if stands.presence:
            return None, stands.presence.state == "in_use", self.sensors.label(counts.pcfg.sensor, s)
        if self.away_mode.record:
            return None, self.away_mode.record.state == "visit", self.sensors.label(s.away.sensor, s)
        seen, motion_entity = self.sensors.motion(s, found.run.chapter if found.run is not None else None)
        return seen, seen, motion_entity

    def _quiet_end_asks(self, run: Running, fading: bool) -> tuple[str | None, str | None]:
        """What the running chapter's quiet end asks of this tick, and who was seen. Nothing for a chapter that waits for the next one,
        whose look was never sent, unless it is fading out."""
        record = self.look_on.record
        if is_record_of(record, run.day, run.chapter.id) and record.get("deferred") and not fading:
            return None, None
        quiet_act, seen_by = self.ends.quiet_act or (None, None)
        if fading and quiet_act is None and not self.hold.active and (run.chapter.end is None or run.chapter.end.kind != "quiet"):
            quiet_act = "reopen"  # a fade-out belongs to a quiet end: this chapter's was taken away or changed meanwhile
        return quiet_act, seen_by

    def _sky_held(self, found: Found, moment: Moment) -> str | None:
        """Why the look that is on keeps the light level it was chosen with (`_sky_quiet`), else None."""
        run, record, beneath = found.run, self.look_on.record or {}, found.beneath
        if not (
            run.chapter.reevaluate
            and isinstance(record.get("sky"), str)  # (a look applied before light levels were remembered: not held)
            and self.daylight.sky.cfg.index(record["sky"]) is not None  # (a level since taken out of Settings: not held)
            and is_record_of(record, run.day, run.chapter.id)
            and look_sent(record)
        ):
            return None
        # When the running chapter stops being current, if that is known and may come before the next start: its fixed end,
        # or another default taking over at midnight. None for a chapter with no end (the next start alone counts).
        ends_at = run.row.end
        if beneath is not None and beneath.running is not None and beneath.next is not None:
            ends_at = beneath.next["at"]
        return self._sky_quiet(moment.now, run.chapter, found.nxt, moment.s, ends_at)

    def _count_unsent(self, day: Settled, found: Found, counts: Counts, stands: Stands, wanted: Wanted) -> str | None:
        """What counts as on though nothing is sent: the chapter of an empty building, and a template change that does not apply now.
        Returns why a change that would apply waits for the sensors: "empty", "fading_off", "quiet", or None."""
        run, swap, presence = found.run, day.swap, stands.presence
        # A template change into a day that runs only when occupied lets the sensors decide. It comes up only when the
        # building is in use: not into an empty building (whoever walks in gets it at once), not over a fade-off (it
        # carries on), and not over lights found on with nobody on the sensors (they get the usual quiet time, under a
        # hold, as when run only when occupied starts on a lit building). Why it waits is the swap's outcome.
        waits: str | None = None
        if presence and wanted.swap_applies:
            if presence.state in ("empty", "fading_off"):
                waits = presence.state
            elif self.only_occupied.hold_wanted:
                waits = "quiet"
        if swap and self.only_occupied.record and self.only_occupied.record.awaits_arrival:
            self.only_occupied.record.awaits_arrival = False  # a later switch settles what an earlier one left waiting
            self._persist_runtime()
        if run is not None:
            # (a night with a start marked after midnight: the row marked so that comes next, if one does)
            self.lamp_night.at_change(run.row, run.day.isoformat(), found.night, day.moment.day)
        if presence and run is not None and (presence.state != "in_use" or self.only_occupied.hold_wanted):
            # Nothing is sent to an empty building, and lights someone set by hand are theirs: the chapter
            # counts as current without being applied, so it is neither applied late nor releases their hold.
            music: dict | None = None
            if waits and swap and swap["changed"]:
                # The new template's chapter, even with the old one's id (Duplicate keeps them): its look is the one
                # counted as current, and its music is left for whoever comes in, unless the switch keeps what plays.
                music = {**self.look_on.music_on(), "key": f"{run.day.isoformat()}|{run.row.chapter_id}" if swap["music"] == "keep" else None}
            self.look_on.note_current(run, wanted.variant, day.moment.now, wanted.ctx["sky"], music=music)
        if self.only_occupied.hold_wanted:  # (after the chapter is noted: a hold on one not noted yet would end at once, as at a new chapter)
            reason, self.only_occupied.hold_wanted = self.only_occupied.hold_wanted, None
            if presence:
                self.hold.begin(reason, by_hand=reason != LIGHTS_FOUND_ON)
        if swap and not wanted.swap_applies:
            self._not_applied_now(day, found, counts, wanted)
        return waits

    def _not_applied_now(self, day: Settled, found: Found, counts: Counts, wanted: Wanted) -> None:
        """A template change that does not apply now: what counts as on from here, and what came of the change."""
        run, swap, now = found.run, day.swap, day.moment.now
        # It never rewrites or forgets the record of a chapter it is not about and whose look is on (`Overlays.look_is_on`, as
        # the tick began): that chapter goes on as it was. A chapter of yesterday's is one, and so is a default beneath that is
        # still the day's default after the change.
        dflt = found.today.dflt
        keeps_record = counts.look_was_on and (not wanted.about_it or (dflt is not None and run.chapter.id == dflt.id))
        if not wanted.can_apply:
            swap["outcome"] = "off" if self.switch.paused is not None else "disconnected" if not self.ha.connected.is_set() else "nothing"
            if swap["changed"] and swap["outcome"] != "nothing" and not keeps_record:
                # Not applied now. Forget what was applied, so the new template's look comes up as soon as
                # Cadence can act again, even when its chapter has the same id as the old one.
                self.look_on.record = None
                self._persist_runtime()
            return
        # From the next chapter, or the new template has not started yet today: the chapter counts as current without being
        # applied, and stays that way through variant changes until a chapter starts. Nothing is sent, so a fade-out of it that
        # is under way goes on, and the record still says so.
        if not keeps_record:
            self.look_on.record = {
                "date": run.day.isoformat(),
                "chapter_id": run.row.chapter_id,
                "variant_key": wanted.key,
                "at": now.isoformat(),
                "scenes": [],
                "music": self.look_on.music_on(),
                "deferred": True,
                **({"closing": wanted.closing} if wanted.fading else {}),
            }
            self._persist_runtime()
        if not run.carried:
            swap["outcome"] = "next_chapter"
            if upcoming := self._takes_over_at(day, found):
                start = datetime.fromisoformat(upcoming.start).strftime("%H:%M") if upcoming.start else None
                swap["next"] = {"name": upcoming.name, "start": start}
            return
        swap["outcome"] = "not_started"
        if next_after(found.chapters, now) is None and (
            has_own_end(run.row) or self.defaults.picks_default(self.defaults.pick_of_no_template(), day.moment.s)
        ):
            # Nothing of today's is still to start: what is on from yesterday runs on, to its own end when it has one, and only
            # then what is beneath today, if anything. (A storyline with neither an end nor a default is told what it was.)
            swap.update(outcome="runs_on", runs_on={"name": run.row.name, "ends": has_own_end(run.row)})

    def _takes_over_at(self, day: Settled, found: Found) -> ResolvedChapter | None:
        """Where a new template takes over: its own next chapter today (the answer names it)."""
        now = day.moment.now
        upcoming = next_after(found.chapters, now)
        if upcoming is None or not upcoming.tail:
            return upcoming
        # A row marked after midnight starts tomorrow, and runs only if tomorrow lets it: the new template does not
        # take over at it otherwise, and the answer says "from the next chapter".
        after = self.rows.resolve(add_days(day.moment.day, 1), day.moment.s, live=True)[2]
        later = (r for r in found.chapters if r.tail and r.enabled and datetime.fromisoformat(r.start or r.nominal) > now)
        return next((r for r in later if lets_run(r, after)), None)

    def _look_again(self, start: Start, day: Settled, found: Found, wanted: Wanted, *, here: bool, judging: bool) -> Again:
        """Whether the chapter changed, and whether its look is to go out again. A hold that is over is released here."""
        run, now = found.run, start.moment.now
        # Chapter boundary => release a hold
        chapter_changed = run is not None and not is_record_of(self.look_on.record, run.day, run.row.chapter_id)
        # (Not on a first start, before Home Assistant has ever said where the building is: the clock is UTC then,
        # and the chapter it names is not the building's.)
        hold_over = chapter_changed and self.place.known()
        # A timed hold (a chapter that holds for a set time) also ends when its minutes are up. The lights then fade back
        # to the chapter's look, by the same path and on the same conditions as any look. While Home Assistant is
        # not connected (the first tick after a start runs before it is) the hold waits, so the fade back is not lost.
        timed_out = bool(
            self.hold.timed and self.hold.until and now >= datetime.fromisoformat(self.hold.until) and self.ha.connected.is_set()
        )
        why: str | None = None
        resumed = at_once = False
        if self.hold.active and hold_over:
            self.hold.release("released at chapter change", "chapter")
        elif self.hold.active and timed_out:
            since, until = self.hold.since, self.hold.until
            self.hold.release("timeout elapsed", "timeout")
            lasted = (datetime.fromisoformat(until) - datetime.fromisoformat(since)).total_seconds() / 60 if since and until else 0
            why = f"Hold over after {round(lasted, 1):g} minutes: fading back to "
        if self._resumed and self.ha.connected.is_set():
            # A person's Resume since the last tick (`resume_hold`), or Cadence is on again (`Switch.on`): the look goes back by the
            # fade back's path, on the same conditions (a hold begun again since is one of them), but at once, as a look
            # applied by hand is. When the chapter changed meanwhile its own look comes up, as at any chapter change, and at once
            # only for a person who switched Cadence on. Taken once; while Home Assistant is not connected it waits, as a timed
            # hold's end does.
            at_once, self._resumed = self._resumed == "chapter", None
            if not chapter_changed:
                why, resumed = "Resumed: back to ", True
        # After an outage the look goes out again by the fade back's path, on the same conditions, once its keypads are
        # there. What sends a look of its own on this tick, or is to, ends that: a hold's end, a Resume, a template change, or a
        # chapter that changed meanwhile, whose own look comes up as at any chapter change. So does a fade-out: the default's
        # look goes out when it is over, as after a restart.
        look = self._look_to_go_back_to(run, wanted.variant) if run is not None else None
        ended = chapter_changed or day.swap is not None or why is not None or wanted.fading
        after_outage = self.outage.look_again(start.moment.s, now, look, mono=start.mono, here=here, ended=ended, judging=judging)
        return Again(chapter_changed, look, after_outage or why, resumed=resumed, after_outage=after_outage is not None, at_once=at_once)

    def _choose(self, start: Start, day: Settled, found: Found, stands: Stands, wanted: Wanted, waits: str | None) -> Chosen:
        """What goes out on this tick, if anything. A hold that it ends is released here, just before it is sent."""
        judging = self.keypad_changes.judging_to_put_back
        here = start.connected and self.ha.connected.is_set()
        again = self._look_again(start, day, found, wanted, here=here, judging=judging)
        return Chosen(self._goes_out(day, found, stands, wanted, waits, again, judging), here=here, judging=judging)

    def _goes_out(
        self, day: Settled, found: Found, stands: Stands, wanted: Wanted, waits: str | None, again: Again, judging: bool
    ) -> Send | None:
        """The first of the six that fits."""
        fades_to, of = self.ends.default_beneath(found.today, found.night) if wanted.quiet_act == "close" else (None, None)
        if wanted.swap_applies and waits:
            self._change_waits(day.swap, stands, waits)
            return None
        if wanted.swap_applies:
            return self._for_a_change(day, found, wanted)
        if wanted.can_apply and stands.pickup:
            return self._for_an_arrival(found, stands.pickup, wanted)
        if fades_to is not None:
            return self._fade_out(day, found, wanted, again, fades_to, of)
        if wanted.quiet_act == "reopen" and (wanted.seen_by or not self.hold.active):
            return self._back_from_a_fade_out(found, wanted, again)
        if not wanted.can_apply or not wanted.in_use or self.hold.active or wanted.fading:
            # (While the chapter fades out none of its looks is sent but the one brought back above: not a new look of it, nor
            # the one a hold's end or a Resume puts back, for a keypad pressed in the moment the fade-out was being sent.)
            return None
        if (self.look_on.record or {}).get("deferred") and not again.chapter_changed:
            return None  # a swap "from the next chapter"
        return self._the_look_again(day, found, wanted, again) if again.why else self._a_new_look(day, found, wanted, again, judging)

    def _change_waits(self, swap: Swap, stands: Stands, waits: str) -> None:
        """A template change that waits for the sensors: nothing is sent and a manual hold stays ("empty", "fading_off" or "quiet")."""
        swap["outcome"] = waits
        if stands.presence and waits == "quiet" and swap["changed"] and stands.started:
            # Lights found on as the switch started run only when occupied: the hold just begun is the switch's,
            # and the first person seen gets the new look (`OnlyOccupied.step`).
            stands.presence.awaits_arrival = True
            self._persist_runtime()
            swap["arrival"] = True
        elif waits == "quiet" and not stands.started:
            swap["by_hand"] = True  # someone switched or touched a light: the hold is theirs, and is left alone

    def _for_a_change(self, day: Settled, found: Found, wanted: Wanted) -> Send:
        """The look for a template change. (Someone who walked in on this tick gets it here too, with the fade that was asked for.)"""
        run, swap = found.run, day.swap
        if self.hold.active:
            if swap.get("away"):
                self.hold.release("released by away mode", "away")
            else:
                self.hold.release("released by template change", "template")
        # music auto: when the new chapter's music is what already plays, it is left playing
        music = run.chapter.music
        actions = music.actions(self.choices.music(run.chapter, run.day, day.moment.s, live=True)) if music else []
        same_music = self.chapter_music.signature(actions) == self.look_on.music_on().get("sig")
        keep_music = swap["music"] == "keep" or (swap["music"] == "auto" and same_music)
        swap.update(outcome="applied", chapter=run.row.chapter_id, variant=wanted.key)
        return Send(
            found.today,
            run,
            wanted.variant,
            entering_chapter=True,
            ctx=wanted.ctx,
            fade_seconds_override=swap["fade_seconds"],
            music="keep" if keep_music else "run",
            prefix=swap.get("prefix") or "Template change → ",
            transition=swap.get("transition", True),
        )

    def _for_an_arrival(self, found: Found, pickup: str, wanted: Wanted) -> Send:
        """The look for a building that has just come into use."""
        if self.hold.active:
            self.hold.release("released: the building is in use again", "in_use")
        self.day_journal.event("lights_on", cause=pickup)  # (before the look, as the journal has it)
        return Send(found.today, found.run, wanted.variant, entering_chapter=True, ctx=wanted.ctx, quick=True, prefix=f"In use ({pickup}) → ")

    def _fade_out(self, day: Settled, found: Found, wanted: Wanted, again: Again, fades_to: Chapter, of: date) -> Send:
        """The building has been quiet for the end's minutes: the lights fade to the default beneath, over its own fade. The
        chapter is still the one on until that is over, and the record says so (`closing`)."""
        run, s, now = found.run, day.moment.s, day.moment.now
        if self.hold.active:
            self.hold.release("released: the building is quiet", "quiet")
        quiet = quiet_for(run.chapter.end) / timedelta(minutes=1)
        fade = self.ends.fade_out_to(fades_to, s)
        was_on = wanted.key if again.chapter_changed else self.look_on.record.get("variant_key")  # (the chapter's look, which the record keeps)
        return Send(
            found.today,
            replace(run, chapter=fades_to, day=of),  # (the default's look, under the row of the chapter that fades out)
            self.choices.look(fades_to, None, wanted.ctx, of, s),
            entering_chapter=True,
            ctx=wanted.ctx,
            music="keep",
            prefix=f"'{run.row.name}' has been quiet for {quiet:g} min: fading to ",
            closing={"chapter_id": run.row.chapter_id, "variant_key": was_on, "until": (now + fade).isoformat()},
            then=("fading_off", {"quiet": minutes(quiet), "fade": minutes(fade / timedelta(minutes=1))}),
        )

    def _back_from_a_fade_out(self, found: Found, wanted: Wanted, again: Again) -> Send:
        """The look back from the fade-out to the default beneath. Someone seen ends a manual hold, as someone who walks in does. When
        nobody was, and it is the chapter's end that is gone, the look waits for the hold, also for one that began on this very tick."""
        run, seen_by = found.run, wanted.seen_by
        if self.hold.active:
            self.hold.release("released: the building is in use again", "in_use")
        why = f"Someone is here ({seen_by})" if seen_by else f"'{run.row.name}' no longer ends when the building is quiet"
        return Send(
            found.today,
            run,
            again.look,
            entering_chapter=True,
            ctx=wanted.ctx,
            music="keep",
            quick=True,
            prefix=f"{why}: back to ",
            then=("lights_on", {"cause": seen_by}) if seen_by else None,
        )

    def _the_look_again(self, day: Settled, found: Found, wanted: Wanted, again: Again) -> Send | None:
        """The hold's minutes are up, a person resumed, or Cadence is back after an outage: the chapter's look again, its
        music left as it is; at the chapter's own fade, but at once for a person's Resume (`quick`: only the fade and
        what follows from it, the slow fade's `transition`, change; it is not a look applied by hand), and after an
        outage over what is left of the look's own fade when it would still be under way."""
        record = self.look_on.record or {}
        if record.get("noted"):
            return None  # never on (an empty building, a template change that waited): there is nothing to go back to
        # (a chapter with no look of its own fades the lamps of the default beneath: None is that look)
        same = (again.look.key if again.look else None) == record.get("variant_key")
        left = self._look_fade_left(day.moment.now) if again.after_outage and same else None
        returning = self.away_mode.record is not None and self.away_mode.record.state == "returning"
        return Send(
            found.today,
            found.run,
            again.look,
            entering_chapter=True,
            ctx=wanted.ctx,
            music="keep",
            quick=again.resumed,
            prefix=again.why,
            fade_left=left,
            transition=not (left and returning),  # (the fade back to the away lights has its own state)
        )

    def _a_new_look(self, day: Settled, found: Found, wanted: Wanted, again: Again, judging: bool) -> Send | None:
        """The look of a chapter that comes on, or another look of the one running."""
        run = found.run
        if not again.chapter_changed:
            # (While a change on a chapter that puts its lights back is judged, no new look of the chapter is sent,
            # as none would be under the hold a chapter that holds begins at once.)
            if self.look_on.record.get("variant_key") == wanted.key or judging or not run.chapter.reevaluate:
                return None
        if self.outage.resend is not None:
            return None  # (while the look to send again after an outage waits, neither: the look that goes out then is the one wanted then)
        # A change of look inside the running chapter goes at once, as for whoever walks in, when someone is seen now,
        # nobody was at the last tick, and the look would be another with nobody seen. Any other change, and a chapter
        # that comes on, takes the chapter's fade. It compares with the last tick, not with when the look was chosen:
        # people come and go without the look changing. The last tick must have found nobody. One that could not tell
        # (none yet after a start, Home Assistant away, a sensor not answering, a mode that had its own idea of motion)
        # does not say that anyone has just come: someone found by the first tick that can tell gets the look at the
        # chapter's pace, and once a tick has found nobody, whoever comes next gets it at once.
        just_seen = False
        if wanted.seen is True and self._last_sighting is False and not again.chapter_changed:
            unseen = self.choices.look(run.chapter, run.row.forced_variant, {**wanted.ctx, "motion": False}, run.day, day.moment.s)
            just_seen = (unseen.key if unseen else None) != wanted.key
        quick = just_seen or again.at_once
        return Send(found.today, run, wanted.variant, entering_chapter=again.chapter_changed, ctx=wanted.ctx, quick=quick)

    def _carry_on(self, start: Start, found: Found, wanted: Wanted, chosen: Chosen) -> None:
        """After what was sent: who was seen, the outage, the lights to watch, the lamps, and the music the running row shows."""
        run = found.run
        self._last_sighting = wanted.seen  # (not before: whoever came on a tick that broke while sending has still just come on the next)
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
            self._persist_runtime()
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

    def _look_to_go_back_to(self, run: Running, variant: Variant | None) -> Variant | None:
        """The look a fade back sends: the one the tick picks now (`variant`), but on a chapter that does not change look while
        it runs the look it had."""
        if not run.chapter.reevaluate and is_record_of(self.look_on.record, run.day, run.chapter.id):
            return next((v for v in run.chapter.variants if v.key == self.look_on.record.get("variant_key")), variant)
        return variant

    def _look_fade_left(self, now: datetime) -> float | None:
        """Seconds left of the fade of the look that is on, had nothing come between; None when it would be over. Known across
        a lost connection and a restart, which both clear `transition`: from the `applied` record (`fade_ends`, kept while the
        look is sent again after an outage), or, for a look from before the setting was on, from its lamps' saved fade."""
        raw = (self.look_on.record or {}).get("fade_ends")
        try:
            left = (datetime.fromisoformat(raw) - now).total_seconds() if raw else None
        except (TypeError, ValueError):
            left = None
        if left is None and self.lamps.fade is not None:
            left = self.lamps.fade.ends - self.lamps.clock()
        return left if left is not None and left > 0 else None


    # ------------------------------------------------------------------ swapping today's template
    def _wait_for_tick(self, change: Swap | None) -> None:
        """A template change waits for the tick that carries it out (None: it has been)."""
        self._swap = change

    def _rules_change(self, after: Template | None, when: str) -> Swap:
        """A template change the rules make on this tick, said, as the tick carries out one a person asks for (`_swap`)."""
        self.day_journal.say_template(after, when)
        return {"when": when, "music": "auto", "fade_seconds": None, "changed": True}

    def save_plan(self, plan: DayPlan) -> None:
        if is_empty(plan):
            self.store.delete(KIND_PLAN, plan.date)
        else:
            self.store.put(KIND_PLAN, plan.date, plan.model_dump())
        self.days_ahead.stale()
