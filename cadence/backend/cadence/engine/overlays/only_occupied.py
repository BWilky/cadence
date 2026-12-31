"""Whether the building is empty, in use or fading off, on a day that runs only when occupied."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from ...ha.client import HAClient
from ...models import CadenceScene, DayPlan, PresenceConfig, PresenceRuntime, Settings, Template, TimeoutBand
from ..by_hand.hold import Hold
from ..by_hand.look_watch import LookWatch
from ..reporting.day_journal import DayJournal, minutes
from ..sending.actions import LAND_MARGIN_S
from ..sending.fade_off import FadeOff
from ..sending.lamp_runner import LampRunner
from ..sending.look_lamps import LookLamps
from ..sending.look_on import LookOn
from ..sensors import Sensors
from ..ties import Asks, Tells
from ..today import Moment

log = logging.getLogger(__name__)

# Why the hold begun when "run only when occupied" starts on lights that are on: not a change by hand, so it is never timed.
LIGHTS_FOUND_ON = "lights were on when run only when occupied started"


def timeout_minutes(bands: list[TimeoutBand], t: time) -> float:
    """The quiet time allowed at `t`: the band with the latest start at or before it. Before the first
    start of the day the last band still runs (it wrapped past midnight)."""
    ordered = sorted(bands, key=lambda b: b.start)
    hhmm = t.strftime("%H:%M")
    current = ordered[-1]
    for b in ordered:
        if b.start <= hhmm:
            current = b
    return current.minutes


@dataclass(frozen=True)
class AsFound:
    """The building as a tick finds it, on a day that runs only when occupied."""

    scene: CadenceScene  # the off scene
    off_led: str | None  # its keypad light: lit when every Lutron light is off
    on: bool | None  # someone is on the presence sensor. None: it does not say
    awake: bool  # someone is on the keep-awake sensor, which counts only while the building is in use or fading off
    dark: bool | None  # nothing the off scene turns off is on. None: not known


class OnlyOccupied:
    def __init__(
        self,
        stored: dict | None,
        ha: HAClient,
        ask: Asks,
        tell: Tells,
        *,
        sensors: Sensors,
        lamps: LampRunner,
        hold: Hold,
        look_on: LookOn,
        look_watch: LookWatch,
        look_lamps: LookLamps,
        fade_off: FadeOff,
        day_journal: DayJournal,
    ) -> None:
        self.ha = ha
        self.ask = ask
        self.tell = tell
        self.sensors = sensors
        self.lamps = lamps
        self.hold = hold
        self.look_on = look_on
        self.look_watch = look_watch
        self.look_lamps = look_lamps
        self.fade_off = fade_off
        self.day_journal = day_journal
        # Where the building is (empty / in use / fading off). None while the mode is off.
        self.record: PresenceRuntime | None = PresenceRuntime(**stored) if stored else None
        self._saved: str | None = None  # its last activity, as last stored
        self.members: set[str] = set()  # the sensors it goes by, while the day runs so
        self.cfg: PresenceConfig | None = None  # the settings of the day that runs only when occupied, as the tick found it
        self.off_lamps: set[str] = set()  # the lamps the off scene turns off: one on means the building is not dark
        self._off_lamps_failed: str | None = None  # why they last could not be worked out, logged once
        self.hold_wanted: str | None = None  # why a manual hold is to begin on this tick
        self._warned: str | None = None  # why the mode cannot run, as last said

    def stored(self) -> dict | None:
        return self.record.model_dump() if self.record else None

    def saved(self) -> None:
        """The store has taken what `stored` says."""
        self._saved = self.record.last_activity if self.record else None

    def stops(self) -> str | None:
        if self.record is None or self.record.state == "in_use":
            return None  # (keypad LEDs follow the lights going off: nobody pressed anything)
        return "the building is empty" if self.record.state == "empty" else "the lights are fading off"

    @property
    def off_scene(self) -> str | None:
        """The off scene, while the mode runs: its press is never put back."""
        return self.cfg.off_scene_id if self.cfg and self.record else None

    def goes_by(self, cfg: PresenceConfig | None, s: Settings, *, off: bool) -> None:
        """The day's settings from this tick on. `off`: Cadence is switched off, and the mode does not run."""
        self.cfg = None if off else cfg
        self.members = self.sensors.members(cfg.sensor, s) | self.sensors.members(cfg.keep_awake, s) if cfg else set()

    def config(self, tmpl: Template | None, plan: DayPlan | None, s: Settings) -> PresenceConfig | None:
        """The day's "run only when occupied" settings: its own when the day runs its own chapters, else its
        template's. None when the mode is off or cannot work."""
        cfg, problem = self.check(tmpl, plan, s)
        if problem:
            if self._warned != problem:
                self._warned = problem
                self.tell.log("warning", "presence", f"Run only when occupied is switched on but {problem}; it is not running")
            return None
        self._warned = None
        return cfg

    def check(self, tmpl: Template | None, plan: DayPlan | None, s: Settings) -> tuple[PresenceConfig | None, str | None]:
        """`config` without its warning: (the settings, None) when the mode can run, (None, why not) when it
        is switched on but cannot, (None, None) when it is off. Writes nothing, so it can be asked about any template."""
        cfg = plan.presence if plan and plan.chapters is not None else (tmpl.presence if tmpl else None)
        if not cfg or not cfg.enabled:
            return None, None
        if cfg.off_scene_id not in self.ask.scenes():
            return None, "its off scene no longer exists"
        if cfg.sensor and cfg.sensor.startswith("group:") and not self.sensors.members(cfg.sensor, s):
            return None, "its sensor group is empty or gone"
        return cfg, None

    async def step(self, cfg: PresenceConfig, s: Settings, now: datetime) -> str | None:
        """Advance empty / in use / fading off. Returns what brought the building into use when the current
        look should come up right now (a pickup), else None."""
        scene = self.ask.scenes()[cfg.off_scene_id]
        off_led = next((ln.led_entity for ln in scene.ha_scenes if ln.led_entity), None)
        self.off_lamps = self._lamps_turned_off(scene)
        dark = self.is_dark(off_led)
        st = self.sensors.state(cfg.sensor, s)
        on = True if st == "on" else False if st == "off" else None
        found = AsFound(scene, off_led, on, self._kept_awake(cfg, s), dark)
        p = self.record
        if p is None:
            return self._begins(cfg, s, now, on, dark)
        self._sensor(p, on, now)
        if p.state == "empty":
            return self._while_empty(p, cfg, s, now, found)
        if p.state == "in_use":
            return await self._while_in_use(p, cfg, s, now, found)
        return await self._while_fading_off(p, cfg, s, now, found)

    def _begins(self, cfg: PresenceConfig, s: Settings, now: datetime, on: bool | None, dark: bool | None) -> str | None:
        """The mode starts: in use when someone is seen or the lights are on, else empty."""
        iso = now.isoformat()
        if on:
            p = PresenceRuntime(state="in_use", since=iso, last_activity=iso, cause=self.sensors.seen_by(cfg.sensor, s))
            self.tell.log("info", "presence", f"Run only when occupied: in use ({p.cause})")
            if dark:
                # Someone is there and the building is dark: they get the look now, like any arrival.
                self.record = p
                self.tell.save()
                return p.cause
        elif dark:
            p = PresenceRuntime(state="empty", since=iso, last_activity=iso, led_confirmed=True)
            self.tell.log("info", "presence", "Run only when occupied: empty, lights off")
        else:
            p = PresenceRuntime(state="in_use", since=iso, last_activity=iso, cause="lights already on", lit=dark is False)
            self.tell.log("info", "presence", "Run only when occupied: lights are on with nobody on the sensors; they get the usual timeout")
            self.hold_wanted = LIGHTS_FOUND_ON
        self.record = p
        self.tell.save()
        return None

    def _sensor(self, p: PresenceRuntime, on: bool | None, now: datetime) -> None:
        """The presence sensor is lost, or back: said once."""
        if on is None and not p.sensor_down:
            p.sensor_down = True
            self.tell.log("warning", "presence", "The presence sensor is unavailable; lights will not fade off until it is back")
            self.tell.save()
        elif on is not None and p.sensor_down:
            p.sensor_down = False
            if p.state == "in_use":
                p.last_activity = now.isoformat()
            self.tell.log("info", "presence", "The presence sensor is back")
            self.tell.save()
        self.day_journal.sensor_trouble("presence", on is None, now)

    def _while_empty(self, p: PresenceRuntime, cfg: PresenceConfig, s: Settings, now: datetime, found: AsFound) -> str | None:
        """The building is empty: until someone is seen, or switches a light on."""
        if found.on:
            cause = self.sensors.seen_by(cfg.sensor, s)
            self.in_use(now, cause)
            self.tell.save()
            return cause
        if found.dark and not p.led_confirmed:
            p.led_confirmed = True
            self.tell.save()
        elif found.dark is False and p.led_confirmed:
            # The building stopped being dark with nobody on the sensors: someone switched a light (or a lamp) on.
            self.in_use(now, "a light was switched on")
            p.lit = True
            if found.off_led:
                self.look_watch.forget(found.off_led)
            self.hold_wanted = "lights switched on in the empty building"
            self.tell.log("info", "presence", "In use (a light was switched on by hand)")
            self.tell.event("lights_on", by_hand=True)
            self.tell.save()
        return None

    async def _while_in_use(self, p: PresenceRuntime, cfg: PresenceConfig, s: Settings, now: datetime, found: AsFound) -> str | None:
        """The building is in use: until it has been quiet for the timeout, or everything was switched off by hand."""
        if found.dark is False and not p.lit:
            p.lit = True
            self.tell.save()
        if found.on and p.awaits_arrival:
            # The first person seen since a template change found the lights on with nobody there: they get the
            # new template's look now, as anyone walking into an empty building does (the tick ends the hold).
            cause = self.sensors.seen_by(cfg.sensor, s)
            self.in_use(now, cause)
            self.tell.save()
            return cause
        # A lamp that cannot be reached was not switched off: lamps dropping off the network together (a Wi-Fi drop,
        # Home Assistant restarting) must not read as everyone leaving. The timeout takes the building off as usual.
        unreachable = any(self.ha.is_on(e) is None for e in self.off_lamps)
        if p.lit and found.dark and not found.on and not unreachable:
            # Everything on the off button (and its lamps) is off again and nobody is on the sensors: whoever switched
            # lights on has switched them off and gone. Back to empty, so the next arrival gets the look.
            self.tell.log("info", "presence", "Everything was switched off by hand")
            self.empty(now, found.off_led, by_hand=True)
            return None
        if found.on or found.awake:
            p.last_activity = now.isoformat()
            if self._saved is None or (now - datetime.fromisoformat(self._saved)).total_seconds() >= 60:
                self.tell.save()
            return None
        if found.on is None:
            return None
        limit = timeout_minutes(cfg.timeouts, now.time())
        if now >= datetime.fromisoformat(p.last_activity) + timedelta(minutes=limit):
            await self._start_fade_off(cfg, s, found.scene, found.off_led, now, limit)
        return None

    async def _while_fading_off(self, p: PresenceRuntime, cfg: PresenceConfig, s: Settings, now: datetime, found: AsFound) -> str | None:
        """The lights are fading off: until they are off, someone turns up, or a light is changed by hand."""
        if found.on or found.awake:
            return await self._someone_back(cfg, s, now, cfg.sensor if found.on else cfg.keep_awake)
        if p.touched and p.touched_at and now >= datetime.fromisoformat(p.touched_at) + timedelta(seconds=2):
            await self._changed_by_hand(now)
            return None
        if p.fade_ends is None or now >= datetime.fromisoformat(p.fade_ends):
            await self.fade_off.land(found.scene)
            self.empty(now, found.off_led)
        return None

    def in_use(self, now: datetime, cause: str) -> None:
        p = self.record
        assert p
        iso = now.isoformat()
        p.state, p.since, p.last_activity, p.cause = "in_use", iso, iso, cause
        p.by_hand, p.led_confirmed, p.fade_ends, p.snapshot, p.touched, p.touched_at = False, False, None, {}, [], None
        p.lit, p.lamp_snapshot, p.awaits_arrival = False, {}, False

    async def _start_fade_off(self, cfg: PresenceConfig, s: Settings, scene: CadenceScene, off_led: str | None, now: datetime, limit: float) -> None:
        """The building has been quiet for `limit` minutes: its lights go off."""
        p = self.record
        assert p
        were = await self.fade_off.start(cfg, s, scene, off_led)
        if were is None:
            self.tell.log("info", "presence", f"Quiet for {limit:g} min → lights off")
            self.empty(now, off_led, quiet=limit)
            return
        snapshot, lamp_snapshot = were
        p.state, p.since, p.awaits_arrival = "fading_off", now.isoformat(), False
        p.fade_ends = (now + timedelta(seconds=cfg.fade_off_minutes * 60 + LAND_MARGIN_S)).isoformat()
        p.by_hand, p.snapshot, p.touched, p.touched_at = self.hold.active, snapshot, [], None
        p.lamp_snapshot = lamp_snapshot
        detail = {"lights": len(snapshot), "lamps": len(lamp_snapshot)}
        self.tell.log("info", "presence", f"Quiet for {limit:g} min → fading off over {cfg.fade_off_minutes:g} min", detail)
        self.tell.event("fading_off", quiet=minutes(limit), fade=minutes(cfg.fade_off_minutes))
        self.tell.save()

    def empty(self, now: datetime, off_led: str | None, *, quiet: float | None = None, by_hand: bool | None = None) -> None:
        """The building is empty. `quiet` (the timeout that ran out) or `by_hand` say why, for the day journal."""
        p = self.record
        assert p
        p.state, p.since, p.awaits_arrival = "empty", now.isoformat(), False
        p.by_hand, p.fade_ends, p.snapshot, p.touched, p.touched_at, p.lamp_snapshot = False, None, {}, [], None, {}
        # Darkness has to be seen before a light coming on counts: after a fade-off a lamp that missed its off command
        # keeps the building from being dark, so it cannot bring it back into use either.
        p.led_confirmed = bool(self.is_dark(off_led))
        self.look_on.transition = None  # the lights are off, by the off scene or by hand: no fade of the look is left
        if self.hold.active:
            self.hold.release("released: the building is empty", "empty")
        self.tell.log("info", "presence", "Empty · lights off")
        self.tell.event("empty", quiet=minutes(quiet), by_hand=by_hand)
        self.tell.save()

    async def _someone_back(self, cfg: PresenceConfig, s: Settings, now: datetime, ref: str | None = None) -> str | None:
        """Someone turned up while the lights were fading off (on the sensor `ref`; the main one by default)."""
        p = self.record
        assert p
        await self.fade_off.stop(p.snapshot)
        cause = self.sensors.seen_by(ref or cfg.sensor, s)
        by_hand, snapshot, lamp_snapshot = p.by_hand and self.hold.active, p.snapshot, p.lamp_snapshot
        self.in_use(now, cause)
        self.tell.save()
        if not by_hand:
            return cause  # the look comes back, its lamps with it
        self.fade_off.put_back_lamps(lamp_snapshot, set())  # returns at once: the lamps leave with the Lutron lights
        await self.fade_off.put_back(snapshot, set())
        self.tell.log("info", "presence", f"In use ({cause}) → lights back as they were set by hand")
        self.tell.event("lights_on", cause=cause)
        return None

    async def _changed_by_hand(self, now: datetime) -> None:
        """Someone changed a light during the fade-off: their lights stay, the rest go back to where they were."""
        p = self.record
        assert p
        touched, snapshot, lamp_snapshot = set(p.touched), p.snapshot, p.lamp_snapshot
        await self.fade_off.stop(p.snapshot)
        self.in_use(now, "a light was changed by hand")
        self.fade_off.put_back_lamps(lamp_snapshot, touched)  # returns at once: the lamps leave with the Lutron lights
        await self.fade_off.put_back(snapshot, touched)
        n = len(touched)
        self.hold_wanted = f"{n} light{'s' if n != 1 else ''} changed by hand during the fade-off"
        self.tell.log("info", "presence", "In use (a light was changed by hand) → fade-off stopped, the other lights are back as they were")
        self.tell.event("lights_on", by_hand=True)
        self.tell.save()
        self.tell.wake()

    async def end(self, why: str, *, lights_back: bool = False) -> None:
        """The day no longer runs so, or Cadence is off. `lights_back`: lights that were fading off go back to where they were."""
        half_way = self.record if self.record and self.record.state == "fading_off" else None
        if half_way:
            await self.fade_off.stop(half_way.snapshot)
        self.record = None
        self.hold_wanted = None
        self.off_lamps = set()
        self.tell.log("info", "presence", f"Run only when occupied stopped: {why}")
        self.tell.save()
        if half_way and lights_back:
            self.fade_off.put_back_lamps(half_way.lamp_snapshot, set())  # returns at once: the lamps leave with the Lutron lights
            await self.fade_off.put_back(half_way.snapshot, set())

    def touched_in_fade_off(self, entity_id: Any, lamp: bool) -> bool:
        """Whether `entity_id`, just changed by hand, is one of the lights fading off as the building empties (`lamp`: one of the
        lamps). It then counts as changed by hand there (`_touched`)."""
        p = self.record
        if not (p and p.state == "fading_off" and entity_id in (p.lamp_snapshot if lamp else p.snapshot)):
            return False
        self._touched(entity_id)
        return True

    def _touched(self, entity_id: str) -> None:
        """A light or lamp was changed by hand during the fade-off. Others changed with it are gathered for two seconds;
        then the fade-off stops (see `_changed_by_hand`)."""
        p = self.record
        assert p
        if entity_id in p.touched:
            return
        p.touched.append(entity_id)
        if not p.touched_at:
            p.touched_at = self.ask.now().isoformat()
            with contextlib.suppress(RuntimeError):
                asyncio.get_running_loop().call_later(2.2, self.tell.wake)
        self.tell.save()

    def arrived(self) -> None:
        """Someone changed the lights: the hold is theirs from now on, even one a template change began, so whoever is
        seen next no longer gets the new template's look (see `PresenceRuntime.awaits_arrival`)."""
        if self.record and self.record.awaits_arrival:
            self.record.awaits_arrival = False
            self.tell.save()

    def _kept_awake(self, cfg: PresenceConfig, s: Settings) -> bool:
        """Is someone on the keep-awake sensor? Unavailable counts as no: it must never hold the lights on."""
        return bool(cfg.keep_awake) and self.sensors.state(cfg.keep_awake, s) == "on"

    def is_dark(self, off_led: str | None) -> bool | None:
        """Is the building dark? Not while any lamp the off scene turns off is on (one unreachable counts as off); else
        what the off scene's LED says: lit means every Lutron light is off. None when the LED is unknown or missing."""
        if any(self.ha.is_on(e) for e in self.off_lamps if e not in self.lamps.left):  # a lamp left alone is nobody's to turn off
            return False
        return self.ha.is_on(off_led) if off_led else None

    def _lamps_turned_off(self, scene: CadenceScene) -> set[str]:
        """The lamps a Cadence scene's lamp scenes turn off (those in a group). A lamp the off scene leaves on, a night
        light say, is not among them: it never keeps the building from being dark."""
        try:
            lamps = {e for e, t in self.look_lamps.targets([scene]).items() if t.brightness == 0}
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the building's state from moving on
            why = f"{type(exc).__name__}: {exc}"
            if self._off_lamps_failed != why:  # once per problem, not every tick
                self._off_lamps_failed = why
                log.warning("the off scene's lamps could not be worked out", exc_info=True)
                said = f"The off scene's lamps could not be worked out ({why}); whether the building is dark reads its LED alone"
                self.tell.log("warning", "presence", said)
            return set()
        self._off_lamps_failed = None
        return lamps

    def shown(self, moment: Moment) -> dict | None:
        """Where the building stands, for the pages. None: the mode does not run."""
        cfg, p, s, now = self.cfg, self.record, moment.s, moment.now
        if cfg is None or p is None:
            return None
        seen = self.sensors.state(cfg.sensor, s) == "on"
        awake = p.state != "empty" and not seen and self._kept_awake(cfg, s)
        active = seen or awake
        limit = timeout_minutes(cfg.timeouts, now.time())
        off_at = None
        if p.state == "in_use" and not active and not p.sensor_down:
            off_at = (datetime.fromisoformat(p.last_activity) + timedelta(minutes=limit)).isoformat()
        return {
            "state": p.state,
            "since": p.since,
            "last_activity": p.last_activity,
            "active": active,  # someone is on the sensors right now (the keep-awake one counts unless the building is empty)
            "kept_awake_by": self.sensors.seen_by(cfg.keep_awake, s) if awake else None,  # only that sensor holds the lights on
            "timeout_minutes": limit,
            "off_at": off_at,  # when the fade-off starts if it stays quiet
            "fade_ends_at": p.fade_ends if p.state == "fading_off" else None,
            "by_hand": self.hold.active if p.state == "in_use" else p.by_hand,
            "sensor": self.sensors.label(cfg.sensor, s),
            "sensor_down": p.sensor_down,
            "cause": p.cause,
        }
