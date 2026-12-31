"""When each template ran, and what picked it, for the Templates page."""

from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING, Any

from ...models import DayPlan, Template, TemplateRun
from ...store import KIND_RUNTIME
from ...storylines import StorylineStore
from ..applied import is_record_of
from ..day.decision import DayDecision
from ..ties import Asks, Tells
from ..today import Today
from .day_journal import DayJournal

if TYPE_CHECKING:
    from ..engine import Running

log = logging.getLogger(__name__)

RUNS_KEPT = 20  # runs remembered for each template, newest first


class TemplateRuns:
    def __init__(self, store: StorylineStore, ask: Asks, tell: Tells, decision: DayDecision, journal: DayJournal) -> None:
        self.store = store
        self.ask = ask
        self.tell = tell
        self.decision = decision
        self.journal = journal
        # Entries that do not read are dropped.
        self.by_template: dict[str, list[dict]] = self._load(store.get(KIND_RUNTIME, "template_runs"))
        self.failed: str | None = None  # why recording a run last failed, logged once

    @staticmethod
    def _load(raw: Any) -> dict[str, list[dict]]:
        """The stored runs, keeping only what reads as a list of runs: a broken entry is dropped, never raised."""
        out: dict[str, list[dict]] = {}
        if not isinstance(raw, dict):
            return out
        for tid, items in raw.items():
            if not isinstance(items, list):
                continue
            runs = []
            for item in items:
                try:
                    runs.append(TemplateRun(**item).model_dump())
                except Exception:  # noqa: BLE001 — a bad entry is skipped
                    continue
            out[str(tid)] = runs[:RUNS_KEPT]
        return out

    def save(self) -> None:
        self.store.put(KIND_RUNTIME, "template_runs", self.by_template)

    def add(self, template_id: str, run: TemplateRun) -> None:
        """Put `run` first among the template's runs, keep the newest few, and write the document."""
        self.by_template[template_id] = [run.model_dump(), *self.by_template.get(template_id, [])][:RUNS_KEPT]
        self.save()

    def forget(self, template_id: str) -> None:
        """Drop a template's runs, as when the template is deleted."""
        if self.by_template.pop(template_id, None) is not None:
            self.save()

    def note(self, t: Today, run: Running | None, tmpl: Template | None, plan: DayPlan | None, *, paused: bool, waits: bool = False) -> None:
        """Note that `tmpl` is running today, and what picked it: once per day and trigger. It runs when one of
        the template's own chapters is current while Cadence drives. `waits`: this tick's template change takes
        effect from the next chapter. It reads nothing from Home Assistant and never raises: the tick that calls
        it is driving real lights."""
        if not (self.journal.live and not paused and run is not None and not run.carried and tmpl is not None and tmpl.id):
            return
        try:
            if waits or ((self.ask.applied() or {}).get("deferred") and is_record_of(self.ask.applied(), t.day, run.chapter.id)):
                return  # a change "from the next chapter": the template is chosen, but its chapters have not come on
            if self.ask.away_look() is not None:
                via, why, rule_id = "away", "", None
            else:
                d = self.decision.decide(t.day, t.s, plan, details=False)
                via = {"default": "default", "rule": "rule", "custom": "chosen"}.get(d["kind"])
                if via is None:
                    return  # the day's own chapters, or nothing runs: no template to record
                why = d["reason"] if via == "rule" else ""
                rule_id = d.get("rule_id")
            seen, iso = self.by_template.get(tmpl.id), t.day.isoformat()
            if not (seen and seen[0]["date"] == iso and seen[0]["via"] == via):
                self.add(tmpl.id, TemplateRun(date=iso, at=t.now.isoformat(), via=via, why=why, rule_id=rule_id))
            self.failed = None
        except Exception as exc:  # noqa: BLE001 — the record must never stop the lights
            if str(exc) != self.failed:
                self.failed = str(exc)
                log.warning("could not record the template run", exc_info=True)
                # The activity log is written to the same store, which may be what failed.
                with contextlib.suppress(Exception):
                    self.tell.log("warning", "runs", f"could not record the template run: {exc}")
