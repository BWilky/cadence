"""The tape: everything a site does that can be seen from outside, on one list, in the order it happened.

A scenario is a script that drives a whole `Site` the way a building does: Home Assistant's states and events go in, and so do
requests to the app's own routes, while the site's own loop does the ticking. What comes out is written down as it happens: calls to
Home Assistant, posted entities, every write to the store, every message told to the pages, HTTP answers and Python log lines. The
recordings in `data/tape_0_31` were made on 0.31.0, before `engine.py` was taken apart, and the tests hold every later version to
them (`held`). Nothing here names anything inside the engine, so code can move without these files changing.

The tape is a list of `[kind, at, payload]`; `at` is the clock's time. The kinds:

    mark      what the script says it does
    call      a service call, as it is sent; `query` is one that only reads
    refused   a call Home Assistant did not take, after the call, with why
    post      an entity posted to Home Assistant;  rest: any other REST call;  ws: a WebSocket command
    put, delete, log
              the store's writes; `log` is a line of Activity, with its `ts` and `seq`
    page      a message told to the pages
    http      a route's answer, written down once everything the request began has come to rest: how many turns of the event loop the
              web framework takes to send an answer is not Cadence's doing
    py        a line of a `cadence` logger: its level and its text; and, as an ERROR, what asyncio says of a task that failed with
              nobody asking how it went

Two things are not on it as they were, and nothing else. The status entity's `version` is replaced by `"VERSION"`: it says which release
is installed, not what it did. And a `py` line is without its logger's name, which is a module's, and without the traceback it may carry.

What Home Assistant does in answer is the stand-in's part (`FakeHA` in `conftest.py`, and `TapedHA` here): it is as much a part of what
was recorded as the engine is, so a change to either changes the tapes. They hold the order of everything too, down to which task gets its
turn first: a tape that fails says that something is done otherwise, not yet that a building would notice.

For whoever writes a scenario: a keypad's LEDs follow presses alone (`press`, or a scene turned on), and it is by the LEDs that Cadence
sees a change at the wall. A light that a script changes by itself leaves every LED as it was, where a real keypad's would go off, and
Cadence notices nothing: change the LED as well, or use `press`.

To record (once, on 0.31.0's code; anything else is refused): `CADENCE_RECORD_TAPE=<name> python -m pytest tests/test_tape_<name>.py`.
To read a recording: `gzip -dc tests/data/tape_0_31/<name>.json.gz`, one entry on a line. That text is what a recording is: two are the
same when it is the same. The `.gz` around it differs by the Python that wrote it (one byte of its header)."""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import hashlib
import importlib
import itertools
import json
import logging
import os
import pkgutil
import re
import sys
import time
import traceback
import uuid
from collections import deque
from collections.abc import Awaitable, Callable, Iterator, Sequence
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from functools import partial
from pathlib import Path
from types import FunctionType, MemberDescriptorType, ModuleType
from typing import Any

import anyio.to_thread
import httpx
import pytest
from fastapi import FastAPI

import cadence
from cadence.api.lamps import build_lamp_router
from cadence.api.routes import build_router
from cadence.config import Options
from cadence.engine.site import Site
from cadence.ha.client import HAError
from cadence.store import Store

from . import conftest
from .conftest import POSTED_SINCE, FakeHA, without_what_came_since

ENGINE_SHA256 = "758c7071e26593d93c5cfafe5230ece87c8a7fffa7cf1e0ecc663419553145f4"  # engine.py at 44f90c8
PACKAGE_SHA256 = "b148041f546779b74d3a9fdb9ecf7253632469aecdaf4c4b4462054a3a65afa6"  # every file of `cadence` at 44f90c8 (`_code`)
RECORDINGS = Path(__file__).parent / "data" / "tape_0_31"
ASKED = "CADENCE_RECORD_TAPE"  # the environment variable that names the tape to record
VERSION = "VERSION"
ENTRY_POINTS = ("cadence.main", "cadence.__main__")  # to import one is to start the add-on, with a real client and a real store

LUTRON_FADE = "lutron_scene_fade"
SCENE_CONFIG = "/config/scene/config/"  # Home Assistant's REST path for a scene's configuration
READS = ("get_", "search_")  # how the name of a service that changes nothing begins


# ------------------------------------------------------------------------------------- the package's modules


def _modules() -> list[ModuleType]:
    """Every module of `cadence` that is imported."""
    return [module for name, module in sorted(sys.modules.items()) if name.partition(".")[0] == "cadence"]


def _import_every_module() -> None:
    """Import what nothing has imported yet, so that a module first asked for in the middle of a run is known before it."""
    for found in pkgutil.walk_packages(cadence.__path__, "cadence."):
        if found.name not in ENTRY_POINTS:
            importlib.import_module(found.name)


CONTAINERS = (dict, list, set, deque)
VALUES = (str, bytes, int, float, complex, type(None))  # what is the same when it is equal

Held = list[tuple[str, object]]  # what something holds, each with what to call it


