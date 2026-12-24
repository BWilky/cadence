"""The site: one engine per storyline, run one after another under one lock.

A site with only the storyline ``main`` behaves as a lone engine always did. The engines' own ``run()`` loops are
never started: the site's loop below is that loop, taken over every engine. A storyline is added, changed and removed
here while the site runs (``add``, ``change``, ``remove``).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import Callable
from typing import Any

from ..config import Options
from ..migrate import migrate_chapters, migrate_hold_length
from ..models import Storyline
from ..store import Store
from ..storylines import (
    KIND_CHAPTER,
    KIND_STORYLINE,
    MAIN,
    SwitchedByHand,
    forget_storyline,
    ids_in_use,
    new_storyline_id,
    scoped,
    stored_storylines,
    storyline_ids,
    unused_storyline_documents,
)
from .engine import KIND_LAMP_GROUP, KIND_LAMP_SCENE, KIND_PLAN, KIND_SCENE, KIND_TEMPLATE, Engine
from .ha_scenes import HASceneSync

log = logging.getLogger(__name__)

# What a storyline holds, as `Site.contents` counts it: the key, the kind of document, and the words for one and for several.
_CONTENTS = (
    ("templates", KIND_TEMPLATE, "template", "templates"),
    ("chapters", KIND_CHAPTER, "chapter", "chapters"),
    ("scenes", KIND_SCENE, "scene", "scenes"),
    ("lamp_groups", KIND_LAMP_GROUP, "lamp group", "lamp groups"),
    ("lamp_scenes", KIND_LAMP_SCENE, "lamp scene", "lamp scenes"),
    ("days", KIND_PLAN, "planned day", "planned days"),
)

# What a new storyline starts with, beside its own dry run: auto mode always on (the usual default, a weekly schedule with no
# windows, would leave it off for ever), and its look sent again after ten minutes away.
_NEW_SETTINGS = {"auto_source": "always", "resend_after_minutes": 10}

_NAME_MAX = 60  # characters in a storyline's name
_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")


class UnknownStoryline(KeyError):
    """No engine runs for this storyline."""


def _usable_colour(colour: str) -> str | None:
    """A storyline's colour as it is kept: "" is none. ValueError for what is not written as a colour."""
    if not colour:
        return None
    if not _COLOUR.fullmatch(colour):
        raise ValueError("A colour looks like #7fb1d6")
    return colour


