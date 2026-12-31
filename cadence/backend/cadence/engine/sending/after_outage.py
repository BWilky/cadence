"""After an outage: how long Cadence was away, and whether the look that is on is to be sent again."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from ...ha.client import HAClient
from ...models import Settings, Variant
from ...store import KIND_RUNTIME, Store
from ...storylines import StorylineStore
from ..lamp_runner import LampRunner
from ..ties import Asks, Tells
from .look_on import LookOn

ALIVE_EVERY = timedelta(minutes=1)  # how often the time Cadence was last there is written, for a storyline that judges outages by it
RESEND_WAIT = timedelta(minutes=5)  # after a connection: how long the look to send again after an outage waits for the keypads at most
# After a power cut a host with no clock battery starts with the time it was switched off at, until it has reached the network.
CLOCK_WITHIN = timedelta(minutes=10)  # after a start: how long a clock put forward has the outage judged once more
CLOCK_JUMP = timedelta(minutes=1)  # how much further than the time that passed the clock must have moved to count as put forward


@dataclass(frozen=True)
class Resend:
    """The running chapter's look, to be sent again after an outage, while it waits for its keypads (`AfterOutage.look_again`)."""

    away: timedelta  # how long Cadence was away, as the first tick back found it
    since: datetime  # when the connection came back (UTC)


@dataclass(frozen=True)
class FirstJudging:
    """The first judging of an outage after a start, kept to do it once more when the host's clock is then put forward
    (`AfterOutage._clock_put_forward`). The times are UTC, as the clock read them before that."""

    alive: datetime  # when Cadence was last there, as the start found it (the ticks since have written later times)
    up: datetime  # when it last ran, connected or not, as the start found it (never before `alive`)
    since: datetime  # when the connection came (the latest, when it was lost again meanwhile)
    at: datetime  # the time of the tick that judged, the first connected to Home Assistant from its beginning
    mono: float  # ... and that moment by the monotonic clock, which nothing puts forward


