"""A chapter's music: started when it is due, and what Home Assistant refused of it."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from functools import partial

from ...models import Chapter, MusicAction, ResolvedChapter, Settings
from ..day.choices import Choices
from ..schedule import add_days
from ..ties import Asks, Tells
from ..timetable.remembered import Remembered
from .actions import Executor
from .handover import Change, Handover
from .look_on import LookOn

MAX_MUSIC_ERROR = 200  # characters of a refused music action's error kept for the status entity


class ChapterMusic:
    def __init__(
        self,
        failed: dict[str, dict[str, str]] | None,
        ask: Asks,
        tell: Tells,
        *,
        exec: Executor,
        handover: Handover,
        choices: Choices,
        remembered: Remembered,
        look_on: LookOn,
    ) -> None:
        self.ask = ask
        self.tell = tell
        self.exec = exec
        self.handover = handover  # when and how what plays changes
        self.choices = choices
        self.remembered = remembered
        self.look_on = look_on
        # Music actions Home Assistant refused: "date|chapter_id" -> {_ref(action): error}
        self.failed: dict[str, dict[str, str]] = failed or {}
        self.tries = 0  # counts chapter applies, to tell an old try's late answer from a newer one's
        self._heard: dict[tuple[str, str], int] = {}  # (chapter key, action) -> the try last heard from

    def stored(self) -> dict[str, dict[str, str]]:
        return self.failed

    def start(self, chapter: Chapter, key: str, s: Settings, mode: str, when: str | None = None) -> dict:
        """Start the chapter's music if it is due (`mode` and `when`: `Send.music`, `Send.music_when`), and return what is on for the
        applied record, which is `key`'s ("<date>|<chapter id>"): `key` is the chapter whose music has been settled, `ran` whether that chapter's own
        music was started, `choice` the music choice it ran with, `sig` what plays (see `signature`).

        The music choice is judged here, once: on the chapter's own date, with sensors as they are now."""
        on = self.look_on.music_on()
        if mode == "keep" or (mode == "once" and on.get("key") == key):
            return {**on, "key": key}
        try:
            day_of = date.fromisoformat(key.split("|")[0])
        except ValueError:
            day_of = self.ask.now().date()
        choice = self.choices.music(chapter, day_of, s, live=True)
        actions = chapter.music.actions(choice) if chapter.music else []
        if not actions:
            # A chapter with no music of its own: whatever was playing carries on, and is still what is on.
            return {**on, "key": key, "ran": False, "choice": None}
        self.tries += 1
        name = self.choices.music_name(choice)
        self.tell.log(
            "info",
            "music",
            f"Music for '{chapter.name}'" + (f" · {name}" if name else ""),
            {"chapter_id": chapter.id, "choice": choice.id if choice else None, "actions": len(actions), "dry_run": self.ask.dry_run()},
        )
        now = chapter.music_now if when is None else when == "now"
        change = Change(key, chapter.id, actions, now=now, even_if_on=mode == "restart", early=key in self.remembered.early)
        self.handover.begin(change, partial(self._result, key, self.tries))
        return {"key": key, "ran": True, "choice": choice.id if choice else None, "sig": self.signature(actions)}

    def carry_on(self, connected: bool) -> None:
        """Once a tick: a change of music that a restart or a refusal left undone. What still waits for a chapter started early goes
        when that start was taken back."""
        change = self.handover.change
        if change is not None and change.early and change.key not in self.remembered.early and self.handover.stage != "started":
            self.handover.drop()
        self.handover.carry_on(connected, lambda key: partial(self._result, key, self.tries))

    def drop_waiting(self) -> None:
        """Cadence is switched off: music that waits, for its delay or for a song to end, is not started after all."""
        self.exec.drop_waiting_music()
        self.handover.drop()

    def _result(self, key: str, attempt: int, where: str, m: MusicAction, error: str | None) -> None:
        """A chapter's music action has run. Remember a refusal for the timeline; forget it once the action works."""
        mk = self._ref(where, m.kind, m.entity_id)
        if attempt < self._heard.get((key, mk), 0):
            return  # an older try answering late (a call can hang for a minute): the newer answer stands
        self._heard[(key, mk)] = attempt
        failed = self.failed.get(key, {})
        if error:
            error = error if len(error) <= MAX_MUSIC_ERROR else error[: MAX_MUSIC_ERROR - 1] + "…"
            if failed.get(mk) == error:
                return
            failed[mk] = error
            self.failed[key] = failed
            self.tell.event("music_failed", entity_id=m.entity_id, label=m.label, error=error)
        elif mk in failed:
            del failed[mk]
            if not failed:
                self.failed.pop(key, None)
        else:
            return
        self.tell.save()
        self.tell.wake()  # the status entity should say so now, not at the next tick

    def mark(self, day: date, chapters: list[ResolvedChapter]) -> None:
        """What today's rows say of their music beside what it is: whether it would change what plays now (`music_new`), and the actions
        Home Assistant refused (`failed` and `error`)."""
        keep = {day.isoformat(), add_days(day, -1).isoformat()}
        if any(k.split("|")[0] not in keep for k in self.failed):
            self.remembered.prune(day)
            self._heard = {k: v for k, v in self._heard.items() if k[0].split("|")[0] in keep}
            self.tell.save()
        for r in chapters:
            r.music_new = self.handover.would_change([(m["ref"], MusicAction(**m)) for m in r.music])
            failed = self.failed.get(f"{day.isoformat()}|{r.chapter_id}")
            for m in r.music if failed else []:
                error = failed.get(self._ref(m.get("ref", ""), m.get("kind", ""), m.get("entity_id", "")))
                if error:
                    m["failed"] = True
                    m["error"] = error

    def prune(self, day: date) -> None:
        keep = {day.isoformat(), add_days(day, -1).isoformat()}
        self.failed = {k: v for k, v in self.failed.items() if k.split("|")[0] in keep}

    @staticmethod
    def _ref(where: str, kind: str, entity_id: str) -> str:
        """One music action of a scene: its place in the scene, plus what it is, so that a mark does not move
        to another action when the scene is edited during the day."""
        return f"{where}|{kind}|{entity_id}"

    @staticmethod
    def signature(actions: list[tuple[str, MusicAction]]) -> str:
        """Everything a chapter's music does, to tell whether a swap would change what plays. Empty for no music."""
        if not actions:
            return ""
        each = sorted(json.dumps(m.model_dump(exclude={"label", "image"}), sort_keys=True, default=str) for _, m in actions)
        return hashlib.sha1("\n".join(each).encode()).hexdigest()[:16]  # noqa: S324 — a fingerprint, not a secret
