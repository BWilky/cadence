"""The site: one engine per storyline, run one after another under one lock.

A site with only the storyline ``main`` behaves as a lone engine always did. The engines' own ``run()`` loops are
never started: the site's loop below is that loop, taken over every engine.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any

from ..config import Options
from ..migrate import migrate_chapters, migrate_hold_length
from ..models import Storyline
from ..store import Store
from ..storylines import KIND_STORYLINE, MAIN, SwitchedByHand, storyline_ids, unused_storyline_documents
from .engine import Engine
from .ha_scenes import HASceneSync

log = logging.getLogger(__name__)


class UnknownStoryline(KeyError):
    """No engine runs for this storyline."""


class Site:
    def __init__(self, ha: Any, store: Store, opts: Options, emit: Callable[[dict], Any]) -> None:
        self.store = store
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
        # by all on their next tick. Its line is said in main's log, as Away's are.
        self.switches = SwitchedByHand(store, lambda level, kind, message, detail=None: self.main._log(level, kind, message, detail))
        self.main = Engine(ha, store, opts, emit, MAIN, lock=self._lock, wake=self._wake, scene_sync=self._scenes, switches=self.switches)
        self.engines: dict[str, Engine] = {MAIN: self.main}
        for key, why in unused_storyline_documents(store).items():  # a hand-written document's mistake is said
            self.skipped[key] = why
            self.main._log("error", "system", f"Storyline document '{key}' was not used: {why}")
        for sid in storyline_ids(store):
            if sid == MAIN:
                continue
            try:
                self.engines[sid] = Engine(
                    ha, store, opts, emit, sid, lock=self._lock, wake=self._wake, scene_sync=self._scenes, switches=self.switches
                )
            except Exception as exc:  # noqa: BLE001 — one storyline's trouble must not stop the others
                self.skipped[sid] = str(exc)
                self.main._log("error", "system", f"Storyline '{sid}' was left out: {exc}")
        self.main.running = set(self.engines)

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

    def is_dry_run(self) -> bool:
        return self.main.is_dry_run()

    def wake(self) -> None:
        self._wake.set()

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
