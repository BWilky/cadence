"""Sends the lamps their levels: one burst, then a check that each got there and a re-send to those that did not; or,
for a look that changes over a minute or more, a slow fade along a straight line, landed by a burst at its end.

Everything here runs in the background. `apply` returns at once, and no lamp's command waits on another lamp's
answer: the commands of a burst or of a fade step leave together, one call per distinct payload, and a slow or failing
call holds up only its own lamps.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections.abc import Callable, Coroutine, Iterable
from dataclasses import dataclass, field
from typing import Any

from ..ha.client import context_id
from ..models import LampColour, LampGroup, LampLevel
from .actions import MIN_LUTRON_FADE_S, deliberate_now
from .lamps import LampTarget, _hue_gap, along, caps_for, command, domain_of, is_there, min_percent_of, read_level

log = logging.getLogger(__name__)

CHECK_AT = (3.0, 7.0, 15.0)  # seconds after a burst: compare each lamp with its target, re-send to those not there
FINAL_LOOK_S = 3.0  # seconds after the last re-send: one more look, sending nothing, before naming lamps still wrong
# A slow fade (from MIN_LUTRON_FADE_S: lamps are slow exactly when the Lutron lights are). A lamp gets a new command
# when its place on the line has moved a step since its last one, and that one is at least STEP_MIN_S old.
STEP_POINTS = 1  # a step: brightness (or saturation) points
STEP_KELVIN = 100  # ... or kelvin
STEP_HUE = 5  # ... or degrees of hue
STEP_MIN_S = 5.0
STEP_EVERY_S = 1.0  # how often the fade looks at its lamps
RESUME_GRACE_S = 30.0  # after a start-up or reconnect, a lamp coming back in this long is never changed by hand
DRY_PREVIEW_QUIET_S = 60.0  # in a dry run, previews are said at most this often: a slider sends many

Commands = dict[str, tuple[str, dict]]  # lamp -> (light service, data)


@dataclass(eq=False)
class _Check:
    """A check under way: the lamps it still waits on, and whether it has any re-sends left."""

    waiting: set[str]  # sent and not yet seen there
    look: bool  # the look's check (False: a Test's)
    last_look: bool = False  # the last re-send has gone out: all that is left is one look, sending nothing


@dataclass(eq=False)
class LampFade:
    """A slow fade under way: each lamp in it moves on a straight line from its start to its target in the look."""

    started: float  # epoch seconds
    seconds: float
    starts: dict[str, LampLevel]  # each fading lamp's level when the fade began (off, for one unreachable then)
    dropped: set[str] = field(default_factory=set)  # changed by hand during the fade: left alone from then on

    @property
    def ends(self) -> float:
        return self.started + self.seconds


@dataclass(frozen=True)
class _Sent:
    """The fade's last command to a lamp: when, the point on the line it asked for, and what was sent."""

    at: float
    point: LampTarget
    command: tuple[str, dict]


def _lamps(n: int) -> str:
    return f"{n} lamp{'' if n == 1 else 's'}"


def _duration(seconds: float) -> str:
    return f"{seconds / 60:g} min" if seconds % 60 == 0 else f"{seconds:g} s"


def _level_said(brightness: int | None, kelvin: int | None = None, hs: Iterable[float] | None = None) -> str:
    """A level for the Activity log: "off", "40% at 2700 K", "40% at hue 30°, saturation 80%", or "on" (no brightness)."""
    if brightness == 0:
        return "off"
    said = "on" if brightness is None else f"{brightness}%"
    if kelvin is not None:
        said += f" at {kelvin} K"
    elif hs is not None:
        hue, sat = hs
        said += f" at hue {hue:g}°, saturation {sat:g}%"
    return said


def _command_said(cmd: tuple[str, dict]) -> str:
    """What a command asks of a lamp, for the Activity log."""
    service, data = cmd
    if service == "turn_off":
        return "off"
    return _level_said(data.get("brightness_pct"), data.get("color_temp_kelvin"), data.get("hs_color"))


def _live_said(live: LampLevel) -> str:
    """What a lamp reports, for the Activity log."""
    colour = live.colour
    return _level_said(live.brightness, colour.kelvin if colour else None, colour.hs if colour else None)


def _moved(last: tuple[str, dict], now: tuple[str, dict]) -> bool:
    """Has a lamp's place on the line moved a whole step since the command it was last sent (or its start)?"""
    (was, before), (service, data) = last, now
    if was != service or before.keys() != data.keys():
        return True
    if abs(before.get("brightness_pct", 0) - data.get("brightness_pct", 0)) >= STEP_POINTS:
        return True
    if abs(before.get("color_temp_kelvin", 0) - data.get("color_temp_kelvin", 0)) >= STEP_KELVIN:
        return True
    if "hs_color" in data:
        (hue_was, sat_was), (hue, sat) = before["hs_color"], data["hs_color"]
        return _hue_gap(hue_was, hue) >= STEP_HUE or abs(sat_was - sat) >= STEP_POINTS
    return False


