"""The status of this moment, whole: what the pages are told and the entities are made from."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import TYPE_CHECKING

from ...ha.client import HAClient
from ...models import AwayPeriod, EngineStatus, PresenceConfig, Settings, Template, Variant
from ..by_hand.hold import Hold
from ..by_hand.look_watch import LookWatch
from ..by_hand.telling import ChangeTelling
from ..day.decision import DayDecision
from ..pause import Paused
from ..schedule import has_own_end
from ..sensors import Sensors
from ..sky import SkyReading
from ..ties import Asks, Place
from .day_journal import DayJournal
from .days_ahead import DaysAhead

if TYPE_CHECKING:
    from ..timetable.found import Found, Running


class Status:
    def __init__(
        self,
        ha: HAClient,
        ask: Asks,
        place: Place,
        *,
        sensors: Sensors,
        decision: DayDecision,
        look_watch: LookWatch,
        hold: Hold,
        telling: ChangeTelling,
        day_journal: DayJournal,
        days_ahead: DaysAhead,
        sky: Callable[[], SkyReading | None],
        paused: Callable[[], Paused | None],
        fading_out: Callable[[], bool],
        chapter_hold: Callable[[], dict | None],
        presence_status: Callable[[PresenceConfig, Settings, datetime], dict],
        away_status: Callable[[Settings, datetime, date], dict],
        away_period: Callable[[date], AwayPeriod | None],
        day_label: Callable[[date], str],
    ) -> None:
        self.ha = ha
        self.ask = ask
        self.place = place
        self.sensors = sensors
        self.decision = decision
        self.look_watch = look_watch
        self.hold = hold
        self.telling = telling
        self.day_journal = day_journal
        self.days_ahead = days_ahead
        self.sky = sky  # the light as last read
        self.paused = paused
        self.fading_out = fading_out  # whether the running chapter is fading out to the default beneath
        self.chapter_hold = chapter_hold  # a chapter that keeps the next one waiting
        self.presence_status = presence_status
        self.away_status = away_status
        self.away_period = away_period
        self.day_label = day_label

    def make(
        self,
        found: Found,
        run: Running | None,
        variant: Variant | None,
        *,
        tmpl: Template | None,
        motion: bool | None,
        motion_entity: str | None,
        occupied: bool,
        occupied_reason: str,
        held: str | None,
        pcfg: PresenceConfig | None,
        transition: dict | None,
        left_in: str,
    ) -> EngineStatus:
        """The status as this tick leaves the building. `pcfg`: the day's settings while it runs only when occupied. `left_in`: the
        band the journal's new events are stamped with, which is done here, once the rest is made: the status shows them so."""
        t = found.today
        day, s = t.day, t.s
        current, beneath = run.row if run is not None else None, found.beneath
        scenes = self.ask.scenes()
        chosen = [scenes[sid] for sid in (variant.scene_ids if variant else []) if sid in scenes]
        kind, reason = self._decided(day, s)
        chapter = next_chapter = None
        if current:
            chapter = {
                "id": current.chapter_id,
                "name": current.name,
                "start": current.start,
                "fade_minutes": current.fade_minutes,
                "color": current.color,
                "note": current.note,
                "kind": current.kind,
                # Only for a chapter with an end: when it ends (None while a waiting end has not come), for the pages.
                **({"end": current.end, "end_pending": current.end_pending} if has_own_end(current) else {}),
                # Only while the default runs.
                **({"beneath": True} if beneath is not None and beneath.running is not None else {}),
            }
        if beneath is not None and beneath.next is not None:
            next_chapter = dict(beneath.next)  # a chapter whose end comes first runs: the default is next
        elif found.nxt:
            nxt = found.nxt
            next_chapter = {
                "id": nxt.chapter_id,
                "name": nxt.name,
                "at": nxt.start or nxt.nominal,
                "pending_condition": nxt.pending_condition,
                "kind": nxt.kind,
            }
        st = EngineStatus(
            ha_connected=self.ha.connected.is_set(),
            dry_run=self.ask.dry_run(),
            now=t.now.isoformat(),
            timezone=str(self.place.tz()),
            date=day.isoformat(),
            template_id=tmpl.id if tmpl else None,
            template_name=tmpl.name if tmpl else None,
            template_kind=kind,
            template_reason=reason,
            chapter=chapter,
            variant=({"key": variant.key, "label": variant.label} if variant else None),
            scenes=[{"id": c.id, "name": c.name, "color": c.color} for c in chosen],
            next_chapter=next_chapter,
            beneath=beneath.info if beneath is not None else None,  # the day's default
            sky={**self._light(s), "held": held},
            motion={"active": motion, "entity": motion_entity, "last_on": self._last_on(motion_entity)},
            asleep=t.asleep,
            occupied=occupied,
            occupied_reason=occupied_reason,
            hold=self.hold.record,
            paused=self.paused().shown() if self.paused() is not None else None,
            sun=self._sun(day),
            fading=[
                {"led": led, "want": "on", "until": datetime.fromtimestamp(until, self.place.tz()).isoformat()}
                for led, until in self.look_watch.waiting()
            ],
            # Today's own rows: a row marked after midnight starts tomorrow, and the installed cards would draw it at the
            # start of today. Those rows are `after_midnight`, which a status of a day that marks none does not carry.
            timeline=[r for r in found.chapters if not r.tail],
            after_midnight=[r for r in found.chapters if r.tail],
            carried=run is not None and run.carried,
            carry_over=found.carry_over,
            chapter_hold=self.chapter_hold(),
            closing=self.ask.applied()["closing"] if self.fading_out() else None,
            last_apply=self.ask.applied(),
            hand_change=self.telling.hand_change,
            presence=self.presence_status(pcfg, s, t.now) if pcfg else None,
            away=self.away_status(s, t.now, day),
            transition=transition,
        )
        st.events, st.events_dropped = self.day_journal.close(t.now, left_in)
        st.tomorrow = self.days_ahead.tomorrow_or_none(day, s)
        return st

    def _decided(self, day: date, s: Settings) -> tuple[str, str]:
        """How the template that runs was chosen, and why. The day is judged on away lights too: that asks for the calendars it reads."""
        decision = self.decision.decide(day, s, self.ask.plan(day))
        if self.ask.away_look():
            period = self.away_period(day)
            return "away", "Away mode" + (f" until {self.day_label(date.fromisoformat(period.end))}" if period else "")
        return decision.kind, decision.reason

    def _light(self, s: Settings) -> dict:
        sky = self.sky()
        return {
            "state": sky.state if sky else None,
            "level": sky.level if sky else None,
            "name": sky.name if sky else None,
            "mode": sky.mode if sky else None,
            "sensor": sky.sensor if sky else None,
            "smoothed": sky.smoothed if sky else None,
            "lux": sky.lux if sky else None,
            "elevation": sky.elevation if sky else None,
            "reason": sky.reason if sky else "",
            "weather": self.ha.state(s.sky.weather_entity) if s.sky.weather_entity else None,
            "lux_entity": s.sky.lux_entity,
        }

    def _last_on(self, motion_entity: str | None) -> str | None:
        at = self.sensors.motion_last_on.get(motion_entity) if motion_entity else None
        return datetime.fromtimestamp(at, self.place.tz()).isoformat() if at is not None else None

    def _sun(self, day: date) -> dict:
        sun, attrs = self.place.sun(), (self.ha.states.get("sun.sun") or {}).get("attributes") or {}
        sunrise, sunset = (sun.event(day, "sunrise"), sun.event(day, "sunset")) if sun else (None, None)
        return {
            "sunrise": sunrise.isoformat() if sunrise else None,
            "sunset": sunset.isoformat() if sunset else None,
            "elevation": attrs.get("elevation"),
            "next_setting": attrs.get("next_setting"),
            "next_rising": attrs.get("next_rising"),
        }
