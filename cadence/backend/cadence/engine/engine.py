"""The Cadence engine: one look at the building at a time (`Engine.tick`), read from top to bottom, by the parts that `parts.py` makes."""

from __future__ import annotations

import asyncio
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
from .by_hand.hands import HAND_EVENTS
from .day.plan_edits import is_empty
from .day.settled import Settled
from .overlays.overlays import Counts
from .parts import Parts, build
from .reporting.day_journal import band
from .reporting.publish import COMMAND_EVENT
from .sending.actions import LUTRON_FADE_FINISHED, LUTRON_FADE_RELEASED
from .sending.ha_scenes import HASceneSync
from .sending.look_wanted import Wanted
from .sending.next_look import Chosen
from .timetable.found import Found
from .today import Moment, Start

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
        self.ha = ha
        self.store = scoped(store, storyline)
        self.opts = opts
        self.emit = emit if storyline == MAIN else _tagged(emit, storyline)
        self.storyline = storyline
        self.primary = storyline == MAIN  # says the lines about the whole site, and runs what is done once for it
        self.removed = False  # its storyline was removed (`leave`): it sends, writes and says nothing any more
        self.lock = lock if lock is not None else asyncio.Lock()  # one tick at a time, over every engine of a site
        self._wake = wake if wake is not None else asyncio.Event()  # shared, when given, by the engines of one site
        # The site's other engines, asked for when Away, which is the site's, is added or sent to (a lone engine: none).
        self.others: Callable[[], Iterable[Engine]] = others or (lambda: ())
        self.running: set[str] | None = None  # the storylines the site built an engine for; None: not built by a site
        self.last_status: EngineStatus | None = None
        self.last_command: dict | None = None  # result of the latest cadence_command, mirrored on sensor.cadence_status
        self.show_request: dict | None = None  # last "show the card" request, mirrored on sensor.cadence_status
        self.command_tasks: set[asyncio.Task] = set()
        music_notes: list[str] = []
        if self.primary:  # once for the site: a storyline made after these migrations has no older documents
            migrate_settings(self.store)
            music_notes = migrate_music(self.store)  # music saved inside looks moves to the chapters
        self._take_parts(build(self, scene_sync=scene_sync, switches=switches))
        self._listen()  # last, so that an engine that cannot be built leaves no listener behind
        for note in music_notes:  # the upgrade that moved music from the looks to the chapters, said once
            self.activity.log("info", "music", note)

    def _take_parts(self, parts: Parts) -> None:
        """What the engine is made of, by the folder each part is in. `parts.py` makes them."""
        # The building round it
        self.place = parts.place  # where the building is: its time zone and its sun
        self.daylight = parts.daylight  # how light it is outside
        self.sensors = parts.sensors  # what a sensor, or a group of them, says
        self.registries = parts.registries  # Home Assistant's entity and device lists: what is the Lutron system's, who a user is
        self.switches = parts.switches  # the named conditions switched by hand, by date: the site's
        self.wakes = parts.wakes  # which changes in Home Assistant the tick must hear of at once
        # day/: which template the day runs
        self.calendars = parts.calendars  # Home Assistant's calendars, as last read
        self.conditions = parts.conditions  # a day's named conditions, judged
        self.choices = parts.choices  # which look and which music a chapter gets
        self.decision = parts.decision  # which template a day runs, and why
        self.defaults = parts.defaults  # the default beneath a day
        self.rows = parts.rows  # a day's chapters with their times
        self.rules_today = parts.rules_today  # today given to a rule, and judged again
        self.fixed_day = parts.fixed_day  # a day that is fixed, held against what the calendars would now give it
        self.template_change = parts.template_change  # a person's change of the template
        self.settling = parts.settling  # which template the building runs now: the rules, the switch and Away asked in turn
        # timetable/: which chapter runs
        self.remembered = parts.remembered  # what has started, let go or ended, over a restart
        self.chapter_holds = parts.chapter_holds  # a chapter that keeps the next one waiting
        self.ends = parts.ends  # a chapter's own end
        self.starts = parts.starts  # a chapter that waits for a sensor, or comes early by the light
        self.gaps = parts.gaps  # what runs when no chapter does
        self.timetable = parts.timetable  # what runs at this moment, in one answer
        # by_hand/: a person changing the lights
        self.hands = parts.hands  # where a change to the lights came from: a wall control, or something done through Home Assistant
        self.look_watch = parts.look_watch  # the keypad lights and the lights of the look that is on
        self.keypad_changes = parts.keypad_changes  # a change to the look's keypad lights or Lutron lights
        self.lamp_changes = parts.lamp_changes  # a lamp changed at its switch, or by somebody's lamp scene
        self.telling = parts.telling  # a change by hand in plain words
        self.hold = parts.hold  # the manual hold
        self.put_back = parts.put_back  # the lights put back
        # overlays/: what stands between the look and the lights
        self.switch = parts.switch  # Cadence's one switch
        self.only_occupied = parts.only_occupied  # run only when occupied: empty, in use or fading off
        self.away_mode = parts.away_mode  # the away periods
        self.overlays = parts.overlays  # the four asked in one order
        # sending/: what goes out
        self.look_wanted = parts.look_wanted  # the look the chapter is to have at this moment
        self.unsent = parts.unsent  # what counts as on though nothing is sent
        self.look_back = parts.look_back  # whether the look that is on goes out again
        self.next_look = parts.next_look  # what goes out on this tick, if anything
        self.sender = parts.sender  # sends a look
        self.by_request = parts.by_request  # a look applied by hand, a scene tried
        self.look_on = parts.look_on  # the look that is on, as last sent
        self.look_lamps = parts.look_lamps  # every lamp's level for a look
        self.chapter_music = parts.chapter_music  # a chapter's music
        self.fade_off = parts.fade_off  # the lights going off as the building empties
        self.lamp_night = parts.lamp_night  # when the night ends for the lamps left alone
        self.outage = parts.outage  # how long Cadence was away
        self.exec = parts.exec  # sends the keypad scenes and the music, or only says so in a dry run
        self.lamps = parts.lamps  # the lamps of the look: bursts, checks and lamps changed by hand
        self.ha_scenes = parts.ha_scenes  # the lamp scenes as Home Assistant scenes: the writing of them, the site's
        self.mirror = parts.mirror  # ... and which are to be there
        # reporting/: what is told and kept
        self.activity = parts.activity  # a line in Activity
        self.day_journal = parts.day_journal  # the day's events
        self.template_runs = parts.template_runs  # when each template ran, and what picked it
        self.days_ahead = parts.days_ahead  # tomorrow, and the coming days
        self.status = parts.status  # the status of this moment
        self.posting = parts.posting  # the entities made from it
        self.publisher = parts.publisher  # ... as Home Assistant is sent them
        self.kept = parts.kept  # the one record kept over a restart

    def _listen(self) -> None:
        """Hear what happens in Home Assistant, and of a condition switched by hand."""
        self.switches.heard.append(self.days_ahead.stale)
        self._listening: list[Callable[[], Any]] = [  # each takes one of its listeners off again
            partial(self.switches.heard.remove, self.days_ahead.stale),
            self.ha.on_state(self.wakes.heard),
            self.ha.on_connection(self.on_connection),
            self.ha.on_event(COMMAND_EVENT, lambda event: commands.heard(self, event)),
            self.ha.on_event(LUTRON_FADE_FINISHED, lambda ev: self.exec.lutron_finished(ev.get("data") or {})),
            self.ha.on_event(LUTRON_FADE_RELEASED, self.keypad_changes.lutron_released),
            self.ha.on_event(HAND_EVENTS[0], self.hands.note_call),  # call_service
            *(self.ha.on_event(started, self.hands.note_started) for started in HAND_EVENTS[1:]),  # automation_triggered, script_started
        ]

    # ------------------------------------------------------------------ the tick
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
        return Start(moment, mono, connected, swap, self.by_request.take())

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
        self.chapter_music.carry_on(start.connected)
        self.chapter_music.mark(start.moment.day, found.chapters)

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

    # ------------------------------------------------------------------ its life
    async def first_status(self) -> EngineStatus | None:
        """The latest status. When nothing has looked at the building yet (a start, or a storyline just added) it is worked out
        now, under the lock: one tick at a time, the site's own passes included."""
        if self.last_status is None:
            async with self.lock:
                if self.last_status is None:  # (unless a tick ran while this waited)
                    await self.tick()
        return self.last_status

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

    def wake(self) -> None:
        self._wake.set()

    async def stop(self) -> None:
        self.exec.cancel_all_fades()
        self.chapter_music.handover.stop()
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
        self.removed = True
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

    # ------------------------------------------------------------------ what is stored, read; and the time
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

    def template_outlook(self, s: Settings) -> dict[str, dict]:
        """What changing today to each template would mean, for whoever is about to: whether it runs only when occupied, so that
        nothing comes on until somebody is there."""
        # (no warning of a template that cannot run so: today's tick gives it)
        return {tid: {"occupied_only": self.only_occupied.check(t, None, s)[0] is not None} for tid, t in self.templates().items()}

    def plan(self, day: date) -> DayPlan | None:
        raw = self.store.get(KIND_PLAN, day.isoformat())
        return DayPlan.model_validate(raw) if raw else None  # (what is no document at all is a ValidationError too)

    def save_plan(self, plan: DayPlan) -> None:
        if is_empty(plan):
            self.store.delete(KIND_PLAN, plan.date)
        else:
            self.store.put(KIND_PLAN, plan.date, plan.model_dump())
        self.days_ahead.stale()

    def is_dry_run(self) -> bool:
        """Whether nothing may be sent: the add-on's switch or the site's is on, or, for another storyline than the first
        (which has none of its own), this storyline's. An engine whose storyline was removed never sends again."""
        return bool(self.removed or self.opts.dry_run or self.settings().dry_run) or self.own_dry_run()

    def own_dry_run(self) -> bool:
        """Whether this storyline is in the dry run of its own. The first one has none, and its document is not asked."""
        return not self.primary and bool((self.store.base.get(KIND_STORYLINE, self.storyline) or {}).get("dry_run"))

    def now(self) -> datetime:
        return datetime.now(self.place.tz())

    def clock(self) -> float:
        return time.time()

    def monotonic(self) -> float:
        """Seconds by a clock that nothing puts forward or back, to tell when the host's was (`AfterOutage`)."""
        return time.monotonic()
