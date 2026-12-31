"""Every lamp's level for a look, with the default's look beneath it."""

from __future__ import annotations

import logging

from ...models import CadenceScene, Chapter
from ..day.choices import Choices
from ..day.defaults import is_default
from ..lamps import LampTarget, resolve
from ..ties import Asks, Tells
from ..timetable.found import Running
from ..today import Today

log = logging.getLogger(__name__)


class LookLamps:
    def __init__(self, ask: Asks, tell: Tells, choices: Choices) -> None:
        self.ask = ask
        self.tell = tell
        self.choices = choices

    def targets(self, scenes: list[CadenceScene]) -> dict[str, LampTarget]:
        """Every lamp's target for these Cadence scenes: their lamp scenes in order, later ones winning."""
        lamp_scenes = self.ask.lamp_scenes()
        chosen = [lamp_scenes[i] for sc in scenes for i in sc.lamp_scene_ids if i in lamp_scenes]
        return resolve(chosen, self.ask.lamp_groups())

    def for_look(self, run: Running, chosen: list[CadenceScene], ctx: dict, t: Today) -> dict[str, LampTarget]:
        """The lamps' targets for a look applied for the current chapter (`Sender.apply` only: a Test, the off scene, the
        fade-off and the mirrored scenes ask `targets`, as before).
        - The default's own look: every lamp of this storyline's groups off, the look laid over that.
        - A chapter's look on a template that gives the lamps a look does not name the default (`unnamed_lamps`
          "default") and has a default that can be read: every lamp off, then the default's look, chosen with the
          chapter's context at this apply, then the chapter's look, later winning. Only the lamps: the default's keypad
          scenes, extra calls and music are not run.
        - Otherwise, as before: the look's own lamps, and a lamp it does not name is not touched."""
        if is_default(run.chapter.id):
            beneath: list[CadenceScene] = []
        else:
            dflt = self._beneath(t, yesterdays=run.carried)
            if dflt is None:
                return self.targets(chosen)
            look = self.choices.look(dflt, None, ctx, run.day, t.s)
            scenes = self.ask.scenes()
            beneath = [scenes[sid] for sid in (look.scene_ids if look else []) if sid in scenes]
        off = {e: LampTarget(0, None) for g in self.ask.lamp_groups() for e in g.entities}
        return {**off, **self.targets([*beneath, *chosen])}

    @staticmethod
    def _beneath(t: Today, *, yesterdays: bool) -> Chapter | None:
        """The default a chapter of today (or of yesterday, `yesterdays`) lays its look over, for lamps: the default of what
        runs that day when it gives the lamps a look does not name the default and that default can be read; else None, and
        the look's own lamps alone are sent."""
        own = (t.ypick if yesterdays else t.pick).own
        if own is None or own.unnamed_lamps != "default":
            return None
        return t.ydflt if yesterdays else t.dflt

    def broke(self, exc: Exception) -> None:
        """The lamps could not be sent their levels: say so, and let the keypad scenes carry on. Call from an except."""
        log.debug("lamp levels not sent", exc_info=True)
        self.tell.log("warning", "action", f"Lamps not sent their levels: {type(exc).__name__}: {exc}")
