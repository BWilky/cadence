"""A change by hand in plain words, and the latest one for the Now page."""

from __future__ import annotations

import logging

from ...ha.client import HAClient
from ..sending.lamp_runner import LampRunner
from ..ties import Asks, Tells
from .hands import HandChange, look_changed

log = logging.getLogger(__name__)


class ChangeTelling:
    def __init__(self, stored: dict | None, ask: Asks, tell: Tells, ha: HAClient, lamps: LampRunner) -> None:
        self.ask = ask
        self.tell = tell
        self.ha = ha
        self.lamps = lamps
        # The latest change by hand Cadence judged: {at, text, outcome}, for the Now page.
        self.hand_change: dict | None = stored if isinstance(stored, dict) else None

    def stored(self) -> dict | None:
        return self.hand_change

    def look_names(self) -> list[str]:
        """The names of the Cadence Scenes of the look that is on."""
        scenes = self.ask.scenes()
        ids = (self.ask.applied() or {}).get("scenes") or []
        return [scenes[sid].name for sid in ids if isinstance(sid, str) and sid in scenes]

    def look_words(self) -> str:
        """The reason a hold begins with, before the change is judged: "The lights of <the look> were changed by hand"."""
        try:
            return look_changed(self.look_names())
        except Exception:  # noqa: BLE001 — the hold must begin whatever the scenes say
            log.warning("the look's scenes could not be named", exc_info=True)
            return look_changed([])

    def pressed_scene(self, led: str) -> tuple[str, str]:
        """The Home Assistant scene a keypad LED belongs to, and its name: the Cadence Scene's that holds it, else Home
        Assistant's."""
        for sc in self.ask.scenes().values():
            for link in sc.ha_scenes:
                if link.led_entity == led:
                    return link.entity_id, sc.name
        return led, self.name(led)

    def name(self, entity_id: str) -> str:
        """An entity's name in Home Assistant; its id's own part, as words, when it has none."""
        name = self.ha.attr(entity_id, "friendly_name")
        return str(name) if name else entity_id.split(".", 1)[-1].replace("_", " ")

    def words(self, change: HandChange, names: dict[str, str]) -> str:
        """The change in plain words; the look's words when it names nothing."""
        if not (change.lights or change.scene):
            return self.look_words()
        return change.words(lambda e: names.get(e) or self.name(e), self.lamps.watched())  # a lamp: "by hand"

    def detail(self, change: HandChange) -> dict:
        """The Activity line's detail for a change: every light, by name, and where it came from."""
        return {
            "lights": [{"entity_id": e, "name": self.name(e), "change": k} for e, k in change.lights],
            "scene": change.scene,
            "source": change.source,
            "by": change.by,
            "known": change.known,
        }

    def keep(self, when: str, text: str, outcome: str) -> None:
        """Keep the latest change for the Now page."""
        self.hand_change = {"at": when, "text": text, "outcome": outcome}
        self.tell.save()
        self.tell.wake()
