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
from typing import Any

from ..models import LampGroup
from .lamps import LampTarget, caps_of, command, is_there, read_level

log = logging.getLogger(__name__)

CHECK_AT = (3.0, 7.0, 15.0)  # seconds after a burst: compare each lamp with its target, re-send to those not there
FINAL_LOOK_S = 3.0  # seconds after the last re-send: one more look, sending nothing, before naming lamps still wrong

Commands = dict[str, tuple[str, dict]]  # lamp -> (light service, data)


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
        self._tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------------ plumbing
    def _spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def stop(self) -> None:
        """Stop every send and check under way."""
        for task in list(self._tasks):
            task.cancel()

    async def settle(self) -> None:
        """Wait until every background send and check has finished (tests and shutdown)."""
        while self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    # ------------------------------------------------------------------ looks
    def apply(self, targets: dict[str, LampTarget], seconds: float = 0.0) -> bool:
        """Take every lamp of a new look to its target in one burst. Returns at once; True if a slow fade started."""
        self.stop()
        self.by_hand.clear()
        self.owed.clear()
        self.targets = dict(targets)
        commands = self._commands(self.targets)
        self.on_change()
        if not commands:
            return False
        if self.is_dry_run():
            sends = [{"service": f"light.{service}", "entity_id": ids, "data": data} for service, ids, data in _batches(commands)]
            self._log("info", f"DRY RUN — would send {_lamps(len(commands))} their levels", {"commands": sends})
            return False
        errors: dict[str, str] = {}
        started = asyncio.get_running_loop().time()
        self._spawn(self._send(commands, errors))
        self._spawn(self._check(dict(self.targets), commands, started, errors))
        return False

    def _commands(self, targets: dict[str, LampTarget]) -> Commands:
        """The command for every reachable lamp, even one already at its level; the unreachable are owed."""
        commands: Commands = {}
        for entity, target in targets.items():
            state = self.ha.states.get(entity)
            if read_level(state) is None:
                self.owed.add(entity)
                continue
            commands[entity] = command(target, caps_of(state.get("attributes") or {}))
        return commands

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

    def _look(self, waiting: set[str], targets: dict[str, LampTarget]) -> Commands:
        """Read each waiting lamp: drop those there, owe those gone unreachable; the rest's commands, to re-send."""
        again: Commands = {}
        dropped = False
        for entity in sorted(waiting):
            state = self.ha.states.get(entity)
            live = read_level(state)
            if live is None:  # gone unreachable: owed its level, not re-sent
                waiting.discard(entity)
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

    async def _check(self, targets: dict[str, LampTarget], commands: Commands, started: float, errors: dict[str, str]) -> None:
        """At each CHECK_AT, re-send to the lamps not yet there; look once more after the last re-send; say once how it went."""
        loop = asyncio.get_running_loop()
        waiting = set(commands)  # sent and not yet seen there
        resent: set[str] = set()
        last_sent: float | None = None
        for at in CHECK_AT:
            await asyncio.sleep(max(0.0, started + at - loop.time()))
            again = self._look(waiting, targets)
            if not again:
                last_sent = None
                break
            resent |= again.keys()
            self._spawn(self._send(again, errors))  # in the background: a hanging call never delays the next look
            last_sent = loop.time()
        missed: list[str] = []
        if last_sent is not None:  # the last re-send went out: give it FINAL_LOOK_S, then name the lamps still wrong
            await asyncio.sleep(max(0.0, last_sent + FINAL_LOOK_S - loop.time()))
            missed = sorted(self._look(waiting, targets))
        detail = {"resent": sorted(resent), "errors": {e: why for e, why in errors.items() if e in resent}}
        if missed:
            self._log("warning", f"{_lamps(len(missed))} did not reach their level: {', '.join(missed)}", {**detail, "missed": missed})
        elif resent:
            self._log("info", f"{_lamps(len(resent))} needed a second send", detail)
