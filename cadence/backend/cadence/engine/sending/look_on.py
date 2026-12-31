"""The look that is on, as it was last sent, and its slow fade."""

from __future__ import annotations

from datetime import datetime

from ...models import Variant
from ..applied import is_record_of, look_sent
from ..ties import Tells
from ..timetable.found import Running


class LookOn:
    def __init__(self, record: dict | None, transition: dict | None, tell: Tells) -> None:
        self.tell = tell
        self.record = record  # {date, chapter_id, variant_key, at, ...}: `applied.py` reads it. None: none is known to be on
        # A slow fade of a minute or more under way: {since, until, what, label}. Set when it starts, cleared when
        # it is cancelled or its end has passed; nothing in it ticks.
        self.transition = transition

    def stored(self) -> tuple[dict | None, dict | None]:
        """The record, and the slow fade."""
        return self.record, self.transition

    def note_current(self, run: Running, variant: Variant | None, now: datetime, sky: str | None, *, music: dict | None = None) -> None:
        """Count the chapter as current without applying it. A record for the same chapter is left as it is, unless
        `music` is given (a template change that waits): then the record is written afresh with that music, because
        the new template's chapter can have the old one's id and still another look and other music."""
        if music is None and is_record_of(self.record, run.day, run.chapter.id):
            return
        self.record = {
            "date": run.day.isoformat(),
            "chapter_id": run.chapter.id,
            "variant_key": variant.key if variant else None,
            "at": now.isoformat(),
            "scenes": [],
            "music": music if music is not None else self.music_on(),
            "noted": True,  # counted as current, never applied
            "sky": sky,
        }
        self.tell.save()

    def fade_over(self) -> None:
        """The look is there at once: the record of its slow fade ends."""
        self.transition = None
        self.tell.save()

    def music_on(self) -> dict:
        """The music that is on, as far as Cadence knows (see `ChapterMusic.start` for the keys). It is carried from one
        applied record to the next, so a chapter that is only noted (an empty building) or waiting (a template
        change from the next chapter) still knows what plays and has not had its own music yet."""
        have = self.record or {}
        rec = have.get("music")
        if isinstance(rec, dict):
            return dict(rec)
        # A record from before chapters had music. A look that was really applied had its music run with it, so
        # that chapter's music is settled; what it was is not known.
        if have.get("chapter_id") and look_sent(self.record):
            return {"key": f"{have.get('date')}|{have.get('chapter_id')}", "ran": False, "choice": None, "sig": None}
        return {"key": None, "ran": False, "choice": None, "sig": None}