def _holds(thing: Any) -> Held:
    """What a thing holds and may come to hold otherwise: a container its members, a module or a class of Cadence's its names, an object of
    such a class its attributes. Nothing for anything else, which is not Cadence's own: what an object of another package's class keeps
    inside (a `Path` its text, a router its index, a lock its loop) is that package's affair."""
    if isinstance(thing, dict):
        return [(f"[{key!r}]", value) for key, value in thing.items()] + [(f" (key {key!r})", key) for key in thing if not isinstance(key, VALUES)]
    if isinstance(thing, (set, frozenset)):
        return [(f"{{{member!r}}}", member) for member in thing]
    if isinstance(thing, (list, tuple, deque)):
        return [(f"[{i}]", value) for i, value in enumerate(thing)]
    module = thing.__name__ if isinstance(thing, ModuleType) else (thing if isinstance(thing, type) else type(thing)).__module__
    if str(module).partition(".")[0] != "cadence":
        return []
    names = list(getattr(thing, "__dict__", {}).items())
    if not isinstance(thing, (ModuleType, type)):
        slots = [name for cls in type(thing).__mro__ for name, slot in vars(cls).items() if isinstance(slot, MemberDescriptorType)]
        names += [(name, getattr(thing, name)) for name in slots if hasattr(thing, name)]
    return [(f".{name}", value) for name, value in names if not (name.startswith("__") and name.endswith("__"))]


def _same(one: object, other: object) -> bool:
    return one is other or (type(one) is type(other) and isinstance(one, VALUES) and one == other)


class _ProcessState:
    """What the `cadence` modules hold in memory, as it was when this was made. In the add-on it ends with the process; here the process
    goes on, and `put_back` is its end.

    A dict, list, set or deque that a module has under a name of its own, or inside another such, is emptied and filled again with what
    it held: the very same things, never copies of them. Nothing else can be put back without knowing what it is, so what else is
    Cadence's own is only watched: the names of its modules, the attributes of its classes and of their objects, and the containers in
    those and in tuples. If any of it has changed, `look_again` fails and says where.

    It sees nothing of what is kept elsewhere: in an object of another package's class (`functools.lru_cache` and `itertools.count` are
    such), and in a function (its defaults, what it closes over)."""

    def __init__(self) -> None:
        self._plain: list[tuple[Any, list]] = []
        self._watched: list[tuple[str, Any, Held]] = []
        seen: set[int] = set()  # (by id: each thing seen is kept, in `_plain` or `_watched`)
        rest: Held = []
        waiting = [(f"{module.__name__}{name}", value) for module in _modules() for name, value in _holds(module)]
        while waiting:
            where, thing = waiting.pop()
            if not isinstance(thing, CONTAINERS):
                rest.append((where, thing))
            elif id(thing) not in seen:
                seen.add(id(thing))
                self._plain.append((thing, self._members(thing)))
                waiting += [(where + name, value) for name, value in _holds(thing)]
        rest += [(module.__name__, module) for module in _modules()]
        while rest:
            where, thing = rest.pop()
            if not isinstance(thing, VALUES) and id(thing) not in seen:
                seen.add(id(thing))
                held = _holds(thing)
                self._watched.append((where, thing, held))
                rest += [(where + name, value) for name, value in held]

    @staticmethod
    def _members(container: Any) -> list:
        return [pair for item in container.items() for pair in item] if isinstance(container, dict) else list(container)

    def put_back(self) -> None:
        for container, had in self._plain:
            has = self._members(container)
            if len(has) == len(had) and all(map(_same, has, had)):
                continue
            container.clear()
            if isinstance(container, dict):
                for key, value in zip(had[::2], had[1::2], strict=True):
                    container[key] = value
            else:
                (container.update if isinstance(container, set) else container.extend)(had)

    def look_again(self) -> None:
        """Fail if anything has changed that `put_back` leaves as it is."""
        changed = [f"{where}{what}" for where, thing, had in self._watched for what in self._changes(thing, had)]
        assert not changed, (
            "the modules hold something in memory that has changed since the site began, and that a restart would lose, but the tape cannot "
            "put back (it can what a module has in a dict, list, set or deque of its own):\n  " + "\n  ".join(changed[:10])
        )

    @staticmethod
    def _changes(thing: Any, had: Held) -> Iterator[str]:
        before, now = dict(had), dict(_holds(thing))
        for name in dict.fromkeys([*before, *now]):
            if name not in now:
                yield f"{name}: was {_shortly(repr(before[name]))}, is gone"
            elif name not in before:
                yield f"{name}: was not there, is {_shortly(repr(now[name]))}"
            elif not _same(before[name], now[name]):
                was, is_now = _shortly(repr(before[name])), _shortly(repr(now[name]))
                yield f"{name}: was {was}, is {is_now if is_now != was else 'another one like it'}"
        if isinstance(thing, dict) and before.keys() == now.keys() and list(before) != list(now):
            yield f": was in the order {_shortly(repr(list(before)))}, is in {_shortly(repr(list(now)))}"


# ------------------------------------------------------------------------------------- the clock


class _Kin(type):
    """The type of the clock's `datetime` and `date`: whatever is one of the real ones is one of these too."""

    def __instancecheck__(cls, thing: object) -> bool:
        return isinstance(thing, cls.__base__)


def _places(module: ModuleType) -> Iterator[tuple[object, str, str]]:
    """Every place where a module can have a clock: an object, its attribute, and what to call it. They are the module's own names, and
    what its functions and its classes' methods took when they were defined: as a default, or in the closure, where a dataclass keeps
    the `default_factory` of a field."""
    for name, value in list(vars(module).items()):
        yield module, name, f"{module.__name__}.{name}"
        if getattr(value, "__module__", None) == module.__name__:
            for function in list(vars(value).values()) if isinstance(value, type) else [value]:
                if isinstance(function, FunctionType):
                    where = f"{module.__name__}.{function.__qualname__}"
                    yield from ((function, taken, where) for taken in ("__defaults__", "__kwdefaults__"))
                    yield from ((cell, "cell_contents", where) for cell in function.__closure__ or ())


