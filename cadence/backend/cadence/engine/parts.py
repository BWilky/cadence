"""Makes the parts round the engine and ties them together. The only file besides `services/` that sees the engine: it is not a part."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from ..storylines import SwitchedByHand
from .by_hand.hands import HandWatch
from .by_hand.hold import Hold
from .by_hand.keypad_changes import KeypadChanges
from .by_hand.lamp_changes import LampChanges
from .by_hand.look_watch import LookWatch
from .by_hand.put_back import PutBack
from .by_hand.telling import ChangeTelling
from .day.calendars import CalendarReader
from .day.choices import Choices
from .day.conditions import DayConditions
from .day.decision import DayDecision
from .day.defaults import DayDefaults
from .day.fixed_day import FixedDay
from .day.rows import DayRows
from .day.rules_today import RulesToday
from .day.settled import Settling
from .day.template_change import TemplateChange
from .daylight import Daylight
from .kept import Kept
from .overlays.away import AwayMode
from .overlays.only_occupied import OnlyOccupied
from .overlays.overlays import Overlays
from .overlays.switch import Switch
from .place import Place
from .registries import Registries
from .reporting.activity import Activity
from .reporting.day_journal import DayJournal
from .reporting.days_ahead import DaysAhead
from .reporting.posting import Posting
from .reporting.publish import Publisher
from .reporting.status import Status
from .reporting.template_runs import TemplateRuns
from .sending.actions import Executor
from .sending.after_outage import AfterOutage
from .sending.by_request import ByRequest
from .sending.chapter_music import ChapterMusic
from .sending.fade_off import FadeOff
from .sending.ha_scenes import HASceneSync
from .sending.handover import Handover
from .sending.lamp_night import LampNight
from .sending.lamp_runner import LampRunner, _night_of
from .sending.look_back import LookBack
from .sending.look_lamps import LookLamps
from .sending.look_on import LookOn
from .sending.look_wanted import LookWanted
from .sending.mirror import LampSceneMirror
from .sending.next_look import NextLook
from .sending.sender import Sender
from .sending.unsent import Unsent
from .sensors import Sensors
from .ties import Asks, Tells
from .timetable.chapter_holds import ChapterHolds
from .timetable.ends import Ends
from .timetable.gaps import Gaps
from .timetable.remembered import Remembered
from .timetable.starts import Starts
from .timetable.timetable import Timetable
from .wakes import Wakes

if TYPE_CHECKING:
    from .engine import Engine


@dataclass(frozen=True)
class Parts:
    """What `Engine._take_parts` takes, which says what each is for."""

    activity: Activity
    exec: Executor
    hands: HandWatch
    registries: Registries
    lamps: LampRunner
    ha_scenes: HASceneSync
    mirror: LampSceneMirror
    switches: SwitchedByHand
    place: Place
    daylight: Daylight
    sensors: Sensors
    day_journal: DayJournal
    calendars: CalendarReader
    conditions: DayConditions
    choices: Choices
    decision: DayDecision
    defaults: DayDefaults
    remembered: Remembered
    rows: DayRows
    rules_today: RulesToday
    fixed_day: FixedDay
    template_change: TemplateChange
    settling: Settling
    look_watch: LookWatch
    hold: Hold
    telling: ChangeTelling
    put_back: PutBack
    keypad_changes: KeypadChanges
    lamp_changes: LampChanges
    chapter_holds: ChapterHolds
    ends: Ends
    starts: Starts
    gaps: Gaps
    timetable: Timetable
    look_on: LookOn
    look_lamps: LookLamps
    outage: AfterOutage
    look_back: LookBack
    chapter_music: ChapterMusic
    fade_off: FadeOff
    switch: Switch
    only_occupied: OnlyOccupied
    away_mode: AwayMode
    overlays: Overlays
    look_wanted: LookWanted
    lamp_night: LampNight
    unsent: Unsent
    next_look: NextLook
    sender: Sender
    by_request: ByRequest
    template_runs: TemplateRuns
    days_ahead: DaysAhead
    status: Status
    publisher: Publisher
    posting: Posting
    kept: Kept
    wakes: Wakes


def build(engine: Engine, *, scene_sync: HASceneSync | None, switches: SwitchedByHand | None) -> Parts:
    """The parts of one engine, a folder at a time, each made after those it is handed. What they may ask the engine and tell it
    (`ties.py`) is asked of the engine each time, so that what stands in for one of its functions counts there too; of a part made
    later, as a function too."""
    made = cast(Parts, SimpleNamespace())  # filled as they are made
    ask, tell = _ties(engine, made)
    _house(engine, made, scene_sync, switches)
    stored = Kept.read(engine.store)  # (persisted lightly so a restart doesn't re-fire the current chapter)
    _surroundings(engine, made, stored, ask, tell)
    _day(engine, made, stored, ask, tell)
    _by_hand(engine, made, stored, ask, tell)
    _timetable(engine, made, ask, tell)
    _what_is_on(engine, made, stored, ask, tell)
    _overlays(engine, made, stored, ask, tell)
    _what_goes_out(engine, made, ask, tell)
    _reporting(engine, made, ask, tell)
    made.kept = Kept(
        engine.store, look_on=made.look_on, hold=made.hold, telling=made.telling, remembered=made.remembered, rules_today=made.rules_today,
        fixed_day=made.fixed_day, switch=made.switch, chapter_music=made.chapter_music, only_occupied=made.only_occupied,
        away_mode=made.away_mode, lamps=made.lamps, daylight=made.daylight, place=made.place,
    )
    made.wakes = Wakes(
        ask, tell, hands=made.hands, sensors=made.sensors, rows=made.rows, timetable=made.timetable, look_watch=made.look_watch,
        keypad_changes=made.keypad_changes, lamp_changes=made.lamp_changes, only_occupied=made.only_occupied, away_mode=made.away_mode,
    )
    return Parts(**vars(made))


def _ties(engine: Engine, made: Parts) -> tuple[Asks, Tells]:
    ask = Asks(
        now=lambda: engine.now(),
        clock=lambda: engine.clock(),
        settings=lambda: engine.settings(),
        scenes=lambda: engine.scenes(),
        dry_run=lambda: engine.is_dry_run(),
        chapter=lambda: made.timetable.chapter,
        applied=lambda: made.look_on.record,
        why_not=lambda: made.overlays.why_not(),
        plan=lambda day: engine.plan(day),
        templates=lambda: engine.templates(),
        away_look=lambda: made.away_mode.look(),
        lamp_groups=lambda: engine.lamp_groups(),
        lamp_scenes=lambda: engine.lamp_scenes(),
        monotonic=lambda: engine.monotonic(),
    )
    tell = Tells(
        log=lambda *said: made.activity.log(*said),
        event=lambda type, **fields: made.day_journal.event(type, **fields),
        save=lambda: made.kept.save(),
        wake=lambda: engine.wake(),
    )
    return ask, tell


def _house(engine: Engine, made: Parts, scene_sync: HASceneSync | None, switches: SwitchedByHand | None) -> None:
    """Activity, and what reaches into Home Assistant: the executor, the lamps, the mirrored scenes."""
    ha, store = engine.ha, engine.store
    made.activity = Activity(store, lambda message: engine.emit(message))  # asked for each time: `leave` puts an end to it
    made.exec = Executor(ha, store, engine.is_dry_run, engine.emit)
    # Told of every call the executor makes, by the context id Home Assistant answers.
    made.hands = HandWatch()
    made.exec.on_call = made.hands.note_own
    made.registries = Registries(ha, lambda *said: made.activity.log(*said), says=engine.primary)
    # Every change to what the lamps keep is saved. What they send is logged as the executor's actions are.
    made.lamps = LampRunner(
        ha,
        lambda level, message, detail=None: made.activity.log(level, "action", message, detail),
        engine.is_dry_run, engine.lamp_groups,
        lambda: made.kept.save(),
    )
    made.lamps.on_call = made.hands.note_own  # its sends are Cadence's own, as the executor's are
    made.lamps.keeps_whose = lambda: made.outage.sees_to_left_alone(engine.settings())
    made.lamps.holds_words = lambda: made.outage.may_be_set_right()
    # The engines of a site share the sync, as they share the lock; a lone engine has its own.
    made.ha_scenes = scene_sync or HASceneSync(ha, lambda level, message, detail=None: made.activity.log(level, "system", message, detail))
    made.mirror = LampSceneMirror(
        store, made.ha_scenes,
        lambda level, kind, message, detail=None: made.activity.log(level, kind, message, detail),
        engine.lamp_groups, engine.lamp_scenes,
    )
    # The site's, shared by its engines as the lock is (a lone engine has its own). Read from the store once, when first asked
    # for; a change made through any engine is in it at once.
    made.switches = switches if switches is not None else SwitchedByHand(store.base, made.activity.log)


def _surroundings(engine: Engine, made: Parts, stored: dict, ask: Asks, tell: Tells) -> None:
    """The place, the light, the sensors, and the journal that hears of them."""
    made.place = Place(stored.get("place"), tell)
    made.daylight = Daylight(
        stored.get("sky"), engine.ha, ask, tell, made.place,
        sensor_said=lambda reading, now: made.day_journal.sky_sensor(reading, now),
    )
    made.sensors = Sensors(engine.ha, ask.clock)
    made.day_journal = DayJournal(engine.store, ask, tell, primary=engine.primary, sky_down=made.daylight.sky.sun_leads)


def _day(engine: Engine, made: Parts, stored: dict, ask: Asks, tell: Tells) -> None:
    """What decides the day (`day/`), with what is remembered of its chapters."""
    ha, store, place = engine.ha, engine.store, made.place
    made.calendars = CalendarReader(ha, ask, tell, place, choices_read=lambda: made.choices.reads_calendar)
    made.conditions = DayConditions(ha, made.switches, made.sensors, made.calendars)
    made.choices = Choices(ask, place, made.calendars, made.conditions)
    made.decision = DayDecision(store, ask, place, made.calendars, made.conditions)
    made.defaults = DayDefaults(store, ask, tell, made.decision)
    made.remembered = Remembered(stored, lambda day: made.chapter_music.prune(day))
    made.rows = DayRows(ask, place, made.sensors, made.choices, made.decision, made.remembered)
    made.rules_today = RulesToday(
        stored, ha, store, ask, tell, place, calendars=made.calendars, conditions=made.conditions, decision=made.decision,
        defaults=made.defaults, rows=made.rows,
        save_plan=lambda plan: engine.save_plan(plan),
    )
    made.fixed_day = FixedDay(stored.get("calendar_says"), ha, ask, tell, place, made.conditions, made.decision, made.defaults)
    made.template_change = TemplateChange(
        ask, tell, exec=made.exec, lock=engine.lock, decision=made.decision, rules_today=made.rules_today, defaults=made.defaults,
        remembered=made.remembered,
        save_plan=lambda plan: engine.save_plan(plan),
        say_template=lambda after, when: made.day_journal.say_template(after, when),
        off_words=lambda: made.switch.words() if made.switch.paused is not None else None,
        tick=lambda: engine.tick(),
    )


def _by_hand(engine: Engine, made: Parts, stored: dict, ask: Asks, tell: Tells) -> None:
    """What notices a person changing the lights, and what follows (`by_hand/`)."""

    def let_go() -> None:
        """A manual hold begins: the lights are someone's now. No look is sent again after an outage, and what is under way stops."""
        made.outage.let_go()
        made.sender.stop_fades()

    made.look_watch = LookWatch(ask, engine.ha, made.exec, made.lamps, made.hands)
    made.hold = Hold(
        stored.get("hold"), stored.get("dry_hold"), ask, tell,
        status=lambda: engine.last_status,
        tz=made.place.tz, own_dry_run=engine.own_dry_run,
        let_go=let_go,
        rename_event=lambda before, reason: made.day_journal.rename_hold(before, reason),
    )
    made.telling = ChangeTelling(stored.get("hand"), ask, tell, engine.ha, made.lamps)
    made.put_back = PutBack(
        ask, tell, ha=engine.ha, exec=made.exec, lamps=made.lamps, watch=made.hands, look_watch=made.look_watch, registries=made.registries,
        hold=made.hold, telling=made.telling, lock=engine.lock,
        judging=lambda: made.keypad_changes.judging_now() or made.lamp_changes.judging_now(),
        fade=lambda: made.look_on.transition,
        fade_over=lambda: made.look_on.fade_over(),
    )
    made.keypad_changes = KeypadChanges(
        ask, tell, exec=made.exec, watch=made.hands, look_watch=made.look_watch, registries=made.registries, hold=made.hold,
        put_back=made.put_back, telling=made.telling,
        touched=lambda entity_id, lamp: made.only_occupied.touched_in_fade_off(entity_id, lamp),
        arrived=lambda: made.only_occupied.arrived(),
        off_scene=lambda: made.only_occupied.off_scene,
    )
    made.exec.on_fades = made.keypad_changes.fades_changed
    made.lamp_changes = LampChanges(
        ask, tell, exec=made.exec, lamps=made.lamps, watch=made.hands, registries=made.registries, hold=made.hold, put_back=made.put_back,
        telling=made.telling,
        touched=lambda entity_id, lamp: made.only_occupied.touched_in_fade_off(entity_id, lamp),
        ha_scenes=made.ha_scenes, lamp_scenes=engine.lamp_scenes, lamp_groups=engine.lamp_groups,
    )
    made.lamps.judges_by_hand = made.lamp_changes.puts_back


