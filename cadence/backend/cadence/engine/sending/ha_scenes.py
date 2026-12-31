"""Every lamp scene is also a real Home Assistant scene, so a script, a dashboard or an automation can call it.

Cadence writes them through Home Assistant's scene configuration API (the one its own scene editor saves through), so
they survive a Home Assistant restart and work while Cadence is stopped; if the add-on's token is refused there, they
are made with `scene.create` instead, again on every reconnect, and removed with `scene.delete`. Cadence finds its scenes by the configuration id it
gave them, so the owner may rename the entity. Cadence never activates them itself: its bursts are direct light calls.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

from ...ha.client import HAError
from ...models import LampGroup, LampScene
from .lamps import SWITCH_CAPS, LampCaps, caps_for, command, resolve

CONFIG_PREFIX = "cadence_lamps_"
_REFUSED = {401, 403}  # the configuration API is closed to the add-on's token: scene.create and scene.delete instead
_NOT_THERE = {400, 404}  # Home Assistant answers a DELETE of a configuration it does not have with 400 "Resource not found"
_ANY_LAMP = LampCaps(dim=True, tone=True, colour=True, min_kelvin=None, max_kelvin=None)  # a lamp with no state


def scene_config(scene: LampScene, groups: list[LampGroup], states: dict) -> dict:
    """The Home Assistant scene mirroring a lamp scene: every lamp it owns that is in a group, at its level, with the
    tone resolved, `min_percent` applied and each lamp given only what it can do (a lamp with no state, all of it)."""
    entities: dict[str, dict] = {}
    for entity, target in resolve([scene], groups).items():
        state = states.get(entity)
        caps = caps_for(entity, state.get("attributes") or {}) if state else (SWITCH_CAPS if entity.startswith("switch.") else _ANY_LAMP)
        service, data = command(target, caps)
        if service == "turn_off":
            entities[entity] = {"state": "off"}
            continue
        held: dict[str, Any] = {"state": "on"}
        if "brightness_pct" in data:
            held["brightness"] = round(data["brightness_pct"] * 255 / 100)
        if "color_temp_kelvin" in data:
            held.update(color_mode="color_temp", color_temp_kelvin=data["color_temp_kelvin"])
        elif "hs_color" in data:
            held.update(color_mode="hs", hs_color=data["hs_color"])
        entities[entity] = held
    return {"id": CONFIG_PREFIX + scene.id, "name": f"Lamps: {scene.name}", "entities": entities}


def _activated_at(state: dict | None) -> datetime | None:
    """When a scene entity was last activated (its state), or None when that is not a time."""
    try:
        at = datetime.fromisoformat((state or {}).get("state") or "")
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo is not None else None


def was_activated(old: dict | None, new: dict | None) -> bool:
    """Did this state change of a scene entity come from someone activating it? Only a move from one activation time
    (or from `unknown`) to a newer one. First sight of the entity, a move to or from `unavailable`, and the entity
    coming back with its old time (Home Assistant reloads its scenes when Cadence rewrites one) are not."""
    if old is None:
        return False
    after = _activated_at(new)
    if after is None:
        return False
    if old.get("state") == "unknown":
        return True
    before = _activated_at(old)
    return before is not None and after > before


def _config_id(state: dict | None) -> str | None:
    """A scene entity's configuration id (its `id` attribute); None for one made by scene.create."""
    config_id = ((state or {}).get("attributes") or {}).get("id")
    return None if config_id is None else str(config_id)


def _why(exc: Exception) -> str:
    return str(exc) or type(exc).__name__


