"""Shared chapters: one list of chapters per storyline, which templates and days place on the day.

A chapter in the list is a document of kind ``chapter`` (a ``ChapterDef``): its name, looks, fade, music and the rest
of what it is wherever it runs. A template, or a day with chapters of its own, stores each place on the day as
``{id, ref, enabled, start, hold}``: ``ref`` names the chapter it uses, and how it starts, its hold and whether it is
switched on are the place's own.

``join`` fills each place in from its chapter when a template or plan is read, and ``strip`` takes the chapter out
again when one is written. The store view (``storylines.py``) does both, so the engine, the schedule and the API see
whole chapters, as they always did. A chapter without a ``ref`` is one written out in full, as every chapter was before
chapters were shared: it is left exactly as it is stored, and still runs.

``promote`` turns such chapters into shared ones (the upgrade, ``migrate.migrate_chapters``); ``users`` says where a
chapter is used.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator
from typing import Any

from pydantic import ValidationError

from .models import ChapterDef

KIND_CHAPTER = "chapter"
# What a chapter is wherever it runs (the ChapterDef's fields, but its id).
SHARED_FIELDS = (
    "name", "note", "color", "fade_minutes", "variants", "motion_entity", "motion_hold_minutes", "reevaluate", "music", "pace",
    "on_hand_change", "hold_minutes", "leave_on",
)
# What a place on a template or a day holds of its own.
PLACE_FIELDS = ("id", "ref", "enabled", "start", "hold", "end", "music_now")
CHAPTER_LISTS = ("chapters", "extra_chapters")  # a template's chapters; a day's own chapters and its legacy extras
MISSING_NAME = "(missing chapter)"

# A place whose chapter is gone: one empty look, no music, no fade. It loads, and sends nothing.
_MISSING_LOOK = {"key": "default", "label": "Default", "when": {}, "scene_ids": [], "note": ""}
_UNSAFE = re.compile(r"[^a-z0-9_]")
_RENAMED = re.compile(r"[0-9]+|[0-9]{4}-[0-9]{2}-[0-9]{2}")  # what an earlier run put in brackets: a number, or a date
_ID_MAX = 64


def _chapters(doc: Any) -> Iterator[dict]:
    """Every chapter on the document's lists. A list that is not one (a plan's ``chapters`` may be None, a hand-edited
    document anything) and an entry that is not an object are passed over."""
    if not isinstance(doc, dict):
        return
    for key in CHAPTER_LISTS:
        chapters = doc.get(key)
        if isinstance(chapters, list):
            yield from (ch for ch in chapters if isinstance(ch, dict))


def has_refs(doc: dict) -> bool:
    """True when some chapter of a template or plan document uses a shared chapter."""
    return any(ch.get("ref") for ch in _chapters(doc))


def join(doc: dict, defs: dict[str, dict]) -> dict:
    """A copy of a template or plan document in which every place that uses a shared chapter carries that chapter's
    fields. A place whose chapter is not in ``defs`` gets an empty chapter named ``MISSING_NAME``. Chapters without a
    ``ref`` are left as they are stored. ``doc`` is not changed."""
    out = copy.deepcopy(doc)
    for ch in _chapters(out):
        ref = ch.get("ref")
        if not ref:
            continue
        found = defs.get(ref) if isinstance(ref, str) else None
        if isinstance(found, dict):
            ch.update({f: copy.deepcopy(found[f]) for f in SHARED_FIELDS if f in found})
            continue
        for f in SHARED_FIELDS:
            ch.pop(f, None)
        ch.update(name=MISSING_NAME, variants=[copy.deepcopy(_MISSING_LOOK)], music=None, fade_minutes=0)
    return out


def strip(doc: dict) -> dict:
    """A copy of a template or plan document in which every place that uses a shared chapter keeps only its own
    fields (``PLACE_FIELDS``). Chapters without a ``ref`` are left whole. Reads nothing."""
    out = copy.deepcopy(doc)
    if not isinstance(out, dict):
        return out
    for key in CHAPTER_LISTS:
        chapters = out.get(key)
        if isinstance(chapters, list):
            out[key] = [{f: ch[f] for f in PLACE_FIELDS if f in ch} if isinstance(ch, dict) and ch.get("ref") else ch for ch in chapters]
    return out


# ----------------------------------------------------------------------------- from a chapter written out to a shared one


def _safe_id(raw: Any) -> str:
    return _UNSAFE.sub("_", str(raw or "").lower())[:_ID_MAX] or "chapter"


def _with_suffix(base: str, n: int) -> str:
    if n < 2:
        return base
    suffix = f"_{n}"
    return base[: _ID_MAX - len(suffix)] + suffix


def _same_name(stored: str, name: str, sources: set[str]) -> bool:
    """A stored chapter's name is this name, or this name as an earlier run renamed it: ``"<name> (<suffix>)"`` where
    the suffix is a number (``"Night (2)"``), a date (``"Coffee (2026-09-22)"``) or the name of a template in
    ``sources`` (``"Coffee (Quiet day)"``). Any other bracket is the owner's own name, and another chapter."""
    if stored == name:
        return True
    head = f"{name} ("
    if not (stored.startswith(head) and stored.endswith(")")):
        return False
    suffix = stored[len(head) : -1]
    return bool(_RENAMED.fullmatch(suffix)) or suffix in sources


