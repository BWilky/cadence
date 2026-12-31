"""The status of this moment, whole: what the pages are told and the entities are made from."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import TYPE_CHECKING

from ...ha.client import HAClient
from ...models import AwayPeriod, EngineStatus, PresenceConfig, ResolvedChapter, Settings, Template, Variant
from ..by_hand.hold import Hold
from ..by_hand.look_watch import LookWatch
from ..by_hand.telling import ChangeTelling
from ..day.decision import DayDecision
from ..pause import Paused
from ..schedule import has_own_end
from ..sensors import Sensors
from ..sky import SkyReading
from ..ties import Asks, Place
from ..today import Today

if TYPE_CHECKING:
    from ..engine import Beneath, Found, Running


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
        self.sky = sky  # the light as last read
        self.paused = paused
        self.fading_out = fading_out  # whether the running chapter is fading out to the default beneath
        self.chapter_hold = chapter_hold  # a chapter that keeps the next one waiting
        self.presence_status = presence_status
        self.away_status = away_status
        self.away_period = away_period
        self.day_label = day_label

    def now(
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
    ) -> EngineStatus:
        """The status as this tick leaves the building, but for what `Engine._tell` adds. `pcfg`: the day's settings while it runs only when
        occupied."""
        t = found.today
        st = self._build(
            t,
            run,
            variant,
            tmpl=tmpl,
            chapters=found.chapters,
            nxt=found.nxt,
            motion=motion,
            motion_entity=motion_entity,
            occupied=occupied,
        )
        if found.beneath is not None:
            self._beneath(st, found.beneath)
        st.closing = self.ask.applied()["closing"] if self.fading_out() else None  # (as this tick leaves it)
        st.occupied_reason = occupied_reason  # type: ignore[assignment]
        st.sky["held"] = held
        st.carried = run is not None and run.carried
        st.carry_over = found.carry_over
        st.chapter_hold = self.chapter_hold()
        st.presence = self.presence_status(pcfg, t.s, t.now) if pcfg else None
        st.away = self.away_status(t.s, t.now, t.day)
        return st

    def _build(
        self,
        t: Today,
        run: Running | None,
        variant: Variant | None,
        *,
        tmpl: Template | None,
        chapters: list[ResolvedChapter],
        nxt: ResolvedChapter | None,
        motion: bool | None,
        motion_entity: str | None,
        occupied: bool,
    ) -> EngineStatus:
        day, s = t.day, t.s
        current = run.row if run is not None else None
        scenes = self.ask.scenes()
        chosen = [scenes[sid] for sid in (variant.scene_ids if variant else []) if sid in scenes]
        decision = self.decision.decide(day, s, self.ask.plan(day))
        if self.ask.away_look():
            period = self.away_period(day)
            until = f" until {self.day_label(date.fromisoformat(period.end))}" if period else ""
            decision = {"kind": "away", "reason": f"Away mode{until}"}
        sun_attrs = (self.ha.states.get("sun.sun") or {}).get("attributes") or {}
        sunrise = sunset = None
        if self.place.sun():
            sr = self.place.sun().event(day, "sunrise")
            ss = self.place.sun().event(day, "sunset")
            sunrise = sr.isoformat() if sr else None
            sunset = ss.isoformat() if ss else None
        fading = [
            {"led": led, "want": "on", "until": datetime.fromtimestamp(until, self.place.tz()).isoformat()}
            for led, until in self.look_watch.waiting()
        ]
        sky = self.sky()
        return EngineStatus(
            ha_connected=self.ha.connected.is_set(),
            dry_run=self.ask.dry_run(),
            now=t.now.isoformat(),
            timezone=str(self.place.tz()),
            date=day.isoformat(),
            template_id=tmpl.id if tmpl else None,
            template_name=tmpl.name if tmpl else None,
            template_kind=decision["kind"],
            template_reason=decision["reason"],
            chapter=(
                {
                    "id": current.chapter_id,
                    "name": current.name,
                    "start": current.start,
                    "fade_minutes": current.fade_minutes,
                    "color": current.color,
                    "note": current.note,
                    "kind": current.kind,
                    # Only for a chapter with an end: when it ends (None while a waiting end has not come), for the pages.
                    **({"end": current.end, "end_pending": current.end_pending} if has_own_end(current) else {}),
                }
                if current
                else None
            ),
            variant=({"key": variant.key, "label": variant.label} if variant else None),
            scenes=[{"id": c.id, "name": c.name, "color": c.color} for c in chosen],
            next_chapter=(
                {"id": nxt.chapter_id, "name": nxt.name, "at": nxt.start or nxt.nominal, "pending_condition": nxt.pending_condition, "kind": nxt.kind}
                if nxt
                else None
            ),
            sky={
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
            },
            motion={
                "active": motion,
                "entity": motion_entity,
                "last_on": (
                    datetime.fromtimestamp(self.sensors.motion_last_on[motion_entity], self.place.tz()).isoformat()
                    if motion_entity and motion_entity in self.sensors.motion_last_on
                    else None
                ),
            },
            asleep=t.asleep,
            occupied=occupied,
            hold=self.hold.record,
            paused=self.paused().shown() if self.paused() is not None else None,
            sun={
                "sunrise": sunrise,
                "sunset": sunset,
                "elevation": sun_attrs.get("elevation"),
                "next_setting": sun_attrs.get("next_setting"),
                "next_rising": sun_attrs.get("next_rising"),
            },
            fading=fading,
            # Today's own rows: a row marked after midnight starts tomorrow, and the installed cards would draw it at the
            # start of today. Those rows are `after_midnight`, which a status of a day that marks none does not carry.
            timeline=[r for r in chapters if not r.tail],
            after_midnight=[r for r in chapters if r.tail],
            last_apply=self.ask.applied(),
            hand_change=self.telling.hand_change,
        )

    @staticmethod
    def _beneath(st: EngineStatus, beneath: Beneath) -> None:
        """The default on the status: `beneath` names the day's default; while the default runs, the chapter
        is marked as it (`beneath: True`); while a chapter whose end comes first runs, the next chapter is the default."""
        st.beneath = beneath.info
        if beneath.running is not None and st.chapter is not None:
            st.chapter["beneath"] = True
        if beneath.next is not None:
            st.next_chapter = dict(beneath.next)
