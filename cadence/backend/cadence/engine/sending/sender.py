"""Sends a look, writes that it is on, and stops what is under way."""

from __future__ import annotations

from datetime import UTC, timedelta

from ...models import CadenceScene, Chapter, Settings, Variant
from ..actions import MIN_LUTRON_FADE_S, Executor
from ..by_hand.look_watch import LookWatch
from ..day.defaults import is_default
from ..lamp_runner import LampRunner
from ..overlays.only_occupied import OnlyOccupied
from ..ties import Asks, Tells
from ..timetable.found import Running
from ..today import Today
from .after_outage import AfterOutage
from .chapter_music import ChapterMusic
from .look_lamps import LookLamps
from .look_on import LookOn


class Sender:
    def __init__(
        self,
        ask: Asks,
        tell: Tells,
        *,
        exec: Executor,
        lamps: LampRunner,
        look_watch: LookWatch,
        look_on: LookOn,
        look_lamps: LookLamps,
        chapter_music: ChapterMusic,
        outage: AfterOutage,
        only_occupied: OnlyOccupied,
    ) -> None:
        self.ask = ask
        self.tell = tell
        self.exec = exec
        self.lamps = lamps
        self.look_watch = look_watch
        self.look_on = look_on
        self.look_lamps = look_lamps
        self.chapter_music = chapter_music
        self.outage = outage
        self.only_occupied = only_occupied

    async def apply(
        self,
        t: Today,
        run: Running,
        variant: Variant | None,
        *,
        entering_chapter: bool,
        ctx: dict,
        manual: bool = False,
        quick: bool = False,
        prefix: str | None = None,
        fade_seconds_override: float | None = None,
        fade_left: float | None = None,
        music: str = "once",
        transition: bool = True,
        closing: dict | None = None,
    ) -> None:
        """Apply a chapter's variant, and start the chapter's music if it is due. `run` is that chapter with its row and its day:
        the one running, or one of today's started by hand.

        `music` says when the chapter's music runs: "once" (the default) runs it unless this chapter's music is
        the music already on, so it starts when the chapter comes on and a change of look, someone walking back
        in or a look picked by hand leaves it alone; "run" starts it whatever is on; "keep" leaves what plays.
        `transition` False keeps a slow fade out of the status's `transition` (the fade back to the away
        lights, which has its own state); it changes nothing in what is sent. `fade_left`: this is the look that is on,
        sent again while its fade would still be under way (after an outage): over these seconds, so that it ends when it
        would have, with the lamps going on from where their fade has them.
        `closing` ({chapter_id, variant_key, until}): this look is what follows a chapter that is fading out, whose row
        `run` has. The record written is still that chapter's, with its look and its music, and says since and until when
        it fades out: that mark is all there is to know of a fade-out, so a restart keeps it, and any other look that goes
        out ends it."""
        chapter = run.chapter
        scenes = self.ask.scenes()
        chosen = [scenes[sid] for sid in (variant.scene_ids if variant else []) if sid in scenes]
        self._say(chapter, variant, chosen, entering_chapter=entering_chapter, manual=manual, prefix=prefix, ctx=ctx)
        s = t.s
        at_once = manual or quick
        fade_seconds = self._fade_seconds(chapter, s, at_once=at_once, override=fade_seconds_override, left=fade_left)
        fade_ends = self.ask.now().astimezone(UTC) + timedelta(seconds=fade_seconds)
        # Keypad LEDs move for as long as the lights do: the chapter's fade, or a longer one asked for here.
        grace = max(s.override_grace_seconds, int(max(chapter.fade_minutes * 60, fade_seconds)) + 60)
        # They are expected before anything is sent: while the sends below are waited for, those of the look that is leaving may
        # already go off, and those of this one come on.
        self.look_watch.expect({ln.led_entity for sc in chosen for ln in sc.ha_scenes if ln.led_entity}, self.ask.clock() + grace)
        await self.exec.stop_lutron_fades()
        applied_on = self._date_of(run)
        lamp_fading = self._send_lamps(t, run, chosen, ctx, fade_seconds, again=fade_left is not None, night=None if manual else applied_on)
        for sc in chosen:
            await self.exec.apply_scene(sc, fade_seconds=fade_seconds)
        self.look_watch.learn_soon([c.id for c in chosen])  # for telling which lights a change by hand touched
        what = "template" if fade_seconds_override is not None else "other" if at_once else "chapter" if entering_chapter else "variant"
        self._note_fade(fade_seconds, what, chapter, variant, slow=transition and (bool(self.exec.lutron_fades) or lamp_fading))
        # The chapter and look the record is of: the ones fading out, while this look is only what follows them.
        of, look = (closing["chapter_id"], closing["variant_key"]) if closing else (chapter.id, variant.key if variant else None)
        music_on = self.chapter_music.start(chapter, f"{applied_on}|{of}", s, music)
        if self.only_occupied.record:
            self.only_occupied.record.awaits_arrival = False  # the look is up: nothing waits for someone to be seen any more
        self.look_on.record = {
            "date": applied_on,
            "chapter_id": of,
            "variant_key": look,
            "at": self.ask.now().isoformat(),
            "scenes": [c.id for c in chosen],
            "music": music_on,
            "sky": ctx.get("sky"),  # the light level the look was chosen with: what it is held at while the sky is quiet
        }
        if closing:
            self.look_on.record["closing"] = {"since": self.look_on.record["at"], "until": closing["until"]}
        if s.resend_after_minutes is not None and fade_seconds >= MIN_LUTRON_FADE_S:
            self.look_on.record["fade_ends"] = fade_ends.isoformat()  # for sending it again after an outage (`Engine._look_fade_left`)
        self.outage.look_went_out()
        self.tell.save()

    def _say(
        self,
        chapter: Chapter,
        variant: Variant | None,
        chosen: list[CadenceScene],
        *,
        entering_chapter: bool,
        manual: bool,
        prefix: str | None,
        ctx: dict,
    ) -> None:
        """The look that goes out, said in Activity, and in the day journal when it was applied by hand or is another look of the
        chapter that is on."""
        label = f"'{chapter.name}'" + (f" · {variant.label}" if variant else "")
        self.tell.log(
            "info",
            "chapter",
            (prefix or ("Manual apply " if manual else "Entering " if entering_chapter else "Variant change → ")) + label,
            {
                "chapter_id": chapter.id,
                "variant": variant.key if variant else None,
                "scenes": [c.name for c in chosen],
                "ctx": ctx,
                "dry_run": self.ask.dry_run(),
            },
        )
        if manual:
            self.tell.event("applied", name=chapter.name, variant=variant.label if variant else None)
        elif not entering_chapter:
            # The chapter is the one already applied (else it would be an entry): its applied variant is the one left.
            was = (self.look_on.record or {}).get("variant_key")
            left = next((v.label for v in chapter.variants if v.key == was), None)
            self.tell.event("variant", **{"from": left, "to": variant.label if variant else None})  # `from` is a keyword

    @staticmethod
    def _fade_seconds(chapter: Chapter, s: Settings, *, at_once: bool, override: float | None, left: float | None) -> float:
        """How long the lights take. A look applied by hand should be there at once; the schedule's own changes take the chapter's
        fade. So should the look for someone who has just walked into an empty building or just been seen, and the look a person's
        Resume puts back. `override`: a template swap says how fast it wants the change. `left`: what is left of a fade."""
        fade_seconds = chapter.fade_minutes * 60 if s.lutron_fade and not at_once else 0.0
        if override is not None:
            fade_seconds = override if s.lutron_fade else 0.0
        if left is not None:
            fade_seconds = left if s.lutron_fade else 0.0
        return fade_seconds

    def _date_of(self, run: Running) -> str:
        """The date the look, its music and the lamps' night are of, as the tick reads the row it carries (`src_iso`)."""
        resolved = run.row
        applied_on = resolved.start[:10] if resolved.start else self.ask.now().date().isoformat()
        if (resolved.tail or is_default(run.chapter.id) or run.of_the_night) and resolved.day:
            # A row marked after midnight starts on the day after its own, and is of its own day: its look, its music and
            # the lamps' night are dated by that day, as the tick reads the row it carries (`src_iso`); so is the default
            # beneath such a night after midnight (only its row has a day), and any row of last night the night's step
            # carries: one its night's hold kept waiting starts after midnight too, and is of its night as the marked rows
            # it runs beside. (Any other row keeps the date of its start: the default's row is dated by the day it took over on.)
            applied_on = resolved.day
        return applied_on

    def _send_lamps(
        self, t: Today, run: Running, chosen: list[CadenceScene], ctx: dict, fade_seconds: float, *, again: bool, night: str | None
    ) -> bool:
        """The look's lamps, and after a power cut the lights left alone with them. Whether they fade. `again`: the look that is on.
        `night`: the one they are of, None by hand."""
        lamp_fading = False
        try:
            targets = self.look_lamps.for_look(run, chosen, ctx, t)
            # (the default's look has no night either, so it never ends the marks of the night it runs in: the tick ends the
            # night when the chapter changes to or from the default, `LampNight.at_change`)
            night = None if is_default(run.chapter.id) else night
            send = self.lamps.apply_again if again else self.lamps.apply
            away = self.outage.left_alone_too(t.s)
            if away is not None:
                self.outage.set_left_right(away)
            lamp_fading = send(targets, fade_seconds, night=night)
            if away is not None and not self.ask.dry_run():
                self.lamps.recover()  # (after the look: one of a later night ends an earlier recovery)
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the rest of the look
            self.look_lamps.broke(exc)
        return lamp_fading

    def _note_fade(self, fade_seconds: float, what: str, chapter: Chapter, variant: Variant | None, *, slow: bool) -> None:
        """A slow fade is under way only when the Lutron Scene Fade integration took one on or the lamps started one (`slow`): not
        in a dry run, nor when everything was sent directly (the integration is missing, or the lights were already there)."""
        self.look_on.transition = None
        if slow and fade_seconds >= MIN_LUTRON_FADE_S:
            since = self.ask.now().replace(microsecond=0)
            self.look_on.transition = {
                "since": since.isoformat(),
                "until": (since + timedelta(seconds=fade_seconds)).isoformat(timespec="seconds"),
                "what": what,
                "label": variant.label if what == "variant" and variant else chapter.name,
            }

    def stop_fades(self) -> None:
        """Cadence lets go of the lights: what it still has under way, of the keypad scenes, the lamps and the music's volume, stops
        where it is. Whoever asks saves it."""
        self.exec.cancel_all_fades()
        self.exec.stop_lutron_fades_soon()
        self.lamps.stop()
        self.lamps.running = False  # the tick says so too; a lamp that comes back before it must not be sent to
        self.look_on.transition = None
