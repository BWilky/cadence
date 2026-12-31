"""The lamp scenes mirrored as Home Assistant scenes: written in the background, one change at a time and in order."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from ...models import LampGroup, LampScene
from ...store import KIND_LAMP_GROUP, KIND_LAMP_SCENE
from ...storylines import StorylineStore, scoped, storyline_ids
from .ha_scenes import HASceneSync

log = logging.getLogger(__name__)

MIRROR_WAIT_S = 5.0  # how long a lamp route waits for Home Assistant's scenes to be written before it answers


class LampSceneMirror:
    """One storyline's part in it: its lamp scenes kept in step. The jobs of every storyline are in the sync's `tasks`, which
    the engines of a site share, and each job waits for those before it."""

    def __init__(
        self,
        store: StorylineStore,
        ha_scenes: HASceneSync,
        log: Callable[..., None],
        lamp_groups: Callable[[], list[LampGroup]],
        lamp_scenes: Callable[[], dict[str, LampScene]],
    ) -> None:
        self.store = store
        self.ha_scenes = ha_scenes
        self.log = log  # what is said in Activity: (level, kind, message, detail)
        self.lamp_groups = lamp_groups
        self.lamp_scenes = lamp_scenes
        self.own: set[asyncio.Task] = set()  # the jobs this storyline asked for, not done yet

    @property
    def tasks(self) -> set[asyncio.Task]:
        return self.ha_scenes.tasks

    def one(self, scene_id: str, name: str) -> None:
        """Bring one lamp scene's Home Assistant scene into step with the store: written, or removed if it is gone. One
        that another storyline holds is that storyline's to keep in step, and is left alone."""

        async def job() -> None:
            scene = self.lamp_scenes().get(scene_id)
            if scene is None:
                if self.store.base.get(KIND_LAMP_SCENE, scene_id) is not None:
                    return  # another storyline's (a delete of it was refused): its mirror stays
                await self.ha_scenes.delete(scene_id)
            else:
                await self.ha_scenes.put(scene, self.lamp_groups())

        self._run(job, f"Lamp scene {name}")

    def all(self) -> None:
        """Write every lamp scene's Home Assistant scene and remove those whose lamp scene is gone. The reconcile removes
        every mirrored scene it is not handed, so it is handed every storyline's, whichever engine asks; each storyline's
        scenes with its own lamp groups, so a scene is written as `one` writes it."""

        async def job() -> None:
            sets: list[tuple[list[LampScene], list[LampGroup]]] = []
            for sid in storyline_ids(self.store.base):
                view = scoped(self.store.base, sid)
                scenes = [LampScene(**d) for d in view.list(KIND_LAMP_SCENE)]
                sets.append((scenes, [LampGroup(**d) for d in view.list(KIND_LAMP_GROUP)]))
            await self.ha_scenes.reconcile(sets)

        self._run(job, "The lamp scenes")

    def _run(self, job: Callable[[], Any], what: str) -> None:
        """Run `job` (it writes Home Assistant's scenes) in the background, after the one before it; if it fails, `what`
        could not be kept in step. With no event loop running it does nothing: the reconcile at the next connect catches
        up. Returns at once."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        task = asyncio.create_task(self._running(job, what, set(self.tasks)))
        for tasks in (self.tasks, self.own):
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    async def _running(self, job: Callable[[], Any], what: str, before: set[asyncio.Task]) -> None:
        loop = asyncio.get_running_loop()
        if waiting := [t for t in before if not t.done() and t.get_loop() is loop]:
            await asyncio.wait(waiting)  # one change at a time, in order: a save then a delete arrive in that order
        try:
            await job()
        except Exception as exc:  # noqa: BLE001 — Home Assistant's scenes must never fail a save
            log.debug("Home Assistant's scenes not written", exc_info=True)
            why = str(exc) or type(exc).__name__
            self.log("error", "system", f"{what} could not be kept in step with Home Assistant: {why}", {"error": why})

    async def mirrored(self, timeout: float | None = None) -> None:
        """Wait, MIRROR_WAIT_S at most, for Home Assistant's scenes to be written (the lamp routes answer after). A
        failure is logged where it happens; running out of time is logged here, and the writing carries on."""
        loop = asyncio.get_running_loop()
        tasks = {task for task in self.tasks if task.get_loop() is loop}
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=MIRROR_WAIT_S if timeout is None else timeout)
        if pending:
            self.log("warning", "system", "Home Assistant's lamp scenes are still being written; they carry on in the background")