class TapeClock:
    """One clock for the engine, `time`, state stamps and the event loop. Never the machine's.

    It stands still until it is moved, and moves from timer to timer: a task that sleeps wakes at its own time, however far the
    script goes at once. `uuid.uuid4` counts, so that what is made in the same order gets the same id."""

    def __init__(self, monkeypatch, start: datetime) -> None:
        self._when = start
        self._monkeypatch = monkeypatch
        ids = itertools.count(1)
        clock = self

        class Now(datetime, metaclass=_Kin):
            @classmethod
            def now(cls, tz=None):
                assert tz is not None, "asks for the time in the machine's own zone"
                return clock.now().astimezone(tz)

            @classmethod
            def today(cls):
                return cls.now()

            @classmethod
            def utcnow(cls):
                return cls.now()

        class Today(date, metaclass=_Kin):
            @classmethod
            def today(cls):
                return clock.now().date()

        self._stand_ins = {
            id(real): stand_in
            for real, stand_in in (
                (datetime, Now),
                (date, Today),
                (time.time, self.seconds),
                (time.monotonic, self.seconds),
                (uuid.uuid4, lambda: uuid.UUID(int=next(ids) << 96)),
            )
        }
        _import_every_module()
        self.take_over()

    def take_over(self) -> list[str]:
        """Give this clock to everything in a `cadence` module that has one of the machine's, whatever it is called there. Answers where
        one was found: a second time that is nowhere, unless a module was first imported meanwhile."""
        places = [(time, "time", "time.time"), (time, "monotonic", "time.monotonic"), (uuid, "uuid4", "uuid.uuid4")]
        for module in (*_modules(), conftest):  # (`conftest` stamps the states of Home Assistant)
            places += _places(module)
        found: list[str] = []
        for owner, name, where in places:
            had = getattr(owner, name)
            has = self._instead(had)
            if name == "__defaults__" and had:
                has = tuple(self._instead(value) for value in had)
            elif name == "__kwdefaults__" and had:
                has = {key: self._instead(value) for key, value in had.items()}
            if has is not had and has != had:
                self._monkeypatch.setattr(owner, name, has)
                found.append(where)
        return found

    def _instead(self, value: object) -> object:
        """This clock's for one of the machine's; anything else as it is."""
        return self._stand_ins.get(id(value), value)

    def now(self) -> datetime:
        return self._when

    def seconds(self) -> float:
        return self._when.timestamp()

    def next(self, hhmm: str, day: int | None = None) -> datetime:
        """The next time it is "HH:MM" (or "HH:MM:SS"), now included. With `day` it is that day of this month, or of the next one when that
        is less than a week off; a time that is past fails, and so does one further off than that."""
        today = datetime.combine(self._when.date(), clock_time.fromisoformat(hhmm), self._when.tzinfo)
        if day is None:
            return today if today >= self._when else today + timedelta(days=1)
        when = next((later for n in range(62) if (later := today + timedelta(days=n)).day == day), None)
        missed = when is None or when < self._when or (when.month != today.month and when - today >= timedelta(days=7))
        assert not missed, f"{hhmm} on day {day} is past, or too far off in the next month: it is {self._when:%H:%M:%S} on day {self._when.day}"
        return when

    @staticmethod
    def _loop() -> Any:
        """The event loop, which counts a timer as due when the clock shows its time, to the microsecond a `datetime` holds."""
        loop: Any = asyncio.get_running_loop()
        loop._clock_resolution = 1e-6
        return loop

    async def settle(self) -> None:
        """Let every task that can go on do so, at the time it is."""
        loop = self._loop()
        for _ in range(100_000):
            await asyncio.sleep(0)
            if not loop._ready:
                return
        raise AssertionError(f"the tasks never came to rest at {self._when}")

    async def _next_timer(self, until: datetime | None = None) -> bool:
        """Move to the next timer that is due, no later than `until`, and let what it wakes go on. False: there is none."""
        due = min((timer.when() for timer in self._loop()._scheduled if not timer.cancelled()), default=None)
        if due is None or (until is not None and due > until.timestamp()):
            return False
        self._when = max(self._when, datetime.fromtimestamp(due, self._when.tzinfo))
        await self.settle()
        return True

    async def until(self, when: datetime) -> None:
        """Move to `when`, from timer to timer, letting each due task run."""
        assert when >= self._when, f"the clock cannot go back from {self._when} to {when}"
        await self.settle()
        while await self._next_timer(when):
            pass
        self._when = when
        await self.settle()

    async def finish(self, work: Awaitable) -> Any:
        """What `work` answers, once it and whatever it began have come to rest. The clock moves only while `work` waits for it."""
        task = asyncio.ensure_future(work)
        await self.settle()
        while not task.done():
            assert await self._next_timer(), f"waits for something that never comes: {task}"
        return task.result()

    async def oversee(self, script: Awaitable[None]) -> None:
        """Run a script, which waits through this clock alone. One that awaits something by itself (`asyncio.sleep`, an event, a task)
        would wait for ever, since nobody moves the clock meanwhile: it fails there and then. That is seen where the event loop, with
        nothing left to run, asks its selector to wait."""
        selector, playing, stuck = self._loop()._selector, asyncio.current_task(), False
        select = selector.select

        def select_at_once(timeout: float | None = None) -> Any:
            nonlocal stuck
            if timeout is None or timeout > 0:
                stuck = True
                playing.cancel()
            return select(0)

        selector.select = select_at_once
        try:
            await script
        except asyncio.CancelledError as exc:
            if not stuck:
                raise
            while playing.cancelling():
                playing.uncancel()
            raise AssertionError("the script waits by itself, and the clock stands still while it does: wait with `site.until`") from exc
        finally:
            del selector.select


