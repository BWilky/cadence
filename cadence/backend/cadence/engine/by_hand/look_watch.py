"""The keypad lights (LEDs) and the lights of the look that is on: which are lit, and which are still expected to change."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable

from ...ha.client import HAClient
from ..applied import is_record_of, look_sent
from ..sending.actions import Executor
from ..sending.lamp_runner import LampRunner
from ..ties import Asks
from .hands import HandWatch

log = logging.getLogger(__name__)


class LookWatch:
    def __init__(self, ask: Asks, ha: HAClient, exec: Executor, lamps: LampRunner, watch: HandWatch) -> None:
        self.ask = ask
        self.ha = ha
        self.exec = exec
        self.lamps = lamps
        self.watch = watch
        self.expected_leds: dict[str, tuple[str, float]] = {}  # led -> (state, grace_until_ts)
        self.active_leds: set[str] = set()
        # Both start empty at every start. The look on before the restart is taken up again once, on the first tick
        # connected to Home Assistant on which its LEDs are known, unless something sends them first (`take_up`).
        self.unwatched = True
        # The lights and switched loads of the keypad scenes of the look that is on, asked of the Lutron Scene Fade
        # integration in a spawned task whenever a look is applied: None until answered, or when they cannot be asked
        # for. `asked` counts the asks, so an answer for a look no longer on is dropped.
        self.lights: set[str] | None = None
        self.asked = 0
        self.tasks: set[asyncio.Task] = set()
        self._failed: str | None = None  # why the lamp groups last could not be read for the hand watch, logged once

    def every_led(self) -> set[str]:
        out = set()
        for sc in self.ask.scenes().values():
            for link in sc.ha_scenes:
                if link.led_entity:
                    out.add(link.led_entity)
        return out

    def knows(self, led: str) -> bool:
        """Whether it is the LED of a keypad scene, or one still expected to change."""
        return led in self.expected_leds or led in self.every_led()

    def waiting(self) -> list[tuple[str, float]]:
        """The LEDs still expected to light, each with the end of its grace time."""
        return [(led, until) for led, (want, until) in self.expected_leds.items() if want == "on"]

    def expect(self, new_leds: set[str], until: float) -> None:
        """Our LEDs should light; LEDs of scenes we're leaving should go dark. Whatever sends them (a look, a restore,
        a fade-off) sets them for what is on now: nothing is taken up after a start any more (`take_up`)."""
        self.unwatched = False
        for led in new_leds:
            if self.ha.is_on(led):
                self.active_leds.add(led)
            else:
                self.expected_leds[led] = ("on", until)
        for led in list(self.active_leds):
            if led not in new_leds:
                self.active_leds.discard(led)
                self.expected_leds[led] = ("off", until)

    def expect_too(self, leds: Iterable[str], until: float) -> None:
        """These should light as well, beside those of the look that is on (a scene tried)."""
        for led in leds:
            if not self.ha.is_on(led):
                self.expected_leds[led] = ("on", until)

    def forget(self, led: str) -> None:
        """Nothing is expected of this LED any more, lit or not."""
        self.active_leds.discard(led)
        self.expected_leds.pop(led, None)

    def take_up(self, connected: bool, want: tuple | None) -> None:
        """After a start, the look that was on before it is watched again, so the look's own LED going off is noticed
        as it is after an apply. Once per start, on a tick connected to Home Assistant from its beginning (an earlier one
        has no states, and may read the wrong clock), until something sends the LEDs (`expect` ends it): when the
        `applied` record is a look really sent (not only noted, not deferred) that is the look on now (`want`: the day,
        chapter and variant the tick picks, and whether the chapter changes look while it runs; one that does not keeps
        the recorded look all chapter, whatever its conditions pick now), its keypad LEDs that are lit are taken as
        active, as if they had just been seen to land, and its lights are asked for as an apply asks. While any of its
        LEDs has no known state yet (the Lutron integration still loading), the next tick tries again. An LED that is
        off is not taken: nothing is judged about what happened while Cadence was stopped. Nothing is sent, held or said
        here; whether a later change is judged is `KeypadChanges.led_changed`'s, as always."""
        if not (connected and self.ha.connected.is_set()):
            return  # (a later tick, the first connected one, does it)
        a = self.ask.applied()
        on_now = bool(
            want
            and look_sent(self.ask.applied())
            and is_record_of(self.ask.applied(), want[0], want[1])
            and (a.get("variant_key") == want[2] or not want[3])
        )
        if not on_now:
            self.unwatched = False
            return
        scenes = self.ask.scenes()
        ids = [sid for sid in a.get("scenes") or () if sid in scenes]
        known = {ln.led_entity: self.ha.is_on(ln.led_entity) for sid in ids for ln in scenes[sid].ha_scenes if ln.led_entity}
        if None in known.values():
            return  # not known yet: taken on a later tick, if nothing has sent them by then
        self.unwatched = False
        lit = {led for led, on in known.items() if on}
        self.active_leds |= lit
        if ids:
            self.learn_soon(ids)
        log.info("after the start, watching the keypad LEDs of the look that is on: %s", sorted(lit) or "none lit")

    def learn_soon(self, scene_ids: list[str]) -> None:
        """Ask, in the background, for the lights of the look just applied (`lights`). Until the answer comes they
        are not known. Returns at once; with no event loop running it does nothing."""
        self.asked += 1
        self.lights = None
        self.watch_again(())
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self.learn(scene_ids, self.asked))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def learn(self, scene_ids: list[str], asked: int) -> None:
        """The lights and switched loads of the keypad scenes of `scene_ids`, from the Lutron Scene Fade integration. Kept
        only if no other look was applied meanwhile; none found (not Lutron scenes, the integration missing) leaves them
        not known."""
        try:
            scenes = self.ask.scenes()
            lights: set[str] = set()
            for sid in scene_ids:
                sc = scenes.get(sid)
                for link in sc.ha_scenes if sc else []:
                    lights.update(await self.exec.lutron_scene_lights(link.entity_id))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — then they are not known, and a change by hand names the look
            log.warning("the look's lights could not be asked for", exc_info=True)
            return
        if asked == self.asked:
            self.lights = lights or None
            self.watch_again(lights)

    def watch_again(self, lights: Iterable[str]) -> None:
        """What the hand watch holds: the switches of the look that is on, and every switch that is a lamp (the watch drops
        any other switch's change, and each look applied resets what it holds). It never raises: with lamp groups that
        cannot be read it holds the look's lights alone, and says why once (the lamps never stop the lights)."""
        try:
            lamps = {e for e in self.lamps.watched() if e.startswith("switch.")}
        except Exception as exc:  # noqa: BLE001 — called from `apply`, before the look is recorded
            why = f"{type(exc).__name__}: {exc}"
            if self._failed != why:  # once per problem, not at every look
                self._failed = why
                log.warning("the lamp groups could not be read; the hand watch holds the look's lights alone", exc_info=True)
            lamps = set()
        else:
            self._failed = None
        self.watch.watch(set(lights) | lamps)
