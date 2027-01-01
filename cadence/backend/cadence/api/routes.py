"""REST API used by the web UI."""

from __future__ import annotations

import contextlib
import math
import re
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.routing import APIRoute
from pydantic import BaseModel, ValidationError

from ..chapters import KIND_CHAPTER, SHARED_FIELDS, default_users, promote, users
from ..engine.day.plan_edits import without_line
from ..engine.engine import Engine
from ..engine.schedule import rises
from ..engine.site import Site, UnknownStoryline
from ..engine.timetable.quiet import MAX_QUIET_MINUTES, quiet_for
from ..migrate import SHARE_DAYS_BACK, migrate_chapters
from ..models import (
    HHMM,
    CadenceScene,
    Chapter,
    ChapterDef,
    ChapterMusic,
    ChapterPace,
    ChapterStart,
    DayPlan,
    NamedCondition,
    RuleCondition,
    Settings,
    SkyConfig,
    Storyline,
    Template,
    TemplateDecision,
    TemplateRule,
    TemplateRun,
    Variant,
)
from ..seed import available_seeds, load_seed
from ..services import away_periods, commands, conditions, day_views, media, planner, rule_checks
from ..store import KIND_LAMP_SCENE, KIND_PLAN, KIND_SCENE, KIND_TEMPLATE
from ..storylines import MAIN, StorylineConflict, scoped, storyline_ids

STALE_PAGE = "This page is from before chapters were shared. Reload it, then change the chapter on the Chapters page."


def _looks(chapter: dict) -> list[dict]:
    """A stored chapter's looks, passing over what is not one (a hand-edited document may hold anything)."""
    variants = chapter.get("variants")
    return [v for v in variants if isinstance(v, dict)] if isinstance(variants, list) else []


def _chapters_using_levels(base, keys: set[str]) -> list[str]:
    """Names of the chapters (each once) whose variants name one of these light levels: in any template, in
    a day plan's own chapters (`chapters`, or the legacy `extra_chapters` that still run on a template day), and in
    the list of shared chapters, used or not. Light levels are the site's, so every storyline's chapters count (`base`
    is the plain store)."""
    chapters: list[dict] = []
    for sid in storyline_ids(base):
        view = scoped(base, sid)
        chapters += [c for t in view.list(KIND_TEMPLATE) for c in t.get("chapters") or []]
        for d in view.list(KIND_PLAN):
            chapters += (d.get("chapters") or []) + (d.get("extra_chapters") or [])
        chapters += view.list(KIND_CHAPTER)
    names: list[str] = []
    for c in chapters:
        if any(keys & set((v.get("when") or {}).get("sky") or []) for v in _looks(c)):
            if c.get("name") not in names:
                names.append(c.get("name"))
    return names


def _check_uses(engine: Engine, chapters: list[Chapter], stored: list[dict]) -> None:
    """Before a template or a day is saved: each chapter that uses a shared chapter names one of this storyline's,
    and changes nothing of it. The store keeps only the place of such a chapter, so a change to its looks, fade or
    music sent with the template would be lost without a word: it comes from a page loaded before chapters were
    shared, and is refused.

    A chapter sent written out in full, with no `ref`, whose id the stored document holds as a use of a shared chapter
    comes from the same old page, and is refused the same way: shared as a new chapter, an edit to it would become a
    renamed copy, and even an unchanged one could pin the template to what the chapter was before someone changed it.
    A whole chapter new to the document, or one stored whole too, is shared on save (`_share`).

    A place the stored document already has, with the same id and chapter, may name a chapter that is gone (or does
    not read): an old day can lose its chapter by a delete, and must still save. It reads as a missing chapter, and
    there is nothing to compare it with. `stored` is the document's chapters as stored."""
    defs = engine.store.chapter_defs()  # a chapter that does not read is left out: a missing one, as on the page
    kept = {(c.get("id"), c.get("ref")) for c in stored if isinstance(c, dict) and c.get("ref")}
    used = {cid for cid, _ in kept}  # the ids the stored document holds as uses of shared chapters
    for ch in chapters:
        if not ch.ref:
            if ch.id in used:
                raise HTTPException(409, STALE_PAGE)
            continue
        if ch.ref not in defs:
            if (ch.id, ch.ref) in kept:
                continue
            raise HTTPException(400, f"unknown chapter: {ch.ref}")
        _keep_look_conditions(ch.variants, defs[ch.ref].get("variants"))  # a page from before named conditions sends none
        shared = ChapterDef(**defs[ch.ref]).model_dump()
        sent = ch.model_dump()
        if any(f in ch.model_fields_set and sent[f] != shared[f] for f in SHARED_FIELDS):
            raise HTTPException(409, STALE_PAGE)


def _listed(value: object) -> list:
    """A stored chapter list, or an empty one when the document holds none (a plan's `chapters` may be None)."""
    return value if isinstance(value, list) else []


# ----------------------------------------------------------------------------- named conditions
#
# The list is the site's (`Settings.named_conditions`); rules (each storyline's own), a look's `conditions` and a music
# choice's `when` name one by id. Every check below is the route's, not the model's, so a stored document always loads.

CONDITION_ID = re.compile(r"^[a-z0-9_]{1,64}$")  # as a chapter's id


def _named_refs(conditions: object) -> list[str]:
    """The ids that the `named` conditions of a stored (or dumped) list name; "" for one that names none."""
    return [str(c.get("condition_id") or "") for c in _listed(conditions) if isinstance(c, dict) and c.get("kind") == "named"]


def _when(look: dict) -> dict:
    when = look.get("when")
    return when if isinstance(when, dict) else {}


def _chapter_refs(chapter: dict) -> list[tuple[tuple[str, str], str, str, str]]:
    """Each named condition a stored (or dumped) chapter's looks and music choices use, as (slot, what it is, the chapter's
    name, the condition id). A slot is ("look", key) or ("music", choice id): where a reference stands, so that the same
    reference stored there before can be told from a new one."""
    chapter_name = str(chapter.get("name") or chapter.get("id") or "")
    found: list[tuple[tuple[str, str], str, str, str]] = []
    for look in _looks(chapter):
        what = str(look.get("label") or look.get("key") or "")
        found += [(("look", str(look.get("key"))), what, chapter_name, cid) for cid in _named_refs(_when(look).get("conditions"))]
    music = chapter.get("music")
    for choice in _listed(music.get("choices")) if isinstance(music, dict) else []:
        if isinstance(choice, dict):
            what = str(choice.get("name") or choice.get("id") or "")
            found += [(("music", str(choice.get("id"))), what, chapter_name, cid) for cid in _named_refs(choice.get("when"))]
    return found


def _said(slot: tuple[str, str], what: str, chapter: str) -> str:
    return f'{"look" if slot[0] == "look" else "music choice"} "{what}" of chapter "{chapter}"'


def _check_named_refs(known: set[str], sent: list[tuple[tuple[str, str], str, str]], stored: list[tuple[tuple[str, str], str]]) -> None:
    """Refuse a reference to a named condition that does not exist, only when it is new or changed: the same one stored in
    the same place (a rule, a look, a music choice) still saves, as the stored document may name one since removed.
    `sent` is (slot, said, id); `stored` is (slot, id)."""
    had = set(stored)
    for slot, said, cid in sent:
        if cid not in known and (slot, cid) not in had:
            raise HTTPException(400, f"{said} uses a condition that does not exist: {cid or '(none chosen)'}")