def _timetable(engine: Engine, made: Parts, ask: Asks, tell: Tells) -> None:
    """What runs at this moment (`timetable/`)."""
    ha, place = engine.ha, made.place
    made.chapter_holds = ChapterHolds(tell, place, made.sensors, made.rows, made.remembered)
    made.ends = Ends(ask, tell, place, made.sensors, made.rows, made.remembered)
    made.starts = Starts(
        ha, ask, tell, place, sensors=made.sensors, rows=made.rows, remembered=made.remembered, chapter_holds=made.chapter_holds,
        ends=made.ends,
        last_tick=lambda: engine.last_status.now if engine.last_status is not None else None,
    )
    made.gaps = Gaps(ask, place, made.defaults, made.ends, chapter_on=lambda: made.timetable.chapter_on)
    made.timetable = Timetable(
        ha, ask, tell, place, defaults=made.defaults, rows=made.rows, chapter_holds=made.chapter_holds, ends=made.ends, starts=made.starts,
        gaps=made.gaps, hold=made.hold, put_back=made.put_back,
        reading=lambda: made.daylight.reading,
    )


def _what_is_on(engine: Engine, made: Parts, stored: dict, ask: Asks, tell: Tells) -> None:
    """The look that is on: its record, its lamps, its music, and what an outage or an emptying building does to it (`sending/`)."""
    ha = engine.ha
    made.look_on = LookOn(stored.get("applied"), stored.get("transition"), tell)
    made.lamps.load(stored.get("lamps"))
    if made.lamps.night is None:
        made.lamps.night = _night_of((made.look_on.record or {}).get("date"))  # a real date only
    made.look_lamps = LookLamps(ask, tell, made.choices)
    made.chapter_music = ChapterMusic(
        stored.get("music_failed"), ask, tell, exec=made.exec, handover=Handover(stored.get("handover"), ha, made.exec, ask, tell),
        choices=made.choices, remembered=made.remembered, look_on=made.look_on,
    )
    made.outage = AfterOutage(ha, engine.store, ask, tell, lamps=made.lamps, look_on=made.look_on)
    made.look_back = LookBack(ha, made.place, lamps=made.lamps, hold=made.hold, outage=made.outage, look_on=made.look_on)
    made.fade_off = FadeOff(
        ha, ask, tell, exec=made.exec, lamps=made.lamps, look_watch=made.look_watch, look_on=made.look_on, look_lamps=made.look_lamps,
    )


