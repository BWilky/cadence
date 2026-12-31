"""The lights going off as the building empties: begun, landed, stopped and put back."""

from __future__ import annotations

import logging
from collections.abc import Iterable

from ...ha.client import HAClient
from ...models import CadenceScene, LampLevel, PresenceConfig, Settings
from ..actions import LUTRON_FADE, MIN_LUTRON_FADE_S, Executor
from ..by_hand.look_watch import LookWatch
from ..lamp_runner import LampRunner
from ..lamps import read_level
from ..ties import Asks, Tells
from .look_lamps import LookLamps
from .look_on import LookOn

log = logging.getLogger(__name__)


class FadeOff:
    def __init__(
        self,
        ha: HAClient,
        ask: Asks,
        tell: Tells,
        *,
        exec: Executor,
        lamps: LampRunner,
        look_watch: LookWatch,
        look_on: LookOn,
        look_lamps: LookLamps,
    ) -> None:
        self.ha = ha
        self.ask = ask
        self.tell = tell
        self.exec = exec
        self.lamps = lamps
        self.look_watch = look_watch
        self.look_on = look_on
        self.look_lamps = look_lamps

    async def start(
        self, cfg: PresenceConfig, s: Settings, scene: CadenceScene, off_led: str | None
    ) -> tuple[dict[str, int | str], dict[str, dict]] | None:
        """Send the lights off, over the day's minutes: what the lights and the lamps were at, to put them back if someone turns up.
        None: they went off at once."""
        await self.exec.stop_lutron_fades()
        self.look_on.transition = None  # the look's own fade stops here, and the fade-off is not a transition
        seconds = cfg.fade_off_minutes * 60
        snapshot: dict[str, int | str] = {}
        lamp_snapshot: dict[str, dict] = {}
        pressed = []
        started = lamps_fading = False
        if seconds >= MIN_LUTRON_FADE_S:
            lights: list[str] = []
            for link in scene.ha_scenes:
                lights += await self.exec.lutron_scene_lights(link.entity_id)
            snapshot = self._levels(lights)
            try:
                lamps = self.look_lamps.targets([scene])
                lamp_snapshot = self._lamp_levels(lamps)
                lamps_fading = self.lamps.apply(lamps, seconds)  # returns at once: a fade, or a burst if no lamp has far to go
            except Exception as exc:  # noqa: BLE001 — the lamps must never stop the Lutron side of the fade-off
                self.look_lamps.broke(exc)
            for link in scene.ha_scenes:
                if await self.exec.fade_lutron_scene(link.entity_id, seconds, land=False):
                    started = True
                else:
                    pressed.append(link)
        self.look_watch.expect({off_led} if off_led else set(), self.ask.clock() + seconds + max(s.override_grace_seconds, 60))
        if not started and not lamps_fading:
            if seconds < MIN_LUTRON_FADE_S:  # (from a minute they were sent above, as a burst: none had far to go)
                try:
                    self.lamps.apply(self.look_lamps.targets([scene]), 0)  # a burst, alongside the off scene
                except Exception as exc:  # noqa: BLE001 — the lamps must never stop the off scene
                    self.look_lamps.broke(exc)
            await self.exec.apply_scene(scene)
            return None
        for link in pressed:
            data = {"transition": link.transition} if link.transition is not None else None
            await self.exec.call("scene", "turn_on", target={"entity_id": link.entity_id}, data=data)
        return snapshot, lamp_snapshot

    async def land(self, scene: CadenceScene) -> None:
        """The fade-off's time is up: the lights are sent off, whatever became of the fade."""
        self.exec.forget_lutron_fades()
        try:
            # The off scene is pressed again as a backstop; so are its lamps, if their fade was lost (a broken
            # step, a dry run). Not while it is still fading or its landing is being checked: that would stop it.
            if not self.lamps.look_under_way and (lamps := self.look_lamps.targets([scene])):
                self.lamps.apply(lamps, 0)
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the off scene
            self.look_lamps.broke(exc)
        await self.exec.apply_scene(scene)

    async def stop(self, snapshot: dict[str, int | str]) -> None:
        """Stop the fade-off. After a restart or a reconnect Cadence no longer tracks the fade, but Home
        Assistant is still running it: stop it by the lights it was started on (`snapshot`). The lamps stop where they are."""
        try:
            self.lamps.stop()
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the Lutron fade from being stopped
            log.debug("lamp fade not stopped", exc_info=True)
            self.tell.log("warning", "action", f"The lamp fade could not be stopped: {type(exc).__name__}: {exc}")
        if self.exec.lutron_fades:
            await self.exec.stop_lutron_fades()
        elif snapshot:
            await self.exec.call(LUTRON_FADE, "stop", None, {"entity_id": sorted(snapshot)})

    async def put_back(self, snapshot: dict[str, int | str], skip: set[str]) -> None:
        by_level: dict[int, list[str]] = {}
        others: dict[tuple[str, str], list[str]] = {}
        for e, v in snapshot.items():
            if e in skip:
                continue
            if isinstance(v, int):
                by_level.setdefault(v, []).append(e)
            else:
                others.setdefault((e.split(".")[0], f"turn_{v}"), []).append(e)
        for level, ents in sorted(by_level.items(), reverse=True):
            if level:
                await self.exec.call("light", "turn_on", {"entity_id": ents}, {"brightness": level, "transition": 2})
            else:
                await self.exec.call("light", "turn_off", {"entity_id": ents}, {"transition": 2})
        for (domain, service), ents in others.items():
            await self.exec.call(domain, service, {"entity_id": ents})

    def put_back_lamps(self, snapshot: dict[str, dict], skip: set[str]) -> None:
        """Put the lamps back from the fade-off's snapshot, but for those in `skip`. Returns at once."""
        if not snapshot:
            return
        try:
            self.lamps.restore({e: LampLevel(**level) for e, level in snapshot.items()}, skip)
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the Lutron lights coming back
            self.look_lamps.broke(exc)

    def _levels(self, entities: list[str]) -> dict[str, int | str]:
        """What the lights are at right now, to put them back if someone turns up during the fade-off."""
        snap: dict[str, int | str] = {}
        for e in entities:
            st = self.ha.state(e)
            if st not in ("on", "off"):
                continue
            if e.startswith("light."):
                b = self.ha.attr(e, "brightness")
                snap[e] = (int(b) if b is not None else 255) if st == "on" else 0
            else:
                snap[e] = st
        return snap

    def _lamp_levels(self, lamps: Iterable[str]) -> dict[str, dict]:
        """What the lamps are at right now, with their tone or colour, to put them back if someone turns up during the
        fade-off. A lamp that cannot be reached is left out: there is nothing to put back."""
        snap: dict[str, dict] = {}
        for e in lamps:
            level = read_level(self.ha.states.get(e))
            if level is not None:
                snap[e] = level.model_dump()
        return snap