# ------------------------------------------------------------------------------------- Home Assistant and the store

Note = Callable[[str, Any], None]  # writes an entry: its kind and its payload


class TapedHA(FakeHA):
    """Home Assistant as `FakeHA` stands in for it, with everything it is asked written down, and with more of what a building does.

    It is only there while it is connected (`connect`). `building` is how things are; `states` is what Cadence knows of it, as the real
    client keeps it: nothing before the first answer, and once the connection is lost how things were then. Meanwhile no change and no
    event is heard, and a call is refused.

    Every call is heard on the bus as it comes in, Cadence's own too. A keypad button (`button`) works from Home Assistant and from the
    wall alike: the lights of its scene go to their level, its LED comes on and those of the other buttons go off. Those lights obey
    `light.` calls as well, a player (`player`) takes the volume it is given, and a scene is shown for each scene configuration held.

    Three things to know. All of it moves as soon as the call is answered: a lag is made with `TapedSite.answers`. A fade to a scene whose
    lights are at its level already is a fade all the same, unless the scene is put in `lutron_at_level`. And a refusal is made with
    `answers` as well, never with `failing`, which can give one call the context of another."""

    def __init__(self, note: Note) -> None:
        super().__init__()
        self.building, self.states = self.states, {}
        self.connected.clear()
        self._note = note
        self.keypads: dict[str, dict[str, str]] = {}  # keypad -> its buttons: scene -> LED
        self.levels: dict[str, int] = {}  # keypad scene -> the brightness (0 to 255) its lights go to
        self.players: set[str] = set()
        self.fades: dict[str, int] = {}  # keypad scene -> the job of the Lutron fade to it, until it has finished or is stopped
        self.answers: dict[str, tuple[float, str | None]] = {}  # service -> how it is answered: after how many seconds, the refusal
        self._answering: set[asyncio.Task] = set()
        self._given: dict | None = None  # the context of the call that is being carried out

    # ---- what stands in the building (beside `set`, `lamp` and `switch`)

    def button(self, scene: str, led: str, lights: list[str], percent: int, keypad: str = "") -> None:
        """A keypad button: its scene, its LED, and the lights it brings to a level. All of it is the Lutron system's."""
        self.lutron_scenes[scene] = lights
        self.levels[scene] = round(percent * 255 / 100)
        self.keypads.setdefault(keypad, {})[scene] = led
        for entity in (scene, led, *lights):
            if not any(entry["entity_id"] == entity for entry in self.registry_entities):
                self.registry_entities.append({"entity_id": entity, "platform": "lutron", "area_id": None, "device_id": None, "labels": []})
                self.set(entity, "unknown" if entity == scene else "off", friendly_name=entity)

    def player(self, player: str, state: str = "idle", volume: float = 0.2) -> None:
        """A media player that takes the volume it is given."""
        self.players.add(player)
        self.set(player, state, volume_level=volume)

    def set(self, eid, state, _age_s=0, **attrs):
        known, self.states = self.states, self.building
        try:
            return super().set(eid, state, _age_s, **attrs)
        finally:
            self.states = known

    # ---- the connection

    def connect(self, up: bool) -> None:
        """The connection comes or goes, and whoever listens is told."""
        self.states = self.building if up else dict(self.building)
        (self.connected.set if up else self.connected.clear)()
        for told in list(self._conn):
            told(up)

    def forget_listeners(self) -> None:
        """The add-on's process is gone: nobody listens any more, and what it knew is gone with it."""
        self.connected.clear()
        self.states = {}
        for listeners in (self._listeners, self._conn, *getattr(self, "_events", {}).values()):
            listeners.clear()

    async def fire(self, eid, state, context=None, **attrs):
        if self.connected.is_set():
            await super().fire(eid, state, context, **attrs)
        else:
            _, new = self.set(eid, state, **attrs)
            new["context"] = context or self.context()

    async def emit_event(self, event_type, data, context=None):
        """A bus event, in the context given or in one of its own, as Home Assistant gives every event one."""
        event = {"event_type": event_type, "data": data, "context": context or self.context()}
        for heard in list(getattr(self, "_events", {}).get(event_type, [])) if self.connected.is_set() else ():
            answer = heard(event)
            if asyncio.iscoroutine(answer):
                await answer

    # ---- what it is asked

    def context(self, user_id=None, parent_id=None):
        given, self._given = self._given, None  # (`FakeHA` makes a call's context as it carries the call out: it was heard before)
        return given or super().context(user_id, parent_id)

    async def call_service(self, domain, service, *, target=None, data=None, return_response=False):
        name = f"{domain}.{service}"
        call = {"service": name, "target": target, "data": data, "return_response": return_response}
        self._note("query" if service.startswith(READS) else "call", call)
        try:
            if not self.connected.is_set():
                raise HAError("not connected")
            context = self.context()
            await self.emit_event("call_service", {"domain": domain, "service": service, "service_data": {**(data or {}), **(target or {})}}, context)
            after, refusal = self.answers.get(name, (0, None))
            if after:
                await asyncio.sleep(after)
            if refusal is not None:
                raise HAError(refusal)
            self._given = context
            answer = await super().call_service(domain, service, target=target, data=data, return_response=return_response)
        except Exception as exc:
            self._given = None
            self._note("refused", {**call, "error": str(exc)})
            raise
        await self._done(name, target or {}, data or {}, answer)
        return answer

    async def _done(self, name: str, target: dict, data: dict, answer: dict) -> None:
        """What a call that was taken does to the building, beyond what `FakeHA` sees to."""
        named = target.get("entity_id") or []
        named = [named] if isinstance(named, str) else named
        if name == f"{LUTRON_FADE}.get_scene":
            for load in answer["response"]["loads"]:
                load["level"] = round(self._level(data["scene"]) / 255 * 100, 1)
        elif name == f"{LUTRON_FADE}.fade_to_scene":
            if (job := answer["response"]["job_id"]) is not None:  # (None: its lights are there already)
                self.fades[data["scene"]] = job
        elif name == f"{LUTRON_FADE}.stop":
            stopped = set(data["entity_id"])
            self.fades = {scene: job for scene, job in self.fades.items() if not stopped & set(self.lutron_scenes[scene])}
        elif name == "scene.turn_on":  # (the Lutron system reports what follows by itself, once the call has been answered)
            answering = asyncio.create_task(self.press(named[0]))
            self._answering.add(answering)
            answering.add_done_callback(self._answering.discard)
        elif name in ("light.turn_on", "light.turn_off"):
            asked = data.get("brightness", round(data.get("brightness_pct", 100) * 255 / 100)) if name == "light.turn_on" else 0
            for light in named:
                if light not in self.lamps and any(light in lights for lights in self.lutron_scenes.values()):
                    await self._goes_to(light, asked, answer["context"])
        elif name == "media_player.volume_set":
            for player in (one for one in named if one in self.players):
                now = self.building[player]
                await self.fire(player, now["state"], answer["context"], **{**now["attributes"], "volume_level": data["volume_level"]})

    async def press(self, scene: str) -> None:
        """A keypad scene is pressed, from Home Assistant or at the wall."""
        for light in self.lutron_scenes.get(scene, ()):
            await self._goes_to(light, self._level(scene))
        for buttons in self.keypads.values():
            for button, led in buttons.items() if scene in buttons else ():
                lit = "on" if button == scene else "off"
                if self.building[led]["state"] != lit:
                    await self.fire(led, lit, **self.building[led]["attributes"])

    async def fade_goes_on(self, scene: str, part: float) -> None:
        """The Lutron fade to a scene brings each light this part of the way that is left, a call on each in the job's own context."""
        context = {"id": f"fadejob{self.fades[scene]}", "user_id": None, "parent_id": None}
        for light in self.lutron_scenes[scene]:
            now = self.building[light]["attributes"].get("brightness") or 0
            level = round(now + (self._level(scene) - now) * part)
            if level != now:
                step = {"domain": "light", "service": "turn_on" if level else "turn_off", "service_data": {"entity_id": light}}
                await self.emit_event("call_service", step, context)
                await self._goes_to(light, level, context)

    def _level(self, scene: str) -> int:
        return self.levels.get(scene, 128)  # (128: the 50 % that `FakeHA` answers for every keypad scene)

    async def _goes_to(self, light: str, brightness: int, context: dict | None = None) -> None:
        """A light of the Lutron system reports the level it has gone to, unless it was there."""
        had = self.building[light]["attributes"]
        if (had.get("brightness") or 0) != brightness:
            await self.fire(light, "on" if brightness else "off", context, **{**had, "brightness": brightness or None})

    async def set_state(self, entity_id, state, attributes=None):
        attributes = dict(attributes or {})
        written = {**attributes, "version": VERSION} if "version" in attributes else attributes
        self._note("post", {"entity": entity_id, "state": state, "attributes": written})
        await super().set_state(entity_id, state, attributes)

    async def rest(self, method, path, json=None):
        self._note("rest", {"method": method, "path": path, "json": json})
        answer = await super().rest(method, path, json)
        if path.startswith(SCENE_CONFIG):
            scene = f"scene.{path.removeprefix(SCENE_CONFIG)}"
            if method == "POST":
                await self.fire(scene, "unknown", id=json["id"])
            elif method == "DELETE":
                self.building.pop(scene, None)
        return answer

    async def command(self, msg_type, **kwargs):
        self._note("ws", {"type": msg_type, **kwargs})
        if not self.connected.is_set():
            raise HAError("not connected")
        return await super().command(msg_type, **kwargs)