def _overlays(engine: Engine, made: Parts, stored: dict, ask: Asks, tell: Tells) -> None:
    """What stands between the look and the lights (`overlays/`), and with it the settling of the day, which asks them."""
    ha, store = engine.ha, engine.store
    made.switch = Switch(
        stored.get("pause"), ask, tell, made.place, lock=engine.lock, rows=made.rows, decision=made.decision, look_on=made.look_on,
        storyline_name=lambda: engine.storyline_name(),
        others=lambda: engine.others(),
        stop_fades=lambda: made.sender.stop_fades(),
        drop_waiting_music=lambda: made.chapter_music.drop_waiting(),
        put_look_back=made.look_back.put_back,
    )
    made.only_occupied = OnlyOccupied(
        stored.get("presence"), ha, ask, tell, sensors=made.sensors, lamps=made.lamps, hold=made.hold, look_on=made.look_on,
        look_watch=made.look_watch, look_lamps=made.look_lamps, fade_off=made.fade_off, day_journal=made.day_journal,
    )
    made.away_mode = AwayMode(
        stored.get("away"), ha, store, ask, tell, made.place, primary=engine.primary, sensors=made.sensors, decision=made.decision,
        switch=made.switch, only_occupied=made.only_occupied, day_journal=made.day_journal,
    )
    made.overlays = Overlays(
        ha, decision=made.decision, switch=made.switch, hold=made.hold, only_occupied=made.only_occupied, away_mode=made.away_mode,
        look_on=made.look_on,
        ticked=lambda: engine.last_status is not None,
        fading_out=lambda: made.timetable.fading_out(),
    )
    made.settling = Settling(
        store, exec=made.exec, rules_today=made.rules_today, decision=made.decision, rows=made.rows, choices=made.choices,
        fixed_day=made.fixed_day, switch=made.switch, away_mode=made.away_mode, overlays=made.overlays, look_on=made.look_on,
        day_journal=made.day_journal,
        last_status=lambda: engine.last_status,
    )


