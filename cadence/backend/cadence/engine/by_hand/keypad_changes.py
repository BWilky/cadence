"""A change to the look's keypad lights or Lutron lights: noticed, judged, and the chapter's choice acted on."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from ...models import hand_mode
from ..applied import look_key
from ..registries import Registries
from ..sending.actions import Executor
from ..ties import Asks, Tells
from . import hands
from .hands import HandChange, HandWatch
from .hold import Hold
from .look_watch import LookWatch
from .put_back import PutBack
from .telling import ChangeTelling

log = logging.getLogger(__name__)

HOLDING_MODES = ("hold", "hold_for")  # a chapter choice that holds at once on a change by hand


class KeypadChanges:
    def __init__(
        self,
        ask: Asks,
        tell: Tells,
        *,
        exec: Executor,
        watch: HandWatch,
        look_watch: LookWatch,
        registries: Registries,
        hold: Hold,
        put_back: PutBack,
        telling: ChangeTelling,
        touched: Callable[..., bool],
        arrived: Callable[[], None],
        off_scene: Callable[[], str | None],
    ) -> None:
        self.ask = ask
        self.tell = tell
        self.exec = exec
        self.watch = watch
        self.look_watch = look_watch
        self.registries = registries
        self.hold = hold
        self.put_back = put_back
        self.telling = telling
        self.touched = touched  # (light, lamp=False): whether it is one of the lights fading off as the building empties
        self.arrived = arrived  # someone changed the lights: nobody's arrival is waited for any more
        self.off_scene = off_scene  # the off scene of the day that runs only when occupied, while that mode runs
        # A change by hand being judged: the one task that waits and judges, and what it is waiting with (see
        # `_hand_changed`). One at a time: a second LED change of the same press adds to it.
        self.task: asyncio.Task | None = None
        self.pending: dict | None = None
        self._let_go: set[tuple[str, str]] = set()  # (job id, light) the Lutron Scene Fade integration let go of

    @property
    def judging_to_put_back(self) -> bool:
        """Whether a change is being judged that will be put back, or begin a hold."""
        return bool(self.pending and self.pending.get("mode") == "put_back")

    def judging_now(self) -> asyncio.Task | None:
        """The judging of a change still under way, if one is."""
        task = self.task
        return task if self.pending is not None and task is not None and not task.done() else None

    def led_changed(self, entity_id: str, old: dict | None, new: dict | None) -> None:
        if not new or not old:
            return
        ns, os_ = new.get("state"), old.get("state")
        if ns == os_ or ns in ("unknown", "unavailable") or os_ in ("unknown", "unavailable"):
            return
        now_ts = self.ask.clock()
        exp = self.look_watch.expected_leds.get(entity_id)
        if exp:
            want, until = exp
            if ns == want:
                # Our scene landed (fade finished or immediate).
                self.look_watch.expected_leds.pop(entity_id, None)
                if want == "on":
                    self.look_watch.active_leds.add(entity_id)
                self.tell.log("info", "scene", f"{entity_id} now {ns} as expected")
                self.tell.wake()
                return
            if now_ts < until:
                return  # transitional flicker inside the grace window
        if not self.ask.running:
            return
        if (entity_id in self.look_watch.active_leds and ns == "off") or (entity_id not in self.look_watch.active_leds and ns == "on"):
            self._hand_changed(entity_id, ns)

    def _hand_changed(self, led: str, state: str) -> None:
        """Someone changed the lights: the look's LED went off, or another scene's came on. On a chapter that holds,
        the hold begins here and now, as it always has, with a reason that names the look; which lights changed, and
        by whom or what, is worked out two seconds later by `_judge_hand_change`, which says it in Activity and acts
        on the chapter's choice. On a chapter that puts its lights back no hold begins here: the judging decides.
        Runs in the WebSocket reader: it never waits."""
        self.arrived()
        pending = self.pending
        if pending is None and self.hold.active:
            return  # a hold already in force stays as it is: a change during it is not judged
        mode = hand_mode(self.ask.chapter())
        began = False
        if mode in HOLDING_MODES and not self.hold.active:
            # Also for a change while a judging waits, when the hold the first change began has already ended (Resume, a
            # chapter change, a look applied by hand) or the first change was carried on: every change outside a hold
            # on a chapter that holds begins one, as it always has.
            self.hold.begin(self.telling.look_words(), said=False)
            began = True
        if pending is not None:
            if began:
                pending.update(mode=mode, since=self.hold.since, said=False)  # judged as the hold now in force
            elif mode == "carry_on" and not self.hold.active:
                pending.update(mode=mode, since=None)  # the first change's hold has ended, and the chapter carries on
            elif mode == "put_back" and not self.hold.active and pending["mode"] != mode:
                # The first change's hold has ended, and the chapter now puts its lights back: judged as of now.
                pending.update(mode=mode, since=None, look=look_key(self.ask.applied()), holds=self.hold.begun)
        else:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                # No event loop (never so in a running add-on): nothing can be judged; the hold is said as it is.
                if began:
                    self.tell.log("warning", "override", f"{self.hold.reason}: {self.hold.words()}")
                return
            pending = self.pending = {
                "at": self.watch.clock(),
                "when": self.ask.now().isoformat(timespec="seconds"),
                "mode": mode,
                "since": self.hold.since if began else None,
                "said": False,  # the Activity line of the hold it began has been written
                "pressed": [],
                # For a chapter that puts its lights back: the look that was on, and how many holds had begun.
                "look": look_key(self.ask.applied()),
                "holds": self.hold.begun,
            }
            self.task = loop.create_task(self._judge_hand_change())
            self.task.add_done_callback(self._hand_done)
        if state == "on" and led not in pending["pressed"]:
            pending["pressed"].append(led)  # another scene's LED: that scene was pressed

    def _hand_done(self, task: asyncio.Task) -> None:
        if self.task is task:
            self.task = None

    async def _judge_hand_change(self) -> None:
        """Wait `SETTLE_S` for the lights' own changes, work out which lights changed and where the change came from,
        then say so and act on the chapter's choice: hold (the hold began at once; its reason is set now), carry on, or
        put back (`_act_put_back`). A failure here is logged, and the change counts as made through Home Assistant and
        not known."""
        try:
            await asyncio.sleep(hands.SETTLE_S)
            pending = self.pending
            if pending is None:
                return
            names: dict[str, str] = {}
            try:
                change = await self._what_changed(pending, names)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — lean towards "through Home Assistant": never put back on a guess
                log.warning("could not tell where a change by hand came from", exc_info=True)
                change = HandChange(lights=[], scene=None, source="home_assistant", by=None, known=False)
            self._act_on_hand_change(pending, change, names)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a task's failure must not go unseen
            log.exception("a change by hand could not be judged")
        finally:
            pending, self.pending = self.pending, None
            if pending is not None:
                self.say_unsaid(pending)

    def _holds_for(self, pending: dict) -> bool:
        """Whether the hold in force is the one `pending`'s change began."""
        return bool(self.hold.active and pending.get("since") and self.hold.since == pending["since"])

    def say_unsaid(self, pending: dict) -> None:
        """A hold begun without its Activity line always gets one: when the judging was cancelled (the engine stopping)
        or failed before it wrote it, the line says the hold with the reason it has."""
        if pending.get("said") or not self._holds_for(pending):
            return
        pending["said"] = True
        try:
            self.tell.log("warning", "override", f"{self.hold.reason}: {self.hold.words()}")
        except Exception:  # noqa: BLE001 — the store may be what failed, or already closed on the way out
            log.warning("the hold's Activity line could not be written", exc_info=True)

    async def _what_changed(self, pending: dict, names: dict[str, str]) -> HandChange:
        """The `HandChange` for `pending`. Fills `names` with the names of the scenes pressed."""
        if self.look_watch.lights is None and (self.ask.applied() or {}).get("scenes"):
            # Not asked for since this look (a restart keeps the look, not its lights): asked for now.
            await self.look_watch.learn(list(self.ask.applied()["scenes"]), self.look_watch.asked)
        pressed = None
        if pending["pressed"]:
            pressed, name = self.telling.pressed_scene(pending["pressed"][0])
            names[pressed] = name
        return self.watch.judge(
            self.look_watch.lights,
            pending["at"],
            pressed=pressed,
            lutron=self.registries.lutron,
            expand=self.registries.expand,
            user_name=self.registries.user_name,
        )

    def _act_on_hand_change(self, pending: dict, change: HandChange, names: dict[str, str]) -> None:
        """Say the change in Activity, keep it for the Now page, and act on the chapter's choice."""
        text = self.telling.words(change, names)
        detail = self.telling.detail(change)
        mode = pending["mode"]
        if mode == "put_back":
            self._act_put_back(pending, change, names, text, detail)
            return
        if mode == "carry_on":
            outcome = "carry_on"
            self.tell.log("info", "override", f"{text}: carrying on", {**detail, "outcome": outcome})
        else:  # hold, hold_for
            outcome = "hold"
            if not self._holds_for(pending):
                # The hold this change began has already ended (Resume, a chapter change in the two seconds): said as
                # such, and the latest change kept for the Now page stays as it was, since nothing holds now.
                self.tell.log("info", "override", f"{text}: the hold had already ended", {**detail, "outcome": None})
                return
            self.hold.set_reason(text)
            self.tell.log("warning", "override", f"{text}: {self.hold.words()}", {**detail, "outcome": outcome})
            pending["said"] = True
        self.telling.keep(pending["when"], text, outcome)

    def _act_put_back(self, pending: dict, change: HandChange, names: dict[str, str], text: str, detail: dict) -> None:
        """A change on a chapter that puts its lights back, once judged. Made at a wall control: put back once the look's
        lights have been still (`put_back.wall_change`). Made through Home Assistant, or Cadence cannot tell: a hold begins now,
        two seconds later than on a chapter that holds, and the change is left as set. The template's own off scene
        pressed on a day that runs only when occupied: a hold too, as on a chapter that holds, and the presence logic
        does what it does today. No hold begins once Cadence no longer runs the look the change was made to."""
        off = self._off_scene_pressed(pending)
        if not change.through_ha and not off:
            self.put_back.wall_change(change, names, at=pending["at"], when=pending["when"], look=pending.get("look"), holds=pending.get("holds", 0))
            return
        if not self.hold.active and self.ask.running and pending.get("look") == look_key(self.ask.applied()):
            self.hold.begin(text, said=False)
            pending["since"] = self.hold.since
        if not self._holds_for(pending):
            # A hold already in force, or Cadence no longer runs that look (the building emptied, Cadence was switched off, the
            # chapter changed): nothing begins, and the latest change kept for the Now page stays as it was.
            self.tell.log("info", "override", f"{text}: left as set", {**detail, "outcome": None})
            return
        tail = self.hold.words() if off else f"left as set, {self.hold.words()}"
        self.tell.log("warning", "override", f"{text}: {tail}", {**detail, "outcome": "hold"})
        pending["said"] = True
        self.telling.keep(pending["when"], text, "hold")

    def _off_scene_pressed(self, pending: dict) -> bool:
        """Whether the change lit the keypad LED of the off scene of the day that runs only when occupied (its own off
        scene, while presence runs): how people leave, which is never put back."""
        sc = self.ask.scenes().get(off) if (off := self.off_scene()) else None
        leds = {ln.led_entity for ln in sc.ha_scenes if ln.led_entity} if sc else set()
        return bool(leds.intersection(pending["pressed"]))

    def lutron_released(self, event: dict) -> None:
        data = event.get("data") or {}
        job_id = str(data.get("job_id"))
        job = self.exec.lutron_fades.get(job_id)
        self.exec.lutron_released(data)
        eid = data.get("entity_id")
        if job is not None and isinstance(eid, str) and eid in job.entities:
            self._let_go.add((job_id, eid))  # the integration no longer steps it: no longer under Cadence's fade
            self.watch.let_go(eid)  # at once, before `fading` is told: a job's end leaves a tail, a release none
            self.fades_changed()
        if data.get("reason") != "override":
            return
        # Not tied to a job Cadence tracks: after a restart it tracks none, and the fade-off is the only fade there is.
        if not self.touched(eid, lamp=False) and isinstance(eid, str) and hand_mode(self.ask.chapter()) == "put_back":
            # On a chapter that puts its lights back, a light of the look changed during its slow fade: the look's LED is
            # not lit yet, so this is how the change is seen. Judged as any change by hand (with no scene pressed).
            if self.ask.running and not self.hold.active and (eid in (self.look_watch.lights or ()) or (job and eid in job.entities)):
                self._hand_changed(eid, "off")

    def fades_changed(self) -> None:
        """The Lutron fades Cadence tracks changed, or let go of a light: tell the hand watch which lights they still
        step (`HandWatch.fading`)."""
        jobs = self.exec.lutron_fades
        self._let_go = {(j, e) for j, e in self._let_go if j in jobs}
        self.watch.fading({e for j, job in jobs.items() for e in job.entities if (j, e) not in self._let_go})
