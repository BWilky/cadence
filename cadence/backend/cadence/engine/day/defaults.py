"""The default beneath a day: whose choice it is, read from the shared chapters, and named."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from datetime import date
from typing import Any, NamedTuple

from pydantic import ValidationError

from ...chapters import KIND_CHAPTER
from ...models import Chapter, ChapterDef, ChapterStart, DayPlan, Settings, Template
from ...store import Store
from ...storylines import StorylineStore
from ..ties import Asks, Tells
from ..today import Pick
from .decision import DayDecision

# The default: the shared chapter a template (or a day with chapters of its own) picks to run whenever the day's template
# runs and no chapter does. It runs under an id of its own that carries no date, so it never collides with a place that
# uses the same chapter (an upgrade gave places and their chapters the same ids), and does not change at midnight.
DEFAULT_PREFIX = "default:"


def is_default(chapter_id: Any) -> bool:
    """Whether a chapter id is a default's. Places have slugs for ids (letters, digits and underscores): never this."""
    return isinstance(chapter_id, str) and chapter_id.startswith(DEFAULT_PREFIX)


class DayCalled(NamedTuple):
    """What a day runs, as people are told it (`DayDefaults.day_called`)."""

    bare: str  # in an answer: Vacant
    quoted: str  # in a line that quotes a template: 'Vacant'
    midway: str  # the same with the sentence going on after it: a phrase that has a comma of its own closes with another


class DayDefaults:
    def __init__(self, store: Store | StorylineStore, ask: Asks, tell: Tells, decision: DayDecision) -> None:
        self.store = store
        self.ask = ask
        self.tell = tell
        self.decision = decision
        self.warned: set[str] = set()  # whose default could not be read (a template, a day, the storyline), said once per start

    def day_pick(self, day: date, s: Settings) -> Pick:
        """What picks `day`'s default as the building runs it now (`pick_from`), read from the store."""
        look = self.ask.away_look()
        return self.pick_from(look, self.ask.plan(day) if look is None else None, lambda: self.decision.template_for(day, s))

    @staticmethod
    def pick_from(look: Template | None, plan: DayPlan | None, template: Callable[[], Template | None]) -> Pick:
        """What picks a day's default: the Away template on away lights (`look`); the day itself, when it has chapters of its
        own; else the day's template, asked for only then."""
        if look is not None:
            return Pick(look)
        return Pick(plan if plan is not None and plan.detached else template())

    def pick_of_no_template(self) -> Pick:
        """What picks the default of a day that runs no template: nothing does, so it has the storyline's alone."""
        return self.pick_from(None, None, lambda: None)

    @staticmethod
    def picked(pick: Pick, s: Settings) -> str | None:
        """Which default a day has: the shared chapter's id, unread, that what picks it names, else the storyline's. The
        storyline's alone for a day that runs no template."""
        return (pick.own.default_chapter if pick.own is not None else None) or s.default_chapter or None

    def picks_default(self, pick: Pick, s: Settings) -> bool:
        """Whether a day with this pick has a default, its own or the storyline's. Reads no chapter."""
        return self.picked(pick, s) is not None

    def read_default(self, ref: str) -> ChapterDef | None:
        """The storyline's shared chapter `ref`, as a default reads it: None when it is gone or does not read. Says nothing."""
        raw = self.store.get(KIND_CHAPTER, ref)
        with contextlib.suppress(ValidationError, TypeError):
            return ChapterDef(**raw) if isinstance(raw, dict) else None
        return None

    def default_ahead(self, day: date, s: Settings) -> dict | None:
        """{id (`default:<chapter id>`), name} of the default `day` picks, as the building runs it now, for a status that
        looks ahead to it. Read quietly: that it cannot be read is said when that day's own tick finds it."""
        info = self.beneath_of(self.day_pick(day, s), s)
        return {"id": f"{DEFAULT_PREFIX}{info['id']}", "name": info["name"]} if info is not None else None

    def beneath_of(self, pick: Pick, s: Settings) -> dict | None:
        """{id, name, color} of the default of a day with this pick, read as the tick reads it, for the pages and tomorrow on the
        status: None when there is none, or its chapter is gone or does not read. Says nothing (the tick says, once, on the day
        it runs)."""
        ref = self.picked(pick, s)
        d = self.read_default(ref) if ref is not None else None
        return {"id": ref, "name": d.name, "color": d.color} if d is not None else None

    def default_for(self, pick: Pick, s: Settings) -> Chapter | None:
        """The default of a day with this pick, read from the storyline's shared chapters and made a chapter: id
        `default:<chapter id>`, an empty start, switched on, with its looks, fade, motion sensor and what a change by hand does,
        and no music. A pick whose chapter is gone or does not read is no default at all (never "every lamp off", nor the
        storyline's in place of a template's), and Activity says so once per start for whoever picked it."""
        ref = self.picked(pick, s)
        if ref is None:
            return None
        d = self.read_default(ref)
        if d is None:
            own = pick.own
            if own is None or not own.default_chapter:
                key, whose = "storyline", "The storyline's default chapter"
            elif isinstance(own, DayPlan):
                key, whose = f"plan:{own.date}", f"The default chapter of '{own.date}'"
            else:
                key, whose = f"template:{own.id}", f"The default chapter of '{own.name}'"
            if key not in self.warned:
                self.warned.add(key)
                self.tell.log("warning", "chapter", f"{whose} cannot be read: running without one")
            return None
        return Chapter(
            id=f"{DEFAULT_PREFIX}{ref}",
            ref=ref,
            name=d.name,
            note=d.note,
            color=d.color,
            enabled=True,
            start=ChapterStart(),
            fade_minutes=d.fade_minutes,
            variants=d.variants,
            motion_entity=d.motion_entity,
            motion_hold_minutes=d.motion_hold_minutes,
            reevaluate=d.reevaluate,
            music=None,
            pace=d.pace,
            on_hand_change=d.on_hand_change,
            hold_minutes=d.hold_minutes,
            leave_on=d.leave_on,
        )

    def day_called(self, name: str | None, s: Settings) -> DayCalled:
        """What Activity and the answers call what a day runs: the template's `name`, or for none (None) "nothing"; but "no
        template, with Night beneath", never in quotation marks, while the storyline has a default that can be read, since that
        one then runs."""
        beneath = self.beneath_of(self.pick_of_no_template(), s) if name is None else None
        if beneath is not None:
            said = f"no template, with {beneath['name']} beneath"
            return DayCalled(said, said, f"{said},")
        said = "nothing" if name is None else name
        return DayCalled(said, f"'{said}'", f"'{said}'")

    def name_in(self, templates: dict[str, Template], s: Settings, tid: str | None) -> str:
        """The template `tid` as the rules' lines quote it (`day_called`): by its id when it is gone."""
        t = templates.get(tid) if tid else None
        return self.day_called(t.name if t else tid or None, s).quoted
