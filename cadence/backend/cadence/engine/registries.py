"""Home Assistant's entity and device lists: what is the Lutron system's, what a call's target reaches, who a user is."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from ..ha.client import HAClient
from .by_hand.hands import TARGET_KEYS

log = logging.getLogger(__name__)

UNREAD_LUTRON = ("scene.", "switch.", "button.")  # what `lutron` counts as the Lutron system's before the registries are read


def _strings(value: Any) -> set[str]:
    """A target's value as the strings it names: one string, or the strings of a list. Anything else names nothing."""
    if isinstance(value, str):
        return {value}
    if isinstance(value, (list, tuple, set, frozenset)):
        return {v for v in value if isinstance(v, str)}
    return set()


class Registries:
    """Read at each connection, for the hand watch. `says`: whether a list that cannot be read is said in Activity (the lists are
    the site's, so one engine says it)."""

    def __init__(self, ha: HAClient, log: Callable[..., None], says: bool) -> None:
        self.ha = ha
        self.log = log  # what is said in Activity: (level, kind, message, detail)
        self.says = says
        # Entity id -> its platform, area, device and labels; device id -> its area. None until read, and when they cannot be.
        self._entities: dict[str, dict] | None = None
        self._devices: dict[str, str | None] = {}
        self._failed = False  # said in Activity, once until a read works
        self.tasks: set[asyncio.Task] = set()

    def forget(self) -> None:
        """A new connection: nothing is read since it, and `lutron` leans the safe way."""
        self._entities, self._devices = None, {}

    def read_soon(self) -> None:
        """Read Home Assistant's entity and device lists in the background (never inside a listener). Returns at once;
        with no event loop running it does nothing, and the next connection reads them."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        task = asyncio.create_task(self._read())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _read(self) -> None:
        try:
            entities = await self.ha.command("config/entity_registry/list")
            devices = await self.ha.command("config/device_registry/list")
            if not isinstance(entities, list) or not isinstance(devices, list):  # not the lists: as good as not read
                raise ValueError("Home Assistant did not answer with its lists")
            registry = {e["entity_id"]: e for e in entities or [] if isinstance(e, dict) and e.get("entity_id")}
            areas = {d["id"]: d.get("area_id") for d in devices or [] if isinstance(d, dict) and d.get("id")}
        except Exception as exc:  # noqa: BLE001 — without them a change is judged on the entities a call names
            log.debug("the registries could not be read", exc_info=True)
            self._entities, self._devices = None, {}
            if not self._failed and self.says:  # the site's lists: said once, by the primary engine
                why = str(exc) or type(exc).__name__
                self.log(
                    "warning",
                    "system",
                    f"Home Assistant's device lists could not be read ({why}): any scene, switch or button pressed through Home "
                    "Assistant will count as the cause of a light change",
                    {"error": why},
                )
            self._failed = True
            return
        self._entities, self._devices, self._failed = registry, areas, False

    def lutron(self, entity_id: str) -> bool:
        """Whether an entity is the Lutron system's (its integration's name has "lutron" in it). While the registries
        have not been read since the connection, any scene, switch or button counts: a tablet's press of a keypad scene
        must never be taken for a wall control, so when unsure a change leans towards "through Home Assistant"."""
        if self._entities is None:
            return entity_id.startswith(UNREAD_LUTRON)
        entry = self._entities.get(entity_id)
        return bool(entry) and "lutron" in str(entry.get("platform") or "").lower()

    def expand(self, target: dict) -> set[str]:
        """The entities a call's target reaches: those it names, and those of the areas, devices and labels it names. An
        entity is in an area when it is set there, or when it has no area of its own and its device is there. What it
        cannot read (a number, a nested list, a registry entry of another shape) is passed over: it never raises."""
        named = {key: _strings(val) for key, val in target.items()} if isinstance(target, dict) else {}
        out = set(named.get("entity_id", set()))
        areas, devices, labels = (named.get(k, set()) for k in TARGET_KEYS[1:])
        if not self._entities or not (areas or devices or labels):
            return out
        for eid, entry in self._entities.items():
            device = entry.get("device_id")
            device = device if isinstance(device, str) else None
            area = entry.get("area_id")
            area = area if isinstance(area, str) and area else self._devices.get(device or "")
            area = area if isinstance(area, str) else None
            if (area and area in areas) or (device and device in devices) or labels & _strings(entry.get("labels")):
                out.add(eid)
        return out

    def user_name(self, user_id: str) -> str | None:
        """The name of the person Home Assistant links to a user, if there is one."""
        for eid, state in self.ha.states.items():
            if eid.startswith("person."):
                attrs = state.get("attributes") or {}
                if attrs.get("user_id") == user_id:
                    return attrs.get("friendly_name") or eid.split(".", 1)[1]
        return None