class Site:
    def __init__(self, ha: Any, store: Store, opts: Options, emit: Callable[[dict], Any]) -> None:
        self.ha = ha
        self.store = store
        self.opts = opts
        self.emit = emit
        self._lock = asyncio.Lock()  # one tick at a time across every storyline
        self._wake = asyncio.Event()  # any engine's wake() starts the next pass
        self.skipped: dict[str, str] = {}
        self._stop = False
        self._task: asyncio.Task | None = None
        # main first: if it cannot be built the site cannot start, as before.
        # One chain of lamp scene writes for the site, as for the lock: a reconcile never overlaps another storyline's
        # write, and a refusal by Home Assistant's scene configuration is said once. Said in main's log.
        self._scenes = HASceneSync(ha, lambda level, message, detail=None: self.main._log(level, "system", message, detail))
        # What is switched by hand is the site's too: one for every engine, read once, so a switch made through one is seen
        # by all on their next tick. Its line is said in main's log, as those of Away's periods are.
        self.switches = SwitchedByHand(store, lambda level, kind, message, detail=None: self.main._log(level, kind, message, detail))
        self.main = self._engine_for(MAIN)
        self.engines: dict[str, Engine] = {MAIN: self.main}
        for key, why in unused_storyline_documents(store).items():  # a hand-written document's mistake is said
            self.skipped[key] = why
            self.main._log("error", "system", f"Storyline document '{key}' was not used: {why}")
        for sid in storyline_ids(store):
            if sid == MAIN:
                continue
            try:
                self.engines[sid] = self._engine_for(sid)
            except Exception as exc:  # noqa: BLE001 — one storyline's trouble must not stop the others
                self.skipped[sid] = str(exc)
                self.main._log("error", "system", f"Storyline '{sid}' was left out: {exc}")
        self.main.running = set(self.engines)

    def _engine_for(self, sid: str) -> Engine:
        """An engine for a storyline, with what the site's engines share."""
        return Engine(
            self.ha,
            self.store,
            self.opts,
            self.emit,
            sid,
            lock=self._lock,
            wake=self._wake,
            scene_sync=self._scenes,
            switches=self.switches,
            others=lambda: [eng for eng in self.engines.values() if eng.storyline != sid],
        )

    # ------------------------------------------------------------------ lookups
    def engine(self, storyline: str = MAIN) -> Engine:
        try:
            return self.engines[storyline]
        except KeyError:
            raise UnknownStoryline(storyline) from None

    def storylines(self) -> list[Storyline]:
        """``main`` first, then the stored storylines that have an engine, in their order."""
        out = [Storyline(id=MAIN, name=self.main.settings().site_name)]
        for sid in self.engines:
            if sid == MAIN:
                continue
            doc = self.store.get(KIND_STORYLINE, sid)
            out.append(Storyline(**doc) if doc else Storyline(id=sid, name=sid))
        return out

    def left_out(self) -> list[tuple[Storyline, str]]:
        """The stored storylines that do not run, as their engine could not be built, in their order, each with why
        (`skipped`). One can be removed, and nothing else. A document that is no storyline at all is not among them."""
        return [(s, self.skipped.get(s.id) or "it could not be started") for s in stored_storylines(self.store) if s.id not in self.engines]

    def _name_of(self, sid: str) -> str:
        """What a storyline is called, whether it runs or was left out. UnknownStoryline for any other."""
        if sid in self.engines:
            return self.engines[sid].storyline_name()
        for s, _ in self.left_out():
            if s.id == sid:
                return s.name
        raise UnknownStoryline(sid)

    def is_dry_run(self) -> bool:
        return self.main.is_dry_run()

    def wake(self) -> None:
        self._wake.set()

    # ------------------------------------------------------------------ adding, changing and removing a storyline
    async def add(self, name: str, color: str | None = None) -> Storyline:
        """A new storyline, which runs from the next pass on. It has nothing yet, so nothing runs in it, and it starts in a
        dry run of its own. Nothing of another storyline's changes. ValueError, in words for a person, for a name or a colour
        that cannot be used. If its engine cannot be built the storyline is taken out again, and the error raised. Once it
        runs it is added: a failure to say so is only logged."""
        async with self._lock:
            name = self._usable_name(name)
            made = Storyline(
                id=new_storyline_id(name, ids_in_use(self.store)),
                name=name,
                color=_usable_colour(color or ""),
                order=max((s.order for s in stored_storylines(self.store)), default=0) + 1,
                dry_run=True,
                settings=dict(_NEW_SETTINGS),
            )
            self.store.put(KIND_STORYLINE, made.id, made.model_dump())
            eng: Engine | None = None
            try:
                eng = self._engine_for(made.id)
                if self.ha.connected.is_set():
                    eng._on_connection(True)
                else:
                    eng.take_place(self.main)
            except Exception as exc:
                await self._take_back(made.id, eng, str(exc))
                raise
            self.engines[made.id] = eng
            self.main.running = set(self.engines)
            try:
                self._changed(f'Storyline "{name}" added (dry run)')
            except Exception:  # noqa: BLE001 — it runs all the same: nobody is to think that nothing was added
                log.exception("storyline %s was added, but that could not be said", made.id)
            return made

    async def _take_back(self, sid: str, eng: Engine | None, why: str) -> None:
        """Undo an `add` whose engine could not be built or connected (`why`). What goes wrong here is only logged: the caller
        is to hear why nothing was added. A storyline whose documents will not go is left out, and can be removed."""
        try:
            if eng is not None:
                await eng.leave()
        except Exception:  # noqa: BLE001 — its documents go all the same
            log.exception("the engine of storyline %s could not be stopped", sid)
        finally:
            try:
                forget_storyline(self.store, sid)
            except Exception:  # noqa: BLE001 — as above
                log.exception("the documents of storyline %s could not be deleted", sid)
                self.skipped[sid] = why
                with contextlib.suppress(Exception):
                    self._changed()  # the list has it now, with why

    async def change(self, sid: str, *, name: str | None = None, color: str | None = None, dry_run: bool | None = None) -> Storyline:
        """Change what is given and return the storyline (None: left as it is; a colour of "": none). Of the first storyline
        only the name can be changed: it is the site's name. Switching a dry run off sends nothing now: the lights are put right
        by the next chapter, or by "Re-apply current chapter"; a manual hold begun in it ends with it (`Engine.end_dry_run`).
        ValueError and UnknownStoryline as `add` and `engine`."""
        async with self._lock:
            if sid == MAIN and color is not None:
                raise ValueError("The first storyline has no colour of its own")
            if sid == MAIN and dry_run is not None:
                raise ValueError("The first storyline has no dry run of its own: its switch is the whole site's, in Settings")
            eng = self.engine(sid)
            if name is not None:
                name = self._usable_name(name, sid)
            was = eng.storyline_name()
            said: list[str] = []
            if name is not None and name != was:
                said.append(f'Storyline "{was}" renamed to "{name}"')
            if sid == MAIN:
                if said:
                    s = eng.settings()
                    s.site_name = name
                    eng.save_settings(s)
                    self._changed(*said)
                return Storyline(id=MAIN, name=eng.storyline_name())
            given: dict[str, Any] = {key: value for key, value in (("name", name), ("dry_run", dry_run)) if value is not None}
            if color is not None:
                given["color"] = _usable_colour(color)
            if dry_run is False:
                await eng.end_dry_run()  # (before its document is read: the settings in it can be saved while this waits)
            stored = self.store.get(KIND_STORYLINE, sid) or {"id": sid, "name": sid}
            before = Storyline(**stored)
            after = before.model_copy(update=given)
            if after == before:
                return before
            if after.dry_run != before.dry_run:
                said.append(f'Storyline "{after.name}": dry run {"on" if after.dry_run else "off"}')
            self.store.put(KIND_STORYLINE, sid, after.model_dump())
            eng.days_stale()  # its entities carry its name
            self._changed(*said)
            return after

    async def remove(self, sid: str) -> None:
        """Remove a storyline with everything it holds, one that was left out (`left_out`) as well. Its lights stay as they
        are; its entities and its mirrored lamp scenes go from Home Assistant; the activity log keeps its lines. If its
        documents cannot be deleted the error is raised and it runs on as it was."""
        async with self._lock:
            held = self.contents(sid)
            name = self._name_of(sid)
            forget_storyline(self.store, sid)
            # From here to `leave`'s own first wait nothing else runs: no part of the engine is left with its documents gone.
            eng = self.engines.pop(sid, None)
            self.skipped.pop(sid, None)
            self.main.running = set(self.engines)
            try:
                if eng is not None:
                    await eng.leave()
            finally:
                self.main._mirror_all()  # its lamp scenes are gone: so are their mirrors in Home Assistant
                parts = [f"{held[key]} {one if held[key] == 1 else more}" for key, _, one, more in _CONTENTS if held[key]]
                self._changed(f'Storyline "{name}" removed' + (f", with {', '.join(parts)}" if parts else ""))

    def contents(self, sid: str) -> dict[str, int]:
        """How much a storyline holds, one that was left out as well, and so how much goes when it is removed. ValueError for
        the first storyline, which cannot be."""
        if sid == MAIN:
            raise ValueError("The first storyline cannot be removed")
        self._name_of(sid)  # one there is
        view = scoped(self.store, sid)
        return {key: len(view.list(kind)) for key, kind, _, _ in _CONTENTS}

    def _usable_name(self, name: str, sid: str | None = None) -> str:
        """The name as it is kept, for a new storyline or for `sid`. ValueError for a blank one, one that is too long, and one
        that another storyline has, whether or not that one runs."""
        name = name.strip()
        if not name:
            raise ValueError("A storyline needs a name")
        if len(name) > _NAME_MAX:
            raise ValueError(f"A name can be at most {_NAME_MAX} characters")
        names = {MAIN: self.main.storyline_name()} | {s.id: s.name for s in stored_storylines(self.store)}
        for other, theirs in names.items():
            if other != sid and theirs.strip().casefold() == name.casefold():
                raise ValueError(f'There is already a storyline called "{theirs}"')
        return name

    def _changed(self, *said: str) -> None:
        """The storylines changed: said in Activity (the first storyline's log), told to the open pages once, and the next
        pass starts now. Each is done whether or not the one before it could be; the error is then raised."""
        try:
            for line in said:
                self.main._log("info", "system", line)
        finally:
            try:
                self.emit({"type": "storylines"})
            finally:
                self.wake()

    # ------------------------------------------------------------------ start
    def share_chapters(self) -> None:
        """Turn the chapters written out in each storyline's templates and coming days into shared ones
        (`migrate_chapters`), and say in Activity what was done. Run once at start, before the first tick, and after
        the starter seed has been loaded, so a fresh install's templates are moved too. Not in `Engine.__init__`: the
        engines built by the tests keep their chapters written out, as the tests expect.

        Before that, the chapters are given how long the building's hold lasted (`migrate_hold_length`), while those
        still written out in full can be reached: the shared chapters made of them then carry it."""
        for eng in list(self.engines.values()):
            try:
                for note in migrate_hold_length(eng.store):
                    eng._log("info", "system", note)
            except Exception:  # noqa: BLE001 — one storyline's trouble must not stop the others
                log.exception("the hold's length was not moved to the chapters (storyline %s)", eng.storyline)
            try:
                for note in migrate_chapters(eng.store):
                    eng._log("info", "system", note)
            except Exception:  # noqa: BLE001 — one storyline's trouble must not stop the others
                log.exception("chapters were not shared (storyline %s)", eng.storyline)

    # ------------------------------------------------------------------ loop
    async def tick_all(self) -> None:
        for eng in list(self.engines.values()):
            try:
                async with self._lock:
                    if eng in self.engines.values():  # (not one removed while this pass waited for the lock)
                        await eng.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("engine tick failed (storyline %s)", eng.storyline)

    async def _run(self) -> None:
        self.main._log("info", "system", f"Cadence engine starting (dry run: {self.is_dry_run()})")
        while not self._stop:
            # Cleared before the pass, not after: a sensor that changes while it runs must start the next one at once.
            self._wake.clear()
            await self.tick_all()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=max(5, self.main.settings().tick_seconds))

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="cadence-site")

    async def stop(self) -> None:
        self._stop = True
        self._wake.set()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        for eng in list(self.engines.values()):
            try:
                await eng.stop()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — one engine's trouble must not leave another running
                log.exception("engine stop failed (storyline %s)", eng.storyline)
