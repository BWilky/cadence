"""A day's chapters with their times."""

from __future__ import annotations

from datetime import date, datetime

from ...models import Chapter, DayPlan, ResolvedChapter, Settings, Template
from ..place import Place
from ..schedule import resolve_day
from ..sensors import Sensors
from ..ties import Asks
from ..timetable.remembered import Remembered
from .choices import Choices
from .decision import DayDecision


class DayRows:
    def __init__(
        self,
        ask: Asks,
        place: Place,
        sensors: Sensors,
        choices: Choices,
        decision: DayDecision,
        remembered: Remembered,
    ) -> None:
        self.ask = ask
        self.place = place
        self.sensors = sensors
        self.choices = choices
        self.decision = decision
        self.remembered = remembered

    def resolve(
        self, day: date, s: Settings, *, with_music: bool = False, live: bool = False, away: Template | None = None
    ) -> tuple[Template | None, DayPlan | None, list[ResolvedChapter]]:
        """The day's template, its plan and its chapters with their start times. `live` asks for what the
        building runs right now: on away lights that is the Away template on every day, and the day's own
        plan (its chapters, moved starts, forced variants) plays no part in the chapters. `away` asks for the
        Away template's chapters on `day` the same way, whatever the building runs now."""
        look = away or (self.ask.away_look() if live else None)
        t = look or self.decision.template_for(day, s)
        p = self.ask.plan(day)
        chapters = self.rows_of(day, t, p, s, on_away=look is not None)
        if with_music:
            # `chapters_for`: a day with its own chapters (detached) has music too
            self.choices.enrich_music(chapters, {c.id: c for c in self.chapters_for(day, s, live=live)}, day, s)
        return t, p, chapters

    def rows_of(self, day: date, t: Template | None, p: DayPlan | None, s: Settings, *, on_away: bool = False) -> list[ResolvedChapter]:
        """The rows of a day, worked out from its template and its plan as they were read, and from what is remembered of its starts
        and ends, a person's early starts among them. `on_away`: the template is the Away template's, and the plan plays no part."""
        chapters = self.laid_out(day, t, None if on_away else p, s)
        # Apply previously triggered conditional starts, starts by light, and waiting ends that came.
        for r in chapters:
            key = self.key(day, r.chapter_id, away=on_away)
            if r.pending_condition and key in self.remembered.triggered:
                r.start = self.remembered.triggered[key]
                r.pending_condition = False
            if (
                r.light_from
                and r.start
                and key in self.remembered.triggered
                and datetime.fromisoformat(self.remembered.triggered[key]) < datetime.fromisoformat(r.start)
            ):
                r.start = self.remembered.triggered[key]  # a start by light that came before its sun time (one at or after it: the sun's stands)
                r.by = "light"
            if r.end_pending and key in self.remembered.ended:
                r.end = self.remembered.ended[key]
                r.end_pending = False
        self._start_early(day, chapters, on_away)
        return chapters

    def _start_early(self, day: date, chapters: list[ResolvedChapter], on_away: bool) -> None:
        """The chapters a person started before their time (`remembered.early`): each starts then, whatever it waits for, and the
        chapters before it that had not started by then do not run that day. Its row keeps its own time as `nominal`."""
        for i, r in enumerate(chapters):
            early = self.remembered.early.get(self.key(day, r.chapter_id, away=on_away))
            if early is None:
                continue
            r.start, r.pending_condition, r.by = early, False, "hand"
            for jumped in chapters[:i]:
                if jumped.start is None or datetime.fromisoformat(jumped.start) > datetime.fromisoformat(early):
                    jumped.enabled = False

    def laid_out(self, day: date, t: Template | None, p: DayPlan | None, s: Settings) -> list[ResolvedChapter]:
        """The rows of a day by its template and its plan alone, nothing remembered: with their times, and their sensors by the names
        people are shown."""
        chapters = resolve_day(day, t, p, s, self.place.tz(), self.place.sun())
        for r in chapters:
            if r.start_entity:
                r.start_entity = self.sensors.label(r.start_entity, s)
            if r.hold:
                r.hold["label"] = self.sensors.label(r.hold.get("entity_id"), s)
        return chapters

    def key(self, day: date, chapter_id: str, *, away: bool | None = None) -> str:
        """Where a chapter's start or hold release is remembered. The Away template's chapters get keys of
        their own, so a chapter it shares an id with on the day's template does not start with it."""
        if away is None:
            away = self.ask.away_look() is not None
        return f"{day.isoformat()}|{'away:' if away else ''}{chapter_id}"

    def chapters_for(self, day: date, s: Settings, *, live: bool = False) -> list[Chapter]:
        """A detached day's own chapters, else template chapters plus any added to this date only.
        `live` asks for what the building runs right now: the Away template's, while it is on away lights."""
        look = self.ask.away_look() if live else None
        if look:
            return list(look.chapters)
        p = self.ask.plan(day)
        if p and p.chapters is not None:
            return list(p.chapters)
        t = self.decision.template_for(day, s)
        return list(t.chapters if t else []) + list(p.extra_chapters if p else [])
