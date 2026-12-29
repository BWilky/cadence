"""An end "when the building is quiet": what it does at a given moment. Pure: the engine reads the sensor and acts on the answer."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from .actions import MIN_LUTRON_FADE_S

# stay: nothing changes. close: begin the fade-out. reopen: someone is here, so bring the look back. end: the chapter ends.
Act = Literal["stay", "close", "reopen", "end"]


def quiet_step(
    now: datetime,
    *,
    earliest: datetime | None,
    latest: datetime | None,
    quiet: timedelta,
    fade: timedelta,
    on: bool | None,
    since: datetime | None,
    closing: tuple[datetime, datetime] | None,
) -> Act:
    """What the running chapter's quiet end does now.

    `on` is whether the sensor sees someone (None: no opinion, which neither holds the chapter nor counts as quiet) and `since`
    when it last stopped. Quiet is counted from then even when that was before `earliest`. `closing` is (since, until) of a
    fade-out under way, and `fade` how long one would take: with less than a slow fade there is nothing to fade to, so the
    chapter just ends. From `latest` on, someone seen no longer brings the look back; a fade-out under way still runs its
    course."""
    if closing is not None:
        if now >= closing[1]:
            return "end"
        return "reopen" if on is True and (latest is None or now < latest) else "stay"
    if latest is not None and now >= latest:
        return "end"
    if earliest is not None and now < earliest:
        return "stay"
    if on is False and since is not None and now - since >= quiet:
        return "close" if fade.total_seconds() >= MIN_LUTRON_FADE_S else "end"
    return "stay"