def _what_goes_out(engine: Engine, made: Parts, ask: Asks, tell: Tells) -> None:
    """The look that is wanted, what goes out for it, and how (`sending/`)."""
    ha = engine.ha
    made.look_wanted = LookWanted(
        ha, sensors=made.sensors, daylight=made.daylight, choices=made.choices, timetable=made.timetable, chapter_holds=made.chapter_holds,
        ends=made.ends, switch=made.switch, hold=made.hold, away_mode=made.away_mode, look_on=made.look_on,
    )
    made.lamp_night = LampNight(made.place, made.lamps, made.look_lamps)
    made.unsent = Unsent(
        ha, tell, rows=made.rows, defaults=made.defaults, switch=made.switch, hold=made.hold, only_occupied=made.only_occupied,
        lamp_night=made.lamp_night, look_on=made.look_on,
    )
    made.next_look = NextLook(
        ha, tell, choices=made.choices, chapter_music=made.chapter_music, ends=made.ends, hold=made.hold,
        keypad_changes=made.keypad_changes, away_mode=made.away_mode, outage=made.outage, look_on=made.look_on, look_back=made.look_back,
    )
    made.sender = Sender(
        ask, tell, exec=made.exec, lamps=made.lamps, look_watch=made.look_watch, look_on=made.look_on, look_lamps=made.look_lamps,
        chapter_music=made.chapter_music, outage=made.outage, only_occupied=made.only_occupied,
    )
    made.by_request = ByRequest(
        ask, tell, lock=engine.lock, exec=made.exec, lamps=made.lamps, rows=made.rows, choices=made.choices, timetable=made.timetable,
        starts=made.starts, remembered=made.remembered, hold=made.hold, only_occupied=made.only_occupied,
        look_watch=made.look_watch, look_on=made.look_on, look_lamps=made.look_lamps, sender=made.sender,
        sky_ctx=lambda: made.daylight.context(made.daylight.sky.state),
        put_look_back=made.look_back.put_back,
        tick_sends=lambda: made.switch.paused is None and engine.ha.connected.is_set(),
        tick=lambda: engine.tick(),
    )