def _check_chapters_named(known: set[str], chapters: list[dict], stored: object) -> None:
    """`_check_named_refs` for chapters written out in full (a shared chapter, or a template's or a day's own), against the
    stored chapters with the same id."""
    have = {c.get("id"): c for c in _listed(stored) if isinstance(c, dict)}
    for ch in chapters:
        before = [(slot, cid) for slot, _, _, cid in _chapter_refs(have.get(ch.get("id")) or {})]
        _check_named_refs(known, [(slot, _said(slot, what, name), cid) for slot, what, name, cid in _chapter_refs(ch)], before)


def _keep_look_conditions(variants: list[Variant], stored: object) -> None:
    """A page loaded before named conditions sends looks whose `when` has no `conditions` (today's page always sends it).
    Such a look keeps the conditions the stored look with its key has, so an old page left open cannot wipe them. A look
    new to the chapter, or with another key, keeps nothing."""
    have = {v.get("key"): v for v in _listed(stored) if isinstance(v, dict)}
    for v in variants:
        if "when" in v.model_fields_set and "conditions" in v.when.model_fields_set:
            continue
        kept = _when(have.get(v.key) or {}).get("conditions")
        if not kept:
            continue
        try:
            v.when.conditions = [RuleCondition(**c) for c in kept]
        except (ValidationError, TypeError):
            pass  # a stored condition that no longer reads: nothing is kept


def _keep_chapters_conditions(chapters, stored: object) -> None:
    """`_keep_look_conditions` for the chapters written out in full on a template or a day, by chapter id. A chapter that
    uses a shared chapter is passed over (`_check_uses` keeps it against the shared chapter)."""
    have = {c.get("id"): c for c in _listed(stored) if isinstance(c, dict)}
    for ch in chapters or []:
        if not ch.ref:
            _keep_look_conditions(ch.variants, (have.get(ch.id) or {}).get("variants"))


def _inline(chapters) -> list[dict]:
    """The chapters of a template or day that are written out in full, as dumped."""
    return [ch.model_dump() for ch in chapters or [] if not ch.ref]


def _keep_condition_words(sent: list[NamedCondition], stored: list[NamedCondition]) -> None:
    """A page loaded before the words sends conditions without them: each list not sent stays as the stored condition with
    its id has it. `[]` sent clears, and a condition new to the list keeps nothing."""
    had = {n.id: n for n in stored}
    for n in sent:
        before = had.get(n.id)
        if before is None:
            continue
        if "on_words" not in n.model_fields_set:
            n.on_words = list(before.on_words)
        if "off_words" not in n.model_fields_set:
            n.off_words = list(before.off_words)


def _check_named_list(sent: list[NamedCondition], stored: list[NamedCondition]) -> None:
    """The list of named conditions on a settings save. A condition sent exactly as stored is not looked at again, so that
    what an earlier release or a hand edit left still saves."""
    had = {n.id: n.model_dump() for n in stored}
    seen: set[str] = set()
    for n in sent:
        if n.id in seen:
            raise HTTPException(400, f"two conditions share an id: {n.id}")
        seen.add(n.id)
    for n in sent:
        if had.get(n.id) == n.model_dump():
            continue
        if not n.id.strip():
            raise HTTPException(400, "a condition needs an id")
        if n.id not in had and not CONDITION_ID.match(n.id):
            raise HTTPException(400, f'condition id "{n.id}" must be 1 to 64 lower-case letters, digits or underscores')
        if not n.name.strip():
            raise HTTPException(400, "a condition needs a name")
        if not n.conditions and not n.by_hand:
            raise HTTPException(400, f'"{n.name}" needs at least one condition, or to be set by hand only')
        if any(c.kind == "named" for c in n.conditions):
            raise HTTPException(400, f'"{n.name}" cannot use another named condition')
        off = {w.casefold() for w in n.off_words}
        for word in n.on_words:
            if word.casefold() in off:
                raise HTTPException(400, f'"{n.name}": "{word}" is in both lists')


def _users_of_conditions(base, ids: set[str], own: str, own_rules: list[dict]) -> dict[str, dict[str, list[str]]]:
    """Who uses each of these named conditions: rules (of every storyline; `own_rules` stand for the saving storyline's),
    looks and music choices (in the shared chapters and in the chapters written out in full on templates and days). Each user
    is named once, with its storyline where that is not the main one; a rule by its id, so two rules sharing a name both
    show."""
    users: dict[str, dict[str, list[str]]] = {i: {"rules": [], "looks": [], "music": []} for i in ids}
    seen: set[tuple] = set()

    def add(kind: str, cid: str, label: str, key: object = None) -> None:
        mark = (kind, cid, label if key is None else key)
        if cid in users and mark not in seen:
            seen.add(mark)
            users[cid][kind].append(label)

    for sid in storyline_ids(base):
        view = scoped(base, sid)
        where = "" if sid == MAIN else f" ({(base.get('storyline', sid) or {}).get('name') or sid})"
        rules = own_rules if sid == own else _listed((view.get("settings", "main") or {}).get("rules"))
        for rule in rules:
            if isinstance(rule, dict):
                for cid in _named_refs(rule.get("conditions")):
                    add("rules", cid, f'{rule.get("name") or rule.get("id")}{where}', (sid, rule.get("id")))
        chapters: list[tuple[dict, str]] = [(c, "") for c in view.list(KIND_CHAPTER)]
        for t in view.list(KIND_TEMPLATE):
            own_chapters = [c for c in _listed(t.get("chapters")) if isinstance(c, dict) and not c.get("ref")]
            chapters += [(c, f' in template {t.get("name") or t.get("id")}') for c in own_chapters]
        for d in view.list(KIND_PLAN):
            both = _listed(d.get("chapters")) + _listed(d.get("extra_chapters"))
            chapters += [(c, f' on {d.get("date")}') for c in both if isinstance(c, dict) and not c.get("ref")]
        for ch, context in chapters:
            for slot, what, name, cid in _chapter_refs(ch):
                add("looks" if slot[0] == "look" else "music", cid, f"{name}: {what}{context}{where}")
    return users


def _check_named_removal(base, removed: list[NamedCondition], own: str, own_rules: list[dict]) -> None:
    """Refuse removing a named condition that a rule, a look or a music choice still uses, naming every user."""
    if not removed:
        return
    users = _users_of_conditions(base, {n.id for n in removed}, own, own_rules)
    said: list[str] = []
    for n in removed:
        u = users[n.id]
        parts = [f"{label}: {', '.join(u[kind])}" for kind, label in (("rules", "rule(s)"), ("looks", "look(s)"), ("music", "music")) if u[kind]]
        if parts:
            said.append(f'condition "{n.name}" is used by ' + "; ".join(parts))
    if said:
        raise HTTPException(409, "; ".join(said))


def _check_calendars_read(stored: Settings, s: Settings) -> None:
    """Refuse removing a calendar that a named condition reads by id. A calendar condition with no calendars listed reads
    all of them, and does not stop one being removed."""
    said: list[str] = []
    for cal in stored.calendars:
        if cal in s.calendars:
            continue
        readers = [n.name for n in s.named_conditions if any(c.kind == "calendar" and cal in c.calendars for c in n.conditions)]
        if readers:
            said.append(f'calendar "{cal}" is read by condition(s): {", ".join(readers)}')
    if said:
        raise HTTPException(409, "; ".join(said))


def _share(engine: Engine, doc: dict, source: str) -> None:
    """Make the chapters written out in full on a template or day document shared ones (`chapters.promote`), and say
    in Activity what was renamed or could not be read."""
    for note in promote(engine.store, doc, source):
        engine.activity.log("info", "system", note)


