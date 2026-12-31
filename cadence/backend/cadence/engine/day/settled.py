"""What day the building runs on this tick, once the rules, the switch and Away have had their say."""

from __future__ import annotations

from dataclasses import dataclass

from ...models import DayPlan, ResolvedChapter, Template
from ..today import Moment
from .template_change import Swap


@dataclass(frozen=True)
class Settled:
    moment: Moment
    tmpl: Template | None  # the template the building runs: the day's own, or the Away template
    plan: DayPlan | None
    chapters: list[ResolvedChapter]  # today's rows by it
    swap: Swap | None  # the template change this tick carries out
    taken: bool  # a rule has taken the day on this tick, where none had
    on_away: bool  # the building is on away lights
