"""The one record kept over a restart, read and saved whole."""

from __future__ import annotations

from ..store import KIND_RUNTIME, Store
from ..storylines import StorylineStore
from .by_hand.hold import Hold
from .by_hand.telling import ChangeTelling
from .day.fixed_day import FixedDay
from .day.rules_today import RulesToday
from .daylight import Daylight
from .overlays.away import AwayMode
from .overlays.only_occupied import OnlyOccupied
from .overlays.switch import Switch
from .place import Place
from .sending.chapter_music import ChapterMusic
from .sending.lamp_runner import LampRunner
from .sending.look_on import LookOn
from .timetable.remembered import Remembered

# Not written while there is nothing to say, so that a site that does not use them has the record it always had.
WHILE_THERE_IS_ONE = {"ended", "early", "hand_seen", "calendar_says", "judged_on", "dry_hold", "pause", "handover"}


class Kept:
    def __init__(
        self,
        store: Store | StorylineStore,
        *,
        look_on: LookOn,
        hold: Hold,
        telling: ChangeTelling,
        remembered: Remembered,
        rules_today: RulesToday,
        fixed_day: FixedDay,
        switch: Switch,
        chapter_music: ChapterMusic,
        only_occupied: OnlyOccupied,
        away_mode: AwayMode,
        lamps: LampRunner,
        daylight: Daylight,
        place: Place,
    ) -> None:
        self.store = store
        self.look_on = look_on
        self.hold = hold
        self.telling = telling
        self.remembered = remembered
        self.rules_today = rules_today
        self.fixed_day = fixed_day
        self.switch = switch
        self.chapter_music = chapter_music
        self.only_occupied = only_occupied
        self.away_mode = away_mode
        self.lamps = lamps
        self.daylight = daylight
        self.place = place

    @staticmethod
    def read(store: Store | StorylineStore) -> dict:
        """The record as the last run left it, for each part to take its own from as it is made."""
        return store.get(KIND_RUNTIME, "state") or {}

    def save(self) -> None:
        """Each part's own, under its key and in this order. A key of `WHILE_THERE_IS_ONE` is left out while its part has nothing (None)."""
        applied, transition = self.look_on.stored()
        triggered, released, ended, early = self.remembered.stored()
        hand_seen, judged_on = self.rules_today.stored()
        record = {
            "applied": applied,
            "hold": self.hold.stored(),
            "hand": self.telling.stored(),
            "triggered": triggered,
            "released": released,
            "ended": ended,
            "early": early,
            "hand_seen": hand_seen,
            "calendar_says": self.fixed_day.stored(),
            "judged_on": judged_on,
            "dry_hold": self.hold.stored_dry(),
            "pause": self.switch.stored(),
            "music_failed": self.chapter_music.stored(),
            "handover": self.chapter_music.handover.stored(),
            "presence": self.only_occupied.stored(),
            "away": self.away_mode.stored(),
            "transition": transition,
            "lamps": self.lamps.dump(),
            "sky": self.daylight.stored(),
            "place": self.place.stored(),
        }
        self.store.put(KIND_RUNTIME, "state", {k: v for k, v in record.items() if v is not None or k not in WHILE_THERE_IS_ONE})
        for part in (self.daylight, self.only_occupied, self.away_mode):  # they save again by what was last stored, or when
            part.saved()
