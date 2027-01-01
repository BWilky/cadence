"""Executes Cadence Scenes against Home Assistant — or only pretends to, in dry-run mode."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from ...ha.client import HAClient, context_id
from ...models import CadenceScene, HAAction, MusicAction
from ...store import Store

log = logging.getLogger(__name__)

# Hears how a chapter's music action went once it has run: (where, action, error or None).
# `where` is the action's place in the chapter's music (see ChapterMusic.actions), which tells two actions on one
# player apart.
MusicResult = Callable[[str, MusicAction, "str | None"], Any]

LUTRON_FADE = "lutron_scene_fade"  # github.com/BWilky/lutron_scene_fade
LUTRON_FADE_FINISHED = f"{LUTRON_FADE}_finished"
LUTRON_FADE_RELEASED = f"{LUTRON_FADE}_released"
MIN_LUTRON_FADE_S = 60.0  # anything shorter is left to the keypad button's own programmed fade
LAND_MARGIN_S = 3.0

# Hears each call Home Assistant took: (the context id it answered, whether someone's press in the app sent it).
CallHeard = Callable[["str | None", bool], Any]
# Set inside `Executor.deliberate()`. A context variable, so a tick running meanwhile in another task is not marked,
# and tasks started under it (a Lutron fade's landing, say) are.
_deliberate: contextvars.ContextVar[bool] = contextvars.ContextVar("cadence_deliberate", default=False)


def deliberate_now() -> bool:
    """Whether a call made here would be someone's press in the app (inside `Executor.deliberate()`): the lamp runner
    reports its own calls with it."""
    return _deliberate.get()


@dataclass
class LutronFade:
    """A fade Cadence started in the Lutron Scene Fade integration, remembered until it lands or is stopped."""

    scene: str
    entities: list[str]
    duration: float
    started: float = field(default_factory=time.monotonic)
    overridden: set[str] = field(default_factory=set)  # lights someone changed by hand meanwhile
    land: bool = True  # False: whoever started the fade fires the scene itself when the time is up


class Executor:
    def __init__(self, ha: HAClient, store: Store, is_dry_run: Callable[[], bool], emit: Callable[[dict], Any]) -> None:
        self.ha = ha
        self.store = store
        self.is_dry_run = is_dry_run
        self.emit = emit
        self._fades: dict[str, asyncio.Task] = {}
        self._delayed: set[asyncio.Task] = set()
        self.lutron_fades: dict[str, LutronFade] = {}  # integration job id -> fade
        self._no_fade_noted: set[str] = set()
        self._tasks: set[asyncio.Task] = set()
        # Told of every call Home Assistant took, with its context id, so the hand watch knows Cadence's own calls.
        self.on_call: CallHeard | None = None
        # Told whenever `lutron_fades` changes, so the hand watch knows which lights Cadence's own fades are stepping.
        self.on_fades: Callable[[], Any] | None = None

    # ------------------------------------------------------------------ plumbing
    @staticmethod
    @contextlib.contextmanager
    def deliberate() -> Iterator[None]:
        """Calls made inside are someone's press in the app (the Scenes page's Test, the Lamps page's sends), not a look
        Cadence applies. Tasks started inside (a lamp burst's check and its re-sends) are marked too."""
        token = _deliberate.set(True)
        try:
            yield
        finally:
            _deliberate.reset(token)

    async def _ha_call(self, domain: str, service: str, **kwargs: Any) -> Any:
        """Call Home Assistant, and tell `on_call` the context id of a call it took."""
        res = await self.ha.call_service(domain, service, **kwargs)
        if self.on_call is not None:
            try:
                self.on_call(context_id(res), deliberate_now())
            except Exception:  # noqa: BLE001 — the call went out; noting it must not turn that into a failure
                log.exception("could not note a call's context")
        return res

    def _log(self, level: str, message: str, detail: dict | None = None) -> None:
        entry = self.store.log(level, "action", message, detail)
        self.emit({"type": "log", "entry": entry})

    async def call(self, domain: str, service: str, target: dict | None = None, data: dict | None = None) -> bool:
        return await self.call_error(domain, service, target, data) is None

    async def call_error(self, domain: str, service: str, target: dict | None = None, data: dict | None = None) -> str | None:
        """Call a service. None when it worked (or would have, in a dry run), else what Home Assistant answered."""
        desc = f"{domain}.{service} {target or ''} {data or ''}".strip()
        if self.is_dry_run():
            self._log("info", f"DRY RUN — would call {desc}", {"domain": domain, "service": service, "target": target, "data": data})
            return None
        try:
            await self._ha_call(domain, service, target=target, data=data)
            self._log("info", f"called {desc}", {"domain": domain, "service": service, "target": target, "data": data})
            return None
        except Exception as exc:  # noqa: BLE001
            self._log("error", f"failed {desc}: {exc}", {"domain": domain, "service": service, "error": str(exc)})
            return str(exc) or type(exc).__name__

    # ------------------------------------------------------------------ scenes
    async def apply_scene(self, scene: CadenceScene, *, fade_seconds: float = 0.0) -> list[str]:
        """Fire every HA scene + action in a Cadence Scene. Returns the LED entities expected to light.

        With `fade_seconds`, Lutron keypad scenes are faded over that time by the Lutron Scene Fade
        integration; every other scene (and every scene when the integration is missing) fires as usual.
        A Cadence Scene carries no music: that belongs to the chapter (see `run_music_actions`)."""
        leds: list[str] = []
        for link in scene.ha_scenes:
            if not (fade_seconds >= MIN_LUTRON_FADE_S and await self.fade_lutron_scene(link.entity_id, fade_seconds)):
                data = {"transition": link.transition} if link.transition is not None else None
                await self.call("scene", "turn_on", target={"entity_id": link.entity_id}, data=data)
            if link.led_entity:
                leds.append(link.led_entity)
        for extra in scene.extra_actions:
            await self.run_extra(extra)
        return leds

    def run_music_actions(self, actions: list[tuple[str, MusicAction]], on_music: MusicResult | None = None) -> None:
        """Start a chapter's music: each action with where it sits in the chapter's music. They run in the
        background; `on_music` hears how each went once it has run."""
        for where, m in actions:
            self.schedule_music(m, partial(on_music, where) if on_music else None)

    # ------------------------------------------------------------------ slow Lutron fades
    async def fade_lutron_scene(self, entity_id: str, seconds: float, *, land: bool = True) -> bool:
        """Start a slow fade to a Lutron keypad scene. False means the caller should fire the scene directly:
        it is not a Lutron keypad scene, the integration is not installed, or there is nothing to fade.
        With `land=False` the caller fires the scene itself once the fade time is up."""
        try:
            res = await self._ha_call(LUTRON_FADE, "get_scene", data={"scene": entity_id}, return_response=True)
        except Exception as exc:  # noqa: BLE001
            if entity_id not in self._no_fade_noted:
                self._no_fade_noted.add(entity_id)
                self._log("info", f"{entity_id} fires directly, without a slow fade ({exc})", {"entity_id": entity_id, "error": str(exc)})
            return False
        self._no_fade_noted.discard(entity_id)
        loads = ((res or {}).get("response") or {}).get("loads") or []
        if not any(ld.get("used") and ld.get("entity_id") for ld in loads):
            return False
        data = {"scene": entity_id, "duration": int(round(seconds))}
        if self.is_dry_run():
            return await self.call(LUTRON_FADE, "fade_to_scene", None, data)
        try:
            res = await self._ha_call(LUTRON_FADE, "fade_to_scene", data=data, return_response=True)
        except Exception as exc:  # noqa: BLE001
            self._log("error", f"failed {LUTRON_FADE}.fade_to_scene {data}: {exc}; firing the scene directly", {"data": data, "error": str(exc)})
            return False
        plan = (res or {}).get("response") or {}
        entities = [o["entity_id"] for o in plan.get("outputs") or [] if o.get("entity_id")]
        if plan.get("job_id") is None or not entities:
            return False  # every light is already at its level: the button press costs nothing and lights the LED
        self.lutron_fades[str(plan["job_id"])] = LutronFade(scene=entity_id, entities=entities, duration=float(data["duration"]), land=land)
        self._fades_changed()
        self._log(
            "info",
            f"fading {entity_id} over {seconds / 60:g} min ({len(entities)} lights)",
            {"domain": LUTRON_FADE, "service": "fade_to_scene", "data": data, "job_id": plan["job_id"], "commands": plan.get("commands")},
        )
        return True

    async def stop_lutron_fades(self) -> None:
        """Stop the fades Cadence started, before a different look is applied or when someone takes over by hand."""
        jobs, self.lutron_fades = self.lutron_fades, {}
        if jobs:
            self._fades_changed()
        entities = sorted({e for job in jobs.values() for e in job.entities})
        if entities:
            await self.call(LUTRON_FADE, "stop", None, {"entity_id": entities})

    def stop_lutron_fades_soon(self) -> None:
        if self.lutron_fades:
            self._spawn(self.stop_lutron_fades())

    def forget_lutron_fades(self) -> None:
        """Home Assistant restarted: its fades are gone and its job ids start over."""
        self.lutron_fades = {}
        self._fades_changed()

    def _fades_changed(self) -> None:
        if self.on_fades is not None:
            try:
                self.on_fades()
            except Exception:  # noqa: BLE001 — the fades are what matter; telling the watch must not undo them
                log.exception("could not say which lights are fading")

    def lutron_released(self, data: dict) -> None:
        job = self.lutron_fades.get(str(data.get("job_id")))
        if job and data.get("reason") == "override" and data.get("entity_id"):
            job.overridden.add(data["entity_id"])

    def lutron_finished(self, data: dict) -> None:
        job_id = str(data.get("job_id"))
        job = self.lutron_fades.get(job_id)
        if job and job.land:
            self._spawn(self._land(job_id, job))

    async def _land(self, job_id: str, job: LutronFade) -> None:
        """The integration reports a fade finished when it has sent its last command; the dimmers are still
        gliding to it. Once the fade time is up, fire the scene itself: the lights settle on their exact
        programmed levels and the keypad LED lights, which is how Cadence knows the look has landed."""
        delay = job.started + job.duration + LAND_MARGIN_S - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        if self.lutron_fades.get(job_id) is not job:
            return  # stopped or replaced meanwhile
        del self.lutron_fades[job_id]
        self._fades_changed()
        if job.overridden:
            n = len(job.overridden)
            self._log(
                "info",
                f"fade to {job.scene} finished; {n} light{'s were' if n != 1 else ' was'} changed by hand, so they are left as they are",
                {"entity_id": job.scene, "overridden": sorted(job.overridden)},
            )
            return
        await self.call("scene", "turn_on", target={"entity_id": job.scene})

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def lutron_scene_lights(self, entity_id: str) -> list[str]:
        """The lights and switches a Lutron keypad scene sets. Empty when it is not one or the integration is missing."""
        try:
            res = await self._ha_call(LUTRON_FADE, "get_scene", data={"scene": entity_id}, return_response=True)
        except Exception:  # noqa: BLE001
            return []
        loads = ((res or {}).get("response") or {}).get("loads") or []
        return [ld["entity_id"] for ld in loads if ld.get("used") and ld.get("entity_id")]

    async def run_extra(self, action: HAAction) -> None:
        await self.call(action.domain, action.service, target=action.target, data=action.data)

    # ------------------------------------------------------------------ music
    def schedule_music(self, m: MusicAction, on_result: Callable[[MusicAction, str | None], Any] | None = None) -> None:
        if m.delay_seconds and m.delay_seconds > 0:
            t = asyncio.create_task(self._delayed_music(m, on_result))
            self._delayed.add(t)
            t.add_done_callback(self._delayed.discard)
        else:
            self._spawn(self._reported_music(m, on_result))

    def drop_waiting_music(self) -> None:
        """Music that waits for its delay is not started after all."""
        for t in list(self._delayed):
            t.cancel()

    async def _delayed_music(self, m: MusicAction, on_result: Callable[[MusicAction, str | None], Any] | None = None) -> None:
        await asyncio.sleep(m.delay_seconds)
        await self._reported_music(m, on_result)

    async def _reported_music(self, m: MusicAction, on_result: Callable[[MusicAction, str | None], Any] | None) -> None:
        dry = self.is_dry_run()  # nothing is sent then, so there is nothing to report
        error = await self.run_music(m)
        if on_result and not dry:
            try:
                on_result(m, error)
            except Exception:  # noqa: BLE001 — the music has run; a listener must not turn that into a lost task
                log.exception("could not note how a music action went")

    async def run_music(self, m: MusicAction) -> str | None:
        """Run one music action. None when Home Assistant took it, else its first error.
        A fade reports only the jump to zero it may start with: its steps are sent quietly.
        A playlist reports whether it started, not whether shuffle could be set first."""
        errors: list[str] = []

        async def call(domain: str, service: str, target: dict | None = None, data: dict | None = None) -> None:
            error = await self.call_error(domain, service, target, data)
            if error:
                errors.append(error)

        eid = m.entity_id
        tgt = {"entity_id": eid}
        if m.kind == "volume_fade":
            start = 0.0 if m.from_zero else m.from_volume
            if m.from_zero:
                await call("media_player", "volume_set", tgt, {"volume_level": 0.0})
            self.start_fade(eid, start, m.volume if m.volume is not None else 0.0, m.minutes or 0)
        elif m.kind == "spotify_context":
            data: dict[str, Any] = {"entity_id": eid, "context_uri": m.media_content_id}
            if m.device:
                data["device_id"] = m.device
            if m.shuffle is not None:
                data["shuffle"] = m.shuffle
            # SpotifyPlus services take entity_id as a data field rather than a target.
            await call("spotifyplus", "player_media_play_context", None, data)
        elif m.kind == "volume_set":
            self.cancel_fade(eid)
            await call("media_player", "volume_set", tgt, {"volume_level": m.volume if m.volume is not None else 0.0})
        elif m.kind == "mute":
            await call("media_player", "volume_mute", tgt, {"is_volume_muted": True})
        elif m.kind == "unmute":
            await call("media_player", "volume_mute", tgt, {"is_volume_muted": False})
        elif m.kind == "source":
            await call("media_player", "select_source", tgt, {"source": m.source})
        elif m.kind == "play_playlist":
            data: dict[str, Any] = {
                "media_content_id": m.media_content_id,
                "media_content_type": m.media_content_type or "playlist",
            }
            if m.enqueue:
                data["enqueue"] = m.enqueue
            if m.shuffle is not None:
                await self.call("media_player", "shuffle_set", tgt, {"shuffle": m.shuffle})
            await call("media_player", "play_media", tgt, data)
        elif m.kind == "play":
            await call("media_player", "media_play", tgt)
        elif m.kind == "pause":
            await call("media_player", "media_pause", tgt)
        elif m.kind == "stop":
            await call("media_player", "media_stop", tgt)
        elif m.kind == "service" and m.service:
            domain, _, service = m.service.partition(".")
            await call(domain, service, tgt, m.data)
        return errors[0] if errors else None

    def start_fade(self, entity_id: str, from_vol: float | None, to_vol: float, minutes: float) -> None:
        self.cancel_fade(entity_id)
        self._fades[entity_id] = asyncio.create_task(self._fade(entity_id, from_vol, to_vol, minutes))

    def cancel_fade(self, entity_id: str) -> None:
        t = self._fades.pop(entity_id, None)
        if t and not t.done():
            t.cancel()

    def cancel_all_fades(self) -> None:
        for eid in list(self._fades):
            self.cancel_fade(eid)

    def tasks(self) -> list[asyncio.Task]:
        """Everything under way in the background: volume fades, music waiting for its moment, and the rest."""
        return [*self._fades.values(), *self._delayed, *self._tasks]

    @property
    def active_fades(self) -> list[str]:
        return [e for e, t in self._fades.items() if not t.done()]

    async def step_volume(self, entity_id: str, level: float) -> bool:
        """One step of a fade: whether Home Assistant took it. Quiet, since a fade logs only its beginning and its end."""
        if self.is_dry_run():
            log.debug("DRY RUN fade %s -> %.3f", entity_id, level)
            return True
        try:
            await self._ha_call("media_player", "volume_set", target={"entity_id": entity_id}, data={"volume_level": round(level, 3)})
        except Exception as exc:  # noqa: BLE001 — the next step may be taken
            log.debug("fade %s -> %.3f: %s", entity_id, level, exc)
            return False
        return True

    async def _fade(self, entity_id: str, from_vol: float | None, to_vol: float, minutes: float) -> None:
        start = from_vol
        if start is None:
            cur = self.ha.attr(entity_id, "volume_level")
            start = float(cur) if cur is not None else 0.0
        to_vol = max(0.0, min(1.0, to_vol))
        total_s = max(0.0, minutes * 60.0)
        if total_s <= 1 or abs(to_vol - start) < 0.005:
            await self.call("media_player", "volume_set", {"entity_id": entity_id}, {"volume_level": round(to_vol, 3)})
            return
        # One step per 1% of range, but never faster than every 3s and never more than ~200 steps.
        steps = int(min(200, max(1, abs(to_vol - start) * 100)))
        interval = max(3.0, total_s / steps)
        steps = max(1, int(total_s / interval))
        self._log(
            "info",
            f"fade {entity_id} {start:.2f} → {to_vol:.2f} over {minutes:g} min ({steps} steps)",
            {"entity_id": entity_id, "from": start, "to": to_vol, "minutes": minutes},
        )
        try:
            for i in range(1, steps + 1):
                await asyncio.sleep(interval)
                level = start + (to_vol - start) * (i / steps)
                await self.step_volume(entity_id, level)
            self._log("info", f"fade complete {entity_id} at {to_vol:.2f}", {"entity_id": entity_id})
        except asyncio.CancelledError:
            self._log("info", f"fade cancelled {entity_id}", {"entity_id": entity_id})
            raise
