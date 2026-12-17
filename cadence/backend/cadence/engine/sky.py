"""The light level: which of the sky settings' levels the building is in, from the light sensor and the sun.

The tracker smooths the sensor (a median over ``smooth_minutes``) and uses each level's band as hysteresis: in
daylight it goes up past a band's "fully reached at" and down below its "begins at", and keeps a level at least
``min_stay_minutes``. While the sun is low it moves one way only (up in the morning, down in the evening), and a
``slide`` band is crossed at its middle. When the sensor is offline it follows the sun, never past the no-sensor level.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from ..models import SkyConfig

Mode = Literal["night", "dawn", "day", "dusk"]


@dataclass
class SkyReading:
    state: str  # the level's key
    level: int
    name: str  # the level's name
    lux: float | None  # the live reading; None when the sensor is not live
    smoothed: float | None
    lux_age_s: float | None
    elevation: float | None
    reason: str
    mode: Mode | None  # None: held with no reading since a start-up
    sensor: Literal["live", "offline", "none", "unknown"]  # none: no lux entity is set; unknown: not read (see held)
    changed_at: datetime | None = None


class SkyTracker:
    def __init__(self, cfg: SkyConfig) -> None:
        self._cfg = cfg
        self.level: int | None = None
        self.changed_at: datetime | None = None
        self.last_move: datetime | None = None  # the first pick is not a move, so it leaves this unset
        self.armed: set[int] = set()  # slide bands still crossed upward at their middle in daylight
        self.seen_offline = False
        self.mode: Mode | None = None
        self._readings: list[tuple[datetime, float]] = []  # live readings inside the smoothing window
        self._live_since: datetime | None = None  # start of the current unbroken run of live readings
        self._after_load = False  # a level came from load(): wait for a window of our own readings

    @property
    def cfg(self) -> SkyConfig:
        return self._cfg

    @cfg.setter
    def cfg(self, cfg: SkyConfig) -> None:
        """The engine swaps in the saved settings at every tick. The level and the armed bands are held by key, so an
        edited level list never points them at another level; a level whose key is gone is picked again from the next
        reading, as on a first call."""
        old = self._cfg.levels
        if self.level is not None:
            self.level = cfg.index(old[self.level].key)
        self.armed = {i for i in (cfg.index(old[a].key) for a in self.armed) if i}
        self._cfg = cfg

    @property
    def state(self) -> str | None:
        return None if self.level is None else self.cfg.levels[self.level].key

    # ---- one reading -------------------------------------------------------------------------------------------

    def update(
        self,
        now: datetime,
        lux: float | None,
        lux_age_s: float | None,
        elevation: float | None,
        rising: bool | None,
        *,
        configured: bool = True,
    ) -> SkyReading:
        cfg = self.cfg
        levels = cfg.levels
        top = len(levels) - 1

        mode = self._mode(elevation, rising)
        if mode == "dawn" and self.mode in ("night", None):  # a first reading at dawn is a morning begun
            self.armed = {i for i in range(1 + (self.level or 0), top + 1) if levels[i].slide}
        elif mode == "dusk" and self.mode != "dusk":
            self.armed = set()
        self.mode = mode

        # An unchanged reading is still live before the day has begun: the sensor reads 0 all night and says nothing.
        live = lux is not None and (
            lux_age_s is None or lux_age_s <= cfg.stale_minutes * 60 or (elevation is not None and elevation < cfg.light_elevation)
        )
        smoothed = self._smooth(now, lux if live else None)
        if not live:
            self.seen_offline = True
        streak = live and (
            cfg.smooth_minutes <= 0 or (self._live_since is not None and now - self._live_since >= timedelta(minutes=cfg.smooth_minutes))
        )
        usable = live and (not self.seen_offline or streak)
        if self._after_load and streak:
            self._after_load = False

        prev = self.level
        moved = True
        if mode == "night":
            new, reason = 0, f"sun {elevation:.1f}° below {cfg.dark_elevation:g}°"
            moved = prev is not None
        elif usable and smoothed is not None:
            if prev is None:
                new, moved = self._first_pick(smoothed), False
                reason = f"smoothed {smoothed:.0f} lx"
            elif self._after_load:
                new, reason = prev, f"smoothed {smoothed:.0f} lx; waiting {cfg.smooth_minutes:g} min after a restart"
            else:
                new, reason = self._follow(now, prev, smoothed, mode)
        else:
            new, reason = self._follow_sun(prev, elevation, mode, live, configured)
            moved = prev is not None

        if new != prev:
            self.armed -= set(range((prev or 0) + 1, new + 1))  # crossed upward, or reached by a first pick: disarmed
            self.level = new
            self.changed_at = now
            if moved:
                self.last_move = now
        lv = levels[new]
        sensor: Literal["live", "offline", "none"] = "none" if not configured else ("live" if live else "offline")
        return SkyReading(
            state=lv.key,
            level=new,
            name=lv.name,
            lux=lux if live else None,
            smoothed=smoothed,
            lux_age_s=lux_age_s,
            elevation=elevation,
            reason=reason,
            mode=mode,
            sensor=sensor,
            changed_at=self.changed_at,
        )

    def held(self, reason: str) -> SkyReading | None:
        """The level as it stands, with nothing read and nothing changed: for a moment with no readings to give, such
        as Home Assistant not answering. None before a level has been picked."""
        if self.level is None:
            return None
        lv = self.cfg.levels[self.level]
        return SkyReading(
            state=lv.key,
            level=self.level,
            name=lv.name,
            lux=None,
            smoothed=None,
            lux_age_s=None,
            elevation=None,
            reason=reason,
            mode=self.mode,
            sensor="unknown",
            changed_at=self.changed_at,
        )

    # ---- the rules ---------------------------------------------------------------------------------------------

    def _mode(self, elevation: float | None, rising: bool | None) -> Mode:
        cfg = self.cfg
        if elevation is None:
            return "day"
        if elevation < cfg.dark_elevation:
            return "night"
        if elevation < cfg.window_elevation:
            if rising is None:  # no word on the sun's direction: an evening carries on as one
                return "dusk" if self.mode in ("day", "dusk") else "dawn"
            return "dawn" if rising else "dusk"
        return "day"

    def _smooth(self, now: datetime, lux: float | None) -> float | None:
        """Median of the live readings with ``now - smooth_minutes < t <= now``; dropped when the sensor goes offline."""
        if lux is None:
            self._readings = []
            self._live_since = None
            return None
        if self._live_since is None:
            self._live_since = now
        if self.cfg.smooth_minutes <= 0:
            self._readings = [(now, lux)]
        else:
            start = now - timedelta(minutes=self.cfg.smooth_minutes)
            self._readings = [(t, v) for t, v in self._readings if start < t <= now] + [(now, lux)]
        return statistics.median(v for _, v in self._readings)

    def _first_pick(self, smoothed: float) -> int:
        """The highest level whose band's middle the reading has reached."""
        pick = 0
        for i, lv in enumerate(self.cfg.levels[1:], start=1):
            if smoothed >= lv.mid:
                pick = i
        return pick

    def _follow(self, now: datetime, level: int, smoothed: float, mode: Mode) -> tuple[int, str]:
        """A usable sensor: up or down through the bands, one way only while the sun is low."""
        cfg = self.cfg
        levels = cfg.levels
        reason = f"smoothed {smoothed:.0f} lx"

        def up_past(i: int) -> bool:
            b = levels[i]
            at_middle = b.slide and (mode == "dawn" or i in self.armed)
            return smoothed >= b.mid if at_middle else smoothed > b.high  # type: ignore[operator]

        def down_past(i: int) -> bool:
            b = levels[i]
            return smoothed < b.mid if (mode == "dusk" and b.slide) else smoothed < b.low  # type: ignore[operator]

        new = level
        if mode in ("day", "dawn"):
            while new + 1 < len(levels) and up_past(new + 1):
                new += 1
        if mode in ("day", "dusk") and new == level:
            while new > 0 and down_past(new):
                new -= 1
        if new != level and mode == "day" and self.last_move is not None:
            if now - self.last_move < timedelta(minutes=cfg.min_stay_minutes):
                return level, f"{reason} (staying)"
        return new, reason

    def _follow_sun(self, level: int | None, elevation: float | None, mode: Mode, live: bool, configured: bool) -> tuple[int, str]:
        """No usable sensor: dark below the middle of the sun's dark-to-light span, the no-sensor level above it.
        The sun alone never goes past the no-sensor level and never drops a brighter level in daylight."""
        cfg = self.cfg
        n = cfg.index(cfg.no_sensor_level) or 1
        mid_el = (cfg.dark_elevation + cfg.light_elevation) / 2
        why = "no light sensor" if not configured else ("sensor back, waiting" if live else "sensor offline")
        if elevation is None:
            return (n if level in (None, 0) else level), f"{why}; no sun data"
        reason = f"{why}; sun {elevation:.1f}°"
        if mode == "dawn":
            if level is None:
                return (n if elevation >= mid_el else 0), reason
            return (n if level == 0 and elevation >= mid_el else level), reason
        if mode == "dusk":
            if elevation < mid_el:
                return 0, reason
            return (n if level is None else level), reason
        return (n if level in (None, 0) else level), reason

    # ---- saved with the runtime --------------------------------------------------------------------------------

    def dump(self) -> dict:
        levels = self.cfg.levels
        return {
            "level": self.state,
            "changed_at": self.changed_at.isoformat() if self.changed_at else None,
            "last_move": self.last_move.isoformat() if self.last_move else None,
            "armed": sorted(levels[i].key for i in self.armed if i < len(levels)),
            "seen_offline": self.seen_offline,
        }

    def load(self, raw: dict | None) -> None:
        """Readings are not saved: a loaded level holds until the tracker's own readings span ``smooth_minutes``."""
        if not raw:
            return

        def when(v: object) -> datetime | None:
            return datetime.fromisoformat(v) if isinstance(v, str) else None

        key = raw.get("level")
        self.level = self.cfg.index(key) if isinstance(key, str) else None
        self.changed_at = when(raw.get("changed_at"))
        self.last_move = when(raw.get("last_move"))
        self.armed = {i for k in raw.get("armed") or [] if (i := self.cfg.index(k))}
        self.seen_offline = bool(raw.get("seen_offline"))
        self._readings = []
        self._live_since = None
        self._after_load = self.level is not None
