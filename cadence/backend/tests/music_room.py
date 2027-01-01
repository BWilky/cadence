"""A speaker that plays songs one after another on a pretend clock, for the music handover's tests.

It stands on the suite's FakeHA: volume, playlist, play, pause and stop calls change it, and `sleep` moves its clock, so a wait of
ten minutes takes no time."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

SPEAKER, SPOTIFY = "media_player.hall_speaker", "media_player.spotify"
ZONE, ZONE_B = "media_player.zone_a", "media_player.zone_b"
TURNS = 25  # more than a call to the fake and what hears of it take


class Room:
    def __init__(self, fake_ha, now: datetime) -> None:
        self.ha = fake_ha
        self.now = now
        self.began = now  # when the song that plays began
        self.state = "idle"
        self.title = 0
        self.length: float | None = 200.0
        self.songs_left: int | None = None  # None: songs without end
        self.reports_position = True
        self.paused_at = 0.0
        self.attrs: dict = {"volume_level": 0.3}
        self.context: str | None = None
        self.stops_after: list[float] = []  # each start of a playlist pauses by itself after so many seconds
        self._stop_at: datetime | None = None
        self.refused: set[str] = set()  # services the speaker refuses
        self.reports_late = 0  # seconds until the speaker says a level it took
        self.real = 0.3  # the level it has, whatever it says
        self.heard: list[tuple[float, str, object]] = []  # (seconds since the room began, what, value)
        self.zero = now
        self.at: list[tuple[float, object]] = []  # what a test wants done at a moment
        for domain, service in (("media_player", "volume_set"), ("media_player", "media_pause"), ("media_player", "media_stop"),
                                ("media_player", "media_play"), ("media_player", "play_media"), ("spotifyplus", "player_media_play_context")):
            fake_ha.failing[(domain, service)] = self._taking(service)
        self._tell()

    # ------------------------------------------------------------------ what a test sets
    def plays(self, context: str, *, length: float | None = 200, at: float = 0, volume: float = 0.3, songs: int | None = None) -> None:
        self.state, self.context, self.length, self.songs_left = "playing", f"spotify:playlist:{context}", length, songs
        self.title, self.began = self.title + 1, self.now - timedelta(seconds=at)
        self.attrs["volume_level"] = self.real = volume
        self._tell()

    def zone(self, entity_id: str, volume: float) -> None:
        self._write(entity_id, "on", {"volume_level": volume})

    def pause(self) -> None:
        self.paused_at = (self.now - self.began).total_seconds()
        self.state, self._stop_at = "paused", None
        self._tell()

    def turn(self, volume: float) -> None:
        """Somebody's hand on the volume."""
        self.real = volume
        self._says(volume)

    def gone(self) -> None:
        self.state = "unavailable"
        self._tell()

    def when(self, seconds: float, do) -> None:
        self.at.append((seconds, do))

    # ------------------------------------------------------------------ what a test reads
    @property
    def t(self) -> float:
        return (self.now - self.zero).total_seconds()

    @property
    def volume(self) -> float:
        return self.attrs["volume_level"]

    def level_of(self, entity_id: str) -> float:
        return self.ha.attr(entity_id, "volume_level")

    @property
    def started(self) -> list[tuple[str, float]]:
        return [(v, t) for t, what, v in self.heard if what == "start"]

    @property
    def levels(self) -> list[tuple[float, float]]:
        """The levels sent to the speaker, each with its moment."""
        return [(t, v[1]) for t, what, v in self.heard if what == "volume" and v[0] == SPEAKER]

    def zones(self, entity_id: str = ZONE) -> list[float]:
        return [v[1] for _, what, v in self.heard if what == "volume" and v[0] == entity_id]

    # ------------------------------------------------------------------ time
    async def sleep(self, seconds: float) -> None:
        """What the handover waits with: the clock goes on at once."""
        await self.passes(seconds)

    async def passes(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        for t, do in [a for a in self.at if a[0] <= self.t]:
            self.at.remove((t, do))
            done = do()
            if asyncio.iscoroutine(done):
                await done
        if self._stop_at is not None and self.now >= self._stop_at:
            self.pause()
        while self.state == "playing" and self.length and self.now >= self.began + timedelta(seconds=self.length):
            if self.songs_left is not None:
                self.songs_left -= 1
                if self.songs_left <= 0:
                    self.state = "idle"
            self.began += timedelta(seconds=self.length)
            self.title += 1
            self._tell()
        for _ in range(TURNS):
            await asyncio.sleep(0)

    # ------------------------------------------------------------------ Home Assistant's side
    def _taking(self, service: str):
        def take(target: dict | None, data: dict | None) -> str | None:
            entity = (target or data or {}).get("entity_id")
            if service in self.refused:
                return f"{service} refused"
            if service == "volume_set":
                self.heard.append((self.t, "volume", (entity, data["volume_level"])))
                if entity == SPEAKER:
                    self.turn(data["volume_level"])
                else:
                    self._write(entity, "on", {"volume_level": data["volume_level"]})
            elif service in ("media_pause", "media_stop"):
                self.heard.append((self.t, "stop", service))
                self.pause()
            else:
                uri = (data or {}).get("context_uri") or (data or {}).get("media_content_id") or "resumed"
                self.heard.append((self.t, "start", uri.rsplit(":", 1)[-1]))
                if service != "media_play":
                    self.context, self.title, self.began, self.songs_left = uri, self.title + 1, self.now, None
                else:
                    self.began = self.now - timedelta(seconds=self.paused_at)
                self.state = "playing"
                self._stop_at = self.now + timedelta(seconds=self.stops_after.pop(0)) if self.stops_after else None
                self._tell()
            return None

        return take

    def _says(self, volume: float) -> None:
        def say() -> None:
            self.attrs["volume_level"] = volume
            self._tell()

        if self.reports_late:
            self.at.append((self.t + self.reports_late, say))
        else:
            say()

    def _tell(self) -> None:
        song = {}
        if self.state in ("playing", "paused"):
            song = {"media_title": f"Song {self.title}", "media_duration": self.length}
            if self.reports_position:
                at, when = (0, self.began) if self.state == "playing" else (self.paused_at, self.now)
                song |= {"media_position": at, "media_position_updated_at": when.astimezone(UTC).isoformat()}
        self._write(SPEAKER, self.state, {} if self.state == "unavailable" else {**self.attrs, **song})
        self._write(SPOTIFY, self.state, {"media_content_id": self.context, "sp_context_uri": self.context} if song else {})

    def _write(self, entity_id: str, state: str, attrs: dict) -> None:
        self.ha.set(entity_id, state, **attrs)
        self.ha.states[entity_id]["last_updated"] = self.now.astimezone(UTC).isoformat()


def playlist(name: str) -> dict:
    return {"kind": "spotify_context", "entity_id": SPOTIFY, "label": name, "media_content_id": f"spotify:playlist:{name}"}
