"""Which chapters have started, let the next one go or ended, and which were started early, over a restart."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from ..schedule import add_days


class Remembered:
    def __init__(self, stored: dict, prune_music: Callable[[date], None]) -> None:
        """`stored`: the runtime record as the start found it. `prune_music`: the music that failed is kept for the same days."""
        self.prune_music = prune_music
        self.triggered: dict[str, str] = stored.get("triggered", {})  # "date|chapter_id" -> ISO start
        self.released: dict[str, str] = stored.get("released", {})  # "date|chapter_id" -> ISO time a chapter hold let go
        # "date|chapter_id" -> ISO time a waiting end came (a fixed end needs no memory: it is in the resolved row). Saved
        # only while it holds something, so a building whose chapters have no ends saves the record it always has.
        self.ended: dict[str, str] = stored.get("ended") or {}
        # "date|chapter_id" -> ISO time a person started the chapter before its own (`DayRows.rows_of` has what follows from it).
        # Saved as `ended` is.
        self.early: dict[str, str] = stored.get("early") or {}

    def stored(self) -> tuple[dict[str, str], dict[str, str], dict[str, str] | None, dict[str, str] | None]:
        """Started, let go, ended (none of these: None), started early (likewise)."""
        return self.triggered, self.released, self.ended or None, self.early or None

    def forget_early(self, day: date) -> bool:
        """The day goes back to its schedule: what was started early on it was not. False: nothing was."""
        kept = {k: v for k, v in self.early.items() if k.split("|")[0] != day.isoformat()}
        self.early, was = kept, self.early
        return len(kept) < len(was)

    def prune(self, day: date) -> None:
        keep = {day.isoformat(), add_days(day, -1).isoformat()}
        self.triggered = {k: v for k, v in self.triggered.items() if k.split("|")[0] in keep}
        self.released = {k: v for k, v in self.released.items() if k.split("|")[0] in keep}
        self.ended = {k: v for k, v in self.ended.items() if k.split("|")[0] in keep}
        self.early = {k: v for k, v in self.early.items() if k.split("|")[0] in keep}
        self.prune_music(day)
