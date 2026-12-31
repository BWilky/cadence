"""Where the building is: its time zone and its sun, as Home Assistant last gave them."""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo

from .suntimes import Sun
from .ties import Tells


class Place:
    def __init__(self, stored: Any, tell: Tells) -> None:
        self.tell = tell
        self._tz = ZoneInfo("UTC")
        self._sun: Sun | None = None
        # The building's time zone and position, as Home Assistant last gave them. The first tick after a start runs
        # before Home Assistant answers: with these the clock and the sun are the building's from the start. Read in
        # UTC, that tick saw another chapter or another day, and let go of a manual hold.
        self.where: dict | None = None
        self._restore(stored)

    def stored(self) -> dict | None:
        return self.where

    def tz(self) -> ZoneInfo:
        """UTC until it is known."""
        return self._tz

    def sun(self) -> Sun | None:
        return self._sun

    def known(self) -> bool:
        """Whether Home Assistant has ever said: until then the clock and the date may not be the building's."""
        return self.where is not None

    def _restore(self, place: Any) -> None:
        """The clock and the sun from the saved time zone and position. One that does not read is left out: the
        clock is UTC until Home Assistant connects, as on a first start."""
        try:
            tzname = place["time_zone"]
            tz = ZoneInfo(tzname)
            lat, lon = place.get("latitude"), place.get("longitude")
            sun = None
            if lat is not None and lon is not None:
                sun = Sun(float(lat), float(lon), tzname, float(place.get("elevation") or 0))
        except Exception:  # noqa: BLE001 — nothing saved yet, or not what was saved: Home Assistant will say
            return
        self._tz, self._sun, self.where = tz, sun, dict(place)

    def take(self, other: Place) -> None:
        """The clock and the sun of another storyline's engine (the building is one), for an engine made while Home
        Assistant is away, and kept for the next start as a connection keeps them. Nothing when that one has none yet."""
        self._restore(other.where)
        if self.where is not None:
            self.tell.save()

    def learn(self, cfg: dict) -> None:
        """What Home Assistant, now connected, says of the building in its configuration."""
        tzname = cfg.get("time_zone") or "UTC"
        try:
            self._tz = ZoneInfo(tzname)
        except Exception:  # noqa: BLE001
            self._tz = ZoneInfo("UTC")
        lat, lon = cfg.get("latitude"), cfg.get("longitude")
        if lat is not None and lon is not None:
            self._sun = Sun(float(lat), float(lon), tzname, float(cfg.get("elevation") or 0))
        place = {"time_zone": str(self._tz), "latitude": lat, "longitude": lon, "elevation": cfg.get("elevation")}
        if place != self.where:  # kept for the next start, whose first tick runs before this
            self.where = place
            self.tell.save()
