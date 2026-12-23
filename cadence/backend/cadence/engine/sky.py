"""The light level: which of the sky settings' levels the building is in, from the light sensor and the sun.

The tracker smooths the sensor (a median over ``smooth_minutes``) and uses each level's band as hysteresis: in
daylight it goes up past a band's "fully reached at" and down below its "begins at", and keeps a level at least
``min_stay_minutes``. While the sun is low it moves one way only (up in the morning, down in the evening), and a
``slide`` band is crossed at its middle. When the sensor has been offline for ``smooth_minutes`` it follows the sun,
never past the no-sensor level; a shorter dropout keeps the level as it is.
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
    # live: read and in use (or back and settling); waiting: not live, the level kept for the wait; offline: not live
    # and the sun followed; none: no lux entity is set; unknown: not read (see held)
    sensor: Literal["live", "waiting", "offline", "none", "unknown"]
    changed_at: datetime | None = None
    # What `update` judged about the reading, read-only for the start by light (nothing here moves the level):
    # usable: the reading `update` moves the level by (live, and steady since the sensor was last offline); fresh: the sensor
    # reported within the smoothing time (the stale time when smoothing is off, and never longer than the stale time), with no
    # allowance for a low sun, so the smoothed value rests on reports made inside the time it smooths over, not on one old
    # report sampled again and again. Both False when nothing was read (held)
    # steady: live on every reading for a whole smoothing time, counted from the tracker's creation, a load, a held() spell or the
    # last reading that was not live (a derived fact: nothing `update` decides uses it)
    usable: bool = False
    fresh: bool = False
    steady: bool = False


class SkyTracker:
    def __init__(self, cfg: SkyConfig) -> None:
        self._cfg = cfg
        self.level: int | None = None
        self.changed_at: datetime | None = None
        self.last_move: datetime | None = None  # the first pick is not a move, so it leaves this unset
        self._min_stay: float = cfg.min_stay_minutes  # the stay the reading in hand is judged with (see `update`)
        self.armed: set[int] = set()  # slide bands still crossed upward at their middle in daylight
        self.seen_offline = False  # the sensor is offline, or back but not yet live for a whole smoothing window
        self.mode: Mode | None = None
        self._readings: list[tuple[datetime, float]] = []  # live readings inside the smoothing window
        self._live_since: datetime | None = None  # start of the current unbroken run of live readings
        self._offline_since: datetime | None = None  # start of the current unbroken run of readings that are not live
        # The sun leads: the sensor was offline a whole smoothing window, or there was no level to keep. It leads until
        # the sensor is live again; nothing else ends it (saved, and kept through held()).
        self.sun_leads = False
        # A level came from load(), or readings stopped while Home Assistant was not answering (held()): wait for a
        # window of our own readings before the sensor moves it.
        self._after_load = False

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
        min_stay: float | None = None,
    ) -> SkyReading:
        """`min_stay` (minutes) takes the place of the settings' minimum stay for this reading: the chapter that is
        running may keep a level longer than the building does, or follow more closely."""
        cfg = self.cfg
        self._min_stay = cfg.min_stay_minutes if min_stay is None else min_stay
        levels = cfg.levels
        top = len(levels) - 1

        mode = self._mode(elevation, rising)
        # A morning begun: from night into dawn, or straight into day when dawn went by unseen (Cadence or Home
        # Assistant down through it), or a first reading at dawn. The mode is saved, so a restart later in the morning
        # does not arm again. Day or dusk straight into dawn is a night gone by unseen (with the sun's direction known,
        # dawn follows day or dusk only after a night): a morning too.
        if (self.mode == "night" and mode in ("dawn", "day")) or (mode == "dawn" and self.mode in (None, "day", "dusk")):
            self.armed = {i for i in range(1 + (self.level or 0), top + 1) if levels[i].slide}
        elif mode == "dusk" and self.mode != "dusk":
            self.armed = set()
        self.mode = mode

        # An unchanged reading is still live before the day has begun: the sensor reads 0 all night and says nothing.
        live = lux is not None and (
            lux_age_s is None or lux_age_s <= cfg.stale_minutes * 60 or (elevation is not None and elevation < cfg.light_elevation)
        )
        smoothed = self._smooth(now, lux if live else None)
        if live:
            self._offline_since = None
            self.sun_leads = False  # back: the level is kept while the sensor settles, then the sensor leads
        else:
            self.seen_offline = True
            if self._offline_since is None:
                self._offline_since = now
            # Offline a whole smoothing window (at once when smooth_minutes is 0), or no level to keep: the sun leads.
            if configured and (self.level is None or now - self._offline_since >= timedelta(minutes=cfg.smooth_minutes)):
                self.sun_leads = True
        streak = live and (
            cfg.smooth_minutes <= 0 or (self._live_since is not None and now - self._live_since >= timedelta(minutes=cfg.smooth_minutes))
        )
        usable = live and (not self.seen_offline or streak)
        if streak:  # live for a whole window: back, and our own readings judge the sky again
            self.seen_offline = False
            self._after_load = False

        prev = self.level
        # Not live, and the level kept for the wait: the sensor is not yet said to be offline.
        waiting = configured and not live and not self.sun_leads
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
        elif prev is None or not configured or self.sun_leads:
            new, reason = self._follow_sun(prev, elevation, mode, live, configured)
            moved = prev is not None
        else:
            # A dropout shorter than the smoothing window (one missed reading, Home Assistant restarting its
            # integrations) is not the sky changing: the level stays until the sensor is back or the wait is over.
            new = prev
            reason = f"sensor {'back' if live else 'offline'}; waiting {cfg.smooth_minutes:g} min"

        if new != prev:
            self.armed -= set(range((prev or 0) + 1, new + 1))  # crossed upward, or reached by a first pick: disarmed
            self.level = new
            self.changed_at = now
            if moved:
                self.last_move = now
        lv = levels[new]
        sensor: Literal["live", "waiting", "offline", "none"] = (
            "none" if not configured else "live" if live else "waiting" if waiting else "offline"
        )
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
            usable=usable,
            steady=streak,
            fresh=lux is not None
            and lux_age_s is not None
            and lux_age_s <= min(cfg.stale_minutes, cfg.smooth_minutes if cfg.smooth_minutes > 0 else cfg.stale_minutes) * 60,
        )

    def held(self, reason: str) -> SkyReading | None:
        """The level as it stands, with nothing read and nothing changed: for a moment with no readings to give, such
        as Home Assistant not answering. None before a level has been picked.

        The readings from before the gap are dropped and what follows is treated as after a restart: the sensor moves
        the level again only once its new readings span ``smooth_minutes``, and a sensor live before the gap and offline
        after it is waited for as any dropout. A sun that led before the gap leads after it, with no new wait. A reading
        kept from before a long gap is no median of the sky now."""
        self._readings = []
        self._live_since = None
        self._offline_since = None
        self._after_load = self.level is not None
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
            if now - self.last_move < timedelta(minutes=self._min_stay):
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
            "mode": self.mode,  # so a restart in the morning does not take it for a morning begun
            "sun_leads": self.sun_leads,  # so a restart during a long dropout neither waits again nor says it twice
        }

    def load(self, raw: dict | None) -> None:
        """Readings are not saved: a loaded level holds until the tracker's own readings span ``smooth_minutes``. With the
        sensor offline it is kept that long before the sun leads, unless the sun led already when it was saved."""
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
        mode = raw.get("mode")
        self.mode = mode if mode in ("night", "dawn", "day", "dusk") else None
        self._readings = []
        self._live_since = None
        self._offline_since = None
        self.sun_leads = bool(raw.get("sun_leads"))
        self._after_load = self.level is not None
