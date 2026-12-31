"""Away: which periods there are, and where the current one stands: the away lights, a visit, or fading back."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from ...ha.client import HAClient
from ...models import AwayConfig, AwayPeriod, AwayRuntime, Settings, Template
from ...store import KIND_AWAY, KIND_TEMPLATE
from ...storylines import StorylineStore
from ..day.decision import DayDecision
from ..place import Place
from ..reporting.day_journal import DayJournal
from ..schedule import add_days, day_label, midnight
from ..sending.actions import LAND_MARGIN_S, MIN_LUTRON_FADE_S
from ..sensors import Sensors
from ..ties import Asks, Tells
from ..today import Moment
from .only_occupied import OnlyOccupied, timeout_minutes
from .switch import Switch

AWAY_EXIT_GRACE_S = 300.0  # "go to away lights now": the least time the sensors are ignored while people walk out


class AwayMode:
    def __init__(
        self,
        stored: dict | None,
        ha: HAClient,
        store: StorylineStore,
        ask: Asks,
        tell: Tells,
        place: Place,
        *,
        primary: bool,
        sensors: Sensors,
        decision: DayDecision,
        switch: Switch,
        only_occupied: OnlyOccupied,
        day_journal: DayJournal,
    ) -> None:
        self.ha = ha
        self.store = store
        self.ask = ask
        self.tell = tell
        self.place = place
        self.primary = primary
        self.sensors = sensors
        self.decision = decision
        self.switch = switch
        self.only_occupied = only_occupied
        self.day_journal = day_journal
        # Where the current away period stands (away lights / a visit / fading back). None outside one.
        self.record: AwayRuntime | None = AwayRuntime(**stored) if stored else None
        self._saved: str | None = None  # its last activity, as last stored
        self.members: set[str] = set()  # the sensors it goes by, while it runs
        self._go = False  # "go to away lights now" was asked for
        self._warned: str | None = None  # why it cannot run although a period has come, as last said

    def stored(self) -> dict | None:
        return self.record.model_dump() if self.record else None

    def saved(self) -> None:
        """The store has taken what `stored` says."""
        self._saved = self.record.last_activity if self.record else None

    def stops(self) -> str | None:
        return "the away lights are coming back" if self.record and self.record.state == "returning" else None  # (keypad LEDs follow them)

    def setup(self, s: Settings) -> tuple[AwayConfig | None, Template | None, str | None]:
        """(settings, the Away template, None) when Away can run, else (None, None, what is missing)."""
        cfg = s.away
        if not cfg.template_id:
            return None, None, "no Away template is chosen"
        raw = self.store.get(KIND_TEMPLATE, cfg.template_id)
        if not raw:
            return None, None, "the Away template no longer exists"
        tmpl = Template(**raw)
        if not any(c.enabled for c in tmpl.chapters):
            return None, None, "the Away template has no chapters"
        if not cfg.sensor:
            return None, None, "no sensor is chosen"
        if cfg.sensor.startswith("group:") and not self.sensors.members(cfg.sensor, s):
            return None, None, "its sensor group is empty or gone"
        if not cfg.timeouts:
            return None, None, "no quiet time is set"
        return cfg, tmpl, None

    def look(self) -> Template | None:
        """The Away template while the building is on away lights (or fading back to them), else None."""
        if not self.record or self.record.state == "visit":
            return None
        tid = self.ask.settings().away.template_id
        raw = self.store.get(KIND_TEMPLATE, tid) if tid else None
        return Template(**raw) if raw else None

    def periods(self) -> list[AwayPeriod]:
        """The current and the coming away periods, soonest first. Ones that are over are dropped."""
        today = self.ask.now().date().isoformat()
        out = []
        for raw in self.store.list(KIND_AWAY):
            p = AwayPeriod(**raw)
            if p.end < today:
                self.store.delete(KIND_AWAY, p.id)
            else:
                out.append(p)
        return sorted(out, key=lambda p: (p.start, p.end))

    def days(self, s: Settings) -> list[AwayPeriod]:
        """The away periods whose days Away will really run on: none while it is not set up."""
        return self.periods() if self.setup(s)[0] else []

    def runs_on(self, day: date, s: Settings) -> Template | None:
        """The Away template on a day Away will run, else None."""
        cfg, tmpl, _ = self.setup(s)
        return tmpl if cfg and self.period_of(day) else None

    def period_of(self, day: date) -> AwayPeriod | None:
        iso = day.isoformat()
        return next((p for p in self.periods() if p.start <= iso <= p.end), None)

    def ask_to_go(self) -> None:
        """ "Go to the away lights now" was asked for: taken on the next tick (`_go`)."""
        self._go = True

    def step(self, moment: Moment) -> dict | None:
        """Advance away lights / a visit / fading back. Returns how the building should change template right
        now ({fade_seconds, prefix}), which the tick carries out like any other template change, else None."""
        day, s, now = moment.day, moment.s, moment.now
        cfg, _, problem = self.setup(s)
        period = self.period_of(day)
        runs = bool(cfg and period)  # a period covers this moment and Away is set up
        self.members = self.sensors.members(cfg.sensor, s) if runs else set()
        if period and not cfg and (self.primary or s.away.template_id):  # (another storyline with no Away template: not covered)
            if self._warned != problem:
                self._warned = problem
                self.tell.log("warning", "away", f"Away is scheduled but {problem}; it is not running")
        else:
            self._warned = None
        go, self._go = self._go, False
        a = self.record
        if not runs:
            return self._finish(s, day, "the period is over" if not period else str(problem)) if a else None
        if not self.ha.connected.is_set() or self.switch.paused is not None:
            return None  # Cadence is not driving the building: the period keeps its place until it is

        st = self.sensors.state(cfg.sensor, s)
        on = True if st == "on" else False if st == "off" else None
        if a is None:
            return self._begins(cfg, s, now, on, period)
        self._sensor(a, on, now)
        if a.state == "visit":
            return self._visit(a, cfg, now, on, go)
        return self._on_away_lights(a, cfg, s, now, on)

    def _begins(self, cfg: AwayConfig, s: Settings, now: datetime, on: bool | None, period: AwayPeriod) -> dict | None:
        """The period begins: the away lights come up, or wait for whoever is here to leave."""
        iso = now.isoformat()
        until = day_label(date.fromisoformat(period.end), self.ask.now())
        if on:
            cause = self.sensors.seen_by(cfg.sensor, s)
            self.record = AwayRuntime(state="visit", since=iso, last_activity=iso, cause=cause)
            self.tell.log("info", "away", f"Away until {until}: someone is here ({cause}); the away lights come up once it has been quiet")
            self.tell.save()
            self.event("visit", cause)  # the away lights wait for them to leave
            return None
        self.record = AwayRuntime(state="away", since=iso, last_activity=iso)
        self.tell.log("info", "away", f"Away until {until} → away lights")
        self.tell.save()
        self.event("started")
        return {"fade_seconds": cfg.fade_back_minutes * 60, "prefix": "Away → "}

    def _sensor(self, a: AwayRuntime, on: bool | None, now: datetime) -> None:
        """The Away sensor is lost, or back: said once."""
        if on is None and not a.sensor_down:
            a.sensor_down = True
            self.tell.log("warning", "away", "The Away sensor is unavailable; the building stays as it is until it is back")
            self.tell.save()
        elif on is not None and a.sensor_down:
            a.sensor_down = False
            if a.state == "visit":
                a.last_activity = now.isoformat()
            self.tell.log("info", "away", "The Away sensor is back")
            self.tell.save()
        self.day_journal.sensor_trouble("away", on is None, now)

    def _visit(self, a: AwayRuntime, cfg: AwayConfig, now: datetime, on: bool | None, go: bool) -> dict | None:
        """Someone is here: until it has been quiet for the timeout, or the away lights are asked for (`go`)."""
        fade = cfg.fade_back_minutes * 60
        if go:
            self.tell.log("info", "away", "Going to the away lights now, as asked")
            return self._go_back(a, now, fade, leaving=True)
        if on:
            a.last_activity = now.isoformat()
            if self._saved is None or (now - datetime.fromisoformat(self._saved)).total_seconds() >= 60:
                self.tell.save()
            return None
        if on is None:
            return None
        limit = timeout_minutes(cfg.timeouts, now.time())
        if now >= datetime.fromisoformat(a.last_activity) + timedelta(minutes=limit):
            over = f" over {cfg.fade_back_minutes:g} min" if fade >= MIN_LUTRON_FADE_S else ""
            self.tell.log("info", "away", f"Quiet for {limit:g} min → back to the away lights{over}")
            return self._go_back(a, now, fade, leaving=False)
        return None

    def _on_away_lights(self, a: AwayRuntime, cfg: AwayConfig, s: Settings, now: datetime, on: bool | None) -> dict | None:
        """On the away lights, or on the way back to them: until someone is seen."""
        iso = now.isoformat()
        leaving = bool(a.exit_until and now < datetime.fromisoformat(a.exit_until))
        if on and not leaving:
            cause = self.sensors.seen_by(cfg.sensor, s)
            a.state, a.since, a.last_activity, a.cause, a.fade_ends, a.exit_until = "visit", iso, iso, cause, None, None
            self.tell.log("info", "away", f"Away: someone is here ({cause})")
            self.tell.save()
            self.event("visit", cause)
            return {"fade_seconds": 0.0, "prefix": f"Someone is here ({cause}) → "}
        if a.state == "returning" and (a.fade_ends is None or now >= datetime.fromisoformat(a.fade_ends)):
            a.state, a.since, a.fade_ends = "away", iso, None
            self.tell.save()
        return None

    def _go_back(self, a: AwayRuntime, now: datetime, fade: float, *, leaving: bool) -> dict:
        a.state, a.since, a.cause = "returning", now.isoformat(), ""
        a.fade_ends = (now + timedelta(seconds=fade + LAND_MARGIN_S)).isoformat()
        a.exit_until = (now + timedelta(seconds=max(fade, AWAY_EXIT_GRACE_S))).isoformat() if leaving else None
        self.tell.save()
        self.event("returning")
        # Not a `transition`: the fade back has its own state (`returning`, the `fading` band), as the fade-off has.
        return {"fade_seconds": fade, "prefix": "Back to away lights → ", "transition": False}

    def event(self, what: str, cause: str | None = None) -> None:
        """Journal a step of the away period. `marks["away_step"]` is the last step recorded, so a period
        ended early is one `ended`, not a second one when the next tick hands the building back."""
        if not self.day_journal.live:
            return
        marks = self.day_journal.record.marks
        if what == "ended" and marks.get("away_step") == "ended":
            return
        marks["away_step"] = what
        self.tell.event("away", what=what, cause=cause)

    def _finish(self, s: Settings, day: date, why: str) -> dict | None:
        """The away period is over (or can no longer run): hand the building back to the day's own template."""
        a, self.record = self.record, None
        self.tell.log("info", "away", f"Away ended: {why}")
        self.tell.save()
        if a is not None:
            self.event("ended", why)
        if a is None or a.state == "visit":
            return None  # someone is there, on the day's own template already
        if self.only_occupied.config(self.decision.template_for(day, s), self.ask.plan(day), s):
            return None  # the day runs only when occupied: its own timeout takes the lights off an empty building
        return {"fade_seconds": s.away.fade_back_minutes * 60, "prefix": "Away ended → "}

    def shown(self, moment: Moment) -> dict:
        """Away mode for the status entity, the cards and the app: whether it is set up, the queue of
        periods, and where the running period stands."""
        s, now, day = moment.s, moment.now, moment.day
        cfg, tmpl, problem = self.setup(s)
        today = day.isoformat()
        periods = self.periods()
        a = self.record
        out: dict = {
            "configured": cfg is not None,
            "active": a is not None,
            "state": a.state if a else None,
            "periods": [{"id": p.id, "start": p.start, "end": p.end, "note": p.note, "current": p.start <= today <= p.end} for p in periods],
            "problem": problem,
        }
        if not cfg or not tmpl:
            return out
        limit = timeout_minutes(cfg.timeouts, now.time())
        out.update(
            template=tmpl.name,
            template_id=tmpl.id,
            sensor=self.sensors.label(cfg.sensor, s),
            timeout_minutes=limit,
            fade_back_minutes=cfg.fade_back_minutes,
        )
        period = next((p for p in periods if p.start <= today <= p.end), None)
        if not a or not period:
            return out
        normal = self.decision.template_for(day, s)
        active = self.sensors.state(cfg.sensor, s) == "on"
        back_at = None
        if a.state == "visit" and not active and not a.sensor_down:
            back_at = (datetime.fromisoformat(a.last_activity) + timedelta(minutes=limit)).isoformat()
        out.update(
            since=a.since,
            period={"id": period.id, "start": period.start, "end": period.end, "note": period.note},
            until=midnight(add_days(date.fromisoformat(period.end), 1), self.place.tz()).isoformat(),
            # what someone walking in gets today: the day's own template (None on a day with its own chapters)
            normal_template=normal.name if normal else None,
            normal_template_id=normal.id if normal else None,
            normal_template_kind=self.decision.decide(day, s, self.ask.plan(day)).kind,  # custom, rule, default, own or none
            sensor_active=active,
            sensor_down=a.sensor_down,
            back_at=back_at,  # when the away lights return if it stays quiet
            fade_ends_at=a.fade_ends if a.state == "returning" else None,
            cause=a.cause,
        )
        return out
