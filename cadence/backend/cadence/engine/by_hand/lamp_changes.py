"""A lamp changed at its own switch or by somebody's lamp scene: noticed, judged, and put back or left as set."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace

from ...models import LampGroup, LampScene, hand_mode, leaves_on
from ..applied import look_key
from ..registries import Registries
from ..sending.actions import Executor
from ..sending.ha_scenes import HASceneSync, was_activated
from ..sending.lamp_runner import LampRunner
from ..sending.lamps import LampTarget, read_level, resolve
from ..ties import Asks, Tells
from . import hands
from .hands import HandChange, HandWatch
from .hold import Hold
from .put_back import PutBack
from .telling import ChangeTelling

log = logging.getLogger(__name__)


class LampChanges:
    def __init__(
        self,
        ask: Asks,
        tell: Tells,
        *,
        exec: Executor,
        lamps: LampRunner,
        watch: HandWatch,
        registries: Registries,
        hold: Hold,
        put_back: PutBack,
        telling: ChangeTelling,
        touched: Callable[..., bool],
        ha_scenes: HASceneSync,
        lamp_scenes: Callable[[], dict[str, LampScene]],
        lamp_groups: Callable[[], list[LampGroup]],
    ) -> None:
        self.ask = ask
        self.tell = tell
        self.exec = exec
        self.lamps = lamps
        self.watch = watch
        self.registries = registries
        self.hold = hold
        self.put_back = put_back
        self.telling = telling
        self.touched = touched  # (lamp, lamp=True): whether it is one of the lamps fading off as the building empties
        self.ha_scenes = ha_scenes
        self.lamp_scenes = lamp_scenes
        self.lamp_groups = lamp_groups
        # The lamps changed by hand on a chapter that puts its lights back, each being judged (`_judge_lamp_change`):
        # task -> lamp, until the judging acts.
        self.judging: dict[asyncio.Task, str] = {}
        self._failed: str | None = None  # why the lamp groups last could not be read, logged once

    def judging_now(self) -> asyncio.Task | None:
        """The judging of a lamp's change still under way, if one is."""
        return next((t for t in self.judging if not t.done()), None)  # (each leaves it when it acts)

    def reported(self, entity_id: str, old: dict | None, new: dict | None) -> bool:
        """A state change, for the lamps: a lamp in a group that reports something, or a lamp scene activated in Home Assistant.
        Whether it was such a lamp, handled without an error. It never raises."""
        lamp = False
        try:
            if entity_id.startswith(("light.", "switch.")) and entity_id in self._lamps_heard():  # the prefix first: this runs on every change
                heard = self.lamps.on_state(entity_id, old, new)
                if heard == "by_hand":
                    was, live = read_level(old), read_level(new)
                    on = was is not None and live is not None and was.brightness == 0 < live.brightness
                    self._lamp_by_hand(entity_id, reported=was is not None, switched_on=on)  # (`reported`: not one coming back)
                elif heard == "left":
                    self._lamp_by_hand(entity_id, reported=False)  # the fade-off hears of it; it is never judged for a put-back
                lamp = True
        except Exception:  # noqa: BLE001 — the lamps must never stop the rest of a state change
            log.warning("a lamp's state change could not be handled: %s", entity_id, exc_info=True)
        try:
            if entity_id.startswith("scene.") and was_activated(old, new):
                self._lamp_scene_activated(entity_id, new)
        except Exception:  # noqa: BLE001 — as above
            log.warning("a lamp scene's activation could not be handled: %s", entity_id, exc_info=True)
        return lamp

    def _lamps_heard(self) -> set[str]:
        """Every lamp in a group, for a light's or a switch's change. It never raises: with lamp groups that cannot be
        read it answers none, and says why once for each reason (as `look_watch.watch_again` does), not at every change."""
        try:
            lamps = self.lamps.watched()
        except Exception as exc:  # noqa: BLE001 — runs in the WebSocket reader, on every light's change
            why = f"{type(exc).__name__}: {exc}"
            if self._failed != why:
                self._failed = why
                log.warning("the lamp groups could not be read; a lamp's change is not handled until they can be", exc_info=True)
            return set()
        self._failed = None
        return lamps

    def _lamp_scene_activated(self, entity_id: str, new: dict | None) -> None:
        """Something other than Cadence activated a lamp scene's Home Assistant scene (Cadence never does): check its
        lamps get there, and leave them as it set them until the next look. During the fade-off, each lamp it turns on
        counts as a lamp changed by hand there (the fade-off stops); one that only turns lamps off, an off button's
        script say, lets the fade-off carry on to empty."""
        scene_id = self.ha_scenes.lamp_scene_id(entity_id, new)
        scene = self.lamp_scenes().get(scene_id) if scene_id is not None else None
        if scene is None:
            return
        targets = resolve([scene], self.lamp_groups())
        said = f"'{scene.name}' was activated in Home Assistant: its lamps stay as it set them until the next look"
        self.tell.log("info", "scene", said, {"entity_id": entity_id, "lamps": sorted(targets), "dry_run": self.ask.dry_run()})
        with self.exec.deliberate():  # its check's re-sends finish what someone else did: not a look Cadence applied
            self.lamps.activated(targets)
        # Home Assistant writes the scene's state before it sends the lamps: their reports will find them already
        # changed by hand, so they are taken as touched here. Not in a dry run, where the reports still count.
        self.handed_over(targets)

    def handed_over(self, targets: dict[str, LampTarget]) -> None:
        """These lamps were just given levels by something other than the look (an activated scene, a preview, a try)
        and now count as changed by hand. During the fade-off each one turned on counts as a lamp changed by hand there
        (the fade-off stops); one turned off touches nothing."""
        for entity, target in targets.items():
            if target.brightness > 0 and entity in self.lamps.by_hand:
                self._lamp_by_hand(entity)

    def _lamp_by_hand(self, entity_id: str, *, reported: bool = False, switched_on: bool = False) -> None:
        """A lamp was newly changed by hand. During the fade-off that counts as a light changed by hand. `reported`: the
        lamp's own report made it so (not a Try, a preview or an activated scene handing it over, nor a lamp coming back
        from unreachable): on a chapter that puts its lights back (`puts_back`), where the change came from is
        judged (`_lamp_changed`). `switched_on`: that report was of a lamp going from off to on."""
        self.touched(entity_id, lamp=True)
        if reported and self.puts_back():
            self._lamp_changed(entity_id, switched_on)

    def puts_back(self) -> bool:
        """Whether a lamp of the look changed by hand now is judged, to be put back or left as set: the chapter puts its
        lights back, no hold is in force, and Cadence runs the look (`Asks.running`). Otherwise it is left until
        the next look, as on any chapter. The lamp runner asks it too, to leave the saying to the engine."""
        return hand_mode(self.ask.chapter()) == "put_back" and not self.hold.active and self.ask.running

    def _lamp_changed(self, entity_id: str, switched_on: bool) -> None:
        """A lamp of the look was changed by hand on a chapter that puts its lights back: judged `hands.SETTLE_S` later
        (`_judge_lamp_change`), in a task, so that Cadence's own call just before it is known as its own by then. The lamp
        stays marked by hand meanwhile. Runs in the WebSocket reader: it never waits."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # (never so in a running add-on) nothing can be judged: the lamp is left as set
        at, when = self.watch.clock(), self.ask.now().isoformat(timespec="seconds")
        task = loop.create_task(self._judge_lamp_change(entity_id, at, when, look_key(self.ask.applied()), self.hold.begun, switched_on))
        self.judging[task] = entity_id
        task.add_done_callback(lambda done: self.judging.pop(done, None))

    async def _judge_lamp_change(self, entity_id: str, at: float, when: str, look: tuple | None, holds: int, switched_on: bool) -> None:
        """Where a lamp's change seen at `at` came from (`HandWatch.judge` with the lamp alone). At its own switch, a
        remote or anything else with no Home Assistant call behind it: a wall change, put back with the look's lights in
        the one wait (`put_back.wall_change`), unless the chapter leaves on a lamp somebody switched on (`_lamp_left_on`). Through
        Home Assistant, or not known: left as set, marked by hand, with no hold (lamps never begin one). A failure here
        leans towards "through Home Assistant"."""
        try:
            await asyncio.sleep(hands.SETTLE_S)
            try:
                change = self.watch.judge(
                    [entity_id], at, pressed=None, lutron=self.registries.lutron, expand=self.registries.expand, user_name=self.registries.user_name
                )
            except Exception:  # noqa: BLE001 — never put back on a guess
                log.warning("could not tell where a lamp's change came from", exc_info=True)
                change = HandChange(lights=[], scene=None, source="home_assistant", by=None, known=False)
            self.judging.pop(asyncio.current_task(), None)  # judged: what it does next is said by what it does
            if self.watch.own_change(entity_id, at):
                # A late report of Cadence's own send (a look's, a fade's): nobody's doing, so nothing to put back and
                # nothing counted. The lamp stays as the runner left it, said as on any chapter.
                self.lamps.say_by_hand(entity_id)
                return
            if not change.through_ha:
                if not (switched_on and self._lamp_left_on(entity_id, change, look, holds)):
                    self.put_back.wall_change(change, {}, at=at, when=when, look=look, holds=holds, lamps={entity_id}, keypad=False)
                return
            if change.lights or change.known:
                text = self.telling.words(replace(change, lights=change.lights or [(entity_id, "changed")]), {})
            else:
                text = f"{self.telling.name(entity_id)} was changed by hand"
            self.tell.log("info", "override", f"{text}: left as set", {**self.telling.detail(change), "outcome": None})
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a task's failure must not go unseen
            log.exception("a lamp's change could not be judged")

    def _lamp_left_on(self, entity_id: str, change: HandChange, look: tuple | None, holds: int) -> bool:
        """A lamp somebody switched on at its own switch, on a chapter that leaves such a lamp on (`leaves_on`): when the look
        has it off it is not put back and counts toward no limit. It stays marked by hand, as a lamp changed on a chapter that
        carries on, until the next look, or until it is switched off again (`LampRunner.leave_on`): off by now, there is
        nothing to say either. False when it is to go by the wall change's own way: the chapter puts every lamp back, the look
        has this one on, or something stops any put-back now, which is then said."""
        if not leaves_on(self.ask.chapter()) or self.put_back.stops(look, holds) is not None:
            return False
        kept = self.lamps.leave_on(entity_id)
        if kept:
            on = replace(change, lights=[(entity_id, "on")])  # (not "changed", for one Cadence switched off a moment before)
            self.tell.log("info", "override", f"{self.telling.words(on, {})}: left on", {**self.telling.detail(on), "outcome": None})
        return kept is not None

    def say_unjudged(self, lamps: list[str]) -> None:
        """Cadence is stopping: these lamps' changes were still being judged, and are said."""
        for lamp in lamps:
            try:
                said = f"{self.telling.name(lamp)} was changed by hand: not put back, Cadence stopped"
                self.tell.log("info", "override", said, {"entity_id": lamp, "outcome": None})
            except Exception:  # noqa: BLE001 — the store may be what failed, or already closed on the way out
                log.warning("a lamp's change could not be said", exc_info=True)