def _keep_unsent(chapters, stored: list[dict] | None) -> None:
    """A page loaded before chapters had music, or times of their own for following the sky, sends chapters with no
    `music` or `pace` at all (today's page always sends both, null included). Such a chapter keeps what it has in the
    store, so an old page left open cannot wipe it. A chapter that uses a shared chapter is passed over: its music and
    pace are the shared chapter's, and the store keeps only its place."""
    have = {c.get("id"): c for c in stored or [] if isinstance(c, dict)}
    for ch in chapters or []:
        if ch.ref:
            continue
        for field, model in (("music", ChapterMusic), ("pace", ChapterPace)):
            kept = (have.get(ch.id) or {}).get(field)
            if field not in ch.model_fields_set and kept:
                try:
                    setattr(ch, field, model(**kept))
                except (ValidationError, TypeError):
                    pass


def _keep_places(chapters, stored: list[dict] | None) -> None:
    """A page loaded before chapters could end sends places with no `end` at all (today's page always sends it, null
    included). Such a place keeps the end the stored place with its id has, so an old page left open cannot wipe it.
    This covers a place that uses a shared chapter as well, which `_keep_unsent` passes over. A place new to the
    document has nothing stored to keep. Its tick for changing the music at once is kept in the same way."""
    have = {c.get("id"): c for c in stored or [] if isinstance(c, dict)}
    for ch in chapters or []:
        if "music_now" not in ch.model_fields_set:
            ch.music_now = bool((have.get(ch.id) or {}).get("music_now"))
        kept = (have.get(ch.id) or {}).get("end")
        if "end" not in ch.model_fields_set and kept:
            try:
                ch.end = ChapterStart(**kept)
            except (ValidationError, TypeError):
                pass


# What the checks of a save look at, for a place or for a day's override of one: the name for the refusal, the place's id
# (an override's chapter id), the start, and the end (an override has none).
Entry = tuple[str, str, ChapterStart | None, ChapterStart | None]


def _as_stored(kept: object, sent: ChapterStart) -> bool:
    """Whether a start or an end is the stored one, unchanged. (Such a one still saves where it breaks a rule.)"""
    try:
        return isinstance(kept, dict) and ChapterStart(**kept).model_dump() == sent.model_dump()
    except (ValidationError, TypeError):
        return False


def _keep_start_keys(chapters, stored: list[dict] | None) -> None:
    """A page loaded before a start could be marked "after midnight", or carry a light level, sends starts with none of
    those keys (today's page always sends them, `false` and `null` included). Such a start keeps what the stored place
    with its id has, so an old page left open cannot move a night chapter to the top of its day or drop a light level.
    This covers a place that uses a shared chapter as well. A place new to the document has nothing to keep. `chapters`
    are places, or a day's overrides, which are matched by `chapter_id`; an end is not looked at.

    A refusal is only ever for a value the page sent. A start the page changed keeps the mark only when the rules allow
    that start to carry it (`_why_not_after_midnight`), and the light keys (`light_lux`, `light_not_before`, kept or
    dropped together: neither sent) only while it is still by the sun; otherwise it is saved without them, and no error.
    A start sent otherwise unchanged keeps them as they are, so a stored start that breaks a rule still saves unchanged."""
    have = {(c.get("id") or c.get("chapter_id")): c for c in stored or [] if isinstance(c, dict)}
    for ch in chapters or []:
        start = ch.start
        if start is None:
            continue
        sent = start.model_fields_set
        kept = ((have.get(getattr(ch, "id", None) or getattr(ch, "chapter_id", None)) or {}).get("start") or {})
        mark = "after_midnight" not in sent and kept.get("after_midnight") is True
        light = "light_lux" not in sent and "light_not_before" not in sent and (
            kept.get("light_lux") is not None or kept.get("light_not_before") is not None
        )
        if not (mark or light):
            continue
        carried = {**({"after_midnight": True} if mark else {}), **({k: kept.get(k) for k in LIGHT_KEYS} if light else {})}
        same = _as_stored(kept, start.model_copy(update=carried))
        if mark and (same or _why_not_after_midnight(start.model_copy(update={"after_midnight": True})) is None):
            start.after_midnight = True
        if light and (same or start.kind == "sun"):
            for k in LIGHT_KEYS:
                setattr(start, k, kept.get(k))


LIGHT_KEYS = ("light_lux", "light_not_before")


def _why_not_by_light(start: ChapterStart) -> str | None:
    """Why a start cannot carry a light level, or None when it can: it is by the sun, the level is a finite number of 0 or
    more, and a "not before" time, when there is one, is HH:MM. A "not before" with no light level is not looked at."""
    if start.light_lux is None:
        return None
    if start.kind != "sun":
        return "only a start by the sun can"
    if not math.isfinite(start.light_lux) or start.light_lux < 0:
        return "the light level must be 0 or more"
    if start.light_not_before is not None and not HHMM.match(start.light_not_before):
        return '"not before" must be a time'
    return None


def _check_light(entries: list[Entry], stored: list[dict]) -> None:
    """Before a template or a day is saved: a start with a light level is one that can carry it (`_why_not_by_light`).
    `stored` is as for `_check_marks`. A stored start that already breaks a rule still saves unchanged: only a start that
    is new or changed is refused."""
    have = {(c.get("id") or c.get("chapter_id")): c.get("start") for c in stored if isinstance(c, dict)}
    for name, key, start, _ in entries:
        why = _why_not_by_light(start) if start is not None else None
        if why is not None and not _as_stored(have.get(key), start):
            raise HTTPException(400, f'"{name}" cannot start by light: {why}')


def _is_before_noon(value: str | None) -> bool:
    return value is not None and value < "12:00"


def _why_not_after_midnight(start: ChapterStart) -> str | None:
    """Why a start cannot be marked "after midnight", or None when it can: a clock time before noon, a sunrise, a dawn
    or a rising sun angle, or a waiting start whose earliest and latest are both before noon."""
    if start.kind == "clock":
        return None if _is_before_noon(start.time) else "only a time before noon can"
    if start.kind == "sun":
        return None if rises(start) else "only a sunrise, a dawn or a rising sun angle can"
    if not (_is_before_noon(start.earliest) and _is_before_noon(start.latest)):
        return "its earliest and latest must both be before noon"
    return None if start.latest > start.earliest else "its latest must come after its earliest"


def _check_marks(entries: list[Entry], stored: list[dict]) -> None:
    """Before a template or a day is saved: a start marked "after midnight" is one that can fall after midnight
    (`_why_not_after_midnight`). A stored start that already breaks the rule still saves unchanged: only a start that is
    new or changed is refused. `stored` is the places (or the overrides) of the document as stored."""
    have = {(c.get("id") or c.get("chapter_id")): c.get("start") for c in stored if isinstance(c, dict)}
    for name, key, start, _ in entries:
        why = _why_not_after_midnight(start) if start is not None and start.after_midnight else None
        if why is not None and not _as_stored(have.get(key), start):
            raise HTTPException(400, f'"{name}" cannot start after midnight: {why}')


def _why_not_when_quiet(end: ChapterStart) -> str | None:
    """Why an end "when the building is quiet" cannot be saved as it is, or None when it can."""
    if not end.entity_id:
        return "it needs a sensor"
    if quiet_for(end) is None:
        return "it needs a number of quiet minutes"
    if end.quiet_minutes > MAX_QUIET_MINUTES:
        return f"at most {MAX_QUIET_MINUTES} quiet minutes"
    return None if end.latest else "it needs a latest time"


def _runs_only_when_occupied(plan: dict) -> bool:
    """Whether a day's own "run only when occupied" is on: it means something only with chapters of the day's own."""
    return plan.get("chapters") is not None and bool((plan.get("presence") or {}).get("enabled"))


