"""One playlist giving way to the next: it waits for the song to end, turns the speaker down, changes what plays, and turns it up again.

`ChapterMusic` decides whether a chapter's music is due and which it is. When it changes, and how, is decided here and nowhere else."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from ...ha.client import HAClient
from ...models import PLAY_KINDS, MusicAction
from ..ties import Asks, Tells
from .actions import Executor, MusicResult

log = logging.getLogger(__name__)

MAX_WAIT = timedelta(minutes=10)  # for a song to end
SHORT_S = 5.0  # no fade is shorter; and a song that stops within this of its end has run out: nobody paused it
PAUSED_AFTER_S = 3  # silent for this long, and not for a moment between two songs
CHECK_S, STEADY_S = 15, 5  # within so long after its start music must have played for so long on end
NEAR = 0.02  # a level reported this near to one sent is that one
PLAYING = ("playing", "buffering")
STARTS = ("spotify_context", "play_playlist", "play")
VOLUMES = ("volume_set", "volume_fade")
NOT_ON = "The music did not start playing"


@dataclass(frozen=True)
class Change:
    """A chapter's music, ready to go."""

    key: str  # "<date>|<chapter id>"
    chapter_id: str
    actions: list[tuple[str, MusicAction]]
    now: bool = False  # it does not wait for the song to end
    even_if_on: bool = False  # also when that playlist is the one that plays
    early: bool = False  # its chapter was started before its time


class _Paused(Exception):
    """Somebody paused the music before it was changed."""


def song_ends(state: dict, began: datetime | None) -> datetime | None:
    """When the song that plays ends, by where the speaker says it is, else by when it was seen to begin. None: that is not known."""
    said = state.get("attributes") or {}
    length, at, when = said.get("media_duration"), said.get("media_position"), said.get("media_position_updated_at")
    if not length:
        return None
    if at is not None and when:
        return datetime.fromisoformat(str(when)).astimezone(UTC) + timedelta(seconds=float(length) - float(at))
    return began + timedelta(seconds=float(length)) if began else None


