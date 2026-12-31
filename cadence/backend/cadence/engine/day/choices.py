"""Which look and which music a chapter gets."""

from __future__ import annotations

from datetime import date

from ...ha.client import HAClient
from ...models import Chapter, MusicChoice, ResolvedChapter, RuleCondition, Settings, Variant, VariantCondition
from ..rules import eval_condition, named_conditions, with_named
from ..sensors import Sensors
from ..ties import Asks, Place
from .calendars import CalendarReader
from .conditions import DayConditions


class Choices:
    def __init__(self, ha: HAClient, ask: Asks, place: Place, sensors: Sensors, calendars: CalendarReader, conditions: DayConditions) -> None:
        self.ha = ha
        self.ask = ask
        self.place = place
        self.sensors = sensors
        self.calendars = calendars
        self.conditions = conditions
        self.reads_calendar = False  # a look or a music choice whose conditions read a calendar was judged by this storyline

    def look(self, chapter: Chapter, forced: str | None, ctx: dict, day: date | None = None, s: Settings | None = None) -> Variant | None:
        """The look `chapter` gets in `ctx`. `day` is the chapter's own day (a chapter carried past midnight, or one
        marked after it, is its night's), for a look's own conditions (`_holds`); `s` the settings the caller
        goes by, for the same: whoever may have a look with conditions gives both."""
        if not chapter.variants:
            return None
        if forced:
            for v in chapter.variants:
                if v.key == forced:
                    return v
        # The looks with conditions, top to bottom: the first that matches. Then the default, the look with no
        # condition (the last such, as the editor lists it), wherever it sits in the list. Then the first look.
        for v in chapter.variants:
            if not v.when.is_empty() and self._matches(v.when, ctx) and self._holds(v.when.conditions, day, s):
                return v
        for v in reversed(chapter.variants):
            if v.when.is_empty():
                return v
        return chapter.variants[0]

    @staticmethod
    def _matches(c: VariantCondition, ctx: dict) -> bool:
        if c.sky is not None and ctx.get("sky") not in c.sky:
            return False
        if c.light is not None:
            light = ctx.get("light")
            if light is None or (c.light == "light") != light:
                return False
        if c.motion is not None and bool(ctx.get("motion")) != c.motion:
            return False
        if c.asleep is not None and bool(ctx.get("asleep")) != c.asleep:
            return False
        if c.occupied is not None and bool(ctx.get("occupied")) != c.occupied:
            return False
        return True

    def _holds(self, conds: list[RuleCondition], day: date | None, s: Settings) -> bool:
        """Whether a look's own conditions (`VariantCondition.conditions`: named conditions above all) all hold. Judged as a
        music choice's are: for `day`, the chapter's own day, with the site's named conditions, what is switched by hand or
        by a calendar pick for that day, the calendars as read for that day (one not read is asked for again, as for a
        rule, and counts as it last said meanwhile), and sensors as they are now. One that cannot be told (a calendar with no
        read that counts, a condition since removed, no day, the building not placed yet) does not hold: the look is passed
        over. With none, True, and nothing is read."""
        if not conds:
            return True
        if day is None or not self.place.known():
            return False
        named, read = named_conditions(s), self.calendars.day_read(day, s)
        every = with_named(conds, named)
        if any(c.kind == "calendar" for c in every):
            self.reads_calendar = True
        events = self.calendars.events(read, s, every, known=True)
        switches = self.conditions.switches(day, s, named, read, known=True)
        return all(eval_condition(c, day, events, lambda ref: self.sensors.state(ref, s), self.ha.numeric, named, switches)[0] is True for c in conds)

    def music(self, ch: Chapter | None, day: date, s: Settings, *, live: bool) -> MusicChoice | None:
        """Which of a chapter's music choices `day` gets: the first whose conditions all hold, top to bottom.
        None is the chapter's own music. `live` reads sensors as they are now; without it (another date) a
        condition on a sensor cannot be judged, and a choice that needs one is passed over."""
        if not ch or not ch.music or not ch.music.choices:
            return None
        named, read = named_conditions(s), self.calendars.day_read(day, s)
        conds = with_named((c for choice in ch.music.choices for c in choice.when), named)
        if any(c.kind == "calendar" for c in conds):
            self.reads_calendar = True
        events = self.calendars.events(read, s, conds, known=True)  # a choice whose calendar has no read that counts is passed over
        switches = self.conditions.switches(day, s, named, read, known=True)
        sensor = (lambda ref: self.sensors.state(ref, s)) if live else None
        numeric = self.ha.numeric if live else None
        for choice in ch.music.choices:
            if all(eval_condition(c, day, events, sensor, numeric, named, switches)[0] is True for c in choice.when):
                return choice
        return None

    @staticmethod
    def music_rows(ch: Chapter | None, choice: MusicChoice | None) -> list[dict]:
        """A chapter's music actions in the order they run with `choice`, each with where it sits (`ref`)."""
        out: list[dict] = []
        for ref, m in ch.music.actions(choice) if ch and ch.music else []:
            d = m.model_dump(exclude_none=True)
            d["ref"] = ref  # as Executor.run_music_actions reports it
            out.append(d)
        return out

    @staticmethod
    def music_name(choice: MusicChoice | None) -> str | None:
        return (choice.name.strip() or "Other music") if choice else None

    def enrich_music(self, chapters: list[ResolvedChapter], by_id: dict[str, Chapter], day: date, s: Settings) -> None:
        """Attach each chapter's music as it would run on `day`, for the planner's music strip and the timeline
        on sensor.cadence_status. Sensors are read for today only."""
        live = day == self.ask.now().date()
        for r in chapters:
            ch = by_id.get(r.chapter_id)
            if ch:
                choice = self.music(ch, day, s, live=live)
                r.music = self.music_rows(ch, choice)
                r.music_name = self.music_name(choice)
