"""The one record kept over a restart, read and saved whole."""

from __future__ import annotations

from ..store import KIND_RUNTIME, Store
from ..storylines import StorylineStore
from .by_hand.hold import Hold
from .by_hand.telling import ChangeTelling
from .day.fixed_day import FixedDay
from .day.rules_today import RulesToday
from .daylight import Daylight
from .lamp_runner import LampRunner
from .overlays.away import AwayMode
from .overlays.only_occupied import OnlyOccupied
from .overlays.switch import Switch
from .place import Place
from .sending.chapter_music import ChapterMusic
from .sending.look_on import LookOn
from .timetable.remembered import Remembered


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
        ended = {"ended": self.remembered.ended} if self.remembered.ended else {}  # (none: the record is as 0.22.0 wrote it)
        dry = {"dry_hold": self.hold.dry} if self.hold.in_dry_run() else {}
        off = {"pause": self.switch.stored()} if self.switch.paused is not None else {}  # (none: Cadence is on, as before)
        self.store.put(
            KIND_RUNTIME,
            "state",
            {
                "applied": self.look_on.record,
                "hold": self.hold.stored(),
                "hand": self.telling.hand_change,
                "triggered": self.remembered.triggered,
                "released": self.remembered.released,
                **ended,
                **self.rules_today.kept_switches(),
                **self.fixed_day.kept_words(),
                **self.rules_today.kept_judged_on(),
                **dry,
                **off,
                "music_failed": self.chapter_music.failed,
                "presence": self.only_occupied.stored(),
                "away": self.away_mode.stored(),
                "transition": self.look_on.transition,
                "lamps": self.lamps.dump(),
                "sky": self.daylight.sky.dump(),
                "place": self.place.where,
            },
        )
        self.daylight.saved = self.daylight.sky.dump()
        self.only_occupied.saved = self.only_occupied.record.last_activity if self.only_occupied.record else None
        self.away_mode.saved = self.away_mode.record.last_activity if self.away_mode.record else None
