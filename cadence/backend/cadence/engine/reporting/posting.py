"""The entities in Home Assistant, made from the status."""

from __future__ import annotations

import logging
from collections.abc import Callable

from ... import __version__
from ...ha.client import HAClient
from ...models import DayPlan, EngineStatus, Settings
from ..sky import SkyReading, SkyTracker
from ..ties import Asks
from .days_ahead import DaysAhead
from .publish import Publisher, build_entities, build_playlists, build_sky

log = logging.getLogger(__name__)


class Posting:
    def __init__(
        self,
        ha: HAClient,
        ask: Asks,
        publisher: Publisher,
        sky: SkyTracker,
        days_ahead: DaysAhead,
        *,
        reading: Callable[[], SkyReading | None],
        light: Callable[[], bool | None],
        outlook: Callable[[Settings], dict[str, dict]],
        storyline: str,
        storyline_name: Callable[[], str],
    ) -> None:
        self.ha = ha
        self.ask = ask
        self.publisher = publisher
        self.sky = sky
        self.days_ahead = days_ahead
        self.reading = reading  # the light as last read
        self.light = light  # whether that is light, as a look's condition reads it. None: not known
        self.outlook = outlook  # what changing today to each template would mean
        self.storyline = storyline
        self.storyline_name = storyline_name
        # sensor.cadence_sky: the answer it last gave, and the readings and the time when it became that (`_sky_entity`)
        self.sky_said: tuple[tuple[str, str | None, str], dict] | None = None
        self.playlists_said = False  # sensor.cadence_playlists is there from the first chapter that has a playlist on
        self.outlook_failed: str | None = None  # why the template outlook could not be worked out, logged once

    def post(self, status: EngineStatus, s: Settings, plan: DayPlan | None, *, show: dict | None, last_command: dict | None) -> None:
        if not self.ha.connected.is_set():
            return
        try:
            outlook = self.outlook(s)
            self.outlook_failed = None
        except Exception as exc:  # noqa: BLE001 — which templates run only when occupied is extra: the status entity is still posted
            outlook = {}
            if self.outlook_failed != str(exc):
                self.outlook_failed = str(exc)
                log.warning("could not work out the template outlook", exc_info=True)
        entities: dict[str, tuple[str, dict]] = {}
        try:
            name = self.storyline_name()
            entities = build_entities(
                status,
                version=__version__,
                show=show,
                templates=sorted(
                    (
                        {
                            "id": t.id,
                            "name": t.name,
                            "color": t.color,
                            "description": t.description,
                            "default": t.id == s.default_template_id,
                            **outlook.get(t.id, {}),
                        }
                        for t in self.ask.templates().values()
                    ),
                    key=lambda t: t["name"].lower(),
                ),
                day_detached=bool(plan and plan.chapters is not None),
                last_command=last_command,
                storyline=self.storyline,
                storyline_name=name,
            )
            entities.update(self.days_ahead.entities or {})
            entities.update(self._sky_entity(s, name))
            places = [ch for t in self.ask.templates().values() for ch in t.chapters] + list((plan and plan.chapters) or [])
            listed = build_playlists(places, [*status.timeline, *status.after_midnight], storyline=self.storyline, storyline_name=name)
            self.playlists_said = self.playlists_said or any(attrs["chapters"] for _, attrs in listed.values())
            entities.update(listed if self.playlists_said else {})
        except Exception:  # noqa: BLE001 — publishing must never break a tick
            log.exception("could not build Home Assistant entities")
        if entities:  # (those built before one that failed too)
            self.publisher.update(entities)

    def _sky_entity(self, s: Settings, name: str) -> dict[str, tuple[str, dict]]:
        """sensor.cadence_sky: dark or light, as a look's condition reads it (`Daylight.context`), whatever level a quiet rule holds a look
        at. The readings it shows are taken when the answer changes (dark or light, the level, or whether it is the light sensor
        that is followed, also while a short dropout is waited out, or the sun), so a reading that only moves posts nothing. In
        memory only: after a restart they are the first tick's."""
        r, light = self.reading(), self.light()
        state = "unknown" if light is None else "light" if light else "dark"
        source = "sun" if self.sky.sun_leads or not s.sky.lux_entity else "sensor"
        answer = (state, self.sky.state, source)
        if self.sky_said is None or self.sky_said[0] != answer:
            readings = {"lux": r.lux if r else None, "elevation": r.elevation if r else None}
            self.sky_said = answer, {**readings, "since": self.ask.now().isoformat(timespec="seconds")}
        return build_sky(
            state,
            level=r.name if r else None,
            level_key=self.sky.state,
            source=source,
            **self.sky_said[1],
            storyline=self.storyline,
            storyline_name=name,
        )