class HASceneSync:
    """Writes, rewrites and removes the Home Assistant scenes mirroring the lamp scenes."""

    def __init__(self, ha: Any, log: Callable[[str, str, dict | None], None]) -> None:
        self.ha = ha
        self._log = log
        self.fallback = False  # the configuration API refused the add-on's token: scene.create, for this session
        # The jobs that write the scenes and are not done, one after the other: a new one waits for all of them, not only
        # for the latest, which may be cancelled (its storyline removed) while an earlier one is still writing. Shared
        # by the engines of a site, so one storyline's reconcile never runs while another's write is half done.
        self.tasks: set[asyncio.Task] = set()

    @staticmethod
    def _path(scene_id: str) -> str:
        return f"/config/scene/config/{CONFIG_PREFIX}{scene_id}"

    def _refused(self, exc: HAError) -> None:
        """The configuration API refused the add-on's token: scene.create and scene.delete from now on, said once."""
        if self.fallback:  # another call found it first
            return
        self.fallback = True
        self._log(
            "warning",
            f"Home Assistant's scene configuration refused Cadence ({_why(exc)}): the lamp scenes are made with "
            "scene.create instead, again after every reconnect",
            {"status": exc.status},
        )

    async def _stored(self, scene_id: str) -> dict | None:
        """The configuration Home Assistant holds for this lamp scene's scene; None when it holds none (404)."""
        try:
            return await self.ha.rest("GET", self._path(scene_id))
        except HAError as exc:
            if exc.status == 404:
                return None
            raise

    async def put(self, scene: LampScene, groups: list[LampGroup]) -> None:
        """Write the scene mirroring this lamp scene, unless Home Assistant already holds it as it would be written
        (each write makes Home Assistant rewrite its scene file and reload its scenes). Refused with 401, 403 or 404,
        it is made with scene.create from then on."""
        cfg = scene_config(scene, groups, self.ha.states)
        if not self.fallback:
            try:
                stored = await self._stored(scene.id)
                if isinstance(stored, dict) and all(stored.get(key) == cfg[key] for key in ("name", "entities")):
                    return
                await self.ha.rest("POST", self._path(scene.id), cfg)
                return
            except HAError as exc:
                if exc.status not in _REFUSED | {404}:
                    raise
                self._refused(exc)
        await self.ha.call_service("scene", "create", data={"scene_id": cfg["id"], "entities": cfg["entities"]})

    async def delete(self, scene_id: str) -> None:
        """Remove the scenes mirroring this lamp scene: its configuration through the configuration API (one Home
        Assistant does not have is gone already), and with scene.delete each mirroring entity made by scene.create
        (one with no configuration id). Once the configuration API has refused Cadence (401 or 403, here or on a
        write), every mirroring entity is removed with scene.delete."""
        found = {e: state for e, state in list(self.ha.states.items()) if self.lamp_scene_id(e, state) == scene_id}
        if not self.fallback:
            try:
                await self.ha.rest("DELETE", self._path(scene_id))
            except HAError as exc:
                if exc.status in _REFUSED:
                    self._refused(exc)
                elif exc.status not in _NOT_THERE:
                    raise
        made = sorted(e for e, state in found.items() if self.fallback or _config_id(state) is None)
        for entity in made:
            await self.ha.call_service("scene", "delete", target={"entity_id": entity})

    def lamp_scene_id(self, entity_id: str, state: dict | None) -> str | None:
        """The lamp scene a `scene.` entity mirrors, else None: by its configuration id, or for one without (made by
        scene.create) by its entity id."""
        if not entity_id.startswith("scene."):
            return None
        config_id = _config_id(state)
        if config_id is not None:
            return config_id[len(CONFIG_PREFIX) :] if config_id.startswith(CONFIG_PREFIX) else None
        name = entity_id[len("scene.") :]
        return name[len(CONFIG_PREFIX) :] if name.startswith(CONFIG_PREFIX) else None

    async def reconcile(self, sets: Iterable[tuple[Iterable[LampScene], list[LampGroup]]]) -> None:
        """Write every lamp scene and remove each mirrored scene whose lamp scene is gone. `sets` holds each storyline's
        lamp scenes with the lamp groups they are resolved against (their own, as `put` is given them one at a time).
        Each is tried; any that failed are named together afterwards, in one HAError."""
        pairs = [(scene, groups) for scenes, groups in sets for scene in scenes]
        keep = {scene.id for scene, _ in pairs}
        failed: list[str] = []
        for scene, groups in pairs:
            try:
                await self.put(scene, groups)
            except Exception as exc:  # noqa: BLE001 — one scene refused must not keep the others out of step
                failed.append(f"{scene.name}: {_why(exc)}")
        gone = {self.lamp_scene_id(entity, state) for entity, state in list(self.ha.states.items())}
        for scene_id in sorted(i for i in gone if i is not None and i not in keep):
            try:
                await self.delete(scene_id)
            except Exception as exc:  # noqa: BLE001 — as above
                failed.append(f"{CONFIG_PREFIX}{scene_id} (to remove): {_why(exc)}")
        if failed:
            raise HAError("; ".join(failed))