class TapedStore(Store):
    """The store, with every write written down."""

    def __init__(self, path: Path, note: Note) -> None:
        super().__init__(path)
        self._conn.execute("PRAGMA synchronous=OFF")  # (a test need not survive a power cut)
        self._note = note

    def put(self, kind, id_, body):
        super().put(kind, id_, body)
        self._note("put", {"kind": kind, "id": id_, "body": body})

    def delete(self, kind, id_):
        there = super().delete(kind, id_)
        self._note("delete", {"kind": kind, "id": id_, "there": there})
        return there

    def forget_storyline(self, sid, tagged, keyed):  # (with every document of its own, in one go)
        super().forget_storyline(sid, tagged, keyed)
        self._note("delete", {"storyline": sid})

    def log(self, *args, **kwargs):
        entry = super().log(*args, **kwargs)
        self._note("log", entry)
        return entry


# ------------------------------------------------------------------------------------- the site


class _PythonLog(logging.Handler):
    """Writes down every line of the `cadence` loggers, and keeps the tracebacks for whoever reads a failure."""

    def __init__(self, note: Note) -> None:
        super().__init__()
        self._note = note
        self.tracebacks: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self._note("py", {"level": record.levelname, "text": record.getMessage()})
        if record.exc_info and record.levelno >= logging.ERROR:
            self.tracebacks.append("".join(traceback.format_exception(*record.exc_info)))


