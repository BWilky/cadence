"""Sends the lamps their levels: one burst, then a check that each got there and a re-send to those that did not.

Everything here runs in the background. `apply` returns at once, and no lamp's command waits on another lamp's
answer: the commands of a burst leave together, one call per distinct payload, and a slow or failing call holds up
only its own lamps.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from ..models import LampColour, LampGroup
from .lamps import LampTarget, caps_of, command, is_there, read_level

log = logging.getLogger(__name__)

CHECK_AT = (3.0, 7.0, 15.0)  # seconds after a burst: compare each lamp with its target, re-send to those not there
FINAL_LOOK_S = 3.0  # seconds after the last re-send: one more look, sending nothing, before naming lamps still wrong

Commands = dict[str, tuple[str, dict]]  # lamp -> (light service, data)


@dataclass(eq=False)
class _Check:
    """A check under way: the lamps it still waits on, and whether it has any re-sends left."""

    waiting: set[str]  # sent and not yet seen there
    look: bool  # the look's check (False: a Test's)
    last_look: bool = False  # the last re-send has gone out: all that is left is one look, sending nothing


def _lamps(n: int) -> str:
    return f"{n} lamp{'' if n == 1 else 's'}"


def _batches(commands: Commands) -> list[tuple[str, list[str], dict]]:
    """One (service, lamps, data) per distinct payload, so lamps asked the same thing share a call."""
    by_payload: dict[str, tuple[str, list[str], dict]] = {}
    for entity, (service, data) in commands.items():
        key = json.dumps([service, data], sort_keys=True)
        by_payload.setdefault(key, (service, [], data))[1].append(entity)
    return [(service, sorted(ids), data) for service, ids, data in by_payload.values()]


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
        """Stop the look's sends and checks (a manual hold). A Test's burst and its check run to their end."""
        self._cancel(self._look_tasks)

    def stop_all(self) -> None:
        """Stop every send and check under way, a Test's too (a new look, or shutting down)."""
        self._cancel(self._tasks)

    def watched(self) -> set[str]:
        """Every lamp in a group."""
        return {entity for group in self.groups() for entity in group.entities}

    def _checking(self, entity: str) -> list[_Check]:
        """The checks under way still dealing with this lamp."""
        return [check for check in self._checks.values() if entity in check.waiting]

    def dump(self) -> dict:
        """What a restart needs: the look's targets and the lamps changed by hand."""
        return {
            "targets": {e: {"brightness": t.brightness, "colour": t.colour.model_dump() if t.colour else None} for e, t in self.targets.items()},
            "by_hand": sorted(self.by_hand),
        }

    def load(self, raw: dict | None) -> None:
        """Take back what `dump` saved. A record that cannot be read is dropped: the next look sets everything."""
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
        self.targets, self.by_hand = targets, by_hand

    async def settle(self) -> None:
        """Wait until every background send and check has finished (tests and shutdown)."""
        while self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    # ------------------------------------------------------------------ looks
    def apply(self, targets: dict[str, LampTarget], seconds: float = 0.0) -> bool:
        """Take every lamp of a new look to its target in one burst. Returns at once; True if a slow fade started."""
        self.stop_all()  # a Test still checking its lamps would pull them away from the new look
        self.by_hand.clear()
        self.owed.clear()
        self.targets = dict(targets)
        commands = self._commands(self.targets)
        self.on_change()
        self._burst(commands, self.targets, look=True)
        return False

    def try_now(self, targets: dict[str, LampTarget]) -> None:
        """Send these levels now, as a burst with its check (a scene's Test button). The lamps then count as changed
        by hand, so the look leaves them as the test set them; the look's own targets do not change. In a dry run it
        only says what it would send: nothing was sent, so nothing is marked."""
        if not targets:
            return
        if self.is_dry_run():
            self._burst(self._commands(targets, owe=False), targets, look=False)
            return
        self.by_hand |= targets.keys()
        self.owed -= targets.keys()
        self.on_change()
        self._burst(self._commands(targets, owe=False), targets, look=False)

    def _burst(self, commands: Commands, targets: dict[str, LampTarget], *, look: bool) -> None:
        """Send `commands` at once, then check them against `targets`, in the background. A look's check (`look`)
        leaves lamps changed by hand alone and owes those it finds unreachable; a test's check does neither."""
        if not commands:
            return
        if self.is_dry_run():
            sends = [{"service": f"light.{service}", "entity_id": ids, "data": data} for service, ids, data in _batches(commands)]
            self._log("info", f"DRY RUN — would send {_lamps(len(commands))} their levels", {"commands": sends})
            return
        errors: dict[str, str] = {}
        started = asyncio.get_running_loop().time()
        check = _Check(set(commands), look)  # in the check window from the moment the burst leaves
        self._spawn(self._send(commands, errors), look)
        task = self._spawn(self._check(dict(targets), check, started, errors), look)
        self._checks[task] = check
        task.add_done_callback(lambda done: self._checks.pop(done, None))

    def _commands(self, targets: dict[str, LampTarget], *, owe: bool = True) -> Commands:
        """The command for every reachable lamp, even one already at its level; the unreachable are owed (`owe`)."""
        commands: Commands = {}
        for entity, target in targets.items():
            state = self.ha.states.get(entity)
            if read_level(state) is None:
                if owe:
                    self.owed.add(entity)
                continue
            commands[entity] = command(target, caps_of(state.get("attributes") or {}))
        return commands

    # ------------------------------------------------------------------ what the lamps report
    def on_state(self, entity_id: str, old: dict | None, new: dict | None) -> str | None:
        """A lamp's state changed. Returns "by_hand" when that makes it newly count as changed by hand."""
        target = self.targets.get(entity_id)
        if target is None or entity_id in self.by_hand:
            return None  # not the look's, or already someone's
        live = read_level(new)
        came_back = live is not None and read_level(old) is None
        checks = self._checking(entity_id)
        if checks:
            if not came_back or not all(check.last_look for check in checks):
                return None  # the check is still dealing with it
            for check in checks:  # back after the last re-send: the check could only name it, so it is taken from there
                check.waiting.discard(entity_id)
        if live is None:
            return None  # gone unreachable: nothing to compare until it comes back
        caps = caps_of((new or {}).get("attributes") or {})
        if came_back:
            if target.brightness > 0:
                if self.running:  # Cadence is running the look: its level, as a burst of one
                    if entity_id in self.owed:
                        self.owed.discard(entity_id)
                        self.on_change()
                    self._burst({entity_id: command(target, caps)}, {entity_id: target}, look=True)
                return None
            if live.brightness == 0:
                return None
            # back on against an off target: someone asked for that light, so it is left on
        elif is_there(live, target, caps):
            return None
        self.by_hand.add(entity_id)
        self.owed.discard(entity_id)
        self.on_change()
        return "by_hand"

    async def _send(self, commands: Commands, errors: dict[str, str]) -> None:
        """Send every command at once, one call per distinct payload."""
        await asyncio.gather(*(self._call(service, ids, data, errors) for service, ids, data in _batches(commands)))

    async def _call(self, service: str, ids: list[str], data: dict, errors: dict[str, str]) -> None:
        try:
            await self.ha.call_service("light", service, target={"entity_id": ids}, data=data or None)
        except Exception as exc:  # noqa: BLE001 — a failed call touches only its own lamps; the check names them
            why = str(exc) or type(exc).__name__
            log.debug("light.%s %s failed: %s", service, ids, why)
            for entity in ids:
                errors[entity] = why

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
            caps = caps_of(state.get("attributes") or {})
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
            self._spawn(self._send(again, errors), check.look)  # in the background: a hanging call never delays the next look
            last_sent = loop.time()
        missed: list[str] = []
        if last_sent is not None:  # the last re-send went out: give it FINAL_LOOK_S, then name the lamps still wrong
            check.last_look = True
            await asyncio.sleep(max(0.0, last_sent + FINAL_LOOK_S - loop.time()))
            missed = sorted(self._look(check, targets))
        detail = {"resent": sorted(resent), "errors": {e: why for e, why in errors.items() if e in resent}}
        if missed:
            self._log("warning", f"{_lamps(len(missed))} did not reach their level: {', '.join(missed)}", {**detail, "missed": missed})
        elif resent:
            self._log("info", f"{_lamps(len(resent))} needed a second send", detail)