class AfterOutage:
    def __init__(self, ha: HAClient, store: Store | StorylineStore, ask: Asks, tell: Tells, *, lamps: LampRunner, look_on: LookOn) -> None:
        self.ha = ha
        self.store = store
        self.ask = ask
        self.tell = tell
        self.lamps = lamps
        self.look_on = look_on
        # After an outage (`Settings.resend_after_minutes`): when the last tick that was connected to Home Assistant from
        # beginning to end was over (UTC), kept only while the setting is on, and what the store has of it (at most a minute
        # older). `_back_at`: when the connection came back (UTC), after a start or a loss of it, until a tick has judged for how
        # long it was away; `resend`: the look that is then to be sent again, until it is or something ends it. Neither is
        # saved: while one is there the time in the store stays the one from before the outage, for a restart to find.
        kept_alive = store.get(KIND_RUNTIME, "alive")
        self._alive: datetime | None = self._read_alive(kept_alive)
        self._alive_saved = self._alive
        self._back_at: datetime | None = None
        self.resend: Resend | None = None
        # The clock put right after a power cut (`_clock_put_forward`): the time the start found, until the first judging
        # takes it or a look goes out before that; then that judging, until it was done once more, ten minutes have
        # passed since the start (`_began`), or something ends it as it ends the wait. In memory only.
        self._began = self.ask.monotonic()
        self._found_alive = self._alive
        self._first_judging: FirstJudging | None = None
        # The lights left alone set right too after a power cut (`Settings.resend_left_alone`). `_found_up`: when Cadence last
        # ran, connected or not, as the start found it: how long it was stopped counts from there. `_cut`: it was stopped for
        # longer than the minutes, before this start or before an earlier one that did not come to deal with it, and that is
        # still to be dealt with. `_up`: when that it runs was last written while the time in `alive` stands still (`_note_up`).
        # `_left_too`: how long the outage was, from its judging until the look that comes up has set them right, or nothing is
        # to come up.
        self._found_up = self._read_alive(kept_alive, "up") or self._alive
        self._cut = isinstance(kept_alive, dict) and kept_alive.get("cut") is True
        self._up: datetime | None = None
        self._left_too: timedelta | None = None

    @staticmethod
    def _read_alive(raw: Any, key: str = "at") -> datetime | None:
        """The stored time Cadence was last there (`up`: when it last ran, cut off). One that cannot be read is none: nothing is
        judged against it."""
        try:
            return datetime.fromisoformat(raw[key]).astimezone(UTC)
        except (KeyError, TypeError, ValueError):
            return None

    def connected(self, now: datetime) -> None:
        """Home Assistant is there, after a start or a loss of the connection: the next tick judges for how long Cadence was away."""
        self._back_at = now.astimezone(UTC)

    def look_went_out(self) -> None:
        """A look has gone out since the connection: none is sent for the outage before it, however long that turns out to be."""
        if self.ha.connected.is_set():
            self._back_at = self.resend = self._found_alive = self._first_judging = self._left_too = None

    def let_go(self) -> None:
        """The lights are someone's now: no look is sent again for the outage."""
        self.resend = self._first_judging = None

    def dealt_with(self, here: bool) -> None:
        """The sends of a tick are over (`here`: it was connected from its beginning). With no look waiting the outage is dealt
        with: its look went out, or something stopped it on the tick it was due, for good. (With the first judging still kept,
        the host's clock may yet be put right.)"""
        if here and self.resend is None:
            self._left_too, self._cut = None, self._cut and self._first_judging is not None

    def stopping(self) -> None:
        """The last write, when the add-on stops: the last connected tick's time, not the time now, so that an outage no tick has
        judged yet, or whose look still waits, is judged at the next start."""
        if self.resend is None and self.ask.settings().resend_after_minutes is not None:
            self._write_alive()

    def note_alive(self, s: Settings) -> None:
        """A tick that was connected to Home Assistant from beginning to end is over: an outage counts from here. Kept only by
        a storyline that sends its look again after one (`resend_after_minutes`), and written at most once a minute; not
        written while a look still waits to be sent after the last one, so that a restart meanwhile finds that outage. With
        the setting off what was kept goes, so that it is no outage when the setting is switched on again days later. In
        UTC: the clocks going forward are not an hour away."""
        if s.resend_after_minutes is None:
            if self._alive is not None:
                self.store.delete(KIND_RUNTIME, "alive")
                self._alive = self._alive_saved = None
            return
        self._alive = self.ask.now().astimezone(UTC)
        saved = self._alive_saved
        if self.resend is None and (saved is None or not timedelta(0) <= self._alive - saved < ALIVE_EVERY):  # (a clock set back: written at once)
            self._write_alive()

    def note_up(self, s: Settings) -> None:
        """A tick is over and Cadence runs, while the time it was last there stands still: Home Assistant is away, or a look waits
        to be sent after an outage. For a storyline that sets the lights left alone right after a power cut that is kept beside
        that time, at most once a minute (the next connected tick's time replaces both), so that a restart meanwhile counts its
        own stop alone; and whether a power cut is still to be dealt with (`cut`), which the restart then does."""
        if not self.sees_to_left_alone(s) or self._alive is None or self._alive_saved is None:
            return
        now = self.ask.now().astimezone(UTC)
        if self._up is not None and timedelta(0) <= now - self._up < ALIVE_EVERY:
            return
        at = self._alive_saved if self.resend is not None else self._alive
        self.store.put(KIND_RUNTIME, "alive", {"at": at.isoformat(), "up": now.isoformat(), **({"cut": True} if self._cut else {})})
        self._up, self._alive_saved = now, at

    def _write_alive(self) -> None:
        if self._alive is not None and self._alive != self._alive_saved:
            self.store.put(KIND_RUNTIME, "alive", {"at": self._alive.isoformat()})
            self._alive_saved, self._up = self._alive, None

    def look_again(
        self, s: Settings, now: datetime, look: Variant | None, *, mono: float, here: bool, ended: bool, judging: bool
    ) -> str | None:
        """The tick's step for sending the running chapter's look again after an outage: "Back after 42 minutes: " on the tick
        that is to send it, else None. The first tick connected to Home Assistant from its beginning (`here`) after a start or a
        lost connection judges for how long Cadence was away, once. The look then waits while Home Assistant does not know the
        state of one of its keypad LEDs (it answers before it has loaded the keypads, after a power cut above all), or while a
        change on a chapter that puts its lights back is judged (`judging`), but not longer than `RESEND_WAIT` after the
        connection. What sends a look, or has one to send, meanwhile ends it: `ended`, a hold begun (`hold.begin`), any look that
        goes out (`Sender.apply`). The fade back's own limits are the tick's, asked when it is due: what stops it then stops it for
        good. Cut off again while it waits, the five minutes start again and it keeps the longer time away. A look only
        noted was never on: nothing waits, and nothing holds back the look that then comes by its own path.

        A host with no clock battery finds the right time only after a while. When the clock is put forward soon after a
        start, that judging is done once more, with the time that tick would have read by the clock as it now is
        (`_clock_put_forward`; `mono`: the monotonic clock at `now`), unless one of the above has ended the matter since.

        Beside each judging of a start it is asked for how long Cadence itself was stopped (`_look_at_stop`): after a power cut
        the look that comes up sets the lights left alone right too (`_left_too`)."""
        now = now.astimezone(UTC)
        if self._found_alive is not None:
            self._look_at_stop(s, self._found_up, now, mono)
        if here and self._back_at is not None:
            since, self._back_at = self._back_at, None
            self._judged_away(self._away_for(s, self._alive, now), since)
            if self._found_alive is not None:
                up = self._found_up or self._found_alive
                self._first_judging, self._found_alive = FirstJudging(self._found_alive, up, since, now, mono), None
            elif self._first_judging is not None:
                self._first_judging = replace(self._first_judging, since=since)
        again = self._clock_put_forward(now, mono) if here else None
        if again is not None:
            first, ahead = again
            # (the connection by the clock as it now is, never later than now: it may have come after the clock was put right)
            self._judged_away(self._away_for(s, first.alive, first.at + ahead), min(first.since + ahead, now))
            self._look_at_stop(s, first.up, first.at + ahead, first.mono)
        if self._cut and self.resend is not None:
            self._left_too = self.resend.away
        if ended or (self.look_on.record or {}).get("noted") or s.resend_after_minutes is None:
            self.resend = self._first_judging = None
        if self.resend is None or not here:
            return None
        waits = judging or self._keypads_unknown(look)
        if waits and timedelta(0) <= now - self.resend.since < RESEND_WAIT:
            return None
        away, self.resend = self.resend.away, None
        self._first_judging = None  # asked once
        return self._back_after(away)

    def _judged_away(self, away: timedelta | None, since: datetime) -> None:
        """An outage was judged: `away` long, or none. The look waits from the connection at `since`; one that waits already
        keeps the longer time away."""
        if self.resend is not None:
            away = max(self.resend.away, away or self.resend.away)
        self.resend = Resend(away, since) if away is not None else None

    @staticmethod
    def _away_for(s: Settings, alive: datetime | None, now: datetime) -> timedelta | None:
        """How long Cadence was away, when that is longer than the setting says: from `alive`, the end of the last tick
        connected to Home Assistant, to `now`, whether it was stopped or cut off. None when it was not, when the setting is off
        or no time was kept to judge by (it was switched on since), or when the clock has gone backwards."""
        if s.resend_after_minutes is None or alive is None:
            return None
        away = now - alive
        return away if away > timedelta(minutes=s.resend_after_minutes) else None

    @staticmethod
    def _back_after(away: timedelta) -> str:
        minutes = int(away / timedelta(minutes=1) + 0.5)
        if minutes >= 120:
            return f"Back after {int(minutes / 60 + 0.5)} hours: "
        return f"Back after {minutes} minute{'' if minutes == 1 else 's'}: "

    def _clock_put_forward(self, now: datetime, mono: float) -> tuple[FirstJudging, timedelta] | None:
        """The first judging after the start, to be done again, and how far the clock was put forward since: once, when that is
        more than `CLOCK_JUMP` within `CLOCK_WITHIN` of the start. The host's clock was behind then, so that judging saw no
        outage, or a shorter one. `now` is UTC (the clocks going forward are no jump), and a clock put back is none."""
        first = self._first_judging
        if first is None:
            return None
        ahead = now - first.at - timedelta(seconds=mono - first.mono)
        in_time = mono - self._began <= CLOCK_WITHIN.total_seconds()
        if in_time and ahead <= CLOCK_JUMP:
            return None
        self._first_judging = None
        return (first, ahead) if in_time else None

    def _keypads_unknown(self, look: Variant | None) -> bool:
        """Whether Home Assistant does not know the state of an LED of one of the look's keypad scenes."""
        scenes = self.ask.scenes()
        links = [ln for sid in (look.scene_ids if look else ()) if sid in scenes for ln in scenes[sid].ha_scenes]
        return any(self.ha.is_on(ln.led_entity) is None for ln in links if ln.led_entity)

    def _long_stop(self, s: Settings, up: datetime | None, now: datetime, mono: float) -> bool:
        """Whether Cadence itself was stopped for longer than the minutes: from when it last ran (`up`) to its start, which is
        `now` less the time it had run by then (`mono`, the monotonic clock at `now`). However long Home Assistant was away
        before the stop, or takes to answer after the start, is not part of it."""
        return self.sees_to_left_alone(s) and self._away_for(s, up, now - timedelta(seconds=mono - self._began)) is not None

    def _look_at_stop(self, s: Settings, up: datetime | None, now: datetime, mono: float) -> None:
        """Take note of a long stop before this start (`_long_stop`): a power cut, as far as Cadence can tell. Every mark of the
        lights left alone from before it is then nobody's, and the look that comes up sets them right."""
        if self._long_stop(s, up, now, mono):
            self._cut = True
            self.lamps.power_was_cut()

    @staticmethod
    def sees_to_left_alone(s: Settings) -> bool:
        """Whether the storyline has the lights left alone set right too after a power cut."""
        return s.resend_after_minutes is not None and s.resend_left_alone

    def may_be_set_right(self) -> bool:
        """Whether a look that sets the lights left alone right may still come up after this start, so that nothing is said yet of
        those found away from it: a power cut is still to be dealt with. Or the machine had been up for minutes only when
        Cadence started (the monotonic clock counts from its boot): its clock may be behind, a stop then reads as a short one,
        and that is known when the clock is put right, or after `CLOCK_WITHIN`."""
        s = self.ask.settings()
        if not self.sees_to_left_alone(s):
            return False
        starting = self._found_alive is not None
        if self._cut or (starting and self._long_stop(s, self._found_up, self.ask.now().astimezone(UTC), self.ask.monotonic())):
            return True
        return self._began < CLOCK_WITHIN.total_seconds() and (starting or self._first_judging is not None)

    def left_alone_too(self, s: Settings) -> timedelta | None:
        """Asked as a look goes out: how long the outage was, when that look sets the lights left alone right too, else None.
        A look that goes out before any tick has judged the outage (one the tick that connected part-way brings up, or one
        applied by hand) has it judged here: no tick will."""
        if not self.sees_to_left_alone(s) or not self.ha.connected.is_set():
            return None
        if self._left_too is None and self._found_alive is not None:
            now = self.ask.now().astimezone(UTC)
            self._look_at_stop(s, self._found_up, now, self.ask.monotonic())
            return self._away_for(s, self._found_alive, now) if self._cut else None
        return self._left_too

    def set_left_right(self, away: timedelta) -> None:
        """The look that comes up after a power cut, just before its lamps are sent: the marks of the lights left alone that are
        nobody's since the cut are forgotten, so the look takes them. Said once, by a storyline that leaves any alone. In a dry
        run nothing is sent, so nothing changes: what would be is said."""
        dry = self.ask.dry_run()
        if any(g.leave_alone and g.entities for g in self.ask.lamp_groups()):
            did = "would be set right too (dry run)" if dry else "are set right too"
            self.tell.log("info", "chapter", f"{self._back_after(away)}the lights left alone {did}")
        if not dry:
            self.lamps.set_right()