class TapedSite:
    """A site on the tape's clock, driven from outside only, and the tape of what it does.

    `documents` is what its store holds before it starts, as stored: `{kind: {id: body}}`, every storyline's. `storylines` are the
    storyline documents, for each storyline beside the first. What stands in the building the script puts there before `begin`, with
    `ha.button`, `ha.lamp`, `ha.switch`, `ha.player` and `ha.set`. After each of the methods below everything it began has come to rest, or
    waits for the clock. A script waits with `until` alone, and does one thing at a time."""

    def __init__(self, tmp_path, monkeypatch, start: datetime, documents: dict, storylines: list[dict]) -> None:
        self.clock = TapeClock(monkeypatch, start)
        self.tape: list[list] = []
        self.ha = TapedHA(self._note)
        self.ha.config["time_zone"] = str(start.tzinfo)
        self.store = TapedStore(tmp_path / "cadence.db", self._note)
        for kind, docs in {**documents, "storyline": {doc["id"]: doc for doc in storylines}}.items():
            for id_, body in docs.items():
                Store.put(self.store, kind, id_, body)  # (not on the tape: Cadence did not write it)
        self.python = _PythonLog(self._note)
        self._logger = logging.getLogger("cadence")
        monkeypatch.setattr(self._logger, "handlers", [self.python])
        monkeypatch.setattr(self._logger, "propagate", False)
        self._log_level = self._logger.level
        self._logger.setLevel(logging.DEBUG)
        monkeypatch.setattr(anyio.to_thread, "run_sync", _at_once)
        self._options = Options(dry_run=False, data_dir=tmp_path)
        self._site: Site | None = None
        self._http: httpx.AsyncClient | None = None
        self._process: _ProcessState | None = None

    def _note(self, kind: str, payload: Any) -> None:
        """Write an entry: the payload as it is now, whatever becomes of the object later."""
        self.tape.append([kind, self.clock.now().isoformat(), json.loads(json.dumps(payload))])

    # ---- the add-on starts and stops

    async def begin(self, connected: bool = True) -> None:
        """Build the site and start its own loop. With `connected`, Home Assistant has answered by its first tick."""
        asyncio.get_running_loop().set_exception_handler(self._task_lost)
        self._process = _ProcessState()
        await self.start_addon(connected)

    async def start_addon(self, connected: bool = False) -> None:
        """Start the add-on again after `stop_addon`, on the same store. Unless `connected`, its first tick comes before Home Assistant has
        answered; `connection(True)` is then for the script to say.

        It is what `cadence/main.py` does, with this Home Assistant and this store, without the sign-in, and without the starter's
        template that a store with none is given."""
        assert self._process is not None and self._site is None, "the add-on runs already, or `begin` has not been called"
        site = Site(self.ha, self.store, self._options, partial(self._note, "page"))
        site.share_chapters()
        app = FastAPI()
        app.include_router(build_router(site))
        app.include_router(build_lamp_router(site))
        self._http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://cadence")
        self._site = site
        site.start()
        if connected:
            self.ha.connect(True)
        await self.clock.settle()

    async def stop_addon(self) -> None:
        """Stop the add-on; what it posts while it stops is on the tape. Its process ends: its tasks, its listeners and what its modules
        hold in memory. The building goes on without it, for as long as the script goes on: `until` moves the clock, `state` changes what
        `start_addon` will find."""
        assert self._site is not None, "the add-on is not running"
        site, self._site = self._site, None
        try:
            await self.clock.finish(site.stop())
            await self._http.aclose()
            self.ha.forget_listeners()
            # What still runs is cancelled, the oldest first (asyncio numbers the names it gives), and what has a name of its own last.
            left = sorted(asyncio.all_tasks() - {asyncio.current_task()}, key=self._age)
            for task in left:
                task.cancel()
            await self.clock.finish(asyncio.gather(*left, return_exceptions=True))
        finally:
            self._process.put_back()
        self._process.look_again()

    @staticmethod
    def _age(task: asyncio.Task) -> tuple[bool, int, str]:
        name = task.get_name()
        number = name.removeprefix("Task-")
        return (False, int(number), "") if number.isdecimal() else (True, len(name), name)

    def _task_lost(self, loop: asyncio.AbstractEventLoop, context: dict) -> None:
        """A task failed and nobody asked how it went: asyncio says so, and it counts as an error of Cadence's."""
        exc = context.get("exception")
        self._note("py", {"level": "ERROR", "text": f"{context['message']}: {exc!r}"})
        if exc is not None:
            self.python.tracebacks.append("".join(traceback.format_exception(exc)))

    async def restart(self, connected: bool = False) -> None:
        """Stop the add-on and start it again at once (`stop_addon`, `start_addon`)."""
        await self.stop_addon()
        await self.start_addon(connected)

    async def end(self) -> None:
        """Stop the add-on for good, if it runs. A second time does nothing."""
        try:
            if self._site is not None:
                await self.stop_addon()
        finally:
            self.store.close()
            self._logger.setLevel(self._log_level)
            asyncio.get_running_loop().set_exception_handler(None)

    # ---- what happens around it

    async def until(self, hhmm: str, day: int | None = None) -> None:
        """Move the clock to the next time it is "HH:MM" (or "HH:MM:SS"); with `day`, on that day of the month, which must be to come
        (of the next month, less than a week off)."""
        await self.clock.until(self.clock.next(hhmm, day))

    def context(self, user: str | None = None) -> dict:
        """A context, as Home Assistant gives one to what somebody does: hand it to `event` and `state` to say that both are that."""
        return self.ha.context(user_id=user)

    async def state(self, entity: str, state: str, *, context: dict | None = None, **attrs) -> None:
        """An entity changes: with no `context` no call made it (a wall control, a sensor, the lamp's own app). It keeps the attributes
        it had but for `attrs`; a light that goes off has no brightness and no colour left."""
        had = (self.ha.building.get(entity) or {}).get("attributes") or {}
        off = {"brightness": None, "color_mode": None} if entity.startswith("light.") and state == "off" else {}
        await self.clock.finish(self.ha.fire(entity, state, context, **{**had, **off, **attrs}))

    async def event(self, kind: str, data: dict, user: str | None = None, context: dict | None = None) -> None:
        """An event on Home Assistant's bus, from that user or in that context. While the connection is lost nobody hears it."""
        await self.clock.finish(self.ha.emit_event(kind, data, context or self.context(user)))

    async def ask(self, method: str, path: str, **kw) -> None:
        """A request to the app. The answer goes on the tape: it is `tape[-1][2]["body"]`, for a script that needs it. (Not `/api/me`: nobody
        has signed in.)"""
        assert self._site is not None, "the add-on is not running: nobody answers"
        answer = await self.clock.finish(self._http.request(method, path, **kw))
        asked = answer.request.url.raw_path.decode()  # (with its query)
        self._note("http", {"method": method, "path": asked, "status": answer.status_code, "body": answer.json()})

    async def connection(self, up: bool) -> None:
        """The connection to Home Assistant is lost, or comes back."""
        assert self._site is not None, "the add-on is not running: it has no connection"
        self.ha.connect(up)
        await self.clock.settle()

    async def press(self, scene: str) -> None:
        """Somebody presses a keypad button at the wall."""
        assert scene in self.ha.lutron_scenes, f"no keypad button has {scene}"
        await self.clock.finish(self.ha.press(scene))

    async def fade_goes_on(self, scene: str, part: float) -> None:
        """The Lutron fade to a keypad scene has brought its lights this part of the way that was left (0.5: half of it)."""
        assert scene in self.ha.fades, f"no fade to {scene} is under way at {self.clock.now()}"
        await self.clock.finish(self.ha.fade_goes_on(scene, part))

    async def fade_finished(self, scene: str) -> None:
        """The Lutron fade to a keypad scene sends its last step, and the Lutron Scene Fade integration says it has finished."""
        await self.fade_goes_on(scene, 1)
        job = self.ha.fades.pop(scene)
        await self.event(f"{LUTRON_FADE}_finished", {"job_id": job, "scene": scene, "entity_ids": self.ha.lutron_scenes[scene]})

    def answers(self, service: str, *, after: float = 0, refusing: str | None = None) -> None:
        """How Home Assistant answers a service ("scene.turn_on") from now on: after so many seconds, or refusing, in these words.
        It holds for whatever the service is called on, over a restart too, until it is set again (`answers(service)`: at once, as ever)."""
        self.ha.answers[service] = (after, refusing)

    def deaf(self, lamp: str, deaf: bool = True) -> None:
        """A lamp stops doing what it is sent, though each call succeeds; or it does so again."""
        (self.ha.deaf.add if deaf else self.ha.deaf.discard)(lamp)

    def calendar_event(self, calendar: str, day: str, summary: str, **more) -> None:
        """An event is put in a calendar: all day on `day`, or from `start` to `end` when `more` gives them (`day` is asked for all
        the same). What is there is in `ha.calendar_events`, for a script that takes one away."""
        self.ha.add_event(calendar, day, summary, **more)

    def calendar_answers(self, calendar: str, answers: bool) -> None:
        """A calendar stops answering, or answers again."""
        (self.ha.unanswered_calendars.discard if answers else self.ha.unanswered_calendars.add)(calendar)

    def mark(self, text: str) -> None:
        """A line on the tape saying what the script did."""
        self._note("mark", text)