def promote(store: Any, doc: dict, source: str) -> list[str]:
    """Turn the chapters written out in full on a template or plan document into uses of shared chapters. Returns
    what to tell the owner.

    A chapter equal to a stored one in everything but its name, and named as it is (or as an earlier run renamed it:
    a number, a date or one of the storyline's template names in brackets after its name, ``_same_name``), uses that
    one. Any other is stored as a new chapter, under its own id made safe. Two different chapters with one
    name both stay: the later is renamed after ``source`` (the template's name, or the plan's date), or numbered when
    both come from ``source``. ``doc`` is changed in place: each chapter shared gets its ``ref`` and loses its shared
    fields. A chapter that does not read as a chapter stays as it is, with a note. Uses only ``store.list`` and
    ``store.put``."""
    from .storylines import StorylineConflict  # storylines imports this module

    notes: list[str] = []
    stored: list[tuple[str, str, dict]] = []  # (id, name, content but the name) of each readable stored chapter
    taken: set[str] = set()
    for raw in store.list(KIND_CHAPTER):
        if not isinstance(raw, dict):
            continue
        if isinstance(raw.get("id"), str):
            taken.add(raw["id"])
        try:
            content = ChapterDef(**raw).model_dump()
        except (ValidationError, TypeError):
            continue
        stored.append((content.pop("id"), content.pop("name"), content))
    names = {name for _, name, _ in stored}
    sources = {str(t.get("name") or t.get("id")) for t in store.list("template") if isinstance(t, dict)}  # the template names a rename may carry
    made_here: set[str] = set()  # names of the chapters stored by this call, all from `source`

    for ch in list(_chapters(doc)):
        if ch.get("ref"):
            continue
        try:
            content = ChapterDef(id="x", **{f: ch[f] for f in SHARED_FIELDS if f in ch}).model_dump(exclude={"id"})
        except ValidationError:
            notes.append(f"Chapter '{ch.get('name') or ch.get('id')}' in {source} could not be read, so it was not added to the list of chapters")
            continue
        name = content.pop("name") or str(ch.get("id") or "")
        matches = [(sid, sname) for sid, sname, other in stored if other == content and _same_name(sname, name, sources)]
        if matches:
            matches.sort(key=lambda m: m[1] != name)  # one called just this first
            ref = matches[0][0]
        else:
            new_name = name
            if name in names:
                by_source = f"{name} ({source})"
                if name not in made_here and by_source not in names:
                    new_name = by_source
                else:
                    n = 2
                    while f"{name} ({n})" in names:
                        n += 1
                    new_name = f"{name} ({n})"
                notes.append(f"Two different chapters were both called '{name}': the one in {source} is now '{new_name}'")
            base, n = _safe_id(ch.get("id")), 1
            while True:
                ref = _with_suffix(base, n)
                n += 1
                if ref in taken:
                    continue
                body = ChapterDef(id=ref, name=new_name, **content).model_dump()
                try:
                    store.put(KIND_CHAPTER, ref, body)
                except StorylineConflict:  # the id is another storyline's chapter
                    taken.add(ref)
                    continue
                break
            taken.add(ref)
            names.add(new_name)
            made_here.add(new_name)
            stored.append((ref, new_name, content))
        ch["ref"] = ref
        for f in SHARED_FIELDS:
            ch.pop(f, None)
    return notes


def _uses(doc: Any, chapter_id: str) -> bool:
    return any(ch.get("ref") == chapter_id for ch in _chapters(doc))


def _default_of(doc: Any, chapter_id: str) -> bool:
    return isinstance(doc, dict) and doc.get("default_chapter") == chapter_id


def users(store: Any, chapter_id: str, since: str, *, defaults: bool = True) -> tuple[list[str], list[str]]:
    """Where a shared chapter is used: the names of the templates, and the dates from ``since`` onward of the days
    with chapters of their own, that place it or (with ``defaults``) name it as their default."""

    templates = [t.get("name") or t.get("id") for t in store.list("template") if _uses(t, chapter_id) or (defaults and _default_of(t, chapter_id))]
    days = [
        p.get("date")
        for p in store.list_range("plan", since, "9999-12-31")
        if _uses(p, chapter_id) or (defaults and isinstance(p.get("chapters"), list) and _default_of(p, chapter_id))
    ]
    return templates, days


def default_users(store: Any, chapter_id: str, since: str) -> tuple[list[str], list[str]]:
    """The templates, and the days from ``since`` onward with chapters of their own, that name the chapter as their default."""
    templates = [t.get("name") or t.get("id") for t in store.list("template") if _default_of(t, chapter_id)]
    days = [
        p.get("date")
        for p in store.list_range("plan", since, "9999-12-31")
        if isinstance(p.get("chapters"), list) and _default_of(p, chapter_id)
    ]
    return templates, days
