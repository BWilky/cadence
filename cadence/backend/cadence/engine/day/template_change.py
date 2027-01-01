"""A person's change of the template a day runs on: read, put on the day, carried out by the tick, and answered in words."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, TypedDict

from ...models import DayPlan, Template
from ..sending.actions import Executor
from ..ties import Asks, Tells
from ..timetable.remembered import Remembered
from ..today import Moment
from .decision import DayDecision
from .defaults import DayDefaults
from .rules_today import RulesToday


def read_fade_minutes(data: dict) -> float | None:
    """A command's `fade_minutes`. None: none given (the Home Assistant script sends '' for a field left blank). A ValueError says
    in words why it cannot be read."""
    raw = data.get("fade_minutes")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    try:
        minutes = float(raw)
    except (TypeError, ValueError):
        minutes = -1
    if not math.isfinite(minutes) or minutes < 0:
        raise ValueError(f"fade_minutes must be a number of minutes, not {raw!r}")
    return minutes


@dataclass(frozen=True)
class Change:
    """A change of the template a day runs on, as it was asked for (`TemplateChange._read_change`)."""

    target: Template | None  # None: the choice is cleared, the day goes back to its rules
    day: date
    when: str  # "now" or "next_chapter"
    music: str  # what the change does with the music that plays (`ChapterMusic.start`)
    fade_minutes: float | None
    replace_own: bool  # also for a day with chapters of its own, which are dropped


class Swap(TypedDict, total=False):
    """A template change for the tick to carry out: a person's (`TemplateChange.ask`), the rules', or Away's. Whoever made it keeps the
    same dictionary, and reads in it what the tick made of it."""

    when: str  # "now" or "next_chapter"
    music: str  # what it does with the music that plays (`Change`)
    fade_seconds: float | None  # None: the chapter's own fade
    changed: bool  # whether the template is another than the one before
    away: bool  # Away's own: to the away lights, or back from them
    prefix: str  # what Activity says before the look's name, when it is not the usual word
    transition: bool  # False: the fade is not said in the status (it has a state of its own)
    # What came of it (`TemplateChange._what_it_did` puts it in words)
    outcome: str
    chapter: str  # applied: the chapter and the look
    variant: str | None
    next: dict  # from the next chapter: which one, and when
    runs_on: dict  # nothing of today's is to come: what runs on from yesterday
    arrival: bool  # it waits for the quiet time: whoever comes in first gets the new look
    by_hand: bool  # ... or for a hold that is someone's


class TemplateChange:
    def __init__(
        self,
        asks: Asks,
        tell: Tells,
        *,
        exec: Executor,
        lock: asyncio.Lock,
        decision: DayDecision,
        rules_today: RulesToday,
        defaults: DayDefaults,
        remembered: Remembered,
        save_plan: Callable[[DayPlan], None],
        say_template: Callable[[Template | None, str], None],
        off_words: Callable[[], str | None],
        tick: Callable[[], Awaitable[None]],
    ) -> None:
        self.asks = asks  # (`ask` is the change itself)
        self.tell = tell
        self.exec = exec
        self.lock = lock  # the site's: the change and the tick that carries it out are one
        self.decision = decision
        self.rules_today = rules_today
        self.defaults = defaults
        self.remembered = remembered
        self.save_plan = save_plan
        self.say_template = say_template  # in the day journal: (the template, how it comes in)
        self.off_words = off_words  # until when Cadence is switched off; None: it is on
        self.waiting: Swap | None = None  # what the next tick is to carry out, which it answers in; None once it has
        self.tick = tick

    async def ask(self, data: dict, who: str | None = None, source: str = "Home Assistant") -> tuple[bool, str]:
        """The `template` command: change the template a day runs on and, for today, apply the result.
        Writes DayPlan.template_id, the field the planner sets, so the day shows as "chosen for this day".
        The applying is the tick's: it alone knows which chapter is current (holds, carry-over, chapters
        waiting for a sensor, run only when occupied), so the swap can never disagree with it.
        The answer says what the switch did, which whoever asked cannot work out: `source` names them in the log."""
        detail: dict = {"command": "template", "data": data, "user_id": who}

        def refuse(message: str) -> tuple[bool, str]:
            self.tell.log("warning", "command", f"Template change refused: {message}", detail)
            return False, message

        async with self.lock:
            now = self.asks.now()
            today = now.date()
            change = self._read_change(data, self.asks.templates(), today)
            if isinstance(change, str):
                return refuse(change)
            day = change.day
            plan = self.asks.plan(day) or DayPlan(date=day.isoformat())
            if plan.chapters is not None and not change.replace_own:
                return refuse(f"{day.isoformat()} runs its own chapters; send replace_own to drop them")
            before = self.decision.template_for(day, self.asks.settings())
            after = self._put_on_day(change, plan, now)

            called = self.defaults.day_called(after.name if after else None, self.asks.settings())
            name, into = called.bare, called.midway  # "to 'Vacant' from the app", "to no template, with Night beneath, from the app"
            unchanged = (before.id if before else None) == (after.id if after else None)
            asked = {"when": change.when, "music": change.music}
            detail.update(old=before.id if before else None, new=after.id if after else None, **asked, date=day.isoformat())
            if day != today:
                self.tell.log("info", "plan", f"{day.isoformat()} set to {into} from {source}", detail)
                self.tell.wake()
                return True, f"{day.isoformat()} set to {name}"

            if after and not unchanged:
                self.say_template(after, change.when)
            fade_seconds = change.fade_minutes * 60 if change.fade_minutes is not None else None
            request: Swap = {**asked, "fade_seconds": fade_seconds, "changed": not unchanged}
            self.waiting = request
            try:
                await self.tick()
            finally:
                self.waiting = None
            detail.update({k: request[k] for k in ("outcome", "chapter", "variant", "fade_seconds") if k in request})
            note = " (unchanged template, re-applied)" if unchanged and request.get("outcome") == "applied" else ""
            self.tell.log("info", "plan", f"{day.isoformat()} switched to {into} from {source}{note}", detail)
            return True, (f"Today already runs {name}" if unchanged else f"Today switched to {name}") + self._what_it_did(request, after)

    def take(self) -> Swap | None:
        """The change that waits, for the tick that carries it out."""
        swap, self.waiting = self.waiting, None
        return swap

    @staticmethod
    def _read_change(data: dict, templates: dict[str, Template], today: date) -> Change | str:
        """What the command asks for, or why it is refused, in words."""

        def given(key: str) -> Any:
            v = data.get(key)  # the Home Assistant script sends '' for every field left blank
            return None if v is None or (isinstance(v, str) and not v.strip()) else v

        key = str(given("template_id") or "").strip()
        target = templates.get(key)  # an id always wins, even a template whose id is "default"
        if not target and key.lower() not in ("", "default"):
            target = next((t for t in templates.values() if t.name.strip().lower() == key.lower()), None)
            if not target:
                return f"No template called {key!r}"
        when = str(given("when") or "now").strip().lower()
        if when not in ("now", "next_chapter"):
            return f"when must be now or next_chapter, not {when!r}"
        music = str(given("music") or "auto").strip().lower()
        if music not in ("auto", "now", "keep", "restart"):
            return f"music must be auto, now, keep or restart, not {music!r}"
        try:
            fade_minutes = read_fade_minutes(data)
        except ValueError as exc:
            return str(exc)
        replace_own = data.get("replace_own") is True or str(given("replace_own") or "").strip().lower() in ("true", "1", "yes", "on")
        day = today
        if given("date") is not None:
            try:
                day = date.fromisoformat(str(given("date")).strip())
            except ValueError:
                return f"date must be YYYY-MM-DD, not {data.get('date')!r}"
        return Change(target, day, when, music, fade_minutes, replace_own)

    def _put_on_day(self, change: Change, plan: DayPlan, now: datetime) -> Template | None:
        """The change written on the day's plan and, where it gives today back to its rules, judged by them; the tweaks the day can
        still use are kept. Returns the template the day runs then."""
        day = change.day
        plan.template_id = change.target.id if change.target else None
        if plan.chapters is not None:
            plan.chapters, plan.chapter_overrides, plan.extra_chapters, plan.presence = None, [], [], None
            plan.default_chapter, plan.unnamed_lamps = None, None
        self.save_plan(plan)
        if day == now.date() and change.when == "now":
            self.remembered.forget_early(day)  # what runs from here is what the new template says
        if day == now.date() and not change.target:
            # The choice was cleared while a rule can still take the day: it takes it now, not a tick later. A decision
            # made from the calendar is judged now on a read made while the day was chosen, so this change and its
            # answer are about the template the day will run. A switch by hand made while the day was chosen is judged
            # now by its own effect, as the tick would, so the answer names what runs and the next tick changes nothing.
            moment = Moment(self.asks.settings(), now)
            if self.rules_today.switch_step(moment, change.when) is None:
                if self.rules_today.scan(moment):
                    self.exec.cancel_all_fades()
                else:
                    self.rules_today.judge_again(moment, change.when)
        plan = self.asks.plan(day) or DayPlan(date=day.isoformat())
        after = self.decision.template_for(day, self.asks.settings())
        # Tweaks made for the old template's chapters: keep the ones the day can still use.
        chapters = {c.id: c for c in [*(after.chapters if after else []), *plan.extra_chapters]}
        kept = []
        for o in plan.chapter_overrides:
            if o.chapter_id not in chapters:
                continue
            if o.variant_key and o.variant_key not in {v.key for v in chapters[o.chapter_id].variants}:
                o.variant_key = None
            if o.start is not None or o.variant_key is not None or o.enabled is not None:
                kept.append(o)
        plan.chapter_overrides = kept
        self.save_plan(plan)
        return after

    def _what_it_did(self, request: Swap, after: Template | None) -> str:
        """What the change did, as the tick left it in `request`, which the card and the app cannot work out for themselves: where
        the new template takes over, until when Cadence is off, why nothing was sent."""
        outcome = request.get("outcome") or ""
        # (With no template there is no chapter of today's to wait for, and the default beneath is not sent before one starts.)
        takes_over = " from the next chapter" if after else "; the lights stay as they are until the next chapter"
        if outcome == "next_chapter" and request.get("next"):
            nxt = request["next"]
            takes_over = f"; it takes over at its next chapter, {nxt['name']}" + (f", at {nxt['start']}" if nxt["start"] else "")
        runs_on = ""
        if on := request.get("runs_on"):
            runs_on = f"; {on['name']} runs on from yesterday" + (" until it ends" if on["ends"] else "")
        switched_off = f" (saved, {off})" if (off := self.off_words()) is not None else ""
        tail = {
            "next_chapter": takes_over,
            "not_started": "; its first chapter has not started yet",
            "runs_on": runs_on,
            "off": switched_off,
            "disconnected": " (saved, Home Assistant is not connected)",
            "nothing": "; nothing runs right now",
            "away": " (Away mode is on: it applies while someone is in the building)",
            "empty": "; nobody is in the building, so the lights stay off until someone comes in",
            "quiet": "; lights were set by hand, so they stay as they are until the quiet time runs out"
            if request.get("by_hand")
            else "; nobody has been seen, so the lights fade off after the quiet time",
            "fading_off": "; nobody is in the building, so the lights carry on fading off",
        }.get(outcome, "")
        if outcome == "quiet" and request.get("arrival"):
            tail += "; if someone comes in first, they get the new look"
        return tail
