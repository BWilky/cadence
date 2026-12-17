"""Sunny / Cloudy / Dark classification (stand-in until the tracker lands)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from ..models import SkyConfig, SkyState


@dataclass
class SkyReading:
    state: SkyState
    lux: float | None
    lux_age_s: float | None
    elevation: float | None
    reason: str
    changed_at: datetime | None = None


@dataclass
class SkyClassifier:
    cfg: SkyConfig
    state: SkyState | None = None
    changed_at: datetime | None = None
    history: list[tuple[datetime, SkyState]] = field(default_factory=list)

    def classify(
        self,
        now: datetime,
        lux: float | None,
        lux_age_s: float | None,
        elevation: float | None,
    ) -> SkyReading:
        cfg = self.cfg
        lux_ok = lux is not None and (lux_age_s is None or lux_age_s <= cfg.stale_minutes * 60)
        prev = self.state
        # Until the tracker replaces this: the middle of the cloudy band is the dark threshold, the middle of the
        # sunny band the sunny one. No hysteresis or dwell.
        dark_at = cfg.levels[1].mid
        sunny_at = cfg.levels[-1].mid

        # 1. Dark from the sun: authoritative when the sun is well below the horizon.
        if elevation is not None and elevation < cfg.dark_elevation:
            new: SkyState = "dark"
            reason = f"sun {elevation:.1f}° below {cfg.dark_elevation:g}°"
        elif lux_ok:
            assert lux is not None
            new = "dark" if lux < dark_at else ("sunny" if lux >= sunny_at else "cloudy")
            reason = f"lux {lux:.0f}"
        elif elevation is not None:
            # 3. No usable lux: sun-only. Low sun counts as cloudy-ish light, high sun as sunny.
            new = "cloudy" if elevation < 15 else "sunny"
            reason = f"no lux; sun {elevation:.1f}°"
        else:
            new = prev or "cloudy"
            reason = "no sensors"

        if new != prev:
            self.state = new
            self.changed_at = now
            self.history.append((now, new))
            self.history = self.history[-50:]
        return SkyReading(new, lux if lux_ok else None, lux_age_s, elevation, reason, self.changed_at)