def _reporting(engine: Engine, made: Parts, ask: Asks, tell: Tells) -> None:
    """What the pages and Home Assistant are told (`reporting/`)."""
    ha = engine.ha
    made.template_runs = TemplateRuns(engine.store, ask, tell, made.decision, made.day_journal)
    made.days_ahead = DaysAhead(
        ask, made.place, calendars=made.calendars, conditions=made.conditions, decision=made.decision, defaults=made.defaults,
        rows=made.rows, away_on=made.away_mode.runs_on, away_days=made.away_mode.days,
        others=lambda: (eng.days_ahead for eng in engine.others()),
        storyline=engine.storyline,
        storyline_name=lambda: engine.storyline_name(),
    )
    made.status = Status(
        ha, ask, made.place, sensors=made.sensors, decision=made.decision, look_watch=made.look_watch, overlays=made.overlays,
        telling=made.telling, day_journal=made.day_journal, days_ahead=made.days_ahead,
        sky=lambda: made.daylight.reading,
        fading_out=lambda: made.timetable.fading_out(),
        chapter_hold=lambda: made.chapter_holds.active,
        away_period=made.away_mode.period_of,
        music_change=made.chapter_music.handover.status,
    )
    made.publisher = Publisher(ha)
    made.posting = Posting(
        ha, ask, made.publisher, made.daylight.sky, made.days_ahead,
        reading=lambda: made.daylight.reading,
        light=lambda: made.daylight.context(made.daylight.sky.state)["light"],
        outlook=lambda s: engine.template_outlook(s),
        storyline=engine.storyline,
        storyline_name=lambda: engine.storyline_name(),
    )
