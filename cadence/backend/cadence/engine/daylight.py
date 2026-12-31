"""How light it is outside, as the looks read it."""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from ..ha.client import HAClient
from ..models import Settings
from .place import Place
from .sky import SkyReading, SkyTracker
from .ties import Asks, Tells
from .today import Moment


class Daylight:
    def __init__(
        self, stored: Any, ha: HAClient, ask: Asks, tell: Tells, place: Place, *, sensor_said: Callable[[SkyReading, datetime], Any]
    ) -> None:
        self.ha = ha
        self.ask = ask
        self.tell = tell
        self.place = place
        self.sensor_said = sensor_said  # the day journal: the light sensor went offline, or is back
        # The light level, on the saved level list: the level restored here is saved by its key and read against it.
        self.sky = SkyTracker(ask.settings().sky)
        self.sky.load(stored)
        self._saved = self.sky.dump()  # what the store has of it
        self.reading: SkyReading | None = None  # the light as last read
        self.stay: float | None = None  # the running chapter's own minimum stay for a light level, if it has one

    def stored(self) -> dict:
        return self.sky.dump()

    def saved(self) -> None:
        """The store has taken what `stored` says."""
        self._saved = self.sky.dump()

    def read(self, moment: Moment) -> None:
        """The light now, once a tick."""
        s, now = moment.s, moment.now
        if self.ha.connected.is_set():
            lux, lux_age = self._lux(s)
            el = self._elevation()
            self.reading = self.sky.update(
                now, lux, lux_age, el, self._rising(now), configured=bool(s.sky.lux_entity), min_stay=self.stay
            )
            if self.sky.dump() != self._saved:  # a new level (the first pick too), armed bands, the sensor offline or back, the sun's mode
                self.tell.save()
            self.sensor_said(self.reading, now)
        else:
            # Home Assistant is not answering (at start-up, the first tick runs before it does): no states, or stale
            # ones, are not the light sensor going offline. The level holds as it is until there is a reading, and the
            # readings from before start afresh after it.
            self.reading = self.sky.held("waiting for Home Assistant")

    def context(self, key: str | None) -> dict:
        """The sky's part of a variant's context: the level's key, and whether it is light (any level but the first).
        Before a level is known, or for a key the level list no longer has, it is neither light nor dark."""
        i = self.sky.cfg.index(key) if key is not None else None
        return {"sky": key, "light": None if i is None else i > 0}

    def _lux(self, s: Settings) -> tuple[float | None, float | None]:
        """The light sensor's reading and its age in seconds. None when it is unavailable, unknown or not a number."""
        eid = s.sky.lux_entity
        if not eid:
            return None, None
        val = self.ha.numeric(eid)
        if val is not None and not math.isfinite(val):
            val = None
        st = self.ha.states.get(eid) or {}
        age = None
        lu = st.get("last_updated") or st.get("last_changed")
        if lu:
            try:
                age = max(0.0, (datetime.fromtimestamp(self.ask.clock(), UTC) - datetime.fromisoformat(lu)).total_seconds())
            except ValueError:
                age = None
        return val, age

    def _elevation(self) -> float | None:
        el = self.ha.attr("sun.sun", "elevation")
        if el is not None:
            try:
                return float(el)
            except (TypeError, ValueError):
                pass
        if self.place.sun():
            return self.place.sun().elevation_now(self.ask.now())
        return None

    def _rising(self, now: datetime) -> bool | None:
        """Whether the sun is climbing: Home Assistant's word for it, else the sun's own geometry."""
        r = self.ha.attr("sun.sun", "rising")
        if isinstance(r, bool):
            return r
        return self.place.sun().rising(now) if self.place.sun() else None