async def _at_once(func: Callable, *args: Any, **kwargs: Any) -> Any:
    """`anyio.to_thread.run_sync` with no thread: FastAPI runs a route's plain functions with it, and what a thread does falls
    wherever the machine lets it."""
    return func(*args)


# ------------------------------------------------------------------------------------- playing, showing, holding


async def play(
    name: str, script: Callable[[TapedSite], Awaitable[None]], setup: dict, *, tmp_path, monkeypatch, expects_errors: Sequence[str] = ()
) -> list:
    """Run `script(site)` on the site that `setup` describes (the `start`, `documents` and `storylines` of a `TapedSite`), and return the
    tape. A line of level ERROR on it fails, unless `expects_errors` names a text it holds: a tick that raises is only logged, and a
    building where nothing happens must not pass for a quiet one."""
    site = TapedSite(tmp_path, monkeypatch, **setup)
    try:
        await site.clock.oversee(script(site))
    except BaseException:
        with contextlib.suppress(AssertionError):  # (what the script failed on is what there is to know)
            await site.end()
        raise
    await site.end()
    if late := site.clock.take_over():
        pytest.fail(f"{name}: imported during the run, these went by the machine's clock: {late}", pytrace=False)
    wrong = [entry for entry in site.tape if entry[0] == "py" and logging.getLevelName(entry[2]["level"]) >= logging.ERROR]
    wrong = [entry for entry in wrong if not any(text in entry[2]["text"] for text in expects_errors)]
    if wrong:
        said = "\n".join(f"{at} {entry['text']}" for _, at, entry in wrong[:5])
        pytest.fail(f"{name}: logged at level ERROR ({len(wrong)}):\n{said}\n\n{''.join(site.python.tracebacks[:1])}", pytrace=False)
    return site.tape