def _check_quiet(entries: list[Entry], stored: list[dict], what: str, *, presence_on: bool, presence_was_on: bool) -> None:
    """Before a template or a day is saved: "when the building is quiet" is an end's alone, such an end has what it needs
    (`_why_not_when_quiet`), and what it is on (`what`: the template, or a day with its own chapters) does not run only when
    occupied, which has a fade-off of its own. A stored start or end that already breaks a rule still saves unchanged: only
    one that is new or changed is refused, and a stored end when this save switches "run only when occupied" on over it."""
    have = {(c.get("id") or c.get("chapter_id")): c for c in stored if isinstance(c, dict)}
    for name, key, start, end in entries:
        kept = have.get(key) or {}
        if start is not None and start.kind == "quiet" and not _as_stored(kept.get("start"), start):
            raise HTTPException(400, f'"{name}" cannot start when the building is quiet: only an end can')
        if end is None or end.kind != "quiet":
            continue
        changed = not _as_stored(kept.get("end"), end)
        why = _why_not_when_quiet(end)
        if changed and why is not None:
            raise HTTPException(400, f'"{name}" ends when the building is quiet: {why}')
        if presence_on and (changed or not presence_was_on):
            raise HTTPException(400, f'"{name}" cannot end when the building is quiet while the {what} runs only when occupied')


def _entries(
    engine: Engine, chapters: list[Chapter], overrides: list | None = None, template_id: str | None = None
) -> tuple[list[Entry], list[Entry]]:
    """An entry for each place, and for each override, to check. A place that uses a shared chapter is called by that
    chapter's name; an override by the name of the place it changes (on the day or on its template), or its id."""
    defs = engine.store.chapter_defs()

    def called(c) -> str:
        return (defs.get(c.get("ref") or "") or {}).get("name") or c.get("name") or c.get("id")

    names = {ch.id: (defs.get(ch.ref or "") or {}).get("name") or ch.name or ch.id for ch in chapters}
    if overrides and template_id:
        for c in _listed((engine.store.get(KIND_TEMPLATE, template_id) or {}).get("chapters")):
            if isinstance(c, dict):
                names.setdefault(c.get("id"), called(c))
    return (
        [(names[ch.id], ch.id, ch.start, ch.end) for ch in chapters],
        [(names.get(o.chapter_id, o.chapter_id), o.chapter_id, o.start, None) for o in overrides or []],
    )


def _keep_default(body: Template | DayPlan, stored: dict) -> None:
    """A page loaded before chapters could be a template's default sends no `default_chapter` or `unnamed_lamps` (today's
    page always sends both, null included): each one not sent keeps what the stored document has."""
    for field in ("default_chapter", "unnamed_lamps"):
        kept = stored.get(field)
        if field in body.model_fields_set or kept is None:
            continue
        try:  # checked as the model checks it
            setattr(body, field, getattr(type(body).model_validate({**body.model_dump(), field: kept}), field))
        except ValidationError:
            pass


def _keep_decision(plan: DayPlan, stored: dict) -> None:
    """A day's decision is the server's: rules make it, judge it again and replace it (a reset and a template change have
    routes of their own), so whatever a page sends, the stored one is kept. A page that holds another decision than the
    stored one was loaded before it changed: whether the day is occupied, sent as the page's own decision left it (what that
    decision's `set` put there, else automatic), was not touched by the person and keeps the stored value; changed, it is
    theirs. The old decision's note line goes, the stored decision's stays."""
    raw = stored.get("decision")
    kept = TemplateDecision(**raw) if raw else None
    sent, plan.decision = plan.decision, kept
    if (sent and (sent.rule_id, sent.template_id, sent.at)) == (kept and (kept.rule_id, kept.template_id, kept.at)):
        return  # the page holds the decision the server holds: everything it sends is the person's, as before
    left = sent.set if sent else {}
    if plan.occupied == left.get("occupied"):
        plan.occupied = stored.get("occupied")
    if left.get("note"):
        plan.notes = without_line(plan.notes, left["note"])
    note = kept.set.get("note") if kept else None
    if note and without_line(stored.get("notes") or "", note) != (stored.get("notes") or "") and without_line(plan.notes, note) == plan.notes:
        plan.notes = (plan.notes + "\n" if plan.notes else "") + note


def _check_default(engine: Engine, chosen: str | None, stored: str | None) -> None:
    """The default a template, a day or the storyline names is one of this storyline's shared chapters. One that is gone may
    stay (it is stored as it was), as `_check_uses` lets a stored place."""
    if chosen and chosen not in engine.store.chapter_defs() and chosen != stored:
        raise HTTPException(400, f"unknown chapter: {chosen}")


def _keep_hand_choice(chapter: ChapterDef, stored: dict | None) -> None:
    """A Chapters page loaded before chapters chose what a change by hand does sends no `on_hand_change` or
    `hold_minutes`, and one from before 0.28.0 no `leave_on` (today's page always sends all three). Each one not sent keeps
    what the stored chapter has, so an old page left open cannot put the chapter back on "hold" for 60 minutes. A new chapter
    gets the defaults."""
    if not isinstance(stored, dict):
        return
    for field in ("on_hand_change", "hold_minutes", "leave_on"):
        if field in chapter.model_fields_set or field not in stored:
            continue
        try:  # checked as the model checks it
            setattr(chapter, field, getattr(ChapterDef.model_validate({**chapter.model_dump(), field: stored[field]}), field))
        except ValidationError:
            pass  # a stored value that no longer reads: the default stands


class ApplyBody(BaseModel):
    chapter_id: str | None = None
    variant_key: str | None = None
    fade_minutes: float | None = None
    music: str | None = None


class SwitchBody(BaseModel):
    """How Cadence is then to be: on, off (until it is switched on) or off_today (for the rest of today). Any value is let through, and
    none: `Switch.use` judges it, for the route as for the command, and answers in the same words."""

    mode: Any = None


class SeedBody(BaseModel):
    name: str
    replace: bool = False


class OccupiedBody(BaseModel):
    occupied: bool | None = None  # True = force on, None = automatic


class TemplateBody(BaseModel):
    """The fields of the `template` command. `template_id` must be sent: null, empty or "default" hands the day back to
    its rules, so a body that leaves it out is refused rather than taken as that."""

    template_id: str | None
    when: str | None = None
    fade_minutes: float | None = None
    music: str | None = None
    replace_own: bool = False


class ByHandBody(BaseModel):
    """A named condition switched by hand for a date: `value` true (on), false (off) or null (back to its own rules), and
    nothing else ("true", "on" or 1 are refused). Both must be sent: a body without `value` is refused rather than taken as
    null. `value` is checked by the route (`_by_hand_value`), so that the refusal says what was wrong in plain words."""

    date: str
    value: Any = None


def _by_hand_value(body: ByHandBody) -> bool | None:
    """The switch `body` asks for: true, false or null, strictly; 422 when `value` is missing or anything else."""
    if "value" not in body.model_fields_set:
        raise HTTPException(422, "value is missing")
    if body.value is not None and not isinstance(body.value, bool):
        raise HTTPException(422, f"value must be true, false or null, not {body.value!r}")
    return body.value


class NewStorylineBody(BaseModel):
    name: str
    color: str | None = None


class StorylineBody(BaseModel):
    """What to change of a storyline: a field that is null or not sent is left as it is. A colour of "" takes it away."""

    name: str | None = None
    color: str | None = None
    dry_run: bool | None = None


class CopyBody(BaseModel):
    source: str
    targets: list[str]


class AwayPeriodBody(BaseModel):
    start: str
    end: str
    note: str = ""


class RulePreviewBody(BaseModel):
    rule: TemplateRule
    start: str
    end: str