class Handover:
    def __init__(self, stored: dict | None, ha: HAClient, exec: Executor, ask: Asks, tell: Tells) -> None:
        self.ha = ha
        self.exec = exec
        self.ask = ask
        self.tell = tell
        self.sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
        self.task: asyncio.Task | None = None
        # Kept over a restart: the change under way, since when and how far (waiting, fading, started), and the level the speaker
        # had before it was first turned down, for as long as it is owed.
        kept = stored or {}
        self.change = self._read(kept.get("change"))
        self.since: datetime | None = datetime.fromisoformat(kept["since"]) if kept else None  # (None: none has begun yet)
        self.stage: str = kept.get("stage", "waiting")
        self.level: float | None = kept.get("level")
        # As last looked at, once a second while a change is under way.
        self._title: str | None = None
        self._began: datetime | None = None  # when that song was seen to begin
        self._ends: datetime | None = None
        self._left: float | None = None  # seconds left of the song, when it last played
        self._silent = 0  # seconds
        self._sent: list[float] = []  # the levels sent since it was first turned down, from the one the speaker last said
        self._asked: tuple[str | None, datetime] | None = None  # the playlist started last, and when

    def stored(self) -> dict | None:
        if self.change is None and self.level is None:
            return None
        c = self.change
        change = {**vars(c), "actions": [(where, m.model_dump(exclude_defaults=True)) for where, m in c.actions]} if c else None
        return {"change": change, "since": self.since.isoformat(), "stage": self.stage, "level": self.level}

    @staticmethod
    def _read(kept: dict | None) -> Change | None:
        return Change(**{**kept, "actions": [(where, MusicAction(**m)) for where, m in kept["actions"]]}) if kept else None

    # ------------------------------------------------------------------ what it is asked
    def begin(self, change: Change, on_result: MusicResult) -> None:
        """A chapter's music, in place of what still waits. With no speaker chosen, and in a dry run, everything starts at once."""
        if not self._speaker() or self.exec.is_dry_run():
            self.exec.run_music_actions(change.actions, on_result)
            return
        plays = self._what_plays(change.actions)
        if not plays:  # only where and how loud: what plays, or waits to, stays
            if self.change is not None:
                self.change = replace(self.change, actions=self._what_plays(self.change.actions))
            self._set_zones(change.actions, self._playing(), on_result)
            return
        self._end_task()
        if self._is_on(plays) and not change.even_if_on:
            self.change = None
            self._set_zones(change.actions, self._playing(), on_result)
        else:
            self.change, self.since = change, self._now()
            self.stage = "waiting" if self._playing() and not change.now else "fading"
            self._title = self._began = self._ends = None
            self._look()
            if self.stage == "waiting":
                self.tell.log("info", "music", "The music changes when this song ends", {"chapter_id": change.chapter_id})
        self.task = asyncio.create_task(self._go(on_result))
        self._said()

    def carry_on(self, connected: bool, on_result: Callable[[str], MusicResult]) -> None:
        """What a restart or a refusal left undone goes on, once the speaker is there. `on_result` is asked for the change's key."""
        if self.stored() is None or not connected or not self._there() or (self.task is not None and not self.task.done()):
            return
        if self.change is not None and self._now() - self.since > 2 * MAX_WAIT:
            self.change = None  # Cadence was away for long: nobody waits for it any more
        self.task = asyncio.create_task(self._go(on_result(self.change.key if self.change else "")))

    def drop(self) -> None:
        """Cadence is switched off: nothing changes any more, and the speaker has its level back at once."""
        self._end_task()
        self.change = None
        if self.level is not None:
            self.task = asyncio.create_task(self._go(None, at_once=True))

    def stop(self) -> None:
        """Cadence stops. What is under way is kept, and goes on at the next start."""
        self._end_task()

    def would_change(self, actions: list[tuple[str, MusicAction]]) -> bool:
        """Whether this music would put an end to what plays now."""
        plays = self._what_plays(actions)
        return bool(plays) and self._playing() and not self.exec.is_dry_run() and not self._is_on(plays)

    def status(self) -> dict | None:
        """{state: waiting or changing, chapter, until}. None: no change is under way."""
        if self.change is None:
            return None
        said = {"state": "waiting" if self.stage == "waiting" else "changing", "chapter": self.change.chapter_id}
        if self.stage == "waiting":
            until = min(self._ends or self.since + MAX_WAIT, self.since + MAX_WAIT)
            said["until"] = until.astimezone(self.ask.now().tzinfo).isoformat(timespec="seconds")
        return said

    # ------------------------------------------------------------------ the course of a change
    async def _go(self, on_result: MusicResult | None, at_once: bool = False) -> None:
        self._silent, self._left = 0, None
        try:
            if self.change is not None and self.stage != "started":
                self._look()
                if self.stage == "waiting":
                    await self._up()  # (an earlier change may have left it down)
                    await self._wait()
                    self.stage = "fading"
                await self._down()
                await self._start(on_result)
        except _Paused:
            self.tell.log("info", "music", "Somebody paused the music, so it is not changed", {"chapter_id": self.change.chapter_id})
            at_once = True
        except Exception:  # noqa: BLE001 — the speaker must get its level back whatever broke
            log.exception("the music could not be changed")
        await self._up(at_once=at_once)
        self.change = None
        self._said()

    async def _wait(self) -> None:
        """Until the song has as long left as the fade takes, for ten minutes at most."""
        fade = max(self.ask.settings().music_fade_seconds, 1)
        while self._now() < self.since + MAX_WAIT:
            if self._playing():
                if not self._said_of("media_duration") or (self._left is not None and self._left <= fade):
                    return
            elif self._has_run_out():
                return
            await self._beat()

    async def _down(self) -> None:
        """Turn the speaker down over what is left of the song, and keep its level. Silent, it goes to nothing at once."""
        fade, at = self.ask.settings().music_fade_seconds, self._volume()
        if self.level is None and fade and at and not self._said_of("is_volume_muted"):
            self.level, self._sent = at, [at]
        self._said()
        if self.level is None:
            return
        if not self._playing():
            await self._send(0)
            return
        left = self._left if self._left is not None and not self.change.now else fade
        await self._fade(0, min(fade, max(SHORT_S, left)), may_pause=True)

    async def _start(self, on_result: MusicResult) -> None:
        """The zones, and what plays; once more when it does not stay on."""
        change, plays = self.change, self._what_plays(self.change.actions)
        if self.level is not None:
            own = [m for _, m in change.actions if self._is_speakers(m)]
            self.level = own[-1].volume or 0 if own else self.level
        self._set_zones(change.actions, self._playing(), on_result)
        for last in (False, True):
            errors = []
            for where, m in plays:
                await self.sleep(m.delay_seconds)
                errors.append((where, m, await self.exec.run_music(m)))
                if m.kind in STARTS:
                    self._asked = (m.media_content_id, self._now())
            self.stage = "started"
            self._said()
            stays = plays[-1][1].kind not in STARTS or await self._stays_on()
            refused = any(error for *_, error in errors)
            if stays and not refused:
                break
            if last and not refused:
                errors = [(where, m, NOT_ON) for where, m, _ in errors]
        for where, m, error in errors:
            on_result(where, m, error)

    async def _stays_on(self) -> bool:
        steady = 0
        for _ in range(CHECK_S):
            await self._beat()
            steady = steady + 1 if self._playing() else 0
            if steady == STEADY_S:
                return True
        return not self._there()  # (a speaker that says nothing cannot be judged by)

    async def _up(self, *, at_once: bool = False) -> None:
        """Give the speaker its level back. A level it does not take stays owed (`carry_on`)."""
        if self.level is None or not self._there():
            return
        fade = self.ask.settings().music_fade_seconds
        if await self._fade(self.level, fade if self._playing() and not at_once else 0):
            self.level = None

    async def _fade(self, to: float, seconds: float, *, may_pause: bool = False) -> bool:
        """One step a second. Whether the speaker took the last. Somebody's hand on the volume ends it: no level is owed then."""
        if not self._sent:  # (after a restart)
            self._sent = [self._volume() or 0]
        start, took = self._sent[-1], False
        steps = max(1, round(seconds)) if start != to else 1
        for i in range(1, steps + 1):
            took = await self._send(start + (to - start) * i / steps)
            if steps > 1:
                await self._beat()
                if may_pause:
                    self._has_run_out()
        return took

    # ------------------------------------------------------------------ the speaker
    async def _send(self, level: float) -> bool:
        if self.level is None:
            return False
        was = self._sent
        self._sent = [*was, level]  # (before: the speaker can say so first)
        took = await self.exec.step_volume(self._speaker(), level)
        if not took:
            self._sent = was  # the speaker is where it was: that is nobody's hand
        return took

    async def _beat(self) -> None:
        await self.sleep(1)
        await self.ha.connected.wait()  # Home Assistant restarts: what it last said is no answer
        self._look()

    def _look(self) -> None:
        """How the song stands, whether it is silent, and whether somebody has had a hand on the volume."""
        title, now = self._said_of("media_title"), self._now()
        if title != self._title:
            self._title, self._began = title, now if self._title is not None else None
        if self._playing():
            self._silent = 0
            self._ends = song_ends(self._state(), self._began)
            self._left = (self._ends - now).total_seconds() if self._ends else None
        elif self._there():
            self._silent += 1
        at = self._volume()
        if self.level is not None and self._sent and at is not None:
            # However late the speaker says a level, it says them in the order they were sent. Any other is somebody's.
            said = next((i for i, level in enumerate(self._sent) if abs(at - level) <= NEAR), None)
            if said is None:
                self.level = None
            else:
                self._sent = self._sent[said:]

    def _has_run_out(self) -> bool:
        """Whether the songs have come to their end. Silent with more of the song to come, somebody paused it."""
        if self._silent < PAUSED_AFTER_S:
            return False
        if self._left is None or self._left > SHORT_S:
            raise _Paused
        return True

    def _is_on(self, plays: list[tuple[str, MusicAction]]) -> bool:
        """Whether that is what plays already. (Of a playlist not started through Spotify it cannot be told.)"""
        return all(self._one_is_on(m) for _, m in plays)

    def _one_is_on(self, m: MusicAction) -> bool:
        if m.kind in ("pause", "stop"):
            return not self._playing()
        if m.kind == "play":
            return self._playing()
        if m.kind != "spotify_context" or not self._playing():
            return False
        state = self.ha.states.get(m.entity_id) or {}
        said, when = state.get("attributes") or {}, state.get("last_updated")  # (it keeps its playlist while it is paused)
        if self._asked and when and datetime.fromisoformat(str(when)) < self._asked[1]:
            return self._asked[0] == m.media_content_id  # Spotify has said nothing since that was started
        return state.get("state") in PLAYING and m.media_content_id in (said.get("media_context_content_id"), said.get("sp_context_uri"))

    def _set_zones(self, actions: list[tuple[str, MusicAction]], playing: bool, on_result: MusicResult) -> None:
        """Where and how loud. While music plays a zone goes to its level from where it is, and one that is there is left alone."""
        send = []
        for where, m in actions:
            if m.kind in PLAY_KINDS or (self.level is not None and self._is_speakers(m)):
                continue
            if playing and m.kind in VOLUMES:
                at = self.ha.attr(m.entity_id, "volume_level")
                if at is not None and round(abs(at - (m.volume or 0)), 3) <= 0.01:
                    self.exec.cancel_fade(m.entity_id)
                    continue
                m = m.model_copy(update={"from_zero": False, "from_volume": None})
            send.append((where, m))
        self.exec.run_music_actions(send, on_result)

    @staticmethod
    def _what_plays(actions: list[tuple[str, MusicAction]]) -> list[tuple[str, MusicAction]]:
        return [a for a in actions if a[1].kind in PLAY_KINDS]

    def _is_speakers(self, m: MusicAction) -> bool:
        return m.kind in VOLUMES and m.entity_id == self._speaker()

    def _speaker(self) -> str | None:
        return self.ask.settings().music_player

    def _state(self) -> dict:
        return self.ha.states.get(self._speaker() or "") or {}

    def _said_of(self, name: str) -> object:
        return (self._state().get("attributes") or {}).get(name)

    def _volume(self) -> float | None:
        return self._said_of("volume_level")

    def _there(self) -> bool:
        return self._state().get("state") not in (None, "unavailable", "unknown")

    def _playing(self) -> bool:
        return self._state().get("state") in PLAYING

    def _now(self) -> datetime:
        return self.ask.now().astimezone(UTC)  # (so that an hour the clocks go back is not waited twice)

    def _end_task(self) -> None:
        if self.task is not None:
            self.task.cancel()
        self.task = None

    def _said(self) -> None:
        self.tell.save()
        self.tell.wake()
