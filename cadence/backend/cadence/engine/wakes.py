"""Which changes in Home Assistant the tick must hear of at once."""

from __future__ import annotations

import logging

from .by_hand.hands import HandWatch
from .by_hand.keypad_changes import KeypadChanges
from .by_hand.lamp_changes import LampChanges
from .by_hand.look_watch import LookWatch
from .day.rows import DayRows
from .overlays.away import AwayMode
from .overlays.only_occupied import OnlyOccupied
from .schedule import add_days
from .sensors import Sensors
from .ties import Asks, Tells
from .timetable.timetable import Timetable

log = logging.getLogger(__name__)


class Wakes:
    def __init__(
        self,
        ask: Asks,
        tell: Tells,
        *,
        hands: HandWatch,
        sensors: Sensors,
        rows: DayRows,
        timetable: Timetable,
        look_watch: LookWatch,
        keypad_changes: KeypadChanges,
        lamp_changes: LampChanges,
        only_occupied: OnlyOccupied,
        away_mode: AwayMode,
    ) -> None:
        self.ask = ask
        self.tell = tell
        self.hands = hands
        self.sensors = sensors
        self.rows = rows
        self.timetable = timetable
        self.look_watch = look_watch
        self.keypad_changes = keypad_changes
        self.lamp_changes = lamp_changes
        self.only_occupied = only_occupied
        self.away_mode = away_mode

    async def heard(self, entity_id: str, old: dict | None, new: dict | None) -> None:
        if entity_id.startswith(("light.", "switch.")):  # (the watch keeps only the switches of the look that is on)
            try:
                self.hands.note_state(entity_id, old, new)
            except Exception:  # noqa: BLE001 — the watch must never stop the rest of a state change
                log.warning("a light's change could not be noted: %s", entity_id, exc_info=True)
        lamp = self.lamp_changes.reported(entity_id, old, new)
        if lamp and entity_id in self.only_occupied.off_lamps and ((old or {}).get("state") == "on") != ((new or {}).get("state") == "on"):
            self.tell.wake()  # on or off: the building may have gone dark, or stopped being dark
        s = self.ask.settings()
        watched = {s.sky.lux_entity, s.asleep_entity, "sun.sun"}
        for rule in s.rules:
            for c in rule.conditions:
                if c.live and c.entity_id:
                    watched |= self.sensors.members(c.entity_id, s)
        today = self.ask.now().date()
        yday = add_days(today, -1)
        running = self.rows.chapters_for(today, s, live=True) + self.rows.chapters_for(yday, s, live=True) if self.away_mode.look() else []
        chapters = self.rows.chapters_for(today, s) + self.rows.chapters_for(yday, s) + running
        for ch in chapters:
            if ch.start.kind == "sensor" and ch.start.entity_id:
                watched |= self.sensors.members(ch.start.entity_id, s)
            if ch.hold:
                watched |= self.sensors.members(ch.hold.entity_id, s)
            if ch.end is not None and ch.end.kind in ("sensor", "quiet") and ch.end.entity_id:
                watched |= self.sensors.members(ch.end.entity_id, s)
        # The motion sensors, each an entity or a Cadence group: the global one, the chapters' (yesterday's, which may still run,
        # too) and the defaults', as `timetable.what_runs` last found them. Someone seen is remembered here, between two ticks.
        for ref in {s.motion_entity, *(ch.motion_entity for ch in chapters), *self.timetable.watch}:
            members = self.sensors.members(ref, s)
            watched |= members
            if entity_id in members and new and new.get("state") == "on" and self.sensors.seen(ref, s).on:
                self.sensors.saw_someone(ref)
        if self.look_watch.knows(entity_id):
            self.keypad_changes.led_changed(entity_id, old, new)
            self.tell.wake()
            return
        if entity_id in self.only_occupied.members:
            p = self.only_occupied.record
            if p and p.state == "in_use" and "on" in ((old or {}).get("state"), (new or {}).get("state")):
                p.last_activity = self.ask.now().isoformat()  # someone was there until this moment, or is there now
            self.tell.wake()
            return
        if entity_id in self.away_mode.members:
            a = self.away_mode.record
            if a and a.state == "visit" and "on" in ((old or {}).get("state"), (new or {}).get("state")):
                a.last_activity = self.ask.now().isoformat()
            self.tell.wake()
            return
        if entity_id in watched:
            self.tell.wake()
            return