def held(name: str, tape: list, evidence: Sequence[tuple[str, str]]) -> None:
    """Hold a tape to its recording: fail at the first entry that is not as recorded, to the letter of its JSON (1 is not 1.0, nor true),
    but for the last digits of the sun's height (`_sun_to_nine_places`), `conftest.CAME_SINCE` and `POSTED_SINCE`.

    `evidence` says what must be on the tape for the scenario to have happened: each a kind, and a text that the JSON of an entry of that
    kind holds. That JSON has its keys in order and a space after each comma and colon (`"now": "2026-…", "type": …`), which a recording
    has not: a text copied from one needs them put in. A tape without the evidence is not recorded; one that is only compared is held to
    its recording first, since that says best what is otherwise."""
    file = RECORDINGS / f"{name}.json.gz"
    tape = [entry for entry in tape if not (entry[0] == "post" and entry[2]["entity"] in POSTED_SINCE)]
    lines = [json.dumps(without_what_came_since(entry), sort_keys=True, ensure_ascii=False, separators=(",", ":")) for entry in tape]
    if os.environ.get(ASKED) == name:
        _shown(tape, evidence)
        _record(name, file, lines)
        return
    if not file.exists():
        pytest.fail(f"no recording `{name}`: record it on 44f90c8", pytrace=False)
    recorded = gzip.decompress(file.read_bytes()).decode().removeprefix("[\n").removesuffix("\n]\n").split(",\n")
    for i, (was, now) in enumerate(itertools.zip_longest(recorded, lines, fillvalue='"nothing: the tape ends here"')):
        if was != now and _sun_to_nine_places(was) != _sun_to_nine_places(now):
            before = "".join(f"  {_shortly(line)}\n" for line in recorded[max(0, i - 5) : i])
            differs = "".join(f"  {line}\n" for line in itertools.islice(_differences(json.loads(was), json.loads(now)), 20))
            pytest.fail(
                f"{name}: entry {i} of {len(recorded)} is not as recorded. The five before it:\n{before}"
                f"was: {_shortly(was)}\nis:  {_shortly(now)}\nwhat differs:\n{differs}",
                pytrace=False,
            )
    _shown(tape, evidence)


def _sun_to_nine_places(line: str) -> str:
    """An entry's JSON with the sun's height rounded to nine places. It is the one number that is told as it was worked out, and the last
    digit of a sine is the machine's mathematics library's own: a Mac and a Linux differ there. Everything else stays to the letter."""
    return re.sub(r'"elevation":(-?\d+\.\d{10,})(?=[,}])', lambda m: f'"elevation":{round(float(m[1]), 9)}', line)


def _shown(tape: list, evidence: Sequence[tuple[str, str]]) -> None:
    missing = list(evidence)
    for kind, _, payload in tape:
        if any(of == kind for of, _ in missing):
            text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
            missing = [(of, wanted) for of, wanted in missing if of != kind or wanted not in text]
    if missing:
        pytest.fail("\n  ".join(["the scenario did not happen: not on the tape", *map(str, missing)]), pytrace=False)


def _record(name: str, file: Path, lines: list[str]) -> None:
    """Write a recording that is not there yet, on 0.31.0's code."""
    package = Path(cadence.__file__).parent
    engine = package / "engine" / "engine.py"
    if not engine.is_file() or hashlib.sha256(engine.read_bytes()).hexdigest() != ENGINE_SHA256:
        pytest.fail("engine.py has changed: this would record what Cadence does now, not what 0.31.0 did", pytrace=False)
    if _code(package) != PACKAGE_SHA256:
        why = "a file beside engine.py has changed (`git status` and `git diff 44f90c8` say which)"
        pytest.fail(f"{why}: this would record what Cadence does now, not what 0.31.0 did", pytrace=False)
    if file.exists():
        pytest.fail(f"there is a recording `{name}` already: delete the file first if it is to be made again", pytrace=False)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(gzip.compress(("[\n" + ",\n".join(lines) + "\n]\n").encode(), mtime=0))


def _code(package: Path) -> str:
    """One SHA-256 for every file of the package: each path within it, in order, with the file's bytes. Left out is what the repository
    does not have: `__pycache__`, hidden files, which a file manager leaves about, and `static/`, where the web pages are built to and
    which git ignores for that reason."""

    def ours(path: Path) -> bool:
        return path.parts[0] != "static" and not any(part == "__pycache__" or part.startswith(".") for part in path.parts)

    files = sorted((path.as_posix(), file) for file in package.rglob("*") if file.is_file() and ours(path := file.relative_to(package)))
    return hashlib.sha256(b"".join(f"{path}\0".encode() + file.read_bytes() + b"\0" for path, file in files)).hexdigest()


def _shortly(text: str) -> str:
    return text if len(text) <= 400 else f"{text[:400]}… ({len(text)} characters)"


def _differences(was: Any, now: Any, place: str = "") -> Iterator[str]:
    """Where two entries differ, down to the value, with what each has there."""
    if isinstance(was, dict) and isinstance(now, dict):
        for key in sorted(was.keys() | now.keys()):
            yield from _differences(was.get(key, "(not there)"), now.get(key, "(not there)"), f"{place}.{key}")
    elif isinstance(was, list) and isinstance(now, list) and len(was) == len(now):
        for i, (a, b) in enumerate(zip(was, now, strict=True)):
            yield from _differences(a, b, f"{place}[{i}]")
    elif (before := json.dumps(was, sort_keys=True, ensure_ascii=False)) != (after := json.dumps(now, sort_keys=True, ensure_ascii=False)):
        yield f"{place or 'the entry'}: was {_shortly(before)}, is {_shortly(after)}"
