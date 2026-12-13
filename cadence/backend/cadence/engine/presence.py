"""Run only when occupied: the pieces that need no engine."""

from __future__ import annotations

from datetime import time

from ..models import TimeoutBand


def timeout_minutes(bands: list[TimeoutBand], t: time) -> float:
    """The quiet time allowed at `t`: the band with the latest start at or before it. Before the first
    start of the day the last band still runs (it wrapped past midnight)."""
    ordered = sorted(bands, key=lambda b: b.start)
    hhmm = t.strftime("%H:%M")
    current = ordered[-1]
    for b in ordered:
        if b.start <= hhmm:
            current = b
    return current.minutes