def _batches(commands: Commands) -> list[tuple[str, str, list[str], dict]]:
    """One (domain, service, lamps, data) per distinct domain and payload, so lamps asked the same thing share a call
    (a light and a switch never do: each is called with its own service)."""
    by_payload: dict[str, tuple[str, str, list[str], dict]] = {}
    for entity, (service, data) in commands.items():
        domain = domain_of(entity)
        key = json.dumps([domain, service, data], sort_keys=True)
        by_payload.setdefault(key, (domain, service, [], data))[2].append(entity)
    return [(domain, service, sorted(ids), data) for domain, service, ids, data in by_payload.values()]


def _described(commands: Commands) -> list[dict]:
    """The calls `commands` make, for the Activity log: one per distinct payload."""
    return [{"service": f"{domain}.{service}", "entity_id": ids, "data": data} for domain, service, ids, data in _batches(commands)]


class LampRunner:
    def __init__(
        self,
        ha: Any,
        log: Callable[[str, str, dict | None], None],
        is_dry_run: Callable[[], bool],
        groups: Callable[[], list[LampGroup]],
        on_change: Callable[[], None] = lambda: None,
    ) -> None:
        self.ha = ha
        self._log = log
        self.is_dry_run = is_dry_run
        self.groups = groups
        self.on_change = on_change
        self.targets: dict[str, LampTarget] = {}  # what the current look wants
        self.by_hand: set[str] = set()
        self.owed: set[str] = set()  # unreachable when sent; sent when they come back
        self.running = False  # set by the engine each tick: Cadence is running the look
        self.clock: Callable[[], float] = time.time
        self._tasks: set[asyncio.Task] = set()  # every send and check under way
        self._look_tasks: set[asyncio.Task] = set()  # those of the look (the rest are a Test's)
        # Each check under way. A lamp its check still waits on is in its check window: a change to it is the check's
        # business, not someone's doing. The window closes for a lamp once the check has found it there or the check
        # has ended (after its final look, at most CHECK_AT[-1] + FINAL_LOOK_S after the burst).
        self._checks: dict[asyncio.Task, _Check] = {}
        self.fade: LampFade | None = None  # the look's slow fade, while one is under way
        # The fade's stepping loop. It is not in `_tasks`: it lasts until the fade ends, many minutes away, and
        # `settle` must not wait on it (see there). Loops told to stop stay in `_steppers` until they have.
        self._stepper: asyncio.Task | None = None
        self._steppers: set[asyncio.Task] = set()
        # The fade's last and previous command to each lamp. Not saved: after a restart or reconnect the fade starts
        # them afresh, and until a lamp has been sent something by this fade no report of it is someone's doing.
        self._sent: dict[str, _Sent] = {}
        self._previous: dict[str, LampTarget] = {}
        self._resumed_at: float | None = None  # when `resume` last ran (on `clock`)
        self._dry_said = False  # this fade's passes skipped in a dry run have been said (once per fade)
        self._dry_preview_said: float | None = None  # when a preview was last said in a dry run (on `clock`)
        self._shut = False  # shut down: the saved state is left as it is for the restart
        # Told of every call Home Assistant took, with its context id and whether it was someone's press in the app
        # (`Executor.deliberate()`), so the hand watch knows Cadence's own lamp sends (the engine sets it).
        self.on_call: Callable[[str | None, bool], Any] | None = None
        # Whether the engine judges a lamp's change by hand itself, and says it (a chapter that puts its lights back):
        # then the runner does not say it. Asked only for a lamp's own report, not for one coming back.
        self.judges_by_hand: Callable[[], bool] = lambda: False

    @property
    def fading(self) -> bool:
        return self.fade is not None

    @property
    def look_under_way(self) -> bool:
        """The look is still on its way: a fade, or sends and checks (a landed fade's included) not yet done."""
        return self.fade is not None or bool(self._look_tasks)

    # ------------------------------------------------------------------ plumbing
    def _spawn(self, coro: Coroutine[Any, Any, None], look: bool) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        if look:
            self._look_tasks.add(task)
            task.add_done_callback(self._look_tasks.discard)
        return task

    def _cancel(self, tasks: set[asyncio.Task]) -> None:
        for task in list(tasks):
            task.cancel()
            self._checks.pop(task, None)

    def stop(self) -> None:
        """Stop the look's sends, checks and fade (a manual hold): the lamps stay where the fade had them. A Test's
        burst and its check run to their end, as do a `restore`'s."""
        if self._shut:
            return
        self._cancel(self._look_tasks)
        if self.fade is not None:
            self._end_fade()
            self.on_change()

    def stop_all(self) -> None:
        """Stop every send, check and fade under way, a Test's too (a new look, which then saves its own state)."""
        if self._shut:
            return
        self._cancel(self._tasks)
        self._end_fade()

    def shutdown(self) -> None:
        """The add-on is stopping: cancel every send, check and the fade's stepping, but keep the fade's plan, so what
        is saved (now or by anything that saves on the way out) is what the restart carries on. From here on lamp
        reports are ignored and nothing that is saved changes: no lamp is marked by hand, nothing calls `on_change`."""
        self._shut = True
        self._cancel(self._tasks)
        stepper, self._stepper = self._stepper, None
        if stepper is not None:
            stepper.cancel()

    def _end_fade(self) -> None:
        """Forget the fade and stop its stepping (unless this is the stepping loop itself, which then returns)."""
        self.fade = None
        self._sent.clear()
        self._previous.clear()
        self._dry_said = False
        stepper, self._stepper = self._stepper, None
        if stepper is None:
            return
        try:
            current = asyncio.current_task()
        except RuntimeError:  # no event loop running here
            current = None
        if stepper is not current:
            stepper.cancel()

    def watched(self) -> set[str]:
        """Every lamp in a group."""
        return {entity for group in self.groups() for entity in group.entities}

    def _checking(self, entity: str) -> list[_Check]:
        """The checks under way still dealing with this lamp."""
        return [check for check in self._checks.values() if entity in check.waiting]

    def dump(self) -> dict:
        """What a restart needs: the look's targets, the lamps changed by hand, and the plan of a fade under way."""
        fade = self.fade
        return {
            "targets": {e: {"brightness": t.brightness, "colour": t.colour.model_dump() if t.colour else None} for e, t in self.targets.items()},
            "by_hand": sorted(self.by_hand),
            "fade": {"started": fade.started, "seconds": fade.seconds, "starts": {e: s.model_dump() for e, s in fade.starts.items()}}
            if fade
            else None,
        }

    def load(self, raw: dict | None) -> None:
        """Take back what `dump` saved. A record that cannot be read is dropped: the next look sets everything. A
        fade's plan is kept only for lamps the look still has a target for; `resume` carries it on."""
        raw = raw or {}
        try:
            targets = {
                e: LampTarget(int(t["brightness"]), LampColour(**t["colour"]) if t.get("colour") else None)
                for e, t in (raw.get("targets") or {}).items()
            }
            by_hand = {str(e) for e in raw.get("by_hand") or []}
        except Exception:  # noqa: BLE001 — a bad stored record must never stop the engine from starting
            log.warning("the stored lamp state could not be read; starting without it", exc_info=True)
            return
        fade = None
        try:
            if plan := raw.get("fade"):
                started, seconds = float(plan["started"]), float(plan["seconds"])
                starts = {str(e): LampLevel(**s) for e, s in (plan.get("starts") or {}).items()}
                starts = {e: s for e, s in starts.items() if e in targets}
                if starts and math.isfinite(started) and math.isfinite(seconds) and seconds > 0:
                    fade = LampFade(started, seconds, starts, dropped=by_hand & starts.keys())
        except Exception:  # noqa: BLE001 — a bad plan costs only the fade: the targets and lamps changed by hand stand
            log.warning("the stored lamp fade could not be read; it is not carried on", exc_info=True)
        self._end_fade()
        self.targets, self.by_hand, self.fade = targets, by_hand, fade

    async def settle(self) -> None:
        """Wait until every background send and check has finished, and any fade stepping told to stop (tests and
        shutdown). A fade still under way is not waited on: its stepping lasts until the fade ends, many minutes off,
        so mid-fade this waits only for the sends and checks of the steps taken so far."""
        while self._tasks or self._stopping():
            await asyncio.gather(*self._tasks, *self._stopping(), return_exceptions=True)

    def _stopping(self) -> list[asyncio.Task]:
        return [task for task in self._steppers if task is not self._stepper]

    # ------------------------------------------------------------------ looks
    def apply(self, targets: dict[str, LampTarget], seconds: float = 0.0) -> bool:
        """Take every lamp of a new look to its target: over `seconds` from MIN_LUTRON_FADE_S, else in one burst.
        Returns at once; True if a slow fade started."""
        if self._shut:
            return False
        self.stop_all()  # a Test still checking its lamps would pull them away from the new look
        self.by_hand.clear()
        self.owed.clear()
        self.targets = dict(targets)
        if seconds >= MIN_LUTRON_FADE_S and self._fade(seconds):
            return self.fade is not None
        commands = self._commands(self.targets)
        self.on_change()
        self._burst(commands, self.targets, look=True)
        return False

    def _fade(self, seconds: float) -> bool:
        """Start a slow fade of the look's lamps over `seconds`, if any reachable lamp is not yet there. A lamp
        already there is left out (the burst's rules hold for it); one unreachable is owed and fades from off, to
        join at the line when it comes back. In a dry run it starts nothing and says once what would fade. False when
        there is nothing to fade: the look is then a burst."""
        starts: dict[str, LampLevel] = {}
        moving: list[str] = []  # reachable and not there
        owed: set[str] = set()
        for entity, target in self.targets.items():
            state = self.ha.states.get(entity)
            live = read_level(state)
            if live is None:
                owed.add(entity)
                if target.brightness > 0:
                    starts[entity] = LampLevel(brightness=0)
            elif not is_there(live, target, caps_for(entity, state.get("attributes") or {})):
                starts[entity] = live
                moving.append(entity)
        if not moving:
            return False  # nothing to fade: the burst sends the look, as for a short change
        self.owed |= owed
        if self.is_dry_run():
            self.on_change()
            self._log("info", f"DRY RUN — would fade {_lamps(len(moving))} over {_duration(seconds)}", {"lamps": sorted(moving), "seconds": seconds})
            return True  # said instead of a burst: no second DRY RUN line
        self.fade = LampFade(self.clock(), seconds, starts)
        self.on_change()
        self.ensure_stepping()
        return True

    def resume(self) -> None:
        """After a start-up or a reconnect: carry on the fade from where its line is now; and for RESUME_GRACE_S take
        no lamp coming back as changed by hand. A fade whose end has passed is landed by the engine's next tick (its
        `ensure_stepping`), which comes after the tick has applied any look that changed meanwhile: that look then
        takes the lamps instead. With no event loop running (the engine still starting) it only sets that up: the
        stepping starts at the next `ensure_stepping`."""
        if self._shut:
            return
        self._resumed_at = self.clock()
        self._sent.clear()  # lamps may have missed commands while Home Assistant was away: each is sent the line afresh
        self._previous.clear()
        if self.fade is None:
            return
        if self.clock() < self.fade.ends:
            self.ensure_stepping()
            return
        stepper, self._stepper = self._stepper, None  # its next pass would land the fade before the tick: left to it
        if stepper is not None:
            stepper.cancel()

    def _connected(self) -> bool:
        return self.ha.connected.is_set()

    def ensure_stepping(self) -> None:
        """Make sure a fade under way is stepping: start its loop, or land it if its end has passed (not in a dry run:
        the plan waits, see `step`). Does nothing with no event loop running, nor while Home Assistant is not
        connected (the plan waits for it); the engine calls it every tick."""
        if self._shut or self.fade is None or (self._stepper is not None and not self._stepper.done()):
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        if not self._connected():
            return
        if self.clock() >= self.fade.ends and not self.is_dry_run():
            self._land()
            return
        self._stepper = task = asyncio.create_task(self._stepping(self.fade))
        self._steppers.add(task)
        task.add_done_callback(self._steppers.discard)

    async def _stepping(self, fade: LampFade) -> None:
        """The fade's loop: a pass every STEP_EVERY_S until it ends. A pass that fails stops the fade where it is."""
        while self.fade is fade:
            try:
                await self.step(self.clock())
            except Exception:  # noqa: BLE001 — a broken step must not loop on its error every second
                log.warning("a lamp fade step failed; the lamps stay where they are", exc_info=True)
                self._end_fade()
                self.on_change()
                return
            if self.fade is not fade:
                return
            await asyncio.sleep(STEP_EVERY_S)

    async def step(self, now: float) -> None:
        """One pass of the fade at `now` (epoch seconds): send, together, every lamp whose place on its line has moved
        a step since its last command, if that command is at least STEP_MIN_S old. Past the end, land the fade.
        In a dry run a pass sends nothing and the plan stays, so the line moves on with the clock; it is said once per
        fade. When the dry run ends, the next pass sends each lamp where its line is then (or lands the fade).
        While Home Assistant is not connected a pass does nothing: the plan waits, to carry on or land once it is."""
        fade = self.fade
        if fade is None or self._shut or not self._connected():
            return
        if self.is_dry_run():
            self._sent.clear()  # nothing goes out now: the first pass after the dry run sends every lamp its point
            self._previous.clear()
            if not self._dry_said:
                self._dry_said = True
                lamps = sorted(e for e in fade.starts if e not in fade.dropped and e not in self.by_hand)
                left = max(0, round(fade.ends - now))
                said = f"DRY RUN — would carry on fading {_lamps(len(lamps))} ({_duration(left)} left)"
                self._log("info", said, {"lamps": lamps, "seconds_left": left})
            return
        if now >= fade.ends:
            self._land()
            return
        fraction = max(0.0, (now - fade.started) / fade.seconds)
        floors = min_percent_of(self.groups())
        commands: Commands = {}
        for entity, start in fade.starts.items():
            if entity in fade.dropped or entity in self.by_hand:
                continue
            state = self.ha.states.get(entity)
            if read_level(state) is None:
                continue  # unreachable: it is sent the line when it comes back
            caps = caps_for(entity, state.get("attributes") or {})
            point = along(start, self.targets[entity], fraction, floors.get(entity, 1))
            cmd = command(point, caps)
            sent = self._sent.get(entity)
            if sent is None:
                if not _moved(command(LampTarget(start.brightness, start.colour), caps), cmd):
                    continue
            elif now - sent.at < STEP_MIN_S or not _moved(sent.command, cmd):
                continue
            self._remember(entity, now, point, cmd)
            commands[entity] = cmd
        self._send_steps(commands)

    def _remember(self, entity: str, at: float, point: LampTarget, cmd: tuple[str, dict]) -> None:
        """Note a fade command to a lamp: its last becomes its previous."""
        if (sent := self._sent.get(entity)) is not None:
            self._previous[entity] = sent.point
        self._sent[entity] = _Sent(at, point, cmd)

    def _send_steps(self, commands: Commands) -> None:
        """Send fade commands, together, in the background; a lamp owed its level is owed no longer."""
        if not commands:
            return
        if self.owed & commands.keys():
            self.owed -= commands.keys()
            self.on_change()
        self._spawn(self._send(commands, {}), True)  # a failed step is made up by the next, and the end is checked

    def _land(self) -> None:
        """The fade's end: every lamp still in it is sent its exact target, then checked as after a burst."""
        fade = self.fade
        if fade is None:
            return
        self._end_fade()
        lamps = {e: self.targets[e] for e in fade.starts if e not in fade.dropped and e not in self.by_hand}
        commands = self._commands(lamps)
        self.on_change()
        self._burst(commands, lamps, look=True)

    def restore(self, levels: dict[str, LampLevel], skip: set[str]) -> None:
        """Put lamps back as they were (someone turned up during the fade-off): a burst, with its check, to `levels`,
        which become the look's targets; the lamps in `skip` (changed by hand meanwhile) are left alone and are not
        targets. The burst and its check run to their end through a manual hold (lights changed by hand during the
        fade-off start one at once); a new look stops them. A Test, Try or activation still checking these lamps
        lets them go, so the two checks do not pull them each its own way."""
        if self._shut:
            return
        self.stop()  # whatever is left of the fade-off ends where it is
        self.targets = {e: LampTarget(level.brightness, level.colour) for e, level in levels.items() if e not in skip}
        self._release(self.targets.keys())
        self.by_hand -= self.targets.keys()
        self.owed.clear()  # owed by the fade-off: put back from here, or no longer the look's
        commands = self._commands(self.targets)
        self.on_change()
        self._burst(commands, self.targets, look=True, through_hold=True)

    async def put_back(self, lamps: Iterable[str]) -> set[str]:
        """Put lamps changed by hand back into the look (a chapter that puts its lights back, once the lights have been
        still): each counts as changed by hand no longer and is sent its target, as a burst of the look with its check
        (a hold stops it). One in the look's slow fade rejoins it instead, sent its point on the line now. One that
        cannot be reached is owed, as a lamp unreachable when a look is sent is. Only lamps still marked by hand that
        the look has a target for are taken. Everything up to the sends is done before this first waits. Returns, once
        Home Assistant has answered, the lamps it took the call for (in a dry run, those it would have been sent to). A
        lamp whose call Home Assistant refused is marked by hand again: nothing sends to it until the next look. In a
        dry run nothing is sent, so nothing changes: each lamp stays marked by hand (and out of a fade it left), and
        what would be sent is said."""
        if self._shut:
            return set()
        back = {e for e in lamps if e in self.by_hand and e in self.targets}
        if not back:
            return set()
        if self.is_dry_run():
            fade = self.fade
            joining = {e for e in back if fade is not None and e in fade.starts}
            commands = self._commands({e: self.targets[e] for e in back - joining}, owe=False)
            self._burst(commands, {}, look=True)  # (a dry run's burst only says what it would send)
            return set(commands) | {e for e in joining if read_level(self.ha.states.get(e)) is not None}
        self._release(back)
        self.by_hand -= back
        fade = self.fade
        joining = {e for e in back if fade is not None and e in fade.starts}
        steps: Commands = {}
        if fade is not None and joining:
            fade.dropped -= joining
            now = self.clock()
            floors = min_percent_of(self.groups())
            for entity in sorted(joining):
                state = self.ha.states.get(entity)
                if read_level(state) is None:
                    continue  # unreachable: it is sent the line when it comes back
                point = along(fade.starts[entity], self.targets[entity], max(0.0, (now - fade.started) / fade.seconds), floors.get(entity, 1))
                cmd = command(point, caps_for(entity, state.get("attributes") or {}))
                self._remember(entity, now, point, cmd)
                steps[entity] = cmd
        rest = {e: self.targets[e] for e in back - joining}
        commands = self._commands(rest)
        self.on_change()
        errors: dict[str, str] = {}
        sending: dict[asyncio.Task, set[str]] = {}  # each send, and the lamps it is for
        if steps:  # as `_send_steps`, keeping what failed
            self.owed -= steps.keys()
            sending[self._spawn(self._send(steps, errors), True)] = set(steps)
        if (task := self._burst(commands, rest, look=True, errors=errors)) is not None:
            sending[task] = set(commands)
        if sending:
            await asyncio.wait(sending)
        stopped = {e for task, lamps in sending.items() if task.cancelled() for e in lamps}  # a hold or a new look
        if refused := errors.keys() & back:
            # Not put back: marked by hand again, as a lamp left as set, so the burst's check (which has not looked yet:
            # its first look is CHECK_AT[0] away) and anything else sends it nothing until the next look.
            self._release(refused)
            self.by_hand |= refused
            if fade is not None:
                fade.dropped |= refused & fade.starts.keys()
            self.on_change()
        return (steps.keys() | commands.keys()) - errors.keys() - stopped

    def say_by_hand(self, entity_id: str) -> None:
        """Say a lamp changed by hand as its own report does on any chapter, with what the look asks of it and what it
        reports now (the engine left its saying to itself, then found it was Cadence's own late report)."""
        target, state = self.targets.get(entity_id), self.ha.states.get(entity_id)
        live = read_level(state)
        if target is None or live is None or state is None:
            return
        self._say_by_hand(entity_id, command(target, caps_for(entity_id, state.get("attributes") or {})), live)

    def try_now(self, targets: dict[str, LampTarget]) -> None:
        """Send these levels now, as a burst with its check (a scene's Test button). The lamps then count as changed
        by hand, so the look leaves them as the test set them; the look's own targets do not change. In a dry run it
        only says what it would send: nothing was sent, so nothing is marked."""
        if not targets or self._shut:
            return
        if self.is_dry_run():
            self._burst(self._commands(targets, owe=False), targets, look=False)
            return
        self._hand_over(targets, send=True)

    def activated(self, targets: dict[str, LampTarget]) -> None:
        """A lamp scene's Home Assistant scene was activated by something else (a script, a dashboard): Home Assistant
        has sent these levels, so only the check follows, as after a Test, re-sending to the lamps not there and naming
        those that never get there. The lamps then count as changed by hand; the look's targets do not change. In a
        dry run it does nothing."""
        if not targets or self._shut or self.is_dry_run():
            return
        self._hand_over(targets, send=False)

    def preview(self, levels: dict[str, LampTarget]) -> set[str]:
        """Send these levels now, with no check (the editor's sliders): every lamp's command together, one call per
        distinct payload. The lamps sent to count as changed by hand and leave a fade under way; any check still
        dealing with them lets them go. The look's targets do not change, and a hold does not stop the send. A lamp
        that cannot be reached is skipped. Previews are not logged; in a dry run nothing is sent or marked, and what
        would be sent is said at most once every DRY_PREVIEW_QUIET_S, however often a slider moves. Returns the lamps
        sent to (none in a dry run). What is saved is written only when it changed: not again as a slider moves on."""
        if not levels or self._shut:
            return set()
        commands = self._commands(levels, owe=False)
        if not commands:
            return set()
        if self.is_dry_run():
            now = self.clock()
            if self._dry_preview_said is None or not 0 <= now - self._dry_preview_said < DRY_PREVIEW_QUIET_S:
                self._dry_preview_said = now
                self._log("info", f"DRY RUN — would preview {_lamps(len(commands))}", {"commands": _described(commands)})
            return set()
        sent = set(commands)
        self._release(sent)
        dropped = (sent & self.fade.starts.keys()) - self.fade.dropped if self.fade is not None else set()
        if dropped or sent - self.by_hand or sent & self.owed:
            if self.fade is not None:
                self.fade.dropped |= dropped
            self.by_hand |= sent
            self.owed -= sent
            self.on_change()
        self._spawn(self._send(commands, {}), False)
        return sent

    def _release(self, lamps: Iterable[str]) -> None:
        """Take these lamps from every check under way: they have been given other levels since."""
        for check in self._checks.values():
            check.waiting.difference_update(lamps)

    def _hand_over(self, targets: dict[str, LampTarget], *, send: bool) -> None:
        """Count these lamps as changed by hand and check them against `targets`, apart from the look (a hold does not
        stop it), sending them their levels first if `send`. An earlier Test or Try still checking them lets them go."""
        self._release(targets.keys())
        self.by_hand |= targets.keys()
        self.owed -= targets.keys()
        self.on_change()
        self._burst(self._commands(targets, owe=False), targets, look=False, send=send)

    def _burst(
        self,
        commands: Commands,
        targets: dict[str, LampTarget],
        *,
        look: bool,
        through_hold: bool = False,
        send: bool = True,
        errors: dict[str, str] | None = None,
    ) -> asyncio.Task | None:
        """Send `commands` at once (unless not `send`: they were sent already), then check them against `targets`, in
        the background. A look's check (`look`) leaves lamps changed by hand alone and owes those it finds unreachable;
        a test's check does neither. A hold (`stop`) stops a look's burst and check unless `through_hold`; a new look
        stops every one. Returns the send's task (None when nothing is sent), whose failures go in `errors`."""
        if not commands:
            return None
        if self.is_dry_run():
            self._log("info", f"DRY RUN — would send {_lamps(len(commands))} their levels", {"commands": _described(commands)})
            return None
        errors = {} if errors is None else errors
        started = asyncio.get_running_loop().time()
        check = _Check(set(commands), look)  # in the check window from the moment the burst leaves
        stoppable = look and not through_hold
        sending = self._spawn(self._send(commands, errors), stoppable) if send else None
        task = self._spawn(self._check(dict(targets), check, started, errors), stoppable)
        self._checks[task] = check
        task.add_done_callback(lambda done: self._checks.pop(done, None))
        return sending

    def _commands(self, targets: dict[str, LampTarget], *, owe: bool = True) -> Commands:
        """The command for every reachable lamp, even one already at its level; the unreachable are owed (`owe`)."""
        commands: Commands = {}
        for entity, target in targets.items():
            state = self.ha.states.get(entity)
            if read_level(state) is None:
                if owe:
                    self.owed.add(entity)
                continue
            commands[entity] = command(target, caps_for(entity, state.get("attributes") or {}))
        return commands

    # ------------------------------------------------------------------ what the lamps report
    def on_state(self, entity_id: str, old: dict | None, new: dict | None) -> str | None:
        """A lamp's state changed. Returns "by_hand" when that makes it newly count as changed by hand."""
        if self._shut:
            return None  # shutting down: what is saved now is what the restart starts from
        target = self.targets.get(entity_id)
        if target is None or entity_id in self.by_hand:
            return None  # not the look's, or already someone's
        live = read_level(new)
        came_back = live is not None and read_level(old) is None
        if self.fade is not None and entity_id in self.fade.starts and entity_id not in self.fade.dropped:
            return self._fade_report(entity_id, live, came_back, new)
        checks = self._checking(entity_id)
        if checks:
            if not came_back or not all(check.last_look for check in checks):
                return None  # the check is still dealing with it
            for check in checks:  # back after the last re-send: the check could only name it, so it is taken from there
                check.waiting.discard(entity_id)
        if live is None:
            return None  # gone unreachable: nothing to compare until it comes back
        caps = caps_for(entity_id, (new or {}).get("attributes") or {})
        if came_back:
            if target.brightness > 0:
                if self.running:  # Cadence is running the look: its level, as a burst of one
                    if entity_id in self.owed:
                        self.owed.discard(entity_id)
                        self.on_change()
                    self._burst({entity_id: command(target, caps)}, {entity_id: target}, look=True)
                return None
            if live.brightness == 0 or self._just_resumed():
                return None  # (just after a start-up or reconnect it reports what it was: nobody's doing)
            # back on against an off target: someone asked for that light, so it is left on
        elif is_there(live, target, caps):
            return None
        self.by_hand.add(entity_id)
        self.owed.discard(entity_id)
        self.on_change()
        if came_back or not self.judges_by_hand():
            self._say_by_hand(entity_id, command(target, caps), live)
        return "by_hand"

    def _fade_report(self, entity_id: str, live: LampLevel | None, came_back: bool, new: dict | None) -> str | None:
        """A lamp in the fade reported. Back from unreachable, it joins at the line (sent nothing in a dry run).
        At a level matching neither the last nor the previous command this fade sent it, it was changed by hand: it
        leaves the fade. Until this fade has sent it something, no report of it is someone's doing."""
        fade = self.fade
        assert fade is not None
        if live is None:
            return None  # gone unreachable: skipped until it comes back
        caps = caps_for(entity_id, (new or {}).get("attributes") or {})
        if came_back:
            if not self.is_dry_run():  # whatever `running` says: the fade's next pass would send it anyway
                now = self.clock()
                floor = min_percent_of(self.groups()).get(entity_id, 1)
                point = along(fade.starts[entity_id], self.targets[entity_id], (now - fade.started) / fade.seconds, floor)
                cmd = command(point, caps)
                self._remember(entity_id, now, point, cmd)
                self._send_steps({entity_id: cmd})
            return None
        sent = self._sent.get(entity_id)
        if sent is None:
            return None
        previous = self._previous.get(entity_id)
        if is_there(live, sent.point, caps) or (previous is not None and is_there(live, previous, caps)):
            return None
        fade.dropped.add(entity_id)
        self.by_hand.add(entity_id)
        self.owed.discard(entity_id)
        self.on_change()
        if not self.judges_by_hand():
            self._say_by_hand(entity_id, sent.command, live)
        return "by_hand"

    def _say_by_hand(self, entity_id: str, sent: tuple[str, dict], live: LampLevel) -> None:
        """A lamp's report made it count as changed by hand: say so, with what Cadence sent it and what it reports.
        (Lamps a Test, a Try, a preview or an activated scene set are not said here: that was someone's own doing.)"""
        service, data = sent
        said = f"{entity_id} was changed by hand (Cadence sent {_command_said(sent)}, it reports {_live_said(live)})"
        detail = {"entity_id": entity_id, "sent": {"service": f"{domain_of(entity_id)}.{service}", "data": data}, "reported": live.model_dump()}
        self._log("info", f"{said}: left as it is until the next look", detail)

    def _just_resumed(self) -> bool:
        return self._resumed_at is not None and self.clock() - self._resumed_at < RESUME_GRACE_S

    async def _send(self, commands: Commands, errors: dict[str, str]) -> None:
        """Send every command at once, one call per distinct payload."""
        await asyncio.gather(*(self._call(domain, service, ids, data, errors) for domain, service, ids, data in _batches(commands)))

    async def _call(self, domain: str, service: str, ids: list[str], data: dict, errors: dict[str, str]) -> None:
        """One light or switch call; a call Home Assistant took is told to `on_call`, as the executor tells its own: a look's, a
        fade's or a put-back's send is Cadence's own, one made inside `Executor.deliberate()` (the Lamps page) is
        someone's press."""
        try:
            res = await self.ha.call_service(domain, service, target={"entity_id": ids}, data=data or None)
        except Exception as exc:  # noqa: BLE001 — a failed call touches only its own lamps; the check names them
            why = str(exc) or type(exc).__name__
            log.debug("%s.%s %s failed: %s", domain, service, ids, why)
            for entity in ids:
                errors[entity] = why
            return
        if self.on_call is not None:
            try:
                self.on_call(context_id(res), deliberate_now())
            except Exception:  # noqa: BLE001 — the call went out; noting it must not turn that into a failure
                log.exception("could not note a lamp call's context")

    def _look(self, check: _Check, targets: dict[str, LampTarget]) -> Commands:
        """Read each waiting lamp: drop those there (and, for a look, those changed by hand), owe those gone
        unreachable (for a look); the rest's commands, to re-send."""
        waiting, look = check.waiting, check.look
        again: Commands = {}
        dropped = False
        for entity in sorted(waiting):
            if look and entity in self.by_hand:  # someone's now (a Test, say): not re-sent, named or owed
                waiting.discard(entity)
                continue
            state = self.ha.states.get(entity)
            live = read_level(state)
            if live is None:  # gone unreachable: owed its level, not re-sent
                waiting.discard(entity)
                if look:
                    self.owed.add(entity)
                    dropped = True
                continue
            caps = caps_for(entity, state.get("attributes") or {})
            if is_there(live, targets[entity], caps):
                waiting.discard(entity)
            else:
                again[entity] = command(targets[entity], caps)
        if dropped:
            self.on_change()
        return again

    async def _check(self, targets: dict[str, LampTarget], check: _Check, started: float, errors: dict[str, str]) -> None:
        """At each CHECK_AT, re-send to the lamps not yet there; look once more after the last re-send; say once how it
        went."""
        loop = asyncio.get_running_loop()
        resent: set[str] = set()
        last_sent: float | None = None
        for at in CHECK_AT:
            await asyncio.sleep(max(0.0, started + at - loop.time()))
            again = self._look(check, targets)
            if not again:
                last_sent = None
                break
            resent |= again.keys()
            # In the background: a hanging call never delays the next look. It is stopped by whatever stops its check.
            self._spawn(self._send(again, errors), asyncio.current_task() in self._look_tasks)
            last_sent = loop.time()
        missed: list[str] = []
        if last_sent is not None:  # the last re-send went out: give it FINAL_LOOK_S, then name the lamps still wrong
            check.last_look = True
            await asyncio.sleep(max(0.0, last_sent + FINAL_LOOK_S - loop.time()))
            missed = sorted(self._look(check, targets))
        detail = {"resent": sorted(resent), "errors": {e: why for e, why in errors.items() if e in resent}}
        if missed:
            their = "its" if len(missed) == 1 else "their"
            self._log("warning", f"{_lamps(len(missed))} did not reach {their} level: {', '.join(missed)}", {**detail, "missed": missed})
        elif resent:
            self._log("info", f"{_lamps(len(resent))} needed a second send", detail)
