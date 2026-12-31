"""Putting a look back: wait until its lights are still, send it, check that it landed, and know when to give up."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime

from ...ha.client import HAClient
from ..applied import look_key
from ..registries import Registries
from ..sending.actions import MIN_LUTRON_FADE_S, Executor
from ..sending.lamp_runner import LampRunner
from ..ties import Asks, Tells
from .hands import HandChange, HandWatch
from .hold import Hold
from .look_watch import LookWatch
from .telling import ChangeTelling

log = logging.getLogger(__name__)

# On a chapter whose choice is "put_back", a change made at a wall control is undone once the look's lights have been still for
# STILL_S seconds, and no later than STILL_MAX_S after the change. When RESTORES restores were sent in the last RESTORES_WITHIN_S
# seconds, or RESTORES_PER_CHAPTER since the chapter began, the next such change holds.
STILL_S = 10
STILL_MAX_S = 60
RESTORES = 3
RESTORES_WITHIN_S = 600
RESTORES_PER_CHAPTER = 10  # and when it has put them back this often since the chapter began


def _folded(first: HandChange, then: HandChange) -> HandChange:
    """Two wall changes as one: the lights of both, in the order they first changed (a light changed both ways reads
    "changed"), and the scene pressed first."""
    kinds = dict(first.lights)
    order = [e for e, _ in first.lights]
    for e, k in then.lights:
        if e not in kinds:
            order.append(e)
            kinds[e] = k
        elif kinds[e] != k:
            kinds[e] = "changed"
    return HandChange(lights=[(e, kinds[e]) for e in order], scene=first.scene or then.scene, source="wall", by=None, known=True)


def _merged(parts: list[HandChange]) -> HandChange:
    """Parts of one wall change as one, in order."""
    out = parts[0]
    for part in parts[1:]:
        out = _folded(out, part)
    return out


class PutBack:
    """Nothing here is saved: a restart drops a wait that was pending."""

    def __init__(
        self,
        ask: Asks,
        tell: Tells,
        *,
        ha: HAClient,
        exec: Executor,
        lamps: LampRunner,
        watch: HandWatch,
        look_watch: LookWatch,
        registries: Registries,
        hold: Hold,
        telling: ChangeTelling,
        lock: asyncio.Lock,
        judging: Callable[[], asyncio.Task | None],
        fade: Callable[[], dict | None],
        fade_over: Callable[[], None],
    ) -> None:
        self.ask = ask
        self.tell = tell
        self.ha = ha
        self.exec = exec
        self.lamps = lamps
        self.watch = watch
        self.look_watch = look_watch
        self.registries = registries
        self.hold = hold
        self.telling = telling
        self.lock = lock  # the site's: a hold and a restore happen only under it, as a tick does
        self.judging = judging  # the judging of a newer change still under way, if one is
        self.fade = fade  # the record of the look's own slow fade, while one is under way
        self.fade_over = fade_over  # ends that record, and saves
        # The one wait for the look's lights to be still (`_put_back_when_still`): what it waits with, and its task.
        self.wait: dict | None = None
        self.wait_task: asyncio.Task | None = None
        self.tasks: set[asyncio.Task] = set()  # the waits and the landing checks, to cancel on stop
        # The check that a keypad restore landed (`_landing_check`): its own task, one at a time, apart from any wait.
        # Only its own result, a keypad change by hand (`_drop_landing`), what stops any restore (`stops`, asked when it
        # ends) and the engine stopping end it; nothing a lamp does touches it.
        self.landing: asyncio.Task | None = None
        self.restores: deque[float] = deque()  # when restores were sent (the limit)
        self.chapter_restores = 0  # restores since the chapter that is on came on (`chapter_began`)
        self.last_restore: tuple[set[str], float] | None = None  # the LEDs the last restore expects, and until when

    def chapter_began(self) -> None:
        """A chapter run begins: its restores count from 0."""
        self.chapter_restores = 0

    def stops(self, look: tuple | None, holds: int, since: float | None = None) -> str | None:
        """Why the look `look` may not be put back now (in plain words), or None when it may: no hold has begun since
        `holds` were counted, Home Assistant is connected (and has not reconnected since `since`, the wait's first change:
        what it did in between is not known), Cadence is running the look, as
        `KeypadChanges.led_changed` asks (`Asks.why_not`), and it is still the look that was on."""
        if self.hold.active or holds != self.hold.begun:
            return "a hold began"
        if not self.ha.connected.is_set():
            return "Home Assistant is not connected"
        if since is not None and self.watch.blind_since(since):
            return "Home Assistant reconnected"
        return self.ask.why_not() or self._look_moved(look, look_key(self.ask.applied()))

    @staticmethod
    def _look_moved(look: tuple | None, now: tuple | None) -> str | None:
        """How the look `now` differs from `look`, in plain words; None when it is the same look."""
        if look is None or now is None:
            return "no look is on"
        if now[:2] != look[:2]:
            return "the chapter changed"
        if now != look:
            return "the look changed"
        return None

    def _not_put_back(self, w: dict, why: str) -> None:
        """Say that the change `w` waited with is not put back, and why."""
        text = self.telling.words(w["change"], w["names"])
        self.tell.log("info", "override", f"{text}: not put back, {why}", {**self.telling.detail(w["change"]), "outcome": None})

    def wall_change(
        self,
        change: HandChange,
        names: dict[str, str],
        *,
        at: float,
        when: str,
        look: tuple | None,
        holds: int,
        lamps: Iterable[str] = (),
        keypad: bool = True,
    ) -> None:
        """A change made at a wall control, on a chapter that puts its lights back, seen at `at` (the hand watch's clock):
        folded into the wait under way, if one waits for the same look, else a new wait begins, unless Cadence has put
        the lights back `RESTORES` times in the last `RESTORES_WITHIN_S` seconds, or `RESTORES_PER_CHAPTER` times since
        the chapter began: then it stops putting them back and holds. `keypad`: the look's keypad lights changed (its
        scenes are pressed when the wait ends); `lamps`: the lamps changed at their own switch (each re-sent its target).
        A lamp's change past the limits begins no hold: lamps never begin one, and it stays as it was set. Runs in a
        task, never in a listener."""
        if keypad:
            self._drop_landing()  # a keypad change by hand: the restore it follows is not checked any more
        w = self.wait
        if w is not None and w["phase"] == "waiting":
            if w["look"] == look:
                w["change"] = _folded(w["change"], change)  # one wait, one message: the lights changed since the first
                w["names"].update(names)
                w["latest"] = max(w["latest"], at)
                w["lamps"] |= set(lamps)
                w["keypad"] = w["keypad"] or keypad
                return
            # A change to another look: the look changed during the wait, which ends; this change is a fresh one.
            self._not_put_back(w, self._look_moved(w["look"], look) or "the look changed")
            self.cancel()
        text = self.telling.words(change, names)
        detail = self.telling.detail(change)
        why = self.stops(look, holds)
        if why:
            self.tell.log("info", "override", f"{text}: not put back, {why}", {**detail, "outcome": None})
            return
        self.cancel()  # a restore still being sent finishes (it is said and counted); its landing check is apart
        if self._gave_up(text, detail, when, keypad):
            return
        self.wait = {
            "phase": "waiting",  # then "sending"
            "change": change,
            "names": dict(names),
            "first": at,  # the wait lasts no longer than STILL_MAX_S from here
            "latest": at,  # the latest change folded in
            "when": when,
            "look": look,
            "holds": holds,
            "lamps": set(lamps),  # lamps changed at their own switch: each re-sent its target
            "keypad": keypad,  # a keypad change is part of it: the look's keypad scenes are pressed
        }
        task = asyncio.get_running_loop().create_task(self._put_back_when_still(change))
        self.wait_task = task
        self.tasks.add(task)
        task.add_done_callback(self._put_back_done)

    def _gave_up(self, text: str, detail: dict, when: str, keypad: bool) -> bool:
        """Whether the lights have been put back too often to do it once more (the limits). Then that is said, and a hold begins,
        but not for a lamp's change alone (not `keypad`)."""
        now = self.watch.clock()
        while self.restores and now - self.restores[0] >= RESTORES_WITHIN_S:
            self.restores.popleft()
        if len(self.restores) < RESTORES and self.chapter_restores < RESTORES_PER_CHAPTER:
            return False
        reason = f"{text}: keeps being changed, so Cadence has stopped putting it back"
        tail = ""
        if keypad:  # (a lamp is left as it was set, marked by hand, and nothing holds)
            self.hold.begin(reason, said=False)
            tail = f": {self.hold.words()}"
        self.tell.log("warning", "override", f"{reason}{tail}", {**detail, "outcome": "gave_up"})
        self.telling.keep(when, text, "gave_up")
        return True

    def _put_back_done(self, task: asyncio.Task) -> None:
        self.tasks.discard(task)
        if self.landing is task:
            self.landing = None
        if self.wait_task is task:  # the current wait is over, however it ended: nothing can fold into it any more
            self.wait_task, self.wait = None, None

    def cancel(self) -> None:
        """Drop the wait under way. A restore being sent is left to finish (it is said and counted). The landing check of
        an earlier restore is not the wait's: it is left alone."""
        task, w = self.wait_task, self.wait
        self.wait_task, self.wait = None, None
        if task is not None and task is not asyncio.current_task() and not (w and w["phase"] == "sending"):
            task.cancel()

    def say_wait_dropped(self) -> None:
        """Cadence is stopping: a change waiting to be put back is dropped, and said."""
        waiting, self.wait = self.wait, None
        if waiting is not None and waiting["phase"] == "waiting":
            try:
                text = self.telling.words(waiting["change"], waiting["names"])
                self.tell.log(
                    "info", "override", f"{text}: not put back, Cadence stopped", {**self.telling.detail(waiting["change"]), "outcome": None}
                )
            except Exception:  # noqa: BLE001 — the store may be what failed, or already closed on the way out
                log.warning("a change waiting to be put back could not be said", exc_info=True)

    def _drop_landing(self) -> None:
        """End the landing check: a keypad change by hand came (its own wait presses the scenes again), or a newer
        restore checks its own."""
        task, self.landing = self.landing, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    def _check_landing(self, w: dict, leds: set[str], until: float) -> None:
        """Start the check that the keypad restore of the wait `w` landed (`_landing_check`), in place of any earlier."""
        self._drop_landing()
        rec = {
            "change": self._part_of(w["change"], w["lamps"], of_lamps=False),  # the lamps were put back by their own burst
            "names": w["names"],
            "look": w["look"],
            "holds": w["holds"],
            "since": self.watch.clock(),
            "leds": leds,
            "until": until,
        }
        task = asyncio.get_running_loop().create_task(self._landing_check(rec))
        self.landing = task
        self.tasks.add(task)  # (cancelled with the rest when the engine stops)
        task.add_done_callback(self._put_back_done)

    async def _landing_check(self, rec: dict) -> None:
        """When the restore's grace time ends: a restored LED still expected on and not lit means the restore was undone
        or did not land, and the keypad change is handed back as one more wall change, with the keypad lights' words.
        Nothing is done when what stops any restore holds now (`stops`: a hold began, the look or chapter
        changed, Cadence switched off, the building emptying, Home Assistant away or reconnected meanwhile)."""
        try:
            await asyncio.sleep(max(0.0, rec["until"] - self.ask.clock()))
            self.landing = None
            if self.stops(rec["look"], rec["holds"], rec["since"]) is not None:
                return
            if not any(self.look_watch.expected_leds.get(led) == ("on", rec["until"]) and not self.ha.is_on(led) for led in rec["leds"]):
                return  # it landed (a later change is judged as any other)
            when = self.ask.now().isoformat(timespec="seconds")
            self.wall_change(rec["change"], rec["names"], at=self.watch.clock(), when=when, look=rec["look"], holds=rec["holds"])
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a task's failure must not go unseen
            log.exception("a restore's landing could not be checked")

    def _wait_ends(self, w: dict) -> bool:
        """Whether the wait `w` ends without a restore (`stops`): said when it does."""
        why = self.stops(w["look"], w["holds"], w["first"])
        if why is None:
            return False
        if self.wait is w:
            self.wait = None
        self._not_put_back(w, why)
        return True

    def _through_ha_meanwhile(self, w: dict) -> HandChange | None:
        """A change made through Home Assistant to the look's lights since the wait `w`'s first change: one makes no
        keypad change while the look's LED is already off, so it was never judged. Only for a wait with a keypad change
        in it: while only lamps wait, the look's LED is lit, and a change to its lights is judged as any other."""
        if not w["keypad"]:
            return None
        return self.watch.through_ha_since(
            self.look_watch.lights, w["first"], lutron=self.registries.lutron, expand=self.registries.expand, user_name=self.registries.user_name
        )

    def _lamps_left_as_set(self, w: dict) -> bool:
        """Leave out of the wait `w` each of its lamps changed through Home Assistant since its first change (a lamp is
        marked by hand while it waits, so the runner reports nothing more of it): such a lamp is left as set, and said so.
        True when nothing is left to put back: the wait is over."""
        for lamp in sorted(w["lamps"]):
            change = self.watch.through_ha_since(
                [lamp], w["first"], lutron=self.registries.lutron, expand=self.registries.expand, user_name=self.registries.user_name
            )
            if change is None:
                continue
            w["lamps"].discard(lamp)
            w["change"] = replace(w["change"], lights=[(e, k) for e, k in w["change"].lights if e != lamp])
            text = self.telling.words(change, {})
            self.tell.log("info", "override", f"{text}: left as set", {**self.telling.detail(change), "outcome": None})
        if w["keypad"] or w["lamps"]:
            return False
        if self.wait is w:
            self.wait = None
        return True

    def _hold_for_meanwhile(self, w: dict, change: HandChange) -> None:
        """The change `change` was made through Home Assistant during the wait `w`: it is left as set, and a hold begins,
        said as any change through Home Assistant on such a chapter is. The wait ends. Under the tick's lock."""
        text = self.telling.words(change, {})
        self.hold.begin(text, said=False)
        self.tell.log("warning", "override", f"{text}: left as set, {self.hold.words()}", {**self.telling.detail(change), "outcome": "hold"})
        self.telling.keep(self.ask.now().isoformat(timespec="seconds"), text, "hold")
        if self.wait is w:
            self.wait = None
        self._not_put_back(w, "a hold began")

    def _name_the_rest(self, w: dict) -> None:
        """Name in the wait `w`'s change the look's lights changed at a wall control since its first change that it does
        not name yet: with the look's scene button already dark such a change makes no keypad change, so nothing judged
        it, but the restore puts it back with the rest. Only what the line says changes, not what is restored. Only for a
        wait with a keypad change in it (while only lamps wait, a change to the look's lights is judged as any other),
        and one that names lights: a scene pressed, said as such, may still be changing the lights it sets."""
        if not w["keypad"] or not w["change"].lights:
            return
        named = {e for e, _ in w["change"].lights}
        wall = self.watch.at_wall_since(self.look_watch.lights, w["first"], lutron=self.registries.lutron, expand=self.registries.expand)
        more = [(e, k) for e, k in wall if e not in named]
        if more:
            w["change"] = replace(w["change"], lights=[*w["change"].lights, *more])

    def _still_for(self, w: dict) -> float:
        """How much longer the wait `w` lasts: until the look's lights and the latest change folded in are `STILL_S`
        old, and no longer than `STILL_MAX_S` from the first change. Zero or less: it is over."""
        last = self.watch.last_change(set(self.look_watch.lights or ()) | w["lamps"])
        still_since = max(w["latest"], last if last is not None else w["latest"])
        return min(still_since + STILL_S, w["first"] + STILL_MAX_S) - self.watch.clock()

    async def _put_back_when_still(self, change: HandChange) -> None:
        """The wait of a change made at a wall control (`change`, with whatever is folded into it meanwhile), as long as
        `_still_for` says, and while a newer change is still being judged. Then, if Cadence may (`_wait_ends`), the look
        is restored (`_restore_look`). A change through Home Assistant to the look's lights meanwhile ends the wait with a
        hold instead (`_through_ha_meanwhile`). The hold and the restore happen only under the tick's lock, every check
        made again once it is held: neither can interleave with a look being applied or a fade-off starting. A restore
        that pressed its scenes is then checked for landing, apart from any wait (`_check_landing`; not in a dry run,
        which cannot light an LED). One that restarted the look's slow fade is not checked: during a fade a change by
        hand is the integration's override (`KeypadChanges.lutron_released`)."""
        w = self.wait
        if w is None:
            return
        try:
            while True:
                if self._wait_ends(w) or self._lamps_left_as_set(w):
                    return
                meanwhile = self._through_ha_meanwhile(w)
                if meanwhile is None:
                    left = self._still_for(w)
                    if left > 0:
                        await asyncio.sleep(left)
                        continue
                    judging = self.judging()
                    if judging is not None:
                        await asyncio.wait({judging})  # its result (a fold, a hold) is taken into account first
                        continue
                async with self.lock:
                    if self._wait_ends(w) or self._lamps_left_as_set(w):
                        return
                    # Found again, or as found before the lock (the tick may have held it long enough for it to age out).
                    ha_change = self._through_ha_meanwhile(w) or meanwhile
                    if ha_change is not None:
                        self._hold_for_meanwhile(w, ha_change)
                        return
                    if self._still_for(w) > 0 or self.judging() is not None:
                        continue  # the lights moved, or another change came, while the tick held the lock
                    self._name_the_rest(w)  # (before the restore's own changes come in)
                    w["phase"] = "sending"
                    lamps = await self.lamps.put_back(w["lamps"])  # marked and sent before anything else here waits
                    sent = await self._restore_look() if w["keypad"] else None
                    break
            if not self._said_put_back(w, lamps, sent):
                return
            if self.last_restore is None or self.ask.dry_run() or sent != "pressed":
                return  # a dry run lights no LED; a fade's change is its override; lamps alone press nothing (their burst
                # checks them). A keypad change by hand while this was sent has its own wait, whose restore's check
                # replaces this one; should this one's grace end first, its change folds into that wait.
            self._check_landing(w, *self.last_restore)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a task's failure must not go unseen
            log.exception("a change could not be put back")

    @staticmethod
    def _part_of(change: HandChange, lamps: set[str], *, of_lamps: bool = True) -> HandChange:
        """The part of a wall change that is these `lamps`, or (not `of_lamps`) the rest: the keypad's, with the scene
        pressed."""
        return replace(change, lights=[(e, k) for e, k in change.lights if (e in lamps) == of_lamps], scene=None if of_lamps else change.scene)

    def _said_put_back(self, w: dict, lamps: set[str], sent: str | None) -> bool:
        """Say and count the restore of the wait `w`: its lamps that were sent (`lamps`) and its keypad scenes (`sent`,
        when a keypad change was part of it). All of it: "<text>: put back". None of it (Home Assistant refused, or the
        lamp could not be reached and is owed its level): "<text>: could not be put back", not counted. Some of it:
        "<what was>: put back; <what was not>: could not be put back", counted. In a dry run nothing was sent: "would be
        put back (dry run)" in place of "put back", nothing counted, and the latest change kept for the Now page stays as
        it was. False when nothing was put back."""
        change, names = w["change"], w["names"]
        failed = w["lamps"] - lamps
        ok_parts = [self._part_of(change, lamps)] + ([self._part_of(change, w["lamps"], of_lamps=False)] if sent is not None and w["keypad"] else [])
        bad_parts = [self._part_of(change, failed)] if failed else []
        if w["keypad"] and sent is None:
            bad_parts.append(self._part_of(change, w["lamps"], of_lamps=False))
        ok = [p for p in ok_parts if p.lights or p.scene]
        text = self.telling.words(change, names)
        if not lamps and sent is None:
            if self.wait is w:
                self.wait = None
            self.tell.log("warning", "override", f"{text}: could not be put back", {**self.telling.detail(change), "outcome": None})
            return False
        dry = self.ask.dry_run()
        did, outcome = ("would be put back (dry run)", None) if dry else ("put back", "put_back")
        if not dry:  # a dry run sent nothing: it counts toward neither limit
            self.restores.append(self.watch.clock())
            self.chapter_restores += 1
        if bad_parts:
            done = _merged(ok) if ok else change
            said = self.telling.words(done, names)
            not_done = self.telling.words(_merged(bad_parts), names)
            detail = {**self.telling.detail(change), "outcome": outcome}
            self.tell.log("warning", "override", f"{said}: {did}; {not_done}: could not be put back", detail)
        else:
            said = text
            self.tell.log("info", "override", f"{text}: {did}", {**self.telling.detail(change), "outcome": outcome})
        if not dry:
            self.telling.keep(w["when"], said, "put_back")
        return True

    def _restore_grace(self) -> float:
        """How long a restore's LEDs may take to light after a press: the usual grace after Cadence's own press."""
        return float(self.ask.settings().override_grace_seconds)

    def _fade_left(self) -> float:
        """Seconds left of the look's own slow fade, as the `transition` record has it; 0 when none is under way."""
        try:
            until = datetime.fromisoformat(self.fade()["until"]) if self.fade() else None
        except (KeyError, TypeError, ValueError):
            return 0.0
        return max(0.0, (until - self.ask.now()).total_seconds()) if until else 0.0

    async def _restore_look(self) -> str | None:
        """Put the look that is on back: its keypad scenes (the Cadence Scenes in `applied`), and nothing else: no extra
        actions, no music, no day journal entry, no lamp's "by hand" mark cleared, and not through `apply`.

        While the look's own slow fade is under way (`transition`, with `MIN_LUTRON_FADE_S` or more left), each link that
        had a Lutron Scene Fade job running for it is faded again, from where the lights are now, over the time the fade
        has left (`Executor.fade_lutron_scene`, which presses the scene when it ends), so the look still arrives when it
        would have; `transition` stays as it was. Every other link (a look whose fade is only the lamps', a link the
        integration will not fade) is pressed at once (`scene.turn_on` with its own `transition`), a fade still running
        stopped first; with no fade restarted `transition` ends (unless a lamp fade runs). The LEDs are expected as
        `apply` expects them: by the fade's end plus a minute when a fade was restarted, never sooner than the usual
        grace. Dry run is honoured by the executor. "faded" when a fade was restarted, "pressed" when the scenes were
        only pressed, None when nothing was sent: no link to press, or Home Assistant refused every call."""
        scenes = self.ask.scenes()
        ids = (self.ask.applied() or {}).get("scenes") or []
        links = [ln for sid in ids if isinstance(sid, str) and sid in scenes for ln in scenes[sid].ha_scenes]
        if not links:
            return None
        left = self._fade_left()
        running = {job.scene for job in self.exec.lutron_fades.values()}  # the links whose fade was under way
        if self.exec.lutron_fades:
            await self.exec.stop_lutron_fades()
        worked: list = []
        faded = False
        for link in links:
            if left >= MIN_LUTRON_FADE_S and link.entity_id in running and await self.exec.fade_lutron_scene(link.entity_id, left):
                faded = True
                worked.append(link)
                continue
            data = {"transition": link.transition} if link.transition is not None else None
            if await self.exec.call("scene", "turn_on", target={"entity_id": link.entity_id}, data=data):
                worked.append(link)
        if not faded and self.fade() and not self.lamps.fading:
            self.fade_over()  # the look is there at once: no fade of it is left
        if not worked:
            return None
        leds = {ln.led_entity for ln in worked if ln.led_entity}
        grace = self._restore_grace()
        if faded:
            grace = max(grace, int(left) + 60)
        until = self.ask.clock() + grace
        self.look_watch.expect(leds, until)
        self.last_restore = (leds, until)
        return "faded" if faded else "pressed"