class TryEventBody(BaseModel):
    title: str
    location: str = ""
    description: str = ""
    calendar: str | None = None  # none: on every calendar set up
    all_day: bool = True
    date: str | None = None  # YYYY-MM-DD; none means today


class TemplatePreviewBody(BaseModel):
    template: Template
    day: str | None = None  # YYYY-MM-DD; none means today


def _day(s: str) -> date:
    try:
        return date.fromisoformat(s)
    except ValueError as exc:
        raise HTTPException(400, "expected YYYY-MM-DD") from exc


def _check_resend(minutes: float | None) -> None:
    """How long away makes the look be sent again: at least a minute, or none for never."""
    if minutes is not None and not (math.isfinite(minutes) and minutes >= 1):
        raise HTTPException(422, "Send the look again after an outage: 1 minute or more, or empty for never")


@contextlib.contextmanager
def _refusals() -> Iterator[None]:
    """What the site refuses about a storyline, as an answer: one it does not know is a 404, and anything else a 400 with the
    site's own words. A stored document that does not read is no refusal: it stays the fault it is (a 500)."""
    try:
        yield
    except UnknownStoryline as exc:
        raise HTTPException(404, f"unknown storyline '{exc.args[0]}'") from exc
    except ValidationError:  # (a ValueError too)
        raise
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class ConflictRoute(APIRoute):
    """A save that meets an id held by another storyline answers 409, whichever handler made it."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def guarded(request: Request):
            try:
                return await handler(request)
            except StorylineConflict as exc:
                raise HTTPException(409, f"'{exc.id}' already exists in storyline '{exc.owner_name}'") from exc

        return guarded


def picker(host: Engine | Site) -> Callable[..., Engine]:
    """A dependency giving the engine for the optional `storyline` query parameter (none means main)."""

    def pick(storyline: str = MAIN) -> Engine:
        if isinstance(host, Site):
            try:
                return host.engine(storyline)
            except UnknownStoryline:
                pass
        elif storyline == host.storyline:
            return host
        raise HTTPException(404, f"unknown storyline '{storyline}'")

    return pick


def build_router(host: Engine | Site) -> APIRouter:
    r = APIRouter(prefix="/api", tags=["api"], route_class=ConflictRoute)
    pick = picker(host)

    def whole_site() -> Site:
        """The site, for the routes that manage its storylines."""
        if not isinstance(host, Site):
            raise HTTPException(400, "This server runs one storyline")
        return host

    def storyline_row(s: Storyline) -> dict:
        """A storyline as the app lists it. The first has no dry run of its own: its switch is the site's setting."""
        first = host.main if isinstance(host, Site) else host
        dry_run = first.settings().dry_run if s.id == MAIN else s.dry_run
        return {"id": s.id, "name": s.name, "color": s.color, "order": s.order, "dry_run": dry_run}

    @r.get("/health")
    async def health(engine: Engine = Depends(pick)) -> dict:
        return {"ok": True, "ha_connected": engine.ha.connected.is_set(), "dry_run": engine.is_dry_run()}

    @r.get("/me")
    async def me(request: Request, engine: Engine = Depends(pick)) -> dict:
        u = request.state.user
        return {"id": u.id, "name": u.name, "via": u.via, "email": u.email}

    @r.get("/storylines")
    async def list_storylines(engine: Engine = Depends(pick)) -> list[dict]:
        """The storylines that run, in their order, then any that could not be started: such a one says why in `problem`, a
        key no other has, and can only be removed."""
        if not isinstance(host, Site):
            return [storyline_row(Storyline(id=host.storyline, name=host.storyline_name()))]
        left_out = [{**storyline_row(s), "problem": why} for s, why in host.left_out()]
        return [storyline_row(s) for s in host.storylines()] + left_out

    @r.post("/storylines")
    async def add_storyline(body: NewStorylineBody, engine: Engine = Depends(pick)) -> dict:
        """A new storyline, running from now on, with nothing in it yet and in a dry run of its own."""
        with _refusals():
            return storyline_row(await whole_site().add(body.name, body.color))

    @r.put("/storylines/{storyline_id}")
    async def change_storyline(storyline_id: str, body: StorylineBody, engine: Engine = Depends(pick)) -> dict:
        """Change a storyline's name, colour or dry run. Of the first only the name can be: it is the site's."""
        with _refusals():
            return storyline_row(await whole_site().change(storyline_id, name=body.name, color=body.color, dry_run=body.dry_run))

    @r.get("/storylines/{storyline_id}/contents")
    async def storyline_contents(storyline_id: str, engine: Engine = Depends(pick)) -> dict[str, int]:
        """How much of each kind a storyline holds: what goes when it is removed."""
        with _refusals():
            return whole_site().contents(storyline_id)

    @r.delete("/storylines/{storyline_id}")
    async def remove_storyline(storyline_id: str, engine: Engine = Depends(pick)) -> dict:
        """Remove a storyline with everything it holds. Its lights stay as they are."""
        with _refusals():
            await whole_site().remove(storyline_id)
        return {"deleted": True}

    @r.get("/status")
    async def status(engine: Engine = Depends(pick)) -> dict:
        found = await engine.first_status()
        return found.model_dump() if found else {}

    @r.get("/sky/reading")
    async def sky_reading(engine: Engine = Depends(pick)) -> dict:
        """The light now, for the start editor ("Outside now: 1,240 lx"): whether a light sensor is set, the sky's word for it
        (live, waiting, offline, none, unknown), the smoothed reading, and whether a start by light would trust it (steady and
        fresh). Read-only, and it never ticks: before the first tick it knows only whether a sensor is set."""
        configured = bool(engine.settings().sky.lux_entity)
        reading = engine.daylight.reading
        if reading is None:
            return {"configured": configured, "sensor": "unknown" if configured else "none", "smoothed": None, "steady": False, "fresh": False}
        return {"configured": configured, "sensor": reading.sensor, "smoothed": reading.smoothed, "steady": reading.steady, "fresh": reading.fresh}

    # ---------------------------------------------------------------- settings
    @r.get("/settings")
    async def get_settings(engine: Engine = Depends(pick)) -> Settings:
        return engine.settings()

    @r.put("/settings")
    async def put_settings(s: Settings, engine: Engine = Depends(pick)) -> Settings:
        stored = engine.settings()
        if "levels" not in s.sky.model_fields_set:
            # A page from before light levels (0.11, still open in a browser) sends the old thresholds and no levels:
            # what it does not know of the sky is kept as stored, rather than reset to the defaults.
            try:
                s.sky = SkyConfig(**{**stored.sky.model_dump(), **s.sky.model_dump(include=s.sky.model_fields_set)})
            except ValidationError as exc:
                raise HTTPException(422, str(exc)) from exc
        dropped = {lv.key for lv in stored.sky.levels} - {lv.key for lv in s.sky.levels}
        if dropped:
            # A chapter's look names its light level by key; a removed key would leave it never matching.
            used = _chapters_using_levels(engine.store.base, dropped)
            if used:
                raise HTTPException(409, f"light level is used by chapter(s): {', '.join(used)}")
        # Named conditions: the site's list is kept when a page from before them does not send it, checked when it does, and a
        # reference to one must name one that exists (unless the same one is stored there already).
        if "named_conditions" not in s.model_fields_set:
            s.named_conditions = list(stored.named_conditions)
        else:
            _keep_condition_words(s.named_conditions, stored.named_conditions)
            _check_named_list(s.named_conditions, stored.named_conditions)
        if "resend_after_minutes" not in s.model_fields_set:  # a page from before it: the stored choice stands
            s.resend_after_minutes = stored.resend_after_minutes
        else:
            _check_resend(s.resend_after_minutes)
        if "resend_left_alone" not in s.model_fields_set:  # likewise
            s.resend_left_alone = stored.resend_left_alone
        if "default_chapter" not in s.model_fields_set:  # likewise
            s.default_chapter = stored.default_chapter
        else:
            s.default_chapter = s.default_chapter or None  # (an empty choice is none)
            _check_default(engine, s.default_chapter, stored.default_chapter)
        rules = [r.model_dump() for r in s.rules]
        was = [(("rule", r.id), cid) for r in stored.rules for cid in _named_refs([c.model_dump() for c in r.conditions])]
        now = [(("rule", r.id), f'rule "{r.name or r.id}"', cid) for r in s.rules for cid in _named_refs([c.model_dump() for c in r.conditions])]
        _check_named_refs({n.id for n in s.named_conditions}, now, was)
        removed = [n for n in stored.named_conditions if n.id not in {m.id for m in s.named_conditions}]
        _check_named_removal(engine.store.base, removed, engine.storyline, rules)
        _check_calendars_read(stored, s)
        engine.save_settings(s)
        return s

    # ---------------------------------------------------------------- scenes
    @r.get("/scenes")
    async def list_scenes(engine: Engine = Depends(pick)) -> list[CadenceScene]:
        return [CadenceScene(**d) for d in engine.store.list(KIND_SCENE)]

    @r.put("/scenes/{scene_id}")
    async def put_scene(scene_id: str, scene: CadenceScene, engine: Engine = Depends(pick)) -> CadenceScene:
        if scene.id != scene_id:
            raise HTTPException(400, "id mismatch")
        unknown = [i for i in scene.lamp_scene_ids if not engine.store.get(KIND_LAMP_SCENE, i)]
        if unknown:
            raise HTTPException(400, f"unknown lamp scene(s): {', '.join(unknown)}")
        engine.store.put(KIND_SCENE, scene_id, scene.model_dump())
        engine.wake()
        return scene

    @r.delete("/scenes/{scene_id}")
    async def delete_scene(scene_id: str, engine: Engine = Depends(pick)) -> dict:
        chapters = [
            c.get("name") or c.get("id") for c in engine.store.list(KIND_CHAPTER) if any(scene_id in (v.get("scene_ids") or []) for v in _looks(c))
        ]
        if chapters:
            raise HTTPException(409, f"scene is used by chapter(s): {', '.join(chapters)}")
        used = [
            t["name"]
            for t in engine.store.list(KIND_TEMPLATE)
            if any(scene_id in v.get("scene_ids", []) for c in t.get("chapters", []) for v in c.get("variants", []))
        ]
        used += [
            t["name"]
            for t in engine.store.list(KIND_TEMPLATE)
            if (t.get("presence") or {}).get("off_scene_id") == scene_id and t["name"] not in used
        ]
        if used:
            raise HTTPException(409, f"scene is used by template(s): {', '.join(used)}")
        return {"deleted": engine.store.delete(KIND_SCENE, scene_id)}

    @r.post("/scenes/{scene_id}/test")
    async def test_scene(scene_id: str, engine: Engine = Depends(pick)) -> dict:
        raw = engine.store.get(KIND_SCENE, scene_id)
        if not raw:
            raise HTTPException(404, "unknown scene")
        await engine.by_request.try_scene(CadenceScene(**raw))
        return {"ok": True, "dry_run": engine.is_dry_run()}

    # ---------------------------------------------------------------- templates
    @r.get("/templates")
    async def list_templates(engine: Engine = Depends(pick)) -> list[Template]:
        return [Template(**d) for d in engine.store.list(KIND_TEMPLATE)]

    @r.put("/templates/{template_id}")
    async def put_template(template_id: str, t: Template, engine: Engine = Depends(pick)) -> Template:
        if t.id != template_id:
            raise HTTPException(400, "id mismatch")
        ids = [c.id for c in t.chapters]
        if len(ids) != len(set(ids)):
            raise HTTPException(400, "duplicate chapter ids")
        if t.presence and t.presence.enabled and not engine.store.get(KIND_SCENE, t.presence.off_scene_id or ""):
            raise HTTPException(400, "run only when occupied: off scene not found")
        stored = engine.store.get(KIND_TEMPLATE, template_id) or {}
        _keep_unsent(t.chapters, stored.get("chapters"))
        _keep_places(t.chapters, stored.get("chapters"))
        _keep_start_keys(t.chapters, stored.get("chapters"))
        _keep_chapters_conditions(t.chapters, stored.get("chapters"))
        _keep_default(t, stored)
        _check_default(engine, t.default_chapter, stored.get("default_chapter"))
        _check_uses(engine, t.chapters, _listed(stored.get("chapters")))
        _check_chapters_named({n.id for n in engine.settings().named_conditions}, _inline(t.chapters), stored.get("chapters"))
        places, had = _entries(engine, t.chapters)[0], _listed(stored.get("chapters"))
        _check_marks(places, had)
        _check_light(places, had)
        presence_was_on = bool((stored.get("presence") or {}).get("enabled"))
        _check_quiet(places, had, "template", presence_on=bool(t.presence and t.presence.enabled), presence_was_on=presence_was_on)
        doc = t.model_dump()
        _share(engine, doc, t.name or template_id)
        engine.store.put(KIND_TEMPLATE, template_id, doc)
        engine.days_ahead.stale()
        engine.wake()
        return Template(**engine.store.get(KIND_TEMPLATE, template_id))

    @r.post("/templates/preview")
    async def preview_template(body: TemplatePreviewBody, engine: Engine = Depends(pick)) -> dict:
        """A template, saved or not, laid out on a day (today if none is given): for the template editor's drawing."""
        return day_views.preview_template(engine, body.template, _day(body.day) if body.day else engine.now().date())

    @r.delete("/templates/{template_id}")
    async def delete_template(template_id: str, engine: Engine = Depends(pick)) -> dict:
        s = engine.settings()
        if s.default_template_id == template_id:
            raise HTTPException(409, "cannot delete the default template")
        used = [rule.name for rule in s.rules if rule.template_id == template_id]
        if used:
            raise HTTPException(409, "template is used by rule(s): " + ", ".join(used))
        if s.away.template_id == template_id:
            raise HTTPException(409, "template is used by Away mode (Settings → Away mode)")
        deleted = engine.store.delete(KIND_TEMPLATE, template_id)
        if deleted:
            engine.template_runs.forget(template_id)
            engine.days_ahead.stale()
        return {"deleted": deleted}

    # ---------------------------------------------------------------- shared chapters
    @r.get("/chapters")
    async def list_chapters(engine: Engine = Depends(pick)) -> list[ChapterDef]:
        return [ChapterDef(**d) for d in engine.store.chapter_defs().values()]

    @r.put("/chapters/{chapter_id}")
    async def put_chapter(chapter_id: str, chapter: ChapterDef, engine: Engine = Depends(pick)) -> ChapterDef:
        if chapter.id != chapter_id:
            raise HTTPException(400, "id mismatch")
        if not chapter.name.strip():
            raise HTTPException(400, "a chapter needs a name")
        stored = engine.store.get(KIND_CHAPTER, chapter_id)
        _keep_hand_choice(chapter, stored)
        _keep_look_conditions(chapter.variants, (stored or {}).get("variants"))
        _check_chapters_named({n.id for n in engine.settings().named_conditions}, [chapter.model_dump()], [stored] if stored else [])
        engine.store.put(KIND_CHAPTER, chapter_id, chapter.model_dump())
        engine.days_ahead.stale()
        engine.wake()
        return chapter

    @r.delete("/chapters/{chapter_id}")
    async def delete_chapter(chapter_id: str, engine: Engine = Depends(pick)) -> dict:
        """Refused while a template, or a day from yesterday on, uses the chapter, or it is the storyline's default. Older
        days keep their place, and read as a missing chapter."""
        since = (engine.now().date() - timedelta(days=1)).isoformat()
        templates, days = users(engine.store, chapter_id, since, defaults=False)
        default_templates, default_days = default_users(engine.store, chapter_id, since)
        why = []
        if templates:
            why.append(f"chapter is used by template(s): {', '.join(templates)}")
        if days:
            why.append(f"chapter is used on: {', '.join(days)}")
        if default_templates:
            why.append(f"chapter is the default of template(s): {', '.join(default_templates)}")
        if default_days:
            why.append(f"chapter is the default on: {', '.join(default_days)}")
        if engine.settings().default_chapter == chapter_id:
            why.append("chapter is the storyline's default")
        if why:
            raise HTTPException(409, "; ".join(why))
        return {"deleted": engine.store.delete(KIND_CHAPTER, chapter_id)}

    @r.get("/template-runs")
    async def template_runs(engine: Engine = Depends(pick)) -> dict[str, list[TemplateRun]]:
        return engine.template_runs.by_template

    @r.get("/template-outlook")
    async def template_outlook(engine: Engine = Depends(pick)) -> dict[str, dict]:
        """For each template: what changing today to it would mean (whether it runs only when occupied)."""
        return engine.template_outlook(engine.settings())

    # ---------------------------------------------------------------- away mode
    @r.get("/away")
    async def get_away(engine: Engine = Depends(pick)) -> dict:
        """Whether Away is set up, its queue of periods and where the running one stands."""
        return away_periods.away_view(engine)

    async def away_command(engine: Engine, refused: int | None = None, **data: object) -> dict:
        """Send an away command the way a card does, so the answer already shows what it changed."""
        ok = await commands.handle(engine, {"command": "away", **data})
        message = (engine.last_command or {}).get("message") or ""
        if not ok and refused:
            raise HTTPException(refused, message)
        return {"ok": ok, "message": message, **away_periods.away_view(engine)}

    @r.post("/away/periods")
    async def add_away_period(body: AwayPeriodBody, engine: Engine = Depends(pick)) -> dict:
        return await away_command(engine, 400, action="add", start=body.start, end=body.end, note=body.note)

    @r.delete("/away/periods/{period_id}")
    async def remove_away_period(period_id: str, engine: Engine = Depends(pick)) -> dict:
        return await away_command(engine, 404, action="remove", period_id=period_id)

    @r.post("/away/end")
    async def end_away(engine: Engine = Depends(pick)) -> dict:
        return await away_command(engine, action="end")

    @r.post("/away/now")
    async def away_now(engine: Engine = Depends(pick)) -> dict:
        return await away_command(engine, action="now")

    # ---------------------------------------------------------------- named conditions switched by hand
    @r.get("/conditions/by-hand")
    async def get_switched_by_hand(
        first: str | None = Query(None, alias="from"), days: int = Query(1), engine: Engine = Depends(pick)
    ) -> dict[str, dict[str, bool]]:
        """What is switched by hand from `from` (today when not given) for `days` days (at most 62), by date. The site's:
        the same whichever storyline is named."""
        start = _day(first) if first is not None else engine.now().date()
        if days < 1:
            raise HTTPException(400, "days must be 1 or more")
        return conditions.switched_by_hand(engine, start, start + timedelta(days=min(days, 62) - 1))

    @r.put("/conditions/{condition_id}/by-hand")
    async def switch_by_hand(condition_id: str, body: ByHandBody, engine: Engine = Depends(pick)) -> dict:
        """Switch a named condition on or off by hand for a date, for the whole site, or put it back to its own rules
        (`conditions.switch_condition`). Answers the day's switches after the change."""
        if condition_id not in {n.id for n in engine.settings().named_conditions}:
            raise HTTPException(404, f"unknown condition: {condition_id}")
        value = _by_hand_value(body)
        d = _day(body.date)
        ok, message = conditions.switch_condition(engine, condition_id, d, value)
        if not ok:
            raise HTTPException(400, message)
        return {"date": d.isoformat(), "by_hand": conditions.switched_by_hand(engine, d, d).get(d.isoformat(), {})}

    # ---------------------------------------------------------------- template rules
    @r.post("/rules/preview")
    async def preview_rule(body: RulePreviewBody, engine: Engine = Depends(pick)) -> dict:
        """Which days in a range the rule would take, judged on calendar and date conditions alone."""
        s, e = _day(body.start), _day(body.end)
        if e < s:
            raise HTTPException(400, "end before start")
        if (e - s) > timedelta(days=366):
            raise HTTPException(400, "range too large (max 366 days)")
        # `live`: the rule reads a sensor, directly or through a named condition, so its days are told on the day itself.
        return {"matches": await rule_checks.preview_rule(engine, body.rule, s, e), "live": rule_checks.rule_reads_sensor(engine, body.rule)}

    @r.post("/rules/try-event")
    async def try_event(body: TryEventBody, engine: Engine = Depends(pick)) -> dict:
        """What the rules as saved make of an event, on a day with that event alone (`rule_checks.try_event`). Writes nothing."""
        if body.calendar is not None and body.calendar not in engine.settings().calendars:
            raise HTTPException(400, f"unknown calendar: {body.calendar}")
        d = _day(body.date) if body.date is not None else engine.now().date()
        return rule_checks.try_event(
            engine, body.title, d, location=body.location, description=body.description, calendar=body.calendar, all_day=body.all_day
        )

    @r.get("/rules/coming")
    async def coming_matches(engine: Engine = Depends(pick)) -> dict:
        """The coming events each rule matched, and the calendar picks (`rule_checks.coming_matches`). Asks the calendars nothing."""
        return rule_checks.coming_matches(engine)

    # ---------------------------------------------------------------- day plans
    @r.get("/plans/{day}")
    async def get_plan(day: str, engine: Engine = Depends(pick)) -> DayPlan | None:
        raw = engine.store.get(KIND_PLAN, day)
        return DayPlan(**raw) if raw else None

    @r.put("/plans/{day}")
    async def put_plan(day: str, plan: DayPlan, engine: Engine = Depends(pick)) -> DayPlan:
        if plan.date != day:
            raise HTTPException(400, "date mismatch")
        stored = engine.store.get(KIND_PLAN, day) or {}
        _keep_unsent(plan.chapters, stored.get("chapters"))
        _keep_places(plan.chapters, stored.get("chapters"))
        _keep_places(plan.extra_chapters, stored.get("extra_chapters"))
        _keep_start_keys(plan.chapters, stored.get("chapters"))
        _keep_start_keys(plan.extra_chapters, stored.get("extra_chapters"))
        _keep_start_keys(plan.chapter_overrides, stored.get("chapter_overrides"))
        _keep_chapters_conditions(plan.chapters, stored.get("chapters"))
        _keep_chapters_conditions(plan.extra_chapters, stored.get("extra_chapters"))
        _keep_default(plan, stored)
        _keep_decision(plan, stored)
        _check_default(engine, plan.default_chapter, stored.get("default_chapter"))
        had, had_overrides = _listed(stored.get("chapters")) + _listed(stored.get("extra_chapters")), _listed(stored.get("chapter_overrides"))
        _check_uses(engine, (plan.chapters or []) + plan.extra_chapters, had)
        known = {n.id for n in engine.settings().named_conditions}
        _check_chapters_named(known, _inline(plan.chapters), stored.get("chapters"))
        _check_chapters_named(known, _inline(plan.extra_chapters), stored.get("extra_chapters"))
        places, overrides = _entries(engine, (plan.chapters or []) + plan.extra_chapters, plan.chapter_overrides, plan.template_id)
        doc = plan.model_dump()
        presence_on, presence_was_on = _runs_only_when_occupied(doc), _runs_only_when_occupied(stored)
        for entries, kept in ((places, had), (overrides, had_overrides)):
            _check_marks(entries, kept)
            _check_light(entries, kept)
            _check_quiet(entries, kept, "day", presence_on=presence_on, presence_was_on=presence_was_on)
        if day >= (engine.now().date() - timedelta(days=SHARE_DAYS_BACK)).isoformat():
            _share(engine, doc, day)  # an older day keeps the copy it has, as the upgrade left it
        engine.store.put(KIND_PLAN, day, doc)
        engine.days_ahead.stale()
        engine.wake()
        return DayPlan(**engine.store.get(KIND_PLAN, day))

    @r.delete("/plans/{day}")
    async def delete_plan(day: str, engine: Engine = Depends(pick)) -> dict:
        ok = engine.store.delete(KIND_PLAN, day)
        engine.days_ahead.stale()
        engine.wake()
        return {"deleted": ok}

    @r.post("/plans/{day}/detach")
    async def detach_plan(day: str, engine: Engine = Depends(pick)) -> DayPlan:
        """Snapshot the chapters this day follows into the day itself so they can be refined."""
        return planner.detach_day(engine, _day(day))

    @r.post("/plans/{day}/reset")
    async def reset_plan(day: str, engine: Engine = Depends(pick)) -> DayPlan | None:
        return planner.reset_day(engine, _day(day))

    @r.post("/plans/{day}/occupied")
    async def set_occupied(day: str, body: OccupiedBody, engine: Engine = Depends(pick)) -> DayPlan | None:
        return planner.set_occupied(engine, _day(day), body.occupied)

    @r.post("/plans/{day}/template")
    async def set_day_template(day: str, body: TemplateBody, engine: Engine = Depends(pick)) -> dict:
        """The phone card's `template` command, for the app: the same code, so the two cannot drift apart.
        It does not go through `commands.handle`, which would overwrite the cards' last_command."""
        d = _day(day)
        data = {**body.model_dump(), "date": d.isoformat()}
        ok, message = await engine.template_change.ask(data, source="the app")
        if not ok:
            raise HTTPException(400, message)
        plan = engine.plan(d)
        return {"ok": True, "message": message, "plan": plan.model_dump() if plan else None}

    @r.post("/plans/copy")
    async def copy_plan(body: CopyBody, engine: Engine = Depends(pick)) -> list[DayPlan]:
        targets = [_day(t) for t in body.targets]
        if len(targets) > 62:
            raise HTTPException(400, "too many targets (max 62)")
        return planner.copy_day(engine, _day(body.source), targets)

    @r.get("/days")
    async def days(start: str = Query(...), end: str = Query(...), engine: Engine = Depends(pick)) -> list[dict]:
        try:
            s, e = date.fromisoformat(start), date.fromisoformat(end)
        except ValueError as exc:
            raise HTTPException(400, "bad date") from exc
        if e < s:
            raise HTTPException(400, "end before start")
        if (e - s) > timedelta(days=62):
            raise HTTPException(400, "range too large (max 62 days)")
        return [d.model_dump() for d in await day_views.day_views(engine, s, e)]

    # ---------------------------------------------------------------- log
    @r.get("/log")
    async def get_log(limit: int = 200, before: int | None = None, only: bool = False, engine: Engine = Depends(pick)) -> list[dict]:
        """The whole site's log, whichever storyline is named; with `only`, that storyline's lines and no others. The first's
        are those that name no storyline, the site's own among them."""
        named = None if engine.storyline == MAIN else engine.storyline
        return engine.store.recent_log(min(limit, 1000), before, only=only, storyline=named)

    # ---------------------------------------------------------------- HA lookups
    @r.get("/ha/entities")
    async def entities(domain: str | None = None, search: str = "", engine: Engine = Depends(pick)) -> list[dict]:
        items = engine.ha.entities(domain)
        q = search.lower().strip()
        if q:
            items = [e for e in items if q in e["entity_id"].lower() or q in e["name"].lower()]
        slim = []
        for e in items[:800]:
            a = e["attributes"]
            slim.append(
                {
                    "entity_id": e["entity_id"],
                    "name": e["name"],
                    "state": e["state"],
                    "device_class": a.get("device_class"),
                    "unit": a.get("unit_of_measurement"),
                    "keypad": a.get("keypad"),
                    "scene": a.get("scene"),
                    "source_list": a.get("source_list"),
                }
            )
        return slim

    @r.get("/ha/state/{entity_id}")
    async def entity_state(entity_id: str, engine: Engine = Depends(pick)) -> dict:
        st = engine.ha.states.get(entity_id)
        if not st:
            raise HTTPException(404, "unknown entity")
        return st

    # ---------------------------------------------------------------- spotify
    @r.get("/spotify/search")
    async def spotify_search(q: str = Query(..., min_length=1), type: str = "playlist", limit: int = 12, engine: Engine = Depends(pick)) -> dict:
        try:
            items = await media.spotify_search(engine.ha, engine.settings(), q.strip(), type, limit)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 — HA / Spotify error
            raise HTTPException(502, f"Spotify search failed: {exc}") from exc
        return {"entity": media.spotify_entity(engine.ha, engine.settings()), "items": items}

    @r.get("/spotify/devices")
    async def spotify_devices(engine: Engine = Depends(pick)) -> dict:
        eid = media.spotify_entity(engine.ha, engine.settings())
        st = engine.ha.states.get(eid) if eid else None
        devices = list(((st or {}).get("attributes") or {}).get("source_list") or [])
        return {"entity": eid, "devices": devices}

    # ---------------------------------------------------------------- engine controls
    @r.post("/engine/apply")
    async def apply(body: ApplyBody, engine: Engine = Depends(pick)) -> dict:
        ok, message = await commands.start_chapter(engine, body.model_dump())
        if not ok:
            raise HTTPException(400, message or "nothing to apply (no template or chapter)")
        return {"ok": True}

    @r.post("/engine/hold/release")
    async def release(engine: Engine = Depends(pick)) -> dict:
        engine.look_back.resume("released from the panel")
        return {"ok": True}

    @r.post("/engine/switch")
    async def switch(body: SwitchBody, engine: Engine = Depends(pick)) -> dict:
        """The cards' `switch` command, for the app: the same code and the same answer."""
        ok, message = await engine.switch.use(body.mode)
        if not ok:
            raise HTTPException(400, message)
        return {"ok": True, "message": message}

    @r.post("/engine/recompute")
    async def recompute(engine: Engine = Depends(pick)) -> dict:
        engine.wake()
        return {"ok": True}

    # ---------------------------------------------------------------- seeds
    @r.get("/seeds")
    async def seeds(engine: Engine = Depends(pick)) -> list[dict]:
        return available_seeds()

    @r.post("/seeds/import")
    async def seed_import(body: SeedBody, engine: Engine = Depends(pick)) -> dict:
        if engine.storyline != MAIN:
            raise HTTPException(400, "The starter set-up is for the first storyline")
        try:
            summary = load_seed(engine.store, body.name, replace=body.replace)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        for note in migrate_chapters(engine.store, engine.now().date()):  # the seed's chapters are written out in full
            engine.activity.log("info", "system", note)
        engine.save_settings(engine.settings())
        return summary

    return r
