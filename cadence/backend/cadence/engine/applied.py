"""What the record of the look that is on (`Engine.applied`) says: whose it is, whether it was sent, and its key."""

from __future__ import annotations

from datetime import date


def is_record_of(applied: dict | None, day: date, chapter_id: str) -> bool:
    """Whether `applied` is the record of `day`'s chapter `chapter_id`, whichever of its looks it holds, sent or not."""
    a = applied or {}
    return (a.get("date"), a.get("chapter_id")) == (day.isoformat(), chapter_id)


def look_sent(applied: dict | None) -> bool:
    """Whether `applied` is the record of a look really sent: not of a chapter only counted as current, in an empty building
    (`noted`) or waiting for the next one after a template change (`deferred`)."""
    a = applied
    return bool(a) and not (a.get("noted") or a.get("deferred"))


def look_key(applied: dict | None) -> tuple | None:
    """The look that is on, to tell whether it is still the one: its day, chapter, variant and Cadence Scenes. None
    when no look was sent (`look_sent`)."""
    a = applied
    if not look_sent(applied):
        return None
    return (a.get("date"), a.get("chapter_id"), a.get("variant_key"), tuple(a.get("scenes") or ()))
