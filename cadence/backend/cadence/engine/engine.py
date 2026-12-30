"""The Cadence engine: decides which chapter and variant the building should be in, applies it,
and watches for people changing things by hand."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import math
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any, Literal, NamedTuple
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from .. import __version__
from ..chapters import KIND_CHAPTER, join
from ..config import Options
from ..ha.client import HAClient
from ..migrate import CURRENT as SETTINGS_SCHEMA
from ..migrate import migrate_music, migrate_settings
from ..models import (
    AwayConfig,
    AwayPeriod,
    AwayRuntime,
    CadenceScene,
    CarryOver,
    Chapter,
    ChapterDef,
    ChapterStart,
    DayCondition,
    DayPick,
    DayPlan,
    DayView,
    EngineStatus,
    LampGroup,
    LampLevel,
    LampScene,
    ManualHold,
    MusicAction,
    MusicChoice,
    NamedCondition,
    PresenceConfig,
    PresenceRuntime,
    ResolvedChapter,
    RuleCondition,
    RuleMatch,
    SceneLink,
    Settings,
    Template,
    TemplateDecision,
    TemplateRule,
    TemplateRun,
    Variant,
    VariantCondition,
    hand_mode,
    leaves_on,
)
from ..store import Store
from ..storylines import (
    BY_HAND_KEPT_DAYS,
    KIND_STORYLINE,
    MAIN,
    StorylineStore,
    SwitchedByHand,
    _owner,
    scoped,
    storyline_ids,
    storyline_title,
)
from . import hands
from .actions import LAND_MARGIN_S, LUTRON_FADE, LUTRON_FADE_FINISHED, LUTRON_FADE_RELEASED, MIN_LUTRON_FADE_S, Executor
from .ha_scenes import HASceneSync, was_activated
from .hands import HAND_EVENTS, TARGET_KEYS, HandChange, HandWatch, look_changed
from .journal import REPEAT_SECONDS, Journal
from .lamp_runner import LampRunner, _night_of
from .lamps import LampCaps, LampTarget, caps_for, diff, grab, read_level, resolve
from .pause import SWITCH_MODES, Paused, ends_at, fixed_changes
from .presence import timeout_minutes
from .publish import COMMAND_EVENT, Publisher, build_days, build_entities, build_sky
from .quiet import quiet_for, quiet_step
from .rules import (
    Events,
    Switch,
    cannot_tell,
    condition_picks,
    eval_condition,
    event_days,
    match_rule,
    pick_word,
    picked,
    reads_calendar,
    reads_sensor,
    rule_events,
    spelt,
    waits_on_calendar,
    winning_pick,
)
from .schedule import (
    add_days,
    apply_overrides,
    at,
    auto_windows_for,
    carried_until,
    has_ends,
    has_own_end,
    has_tails,
    hold_end,
    latest_before,
    lets_run,
    light_says,
    midnight,
    next_after,
    next_of_the_night,
    of_the_night,
    parse_hhmm,
    resolve_day,
    runs_on_into,
    window_active,
)
from .sky import SkyReading, SkyTracker
from .suntimes import Sun
from .today import Moment, Pick, Today

log = logging.getLogger(__name__)

UNREAD_LUTRON = ("scene.", "switch.", "button.")  # what `_lutron` counts as the Lutron system's before the registries are read

KIND_SETTINGS = "settings"
KIND_SCENE = "scene"
KIND_TEMPLATE = "template"
KIND_PLAN = "plan"
KIND_RUNTIME = "runtime"
KIND_LAMP_GROUP = "lamp_group"
KIND_LAMP_SCENE = "lamp_scene"
KIND_AWAY = "away"  # away periods, one document each
MAX_AWAY_DAYS = 366
AWAY_EXIT_GRACE_S = 300.0  # "go to away lights now": the least time the sensors are ignored while people walk out
RUNS_KEPT = 20  # runs remembered for each template, newest first
MAX_MUSIC_ERROR = 200  # characters of a refused music action's error kept for the status entity
DAYS_AHEAD = 28  # the coming days on sensor.cadence_days, from tomorrow
RETRY_UNREAD_S = 60  # a calendar not read, that a condition reads, is asked for again at most this often (per engine)
DAYS_EVERY = timedelta(minutes=1)  # how often the coming days are worked out again when nothing has asked for it sooner
ALIVE_EVERY = timedelta(minutes=1)  # how often the time Cadence was last there is written, for a storyline that judges outages by it
RESEND_WAIT = timedelta(minutes=5)  # after a connection: how long the look to send again after an outage waits for the keypads at most
# After a power cut a host with no clock battery starts with the time it was switched off at, until it has reached the network.
CLOCK_WITHIN = timedelta(minutes=10)  # after a start: how long a clock put forward has the outage judged once more
CLOCK_JUMP = timedelta(minutes=1)  # how much further than the time that passed the clock must have moved to count as put forward
# Why a named condition that reads a sensor cannot be told on a day other than today (the Planner's days).
ON_THE_DAY = "it reads a sensor, so it can only be told on the day"
LAST_KNOWN = "as last known: the calendar could not be read"  # beside a reason that rests on what `Engine._last_read` kept
LAST_KNOWN_HOURS = 48  # what a calendar last said counts for this long after it was read
ANSWERS = {True: "holds", False: "does not hold", None: "cannot tell"}  # a judging's answer, in the Planner's words
MIRROR_WAIT_S = 5.0  # how long a lamp route waits for Home Assistant's scenes to be written before it answers


Calendars = Mapping[str, list[dict] | None] | None  # one day by calendar: its events, or None when not read; None: none was


class LastRead(NamedTuple):
    """What a calendar last said of a day."""

    when: datetime
    events: list[dict]  # []: read, with none


class DayRead(NamedTuple):
    """One day's calendars, as `Engine._day_read` gives them."""

    now: Calendars  # as read in the last 15 minutes
    known: Calendars  # the same, and in place of one not read what it last said, while that counts (`LAST_KNOWN_HOURS`)
    last: Calendars = None  # what each last said, while that counts: only to know what a pick there leaves untold in `now` (`picked`)


class Judging(NamedTuple):
    """A day's rules judged (`Engine._judge_day`). The order of the fields matters: tests read `_take(...)[1]` and `[2]`, `held`
    and `whys`, by position."""

    matches: list[RuleMatch]  # the rules that hold, in priority order: the first takes the day
    held: bool  # a rule above that first one (any rule, when none holds) cannot tell: the day waits
    whys: dict[str, str]  # each rule's reason, the ones that do not hold included
    pending: list[RuleMatch]  # the rules none of whose conditions is false but one cannot be told
    waits: set[str]  # those of them that wait on a calendar not read
    last_known: bool = False  # what a calendar not read last said told a rule: the first that holds, or one above it

    @property
    def first(self) -> RuleMatch | None:
        return self.matches[0] if self.matches else None


class DayCalled(NamedTuple):
    """What a day runs, as people are told it (`Engine._day_called`)."""

    bare: str  # in an answer: Vacant
    quoted: str  # in a line that quotes a template: 'Vacant'
    midway: str  # the same with the sentence going on after it: a phrase that has a comma of its own closes with another


class Seen(NamedTuple):
    """Whether a sensor reference sees someone (`Engine._seen`)."""

    on: bool | None  # None: no opinion (unavailable, unknown, an empty or missing group, Home Assistant not connected)
    since: datetime | None  # when it is off: when it last changed, the latest of a group's members, readable or not; else None


def _minutes(m: float | None) -> float | int | None:
    """Minutes for the day journal: a whole number as an int (15, not 15.0), a fraction as it is."""
    return int(m) if m is not None and float(m).is_integer() else m


def _same_chapter(seen: Any, running: list | None) -> bool:
    """Whether the journal's chapter mark `seen` is the `running` one ([source day, id, name, colour]). A mark
    stored before the name and colour were part of it ("day|id") is compared on day and id alone, so the
    upgrade itself is not a chapter change."""
    if isinstance(seen, str) and running is not None:
        return seen == f"{running[0]}|{running[1]}"
    return seen == running


# The default: the shared chapter a template (or a day with chapters of its own) picks to run whenever the day's template
# runs and no chapter does. It runs under an id of its own that carries no date, so it never collides with a place that
# uses the same chapter (an upgrade gave places and their chapters the same ids), and does not change at midnight.
DEFAULT_PREFIX = "default:"


def _is_default(chapter_id: Any) -> bool:
    """Whether a chapter id is a default's. Places have slugs for ids (letters, digits and underscores): never this."""
    return isinstance(chapter_id, str) and chapter_id.startswith(DEFAULT_PREFIX)


def _tail_to_come(rows: list[ResolvedChapter], now: datetime, bound: datetime | None) -> bool:
    """Whether a row of last night that starts after midnight (a tail) is still to come before the night's `bound` (None:
    nothing bounds it): it starts later, or it waits, for its condition or for a hold."""
    for r in rows:
        ref = datetime.fromisoformat(r.start or r.nominal)
        if r.tail and r.enabled and (r.start is None and r.pending_condition or ref > now) and (bound is None or ref < bound):
            return True
    return False


@dataclass
class Beneath:
    """What the tick's step for ends and the default found (`Engine._chapter_ends`)."""

    running: Chapter | None = None  # the default, when it is the current chapter
    row: ResolvedChapter | None = None  # ... and its row: start (and nominal) when it took over, kind "clock"
    src: date | None = None  # the date its run took over on: its `applied` date, unchanged by midnight (or the night's own day)
    carried: bool = False  # yesterday's default running on into a day whose template picks none, or a night's own default
    info: dict | None = None  # the day's default, when it can be read: {id, name, color}, for the status
    next: dict | None = None  # the status's next chapter while a chapter whose end comes first runs: the default
    watch: set[str] = field(default_factory=set)  # motion sensors of the defaults, to wake the tick
    night_of: date | None = None  # the night's own day, when the default running is the one that fills a gap of that night


@dataclass(frozen=True)
class Resend:
    """The running chapter's look, to be sent again after an outage, while it waits for its keypads (`Engine._after_outage`)."""

    away: timedelta  # how long Cadence was away, as the first tick back found it
    since: datetime  # when the connection came back (UTC)


@dataclass(frozen=True)
class FirstJudging:
    """The first judging of an outage after a start, kept to do it once more when the host's clock is then put forward
    (`Engine._clock_put_forward`). The times are UTC, as the clock read them before that."""

    alive: datetime  # when Cadence was last there, as the start found it (the ticks since have written later times)
    up: datetime  # when it last ran, connected or not, as the start found it (never before `alive`)
    since: datetime  # when the connection came (the latest, when it was lost again meanwhile)
    at: datetime  # the time of the tick that judged, the first connected to Home Assistant from its beginning
    mono: float  # ... and that moment by the monotonic clock, which nothing puts forward


@dataclass
class Night:
    """What the tick's step for a night with a start marked after midnight found (`Engine._the_night`), for the ends and the
    default. Never made for a day and a day before that mark nothing."""

    covering: ResolvedChapter | None = None  # last night's row at 00:00: whether last night's default ran at midnight
    # Last night still runs (before the bound, if today has one) and a row of it marked after midnight that today lets run
    # is still to come: the night is its own day's, so the default beneath it (in a gap before that row) is that day's,
    # carried and dated by that day, and its gaps end no night. Once none is to come (its last row has ended, or one to
    # come no longer is) the night is over: today's default takes over, as in a day with no mark, and the night ends.
    owns: bool = False
    # Tonight has a row marked after midnight that tomorrow lets run: today's default runs on past midnight (tomorrow's
    # `owns`), so no other default is "next at 00:00", an end after midnight is followed by today's, and today's gaps end
    # no night.
    keeps: bool = False
    # When today's and yesterday's first own chapter started (None: none has): a day's night begins at its first own
    # chapter, so the night's gaps keep it only from then (`_night_at_change`). Read from the lists and the clock.
    first: datetime | None = None
    yfirst: datetime | None = None
    # While the night runs on: when its row now running stops being the one that runs by the schedule alone, the night's next
    # row (a tail still to come, or one armed that waits) or today's first own start, whichever is first (None: neither).
    until: datetime | None = None


@dataclass(frozen=True)
class Running:
    """The chapter running (`Engine._running`): one of today's, yesterday's after midnight, or the default."""

    chapter: Chapter
    row: ResolvedChapter
    day: date  # its own day: yesterday for one carried past midnight; for the default, the day its run took over on, or its night's
    carried: bool  # yesterday's, running on into today (the default too, while it is yesterday's or last night's that runs)
    of_the_night: bool  # ... and carried by the night's step (`Engine._the_night`): a row of last night


@dataclass(frozen=True)
class Found:
    """What `Engine._what_runs` found beside the chapter running, for the rest of the tick."""

    today: Today
    chapters: list[ResolvedChapter]  # today's rows, as the holds and the ends leave them
    carry_over: CarryOver | None
    nxt: ResolvedChapter | None
    beneath: Beneath | None  # the default, as the step for the ends found it (None: that step was not needed, or found none)
    night: Night | None  # None for a day and a day before that mark no start after midnight
    ytmpl: Template | None  # yesterday's template and plan
    yplan: DayPlan | None


HOLDING_MODES = ("hold", "hold_for")  # a chapter choice that holds at once on a change by hand

# Put them back (a chapter whose choice is "put_back"): a change made at a wall control is undone once the look's lights
# have been still for STILL_S seconds, and no later than STILL_MAX_S after the change. When RESTORES restores were sent
# in the last RESTORES_WITHIN_S seconds, or RESTORES_PER_CHAPTER since the chapter began, the next such change holds.
STILL_S = 10
STILL_MAX_S = 60
RESTORES = 3
RESTORES_WITHIN_S = 600
RESTORES_PER_CHAPTER = 10  # and when it has put them back this often since the chapter began


def _folded(first: HandChange, then: HandChange) -> HandChange:
    """Two wall changes as one: the lights of both, in the order they first changed (a light changed both ways reads
    "changed"), and the scene pressed first."""
    kinds = dict(first.lights)
    order = [e for e, _ in first.lights]
    for e, k in then.lights:
        if e not in kinds:
            order.append(e)
            kinds[e] = k
        elif kinds[e] != k:
            kinds[e] = "changed"
    return HandChange(lights=[(e, kinds[e]) for e in order], scene=first.scene or then.scene, source="wall", by=None, known=True)


def _merged(parts: list[HandChange]) -> HandChange:
    """Parts of one wall change as one, in order."""
    out = parts[0]
    for part in parts[1:]:
        out = _folded(out, part)
    return out


def _strings(value: Any) -> set[str]:
    """A target's value as the strings it names: one string, or the strings of a list. Anything else names nothing."""
    if isinstance(value, str):
        return {value}
    if isinstance(value, (list, tuple, set, frozenset)):
        return {v for v in value if isinstance(v, str)}
    return set()


def without_line(notes: str, line: str) -> str:
    """A day's notes without `line`, where it stands as a line of its own (as a rule's note is added); else as they are."""
    if notes == line:
        return ""
    if notes.endswith("\n" + line):
        return notes[: -len(line) - 1]
    if notes.startswith(line + "\n"):
        return notes[len(line) + 1 :]
    if f"\n{line}\n" in notes:
        return notes.replace(f"\n{line}\n", "\n", 1)
    return notes


def _named_storyline(data: dict) -> str:
    """The storyline a `cadence_command` is for: its `storyline` field, `main` when that is missing or empty."""
    return str(data.get("storyline") or "").strip() or MAIN


def _tagged(emit: Callable[[dict], Any], storyline: str) -> Callable[[dict], Any]:
    """`emit`, with every message saying which storyline it is for."""
    return lambda message: emit({**message, "storyline": storyline})


def _readable_links(scene: dict) -> list[SceneLink]:
    """The keypad scene links of a stored Cadence Scene. A stored link that cannot be read is left out: it names nothing."""
    out: list[SceneLink] = []
    for raw in scene.get("ha_scenes") or []:
        try:
            out.append(SceneLink(**raw))
        except (ValidationError, TypeError):
            continue
    return out


# Why the hold begun when "run only when occupied" starts on lights that are on is not a change by hand: it is never timed.
LIGHTS_FOUND_ON = "lights were on when run only when occupied started"


class Engine:
    def __init__(
        self,
        ha: HAClient,
        store: Store | StorylineStore,
        opts: Options,
        emit: Callable[[dict], Any],
        storyline: str = MAIN,
        *,
        lock: asyncio.Lock | None = None,
        wake: asyncio.Event | None = None,
        scene_sync: HASceneSync | None = None,
        switches: SwitchedByHand | None = None,
        others: Callable[[], Iterable[Engine]] | None = None,
    ) -> None:
        # The engine sees only its own storyline's documents; main's view is the plain store, and main's messages are
        # sent as they always were.
        store = scoped(store, storyline)
        if storyline != MAIN:
            emit = _tagged(emit, storyline)
        self.ha = ha
        self.store = store
        self.storyline = storyline
        self.primary = storyline == MAIN  # says the lines about the whole site, and runs what is done once for it
        self._removed = False  # its storyline was removed (`leave`): it sends, writes and says nothing any more
        self._listening: list[Callable[[], Any]] = []  # takes each of its listeners off again
        self.opts = opts
        self.emit = emit
        music_notes: list[str] = []
        if self.primary:  # once for the site: a storyline made after these migrations has no older documents
            migrate_settings(store)
            music_notes = migrate_music(store)  # music saved inside looks moves to the chapters; told to Activity below
        self.exec = Executor(ha, store, self.is_dry_run, emit)
        # The last seconds of what Home Assistant did, to tell a wall control from a change made through it. Told of
        # every call the executor makes, by the context id Home Assistant answers.
        self.hands = HandWatch()
        self.exec.on_call = self.hands.note_own
        self._let_go: set[tuple[str, str]] = set()  # (job id, light) the Lutron Scene Fade integration let go of
        self.exec.on_fades = self._fades_changed
        # Home Assistant's entity and device lists, read at each connection for the hand watch: entity id -> its
        # platform, area, device and labels; device id -> its area. None until read, and when they cannot be.
        self._registry: dict[str, dict] | None = None
        self._devices: dict[str, str | None] = {}
        self._registry_failed = False  # said in Activity, once until a read works
        self._registry_tasks: set[asyncio.Task] = set()
        # The lights and switched loads of the keypad scenes of the look that is on, asked of the Lutron Scene Fade
        # integration in a spawned task whenever a look is applied: None until answered, or when they cannot be asked
        # for. `_look_asked` counts the asks, so an answer for a look no longer on is dropped.
        self._look_lights: set[str] | None = None
        self._look_asked = 0
        self._look_tasks: set[asyncio.Task] = set()
        # A change by hand being judged: the one task that waits and judges, and what it is waiting with (see
        # `_hand_changed`). One at a time: a second LED change of the same press adds to it.
        self._hand_task: asyncio.Task | None = None
        self._hand_pending: dict | None = None
        # Put them back: the one wait for the look's lights to be still (`_put_back_when_still`) and what it waits with
        # (`_put_back`), the tasks to cancel on stop, and when restores were sent (the limit). None of it is saved: a
        # restart drops a wait that was pending.
        self._put_back_task: asyncio.Task | None = None
        self._put_back: dict | None = None
        self._put_back_tasks: set[asyncio.Task] = set()
        self._restores: deque[float] = deque()
        self._chapter_restores = 0  # restores since the chapter that is on came on (the tick starts it again)
        self._last_restore: tuple[set[str], float] | None = None  # the LEDs the last restore expects, and until when
        self._holds_begun = 0  # counts holds begun, so a wait knows that one began meanwhile, even one that has ended
        self._presence_off: str | None = None  # the off scene of the day that runs only when occupied, as the tick found it
        # The lamps changed by hand on a chapter that puts its lights back, each being judged (`_judge_lamp_change`):
        # task -> lamp, until the judging acts.
        self._lamp_judging: dict[asyncio.Task, str] = {}
        # The check that a keypad restore landed (`_landing_check`): its own task, one at a time, apart from any wait.
        # Only its own result, a keypad change by hand (`_drop_landing`), what stops any restore (`_put_back_stops`,
        # asked when it ends) and the engine stopping end it; nothing a lamp does touches it.
        self._landing: asyncio.Task | None = None
        # The lamps of the look: bursts, checks and lamps changed by hand. Every change to what it keeps is saved.
        # What it sends is logged as the executor's actions are.
        self.lamps = LampRunner(
            ha,
            lambda level, message, detail=None: self._log(level, "action", message, detail),
            self.is_dry_run,
            self.lamp_groups,
            self._persist_runtime,
        )
        self.lamps.on_call = self.hands.note_own  # its sends are Cadence's own, as the executor's are
        self.lamps.judges_by_hand = self._puts_lamps_back
        self.lamps.keeps_whose = lambda: self._sees_to_left_alone(self.settings())
        self.lamps.holds_words = self._may_be_set_right
        # The lamp scenes mirrored as Home Assistant scenes. Written in the background, one change at a time and in
        # order (each job waits for those in the sync's `tasks` before it). The engines of a site share one, as they
        # share the lock; a lone engine has its own. `_mirror_own`: the jobs this engine asked for, not done yet.
        self.ha_scenes = scene_sync or HASceneSync(ha, lambda level, message, detail=None: self._log(level, "system", message, detail))
        self._mirror_own: set[asyncio.Task] = set()
        # The named conditions switched by hand, by date: the site's, shared by its engines as the lock is (a lone engine has
        # its own). Read from the store once, when first asked for; a change made through any engine is in it at once.
        self.switches = switches if switches is not None else SwitchedByHand(self.store.base, self._log)
        # The site's other engines, asked for when Away, which is the site's, is added or sent to (a lone engine: none).
        self.others: Callable[[], Iterable[Engine]] = others or (lambda: ())
        self.tz = ZoneInfo("UTC")
        self.sun: Sun | None = None
        # The light level, on the saved level list: the level restored below is saved by its key and read against it.
        self.sky = SkyTracker(self.settings().sky)
        self._chapter_stay: float | None = None  # the running chapter's own minimum stay for a light level, if it has one
        # Whether the last tick to get through what it sends saw someone on the running chapter's motion sensor, for the look that
        # comes on at once for someone just seen. None: it could not tell, or there has been none since the start. Not saved.
        self._last_sighting: bool | None = None
        # What runs, as `_what_runs` last found it, which alone sets it: `_hold_chapter` and `_chapter_on` are read from it. None:
        # nothing does, or it has not been asked yet. Not saved.
        self._running: Running | None = None
        self._beneath_watch: set[str] = set()  # the motion sensors of the defaults the day picks, which wake the tick (not saved)
        self._default_warned: set[str] = set()  # whose default could not be read (a template, a day, the storyline), said once per start
        self._night_seen: tuple[str, str] | None = None  # (date, chapter id) the tick last found current, for the lamps' night
        # When a manual hold begun now ends, while the running chapter can end before the next one starts: {"until": ISO,
        # or None for "when the chapter ends"}; None when it has no end (the hold lasts until the next chapter, as ever).
        # As `_what_runs` last found it, on a tick or at a press. `_held_to_end` is the `since` of a hold announced "until the chapter
        # ends". `_beneath_took` is (default id, date, when) the default last took over, for a run across several
        # midnights. None of these is saved.
        self._hold_end: dict | None = None
        self._held_to_end: str | None = None
        self._beneath_took: tuple[str, date, datetime] | None = None
        # What the running chapter's end "when the building is quiet" asks of this tick, beside ending it (`_arm_end`): "close"
        # (begin the fade-out) or "reopen" (someone is here: bring the look back), and its sensor in words. The tick's apply
        # chain takes it, when something can be sent. Nothing is remembered by the asking: the fade-out's own memory is the
        # `closing` mark of the `applied` record (`apply`).
        self._quiet_act: tuple[str, str] | None = None
        # The day whose night's own default `_what_runs` last took (a gap in a night with a row marked after midnight still to
        # come), and (today, when) it found that night over while it ran (`_night_gone`). In memory only.
        self._night_default: date | None = None
        self._night_went: tuple[date, datetime] | None = None
        self.sky_reading: SkyReading | None = None
        self._sky_down = False  # the light sensor was offline at the last reading, as Activity last said
        # sensor.cadence_sky: the answer it last gave, and the readings and the time when it became that (`_sky_entity`)
        self._sky_said: tuple[tuple[str, str | None, str], dict] | None = None
        self._wake = wake if wake is not None else asyncio.Event()  # shared, when given, by the engines of one site
        self._task: asyncio.Task | None = None
        self._stop = False
        self._lock = lock if lock is not None else asyncio.Lock()

        # Runtime state (persisted lightly so a restart doesn't re-fire the current chapter)
        rt = store.get(KIND_RUNTIME, "state") or {}
        # Today's switches by hand as this storyline last judged its day with them (`_switch_step`): a change to one its
        # rules use judges the day again. Kept in the runtime record while it holds a switch (`_hand_kept`), so a switch not
        # yet judged is still judged after a restart; with none kept, nothing was seen switched.
        self._hand_seen: tuple[str, dict[str, bool]] | None = self._read_hand_seen(rt.get("hand_seen"))
        self._hand_saved = self._hand_kept()  # what the runtime record holds of it
        # What today, once it is fixed, says of the calendar (`_compare_fixed`): (its date, the text). None: nothing to say.
        # Kept in the runtime record while there is one, so a restart neither loses it nor says it again.
        self._calendar_says: tuple[str, str] | None = self._read_calendar_says(rt.get("calendar_says"))
        # The last date that needs no late judging (`_rules_for_today`): judged on the calendars while it was open, taken by a rule,
        # or in a person's hand. None: nothing is known of the days before. Kept in the runtime record while a rule of this
        # storyline reads a calendar, so that a restart after "decide by" tells a day that was judged from one that was missed.
        self._judged_on: str | None = self._read_date(rt.get("judged_on"))
        self._judged_saved = self._judged_on  # what the runtime record holds of it
        # The building's time zone and position, as Home Assistant last gave them. The first tick after a start runs
        # before Home Assistant answers: with these the clock and the sun are the building's from the start. Read in
        # UTC, that tick saw another chapter or another day, and let go of a manual hold.
        self._place: dict | None = None
        self._restore_place(rt.get("place"))
        self.applied: dict | None = rt.get("applied")  # {date, chapter_id, variant_key, at}
        self.hold = ManualHold(**rt.get("hold", {})) if rt.get("hold") else ManualHold()
        # The `since` of the last hold begun in this storyline's own dry run, which ends with it (`end_dry_run`). Kept in the
        # runtime record while that hold is on; never for the first storyline, which has no dry run of its own.
        self._dry_hold: str | None = rt.get("dry_hold")
        # The latest change by hand Cadence judged: {at, text, outcome}, for the Now page.
        self.hand_change: dict | None = rt.get("hand") if isinstance(rt.get("hand"), dict) else None
        # Whether Cadence is switched off, and until when: the one answer, which everything that asks reads. None: it is on. Judged once a
        # tick, before any step asks (`_judge_paused`), and as the switch is used (`switch_off`, `switch_on`), which waits for a tick under way.
        self.paused: Paused | None = Paused.read(rt.get("pause"))
        self.auto_override: str = rt.get("auto_override", "none")
        self.auto_override_date: str | None = rt.get("auto_override_date")
        self.triggered: dict[str, str] = rt.get("triggered", {})  # "date|chapter_id" -> ISO start
        self.released: dict[str, str] = rt.get("released", {})  # "date|chapter_id" -> ISO time a chapter hold let go
        # "date|chapter_id" -> ISO time a waiting end came (a fixed end needs no memory: it is in the resolved row). Saved
        # only while it holds something, so a building whose chapters have no ends saves the record it always has.
        self.ended: dict[str, str] = rt.get("ended") or {}
        # Music actions Home Assistant refused: "date|chapter_id" -> {_music_ref(action): error}
        self.music_failed: dict[str, dict[str, str]] = rt.get("music_failed") or {}
        self._music_tries = 0  # counts chapter applies, to tell an old try's late answer from a newer one's
        self._music_heard: dict[tuple[str, str], int] = {}  # (chapter key, action) -> the try last heard from
        # Run only when occupied: where the building is (empty / in use / fading off). None while the mode is off.
        self.presence: PresenceRuntime | None = PresenceRuntime(**rt["presence"]) if rt.get("presence") else None
        # A slow fade of a minute or more under way: {since, until, what, label}. Set when it starts, cleared when
        # it is cancelled or its end has passed; nothing in it ticks.
        self.transition: dict | None = rt.get("transition")
        self.lamps.load(rt.get("lamps"))
        if self.lamps.night is None:
            self.lamps.night = _night_of((self.applied or {}).get("date"))  # a real date only
        self.sky.load(rt.get("sky"))
        self._sky_saved = self.sky.dump()
        self._sky_down = self.sky.sun_leads  # "offline" was said before the restart: not said again, and no false "back"
        self._presence_members: set[str] = set()
        self._off_lamps: set[str] = set()  # the lamps the off scene turns off: one on means the building is not dark
        self._off_lamps_failed: str | None = None  # why they last could not be worked out, logged once
        self._watch_failed: str | None = None  # why the lamp groups last could not be read for the hand watch, logged once
        self._lamp_changes_failed: str | None = None  # ... and for a light's or switch's change, logged once
        self._presence_warned: str | None = None
        self._presence_hold_pending: str | None = None
        self._presence_saved: str | None = None
        # Away mode: where the current away period stands (away lights / a visit / fading back). None outside one.
        self.away: AwayRuntime | None = AwayRuntime(**rt["away"]) if rt.get("away") else None
        self._away_on = False  # an away period covers this moment and Away is set up
        self._away_members: set[str] = set()
        self._away_warned: str | None = None
        self._away_saved: str | None = None
        self._away_go = False  # "go to away lights now" was asked for
        # The day journal: today's events for the activity timeline, and what the engine last saw.
        self.journal = Journal.load(store.get(KIND_RUNTIME, "journal"))
        self._journal_saved = self.journal.dump()
        # Nothing is recorded until Home Assistant has connected. On a first start the clock reads UTC until then (no
        # `place` is saved yet), and a tick would roll the journal to the wrong day and mark the wrong chapter.
        self._journal_live = False
        self._journal_failed: str | None = None  # why the journal last failed, logged once
        self._journal_failed_now = False  # it failed during the tick under way
        # When each template ran and what picked it, for the Templates table. Entries that do not read are dropped.
        self.template_runs: dict[str, list[dict]] = self._load_runs(store.get(KIND_RUNTIME, "template_runs"))
        self._runs_failed: str | None = None  # why recording a run last failed, logged once
        self._first_tick = True  # the next tick that records is the first since start-up
        self._sensor_back: dict[str, datetime] = {}  # sensor -> when it came back, while the journal still has it down
        self._started_by: dict[str, str] = {}  # chapter id -> what started it this tick, for its `chapter` event
        self._tomorrow_failed: str | None = None  # why tomorrow's chapters could not be worked out, logged once
        self._outlook_failed: str | None = None  # why the template outlook could not be worked out, logged once
        # sensor.cadence_days: the entity last built, and the date and time its days were worked out (None: do it again
        # on the next tick). Kept in memory only.
        self._days_entities: dict[str, tuple[str, dict]] | None = None
        self._days_made: tuple[date, datetime] | None = None
        self._days_failed: str | None = None  # why the coming days could not be worked out, logged once
        self.active_hold: dict | None = None
        self.motion_last_on: dict[str, float] = {}
        self.expected_leds: dict[str, tuple[str, float]] = {}  # led -> (state, grace_until_ts)
        self.active_leds: set[str] = set()
        # Both start empty at every start. The look on before the restart is taken up again once, on the first tick
        # connected to Home Assistant on which its LEDs are known, unless something sends them first (`_watch_the_look_on`).
        self._look_unwatched = True
        self.last_status: EngineStatus | None = None
        # The calendars as last read, by day (YYYY-MM-DD): (when, {calendar: its events that day, or None when it was not read}).
        # Good for 15 minutes. `_day_read` alone gives it to what judges by it or shows it, and so the next.
        self.calendar_cache: dict[str, tuple[float, dict[str, list[dict] | None]]] = {}
        # What each calendar last said of each day, by date and calendar (no key: never read, or longer ago than
        # `LAST_KNOWN_HOURS`): what counts in place of a calendar that cannot be read. In memory only: nothing of a calendar's
        # events is stored.
        self._last_read: dict[str, dict[str, LastRead]] = {}
        self._calendar_asked = False  # a condition that reads a calendar was judged on a day that calendar was not read for
        self._calendar_tried_at: datetime | None = None  # when the tick last asked for the calendars (`self.now()`)
        self._calendars_out: set[str] = set()  # the calendars said to be out (a storyline with a calendar condition): say when they are back
        self._music_reads_calendar = False  # a music choice with a calendar condition was judged by this engine
        self._look_reads_calendar = False  # a look whose conditions read a calendar was judged by this engine
        # What today's decision was last judged on (`_judged_by`): judged again only when some of it is new (`_judge_again`).
        # In memory: after a restart the first tick judges it once more.
        self._judged: tuple[str, float | None, tuple] | None = None
        # What a fixed day was last compared on (`_compare_fixed`), compared again only when some of it is new. In memory too.
        self._compared: tuple | None = None
        # What today's decision dropped by the Planner's Reset had set (`reset_day`): the scan's next decision for that day
        # takes it back first (`_scan_rules`). In memory only.
        self._reset_set: tuple[str, dict] | None = None
        self.publisher = Publisher(ha)
        self._swap: dict | None = None  # a template change waiting for the tick that carries it out
        # The next tick connected to Home Assistant puts the running chapter's look back at once: a person's Resume released a hold
        # (`resume_hold`), or Cadence came back on by itself ("look": a chapter that has started since comes on as at any chapter
        # change), or a person switched it on ("chapter": that one at once too, since it can have started hours ago). In memory
        # only: a restart before that tick loses it, and the lights stay as they are.
        self._resumed: Literal["look", "chapter"] | None = None
        # After an outage (`Settings.resend_after_minutes`): when the last tick that was connected to Home Assistant from
        # beginning to end was over (UTC), kept only while the setting is on, and what the store has of it (at most a minute
        # older). `_back_at`: when the connection came back (UTC), after a start or a loss of it, until a tick has judged for how
        # long it was away; `_resend`: the look that is then to be sent again, until it is or something ends it. Neither is
        # saved: while one is there the time in the store stays the one from before the outage, for a restart to find.
        kept_alive = store.get(KIND_RUNTIME, "alive")
        self._alive: datetime | None = self._read_alive(kept_alive)
        self._alive_saved = self._alive
        self._back_at: datetime | None = None
        self._resend: Resend | None = None
        # The clock put right after a power cut (`_clock_put_forward`): the time the start found, until the first judging
        # takes it or a look goes out before that; then that judging, until it was done once more, ten minutes have
        # passed since the start (`_began`), or something ends it as it ends the wait. In memory only.
        self._began = self.monotonic()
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
        self.running: set[str] | None = None  # the storylines the site built an engine for; None: not built by a site
        self.last_command: dict | None = None  # result of the latest cadence_command, mirrored on sensor.cadence_status
        self.show_request: dict | None = None  # last "show the card" request, mirrored on sensor.cadence_status
        self._command_tasks: set[asyncio.Task] = set()
        # Last, so that an engine that cannot be built leaves no listener behind.
        self.switches.heard.append(self.days_stale)
        self._listening += [
            partial(self.switches.heard.remove, self.days_stale),
            self.ha.on_state(self._on_state),
            self.ha.on_connection(self._on_connection),
            self.ha.on_event(COMMAND_EVENT, self._on_command),
            self.ha.on_event(LUTRON_FADE_FINISHED, lambda ev: self.exec.lutron_finished(ev.get("data") or {})),
            self.ha.on_event(LUTRON_FADE_RELEASED, self._on_lutron_released),
            self.ha.on_event(HAND_EVENTS[0], self.hands.note_call),  # call_service
            *(self.ha.on_event(started, self.hands.note_started) for started in HAND_EVENTS[1:]),  # automation_triggered, script_started
        ]
        for note in music_notes:  # the upgrade that moved music from the looks to the chapters, said once
            self._log("info", "music", note)

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._task = asyncio.create_task(self.run(), name="cadence-engine")

    async def stop(self) -> None:
        self._stop = True
        self._wake.set()
        self.exec.cancel_all_fades()
        self.lamps.shutdown()  # keeps a lamp fade's saved plan for the restart, whatever is saved on the way out
        try:
            self._keep_alive_time_at_stop()
        except Exception:  # noqa: BLE001 — the store may be what failed: everything below still stops
            log.warning("the time Cadence was last there could not be kept", exc_info=True)
        mirroring = list(self._mirror_tasks)  # a site's engines stop together: the shared chain ends with the first
        for task in mirroring:
            task.cancel()  # the reconcile at the next start-up catches up
        await asyncio.gather(*mirroring, return_exceptions=True)
        # A change by hand still being judged keeps the hold it began, with its first reason, and the hold is said.
        # A change waiting to be put back is dropped, and said: nothing is sent for it, now or after the restart.
        waiting, self._put_back = self._put_back, None
        if waiting is not None and waiting["phase"] == "waiting":
            try:
                text = self._change_words(waiting["change"], waiting["names"])
                self._log("info", "override", f"{text}: not put back, Cadence stopped", {**self._change_detail(waiting["change"]), "outcome": None})
            except Exception:  # noqa: BLE001 — the store may be what failed, or already closed on the way out
                log.warning("a change waiting to be put back could not be said", exc_info=True)
        judging = [
            t
            for t in (self._hand_task, *self._look_tasks, *self._put_back_tasks, *self._lamp_judging)
            if t is not None and t.get_loop() is asyncio.get_running_loop()
        ]
        unjudged = [lamp for t, lamp in self._lamp_judging.items() if not t.done()]  # (they stay marked by hand)
        for task in judging:
            task.cancel()
        await asyncio.gather(*judging, return_exceptions=True)
        for lamp in unjudged:
            try:
                said = f"{self._ha_name(lamp)} was changed by hand: not put back, Cadence stopped"
                self._log("info", "override", said, {"entity_id": lamp, "outcome": None})
            except Exception:  # noqa: BLE001 — as above
                log.warning("a lamp's change could not be said", exc_info=True)
        pending, self._hand_pending = self._hand_pending, None
        if pending is not None:  # (a task cancelled before its first step never reaches its own `finally`)
            self._say_unsaid_hold(pending)
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        await self.publisher.mark_unavailable()

    async def leave(self) -> None:
        """Stop this engine alone: its storyline is being removed while the site runs on (`Site.remove`, which holds the
        site's lock). Unlike `stop`, it touches nothing the storylines share: of the site's mirror jobs only its own are
        cancelled, and it stops listening to Home Assistant and to the switches by hand. Nothing is sent, so its lights
        stay as they are, and nothing is said of what is dropped; its entities are taken out of Home Assistant.

        Everything up to the first wait happens at once, so nothing else runs between the storyline's documents going and
        the engine letting go. From there it is carried through even when whoever waits for it is cancelled (a web request, at
        a server closing down): they hear of their cancel once the entities are out. What still holds the engine afterwards (a
        web request that was waiting for the lock) finds that it sends nothing (`is_dry_run`), writes nothing (the closed view)
        and tells the pages nothing."""
        self._stop = self._removed = True
        self.store.close()
        self.emit = self.exec.emit = lambda message: None
        self.others = lambda: ()
        while self._listening:
            self._listening.pop()()
        self._put_back = self._hand_pending = None  # a change waiting or being judged is dropped, and not said
        self.publisher.close()
        under_way = self._under_way()
        self.lamps.shutdown()
        for task in under_way:
            task.cancel()  # one waiting for the lock lets go of its place: nothing here waits for the lock's holder

        async def let_go() -> None:
            await asyncio.gather(*under_way, return_exceptions=True)
            await self.publisher.remove()

        letting_go = asyncio.create_task(let_go(), name="cadence-leave")
        cancelled: asyncio.CancelledError | None = None
        while not letting_go.done():
            try:
                await asyncio.wait([letting_go])  # (a cancel ends this wait alone, not the task)
            except asyncio.CancelledError as exc:
                cancelled = exc
        if cancelled is not None:
            raise cancelled
        letting_go.result()

    def _under_way(self) -> list[asyncio.Task]:
        """Every task of this engine's own not done yet, whatever began it; none of another storyline's."""
        loop = asyncio.get_running_loop()
        tasks = [
            self._task,
            self._hand_task,
            *self._look_tasks,
            *self._put_back_tasks,
            *self._lamp_judging,
            *self._registry_tasks,
            *self._command_tasks,
            *self._mirror_own,
            *self.exec.tasks(),
            *self.lamps.tasks(),
        ]
        return [t for t in tasks if t is not None and not t.done() and t.get_loop() is loop]

    def wake(self) -> None:
        self._wake.set()

    def _restore_place(self, place: Any) -> None:
        """The clock and the sun from the saved time zone and position. One that does not read is left out: the
        clock is UTC until Home Assistant connects, as on a first start."""
        try:
            tzname = place["time_zone"]
            tz = ZoneInfo(tzname)
            lat, lon = place.get("latitude"), place.get("longitude")
            sun = None
            if lat is not None and lon is not None:
                sun = Sun(float(lat), float(lon), tzname, float(place.get("elevation") or 0))
        except Exception:  # noqa: BLE001 — nothing saved yet, or not what was saved: Home Assistant will say
            return
        self.tz, self.sun, self._place = tz, sun, dict(place)

    def take_place(self, other: Engine) -> None:
        """The clock and the sun of another storyline's engine (the building is one), for an engine made while Home
        Assistant is away, and kept for the next start as a connection keeps them. Nothing when that one has none yet."""
        self._restore_place(other._place)
        if self._place is not None:
            self._persist_runtime()

    def _persist_runtime(self) -> None:
        ended = {"ended": self.ended} if self.ended else {}  # (none: the record is as 0.22.0 wrote it)
        self._hand_saved = self._hand_kept()
        seen = {"hand_seen": self._hand_saved} if self._hand_saved else {}  # (none: nothing seen switched, as before)
        says = {"calendar_says": list(self._calendar_says)} if self._calendar_says else {}  # (none: nothing to say, as before)
        dry = {"dry_hold": self._dry_hold} if self._held_in_dry_run() else {}
        self._judged_saved = self._judged_on
        judged = {"judged_on": self._judged_on} if self._judged_on else {}  # (none: no rule reads a calendar, as before)
        off = {"pause": self.paused.stored()} if self.paused is not None else {}  # (none: Cadence is on, as before)
        self.store.put(
            KIND_RUNTIME,
            "state",
            {
                "applied": self.applied,
                "hold": self.hold.model_dump(),
                "hand": self.hand_change,
                "auto_override": self.auto_override,
                "auto_override_date": self.auto_override_date,
                "triggered": self.triggered,
                "released": self.released,
                **ended,
                **seen,
                **says,
                **judged,
                **dry,
                **off,
                "music_failed": self.music_failed,
                "presence": self.presence.model_dump() if self.presence else None,
                "away": self.away.model_dump() if self.away else None,
                "transition": self.transition,
                "lamps": self.lamps.dump(),
                "sky": self.sky.dump(),
                "place": self._place,
            },
        )
        self._sky_saved = self.sky.dump()
        self._presence_saved = self.presence.last_activity if self.presence else None
        self._away_saved = self.away.last_activity if self.away else None

    def _log(self, level: str, kind: str, message: str, detail: dict | None = None) -> None:
        entry = self.store.log(level, kind, message, detail)
        self.emit({"type": "log", "entry": entry})
        getattr(log, level if level != "warn" else "warning", log.info)("%s: %s", kind, message)

    def _say_for_site(self, level: str, kind: str, message: str, detail: dict | None = None) -> None:
        """Say something of the whole site's: in the first storyline's log, whichever storyline it was asked from (the
        line the switches by hand are given, so an engine of no site says it in its own)."""
        self.switches.say(level, kind, message, detail)

    # ------------------------------------------------------------------ day journal
    def _save_journal(self) -> None:
        raw = self.journal.dump()
        if raw != self._journal_saved:
            self.store.put(KIND_RUNTIME, "journal", raw)
            self._journal_saved = raw

    @staticmethod
    def _load_runs(raw: Any) -> dict[str, list[dict]]:
        """The stored runs, keeping only what reads as a list of runs: a broken entry is dropped, never raised."""
        out: dict[str, list[dict]] = {}
        if not isinstance(raw, dict):
            return out
        for tid, items in raw.items():
            if not isinstance(items, list):
                continue
            runs = []
            for item in items:
                try:
                    runs.append(TemplateRun(**item).model_dump())
                except Exception:  # noqa: BLE001 — a bad entry is skipped
                    continue
            out[str(tid)] = runs[:RUNS_KEPT]
        return out

    def _save_runs(self) -> None:
        self.store.put(KIND_RUNTIME, "template_runs", self.template_runs)

    def _add_run(self, template_id: str, run: TemplateRun) -> None:
        """Put `run` first among the template's runs, keep the newest few, and write the document."""
        self.template_runs[template_id] = [run.model_dump(), *self.template_runs.get(template_id, [])][:RUNS_KEPT]
        self._save_runs()

    def forget_runs(self, template_id: str) -> None:
        """Drop a template's runs, as when the template is deleted."""
        if self.template_runs.pop(template_id, None) is not None:
            self._save_runs()

    def _note_run(
        self, t: Today, run: Running | None, tmpl: Template | None, plan: DayPlan | None, auto_active: bool, *, waits: bool = False
    ) -> None:
        """Note that `tmpl` is running today, and what picked it: once per day and trigger. It runs when one of
        the template's own chapters is current while Cadence drives. `waits`: this tick's template change takes
        effect from the next chapter. It reads nothing from Home Assistant and never raises: the tick that calls
        it is driving real lights."""
        if not (self._journal_live and auto_active and run is not None and not run.carried and tmpl is not None and tmpl.id):
            return
        try:
            if waits or ((self.applied or {}).get("deferred") and self._is_record_of(t.day, run.chapter.id)):
                return  # a change "from the next chapter": the template is chosen, but its chapters have not come on
            if self._away_look() is not None:
                via, why, rule_id = "away", "", None
            else:
                d = self._decide(t.day, t.s, plan, details=False)
                via = {"default": "default", "rule": "rule", "custom": "chosen"}.get(d["kind"])
                if via is None:
                    return  # the day's own chapters, or nothing runs: no template to record
                why = d["reason"] if via == "rule" else ""
                rule_id = d.get("rule_id")
            seen, iso = self.template_runs.get(tmpl.id), t.day.isoformat()
            if not (seen and seen[0]["date"] == iso and seen[0]["via"] == via):
                self._add_run(tmpl.id, TemplateRun(date=iso, at=t.now.isoformat(), via=via, why=why, rule_id=rule_id))
            self._runs_failed = None
        except Exception as exc:  # noqa: BLE001 — the record must never stop the lights
            if str(exc) != self._runs_failed:
                self._runs_failed = str(exc)
                log.warning("could not record the template run", exc_info=True)
                # The activity log is written to the same store, which may be what failed.
                with contextlib.suppress(Exception):
                    self._log("warning", "runs", f"could not record the template run: {exc}")

    def _journal_broke(self, exc: Exception) -> None:
        """The journal failed: log it once, with the traceback, and let the building carry on. Call from an except."""
        self._journal_failed_now = True
        why = f"{type(exc).__name__}: {exc}"
        if self._journal_failed != why:
            self._journal_failed = why
            log.warning("the day journal failed; the lights carry on without it", exc_info=True)

    def _event(self, type: str, **fields) -> None:
        """Record an event in today's journal. The next tick stamps it with the band it leaves the building in.
        Nothing is recorded before Home Assistant has connected, and a journal that fails never stops the caller."""
        if not self._journal_live:
            return
        try:
            now = self.now()
            self.journal.roll(now.date().isoformat())
            self.journal.add(now, type, **fields)
            self._save_journal()
        except Exception as exc:  # noqa: BLE001 — the journal is a record; it must never stop the lights
            self._journal_broke(exc)

    def _sensor_trouble(self, which: str, down: bool, now: datetime) -> None:
        """Journal a sensor's trouble from its first drop until it has been steady again for a minute, so a
        flapping sensor is one `down` and one `back`. `marks["sensor_<which>"]` is set while the journal has it down."""
        if not self._journal_live:
            return
        key, marks = f"sensor_{which}", self.journal.marks
        if down:
            self._sensor_back.pop(which, None)
            if not marks.get(key):
                marks[key] = True
                self._event("sensor", which=which, down=True)
            return
        if not marks.get(key):
            return
        since = self._sensor_back.setdefault(which, now)
        if (now - since).total_seconds() >= REPEAT_SECONDS:
            del self._sensor_back[which]
            del marks[key]
            self._event("sensor", which=which, down=False)

    def _sky_sensor(self, reading: SkyReading, now: datetime) -> None:
        """Say once each way when the light sensor goes offline and comes back, and journal it as the other sensors are.
        Offline means the sun is being followed: a dropout still inside the wait (`waiting`) says nothing, so one that
        ends before the wait is over writes no line either way."""
        if reading.sensor == "waiting":
            return  # neither down nor back: the mark and the journal stay as they are
        down = reading.sensor == "offline"
        if down != self._sky_down:
            self._sky_down = down
            if self.primary and down:  # one light sensor for the whole site: only the primary engine says it
                self._log("warning", "sky", "light sensor offline, following the sun")
            elif self.primary and reading.sensor == "live":
                self._log("info", "sky", "light sensor back")
        self._sensor_trouble("sky", down, now)

    def _band(self, auto_active: bool, current: ResolvedChapter | None) -> str:
        """The state the building is in from now on, as the day journal stamps it."""
        if self.away:
            if self.away.state == "visit":
                return "hold" if self.hold.active else "lit"
            return "fading" if self.away.state == "returning" else "away"
        if not auto_active or current is None:
            return "off"
        if self.presence and self.presence.state == "empty":
            return "empty"
        if self.presence and self.presence.state == "fading_off":
            return "fading"
        if self._fading_out():
            return "fading"
        return "hold" if self.hold.active else "lit"

    def _journal_detect(self, t: Today, run: Running | None, tmpl: Template | None, auto_active: bool, auto_reason: str) -> None:
        """Record chapter, template, switch and auto changes against what the journal last saw. The marks are stored,
        so a restart compares with what was seen before it, and a chapter that started while Cadence was stopped
        is recorded then. Only a journal that has never taken note (a new one, or the first run of this version)
        records nothing the first time. A new day's own template is not a change, nor is Away swapping templates.
        The new day is told from `marks["day"]`, not from the roll: an event recorded between midnight and the
        day's first tick has already rolled the journal."""
        m, today = self.journal.marks, t.day.isoformat()
        self.journal.roll(today)
        new_day = m.get("day") != today
        # The running chapter as a heading shows it: a swap to a copy with the same ids, or a rename, is a change.
        row = run.row if run is not None else None
        chapter = [run.day.isoformat(), row.chapter_id, row.name, row.color] if run is not None else None
        template = tmpl.id if tmpl else None
        away = self.away is not None
        if m.get("day"):
            if row is not None and not _same_chapter(m.get("chapter"), chapter):
                self._event("chapter", id=row.chapter_id, name=row.name, color=row.color, by=self._started_by.get(row.chapter_id))
            if tmpl and template != m.get("template") and not (away or m.get("away") or new_day):
                self._event("template", name=tmpl.name)
            if (self.paused is not None) != bool(m.get("paused")):
                self._event("pause", off=self.paused is not None)
            if self.paused is None and "auto" in m and auto_active != m["auto"]:
                self._event("auto", on=auto_active, why=auto_reason)
        m.update(day=today, chapter=chapter, template=template, away=away)
        if self.paused is not None:
            m["paused"] = True  # (a mark only while it is; auto mode's stays as it was: the switch is not its doing)
        else:
            m.pop("paused", None)
            m["auto"] = auto_active

    # ------------------------------------------------------------------ config access
    def settings(self) -> Settings:
        raw = self.store.get(KIND_SETTINGS, "main")
        return Settings(**raw) if raw else Settings()

    def save_settings(self, s: Settings) -> None:
        # Settings are always written in today's shape: a body still marked with an older schema_version (a page left
        # open from before an upgrade) would otherwise have the migration run over it again at the next start.
        s.schema_version = SETTINGS_SCHEMA
        self.store.put(KIND_SETTINGS, "main", s.model_dump())
        self.sky.cfg = s.sky
        self._every_days_stale()  # (what is the whole site's in them counts in every storyline)
        self.wake()

    def storyline_name(self) -> str:
        """What this storyline is called: the site's name for `main`, another's own name."""
        if self.primary:
            return self.settings().site_name
        doc = self.store.base.get(KIND_STORYLINE, self.storyline) or {}
        return doc.get("name") or self.storyline

    def scenes(self) -> dict[str, CadenceScene]:
        return {d["id"]: CadenceScene(**d) for d in self.store.list(KIND_SCENE)}

    def lamp_groups(self) -> list[LampGroup]:
        return [LampGroup(**d) for d in self.store.list(KIND_LAMP_GROUP)]

    def lamp_scenes(self) -> dict[str, LampScene]:
        return {d["id"]: LampScene(**d) for d in self.store.list(KIND_LAMP_SCENE)}

    def save_lamp_group(self, g: LampGroup) -> LampGroup:
        # Raw, with the key each is stored under: a stored group need not be readable, nor carry its id or a name.
        stored = [(key, doc) for key, doc in self.store.base.keyed(KIND_LAMP_GROUP) if isinstance(doc, dict)]
        for sid in storyline_ids(self.store.base):  # a lamp is in one group on the whole site, whichever storyline holds it
            mine = sid == self.storyline
            for key, doc in stored:
                held = doc.get("entities")
                if _owner(doc) != sid or (mine and key == g.id) or not isinstance(held, list):
                    continue
                for lamp in g.entities:
                    if lamp in held:
                        name = doc.get("name") or key  # a group with no name: by its key
                        raise ValueError(f"{lamp} is already in {name}" + ("" if mine else f" ({storyline_title(self.store.base, sid)})"))
        keypad = {
            link.led_entity: scene.get("name") or scene.get("id")
            for sid in storyline_ids(self.store.base)
            for scene in scoped(self.store.base, sid).list(KIND_SCENE)
            for link in _readable_links(scene)
            if link.led_entity
        }
        for lamp in g.entities:
            if lamp.startswith("switch.") and lamp in keypad:
                raise ValueError(f"{lamp} is the keypad light of {keypad[lamp]}: it cannot be a lamp")
        self.store.put(KIND_LAMP_GROUP, g.id, g.model_dump())
        self._mirror_all()  # a lamp joining or leaving, or a new floor, changes what they hold
        self._watch(self._look_lights or ())  # a switch that joined is watched at once, not from the next look
        self.wake()
        return g

    async def lamp_overlaps(self) -> dict[str, list[dict]]:
        """For each lamp in this storyline's groups that a keypad scene also sets: the Cadence Scenes, in every storyline,
        whose links press such a scene. One question per distinct keypad scene, none when there is no lamp to ask about,
        and a scene that cannot be read names nothing."""
        mine = {lamp for g in self.lamp_groups() for lamp in g.entities}
        if not mine:
            return {}
        pressed: dict[str, list[dict]] = {}  # keypad scene entity -> the Cadence Scenes whose links press it
        for sid in storyline_ids(self.store.base):
            title = storyline_title(self.store.base, sid)
            for scene in scoped(self.store.base, sid).list(KIND_SCENE):
                for link in _readable_links(scene):
                    who = {"scene": scene.get("name") or scene.get("id"), "storyline": title, "own": sid == self.storyline}
                    if who not in pressed.setdefault(link.entity_id, []):
                        pressed[link.entity_id].append(who)
        out: dict[str, list[dict]] = {}
        for entity_id, who in pressed.items():
            try:
                lights = await self.exec.lutron_scene_lights(entity_id)
            except Exception:  # noqa: BLE001
                continue
            for lamp in dict.fromkeys(lights):
                if lamp in mine:
                    out.setdefault(lamp, []).extend(w for w in who if w not in out.get(lamp, []))
        return out

    def delete_lamp_group(self, group_id: str) -> bool:
        deleted = self.store.delete(KIND_LAMP_GROUP, group_id)
        self._mirror_all()
        self._watch(self._look_lights or ())
        self.wake()
        return deleted

    def save_lamp_scene(self, s: LampScene) -> LampScene:
        self.store.put(KIND_LAMP_SCENE, s.id, s.model_dump())
        self._mirror_one(s.id, s.name)
        self.wake()
        return s

    def delete_lamp_scene(self, scene_id: str) -> bool:
        used = [d["name"] for d in self.store.list(KIND_SCENE) if scene_id in d.get("lamp_scene_ids", [])]
        if used:
            raise LookupError(f"used by scene(s): {', '.join(used)}")
        gone = self.lamp_scenes().get(scene_id)
        deleted = self.store.delete(KIND_LAMP_SCENE, scene_id)
        self._mirror_one(scene_id, gone.name if gone else scene_id)
        self.wake()
        return deleted

    # ------------------------------------------------------------------ the lamp editor
    def _lamp_name(self, entity_id: str) -> str:
        return ((self.ha.states.get(entity_id) or {}).get("attributes") or {}).get("friendly_name") or entity_id

    def lamps_live(self) -> list[dict]:
        """Every lamp in every group, in group order: what it is doing now, what it can do, the look's target for it and
        whether it was changed by hand. A lamp with no state at all cannot be reached and can do nothing."""
        rows: list[dict] = []
        for group in self.lamp_groups():
            for entity in group.entities:
                state = self.ha.states.get(entity)
                level = read_level(state)
                caps = caps_for(entity, state.get("attributes") or {}) if state else LampCaps(False, False, False, None, None)
                target = self.lamps.targets.get(entity)
                rows.append(
                    {
                        "entity_id": entity,
                        "name": self._lamp_name(entity),
                        "group_id": group.id,
                        "group_name": group.name,
                        "min_percent": group.min_percent,
                        "reachable": level is not None,
                        "level": level,
                        "can": asdict(caps),
                        "target": {"brightness": target.brightness, "colour": target.colour} if target else None,
                        "by_hand": entity in self.lamps.by_hand,
                        "left_alone": entity in self.lamps.left,
                        "leave_alone": group.leave_alone,
                    }
                )
        return rows

    def _editor_targets(self, scene: LampScene) -> dict[str, LampTarget]:
        """The editor's levels resolved as a look's are; a level for a lamp in no group is refused (ValueError)."""
        groups = self.lamp_groups()
        grouped = {e for group in groups for e in group.entities}
        if stray := sorted(scene.levels.keys() - grouped):
            raise ValueError(f"not in a lamp group: {', '.join(stray)}")
        return resolve([scene], groups)

    def lamp_preview(self, levels: dict[str, LampLevel]) -> None:
        """Send these levels to the lamps now, with no check (the editor's sliders); they count as changed by hand.
        Returns at once. A lamp in no group is refused (ValueError) and nothing is sent."""
        targets = self._editor_targets(LampScene(id="preview", name="Preview", levels=levels))
        try:
            with self.exec.deliberate():  # someone's press: what it sends is theirs, not a look Cadence applied
                sent = self.lamps.preview(targets)  # none in a dry run, nor any it could not reach
        except Exception as exc:  # noqa: BLE001 — a broken preview is said, never raised to the editor
            self._lamps_broke(exc)
            return
        self._lamps_handed_over({e: t for e, t in targets.items() if e in sent})

    def lamp_try(self, scene: LampScene) -> None:
        """Send a lamp scene as the editor holds it, saved or not, as a burst with its check (Try it); its lamps count as
        changed by hand. Returns at once. A level for a lamp in no group is refused (ValueError) and nothing is sent."""
        targets = self._editor_targets(scene)
        if not targets:
            return
        said = f"Try: sending '{scene.name}' to its lamps"
        self._log("info", "scene", said, {"lamp_scene_id": scene.id, "lamps": sorted(targets), "dry_run": self.is_dry_run()})
        try:
            with self.exec.deliberate():  # as above
                self.lamps.try_now(targets)
        except Exception as exc:  # noqa: BLE001 — as above
            self._lamps_broke(exc)
            return
        if not self.is_dry_run():
            self._lamps_handed_over(targets)

    def lamp_grab(self, scene: LampScene) -> dict:
        """The lamp scene with every lamp's live level (see `grab`), and the lamps that could not be read."""
        got, unreachable = grab(scene, self.lamp_groups(), self.ha.states)
        return {"scene": got, "unreachable": unreachable}

    def lamp_diff(self, scene: LampScene) -> dict:
        """What saving this lamp scene would change against the stored one with its id (see `diff`), each lamp's colours
        judged by what it can do where Home Assistant says (a lamp it says nothing of is judged on the colours as stored)."""
        groups = self.lamp_groups()
        saved = self.lamp_scenes().get(scene.id)
        lamps = {e for group in groups for e in group.entities} | scene.levels.keys() | (saved.levels.keys() if saved else set())
        attrs = {e: (self.ha.states.get(e) or {}).get("attributes") or {} for e in lamps}
        caps = {e: caps_for(e, a) for e, a in attrs.items() if e.startswith("switch.") or a.get("supported_color_modes")}  # where Home Assistant says
        return diff(saved, scene, groups, {e: self._lamp_name(e) for e in lamps}, caps=caps)

    # ------------------------------------------------------------------ lamp scenes as Home Assistant scenes
    @property
    def _mirror_tasks(self) -> set[asyncio.Task]:
        return self.ha_scenes.tasks

    def _mirror_one(self, scene_id: str, name: str) -> None:
        """Bring one lamp scene's Home Assistant scene into step with the store: written, or removed if it is gone. One
        that another storyline holds is that storyline's to keep in step, and is left alone."""

        async def job() -> None:
            scene = self.lamp_scenes().get(scene_id)
            if scene is None:
                if self.store.base.get(KIND_LAMP_SCENE, scene_id) is not None:
                    return  # another storyline's (a delete of it was refused): its mirror stays
                await self.ha_scenes.delete(scene_id)
            else:
                await self.ha_scenes.put(scene, self.lamp_groups())

        self._mirror(job, f"Lamp scene {name}")

    def _mirror_all(self) -> None:
        """Write every lamp scene's Home Assistant scene and remove those whose lamp scene is gone. The reconcile removes
        every mirrored scene it is not handed, so it is handed every storyline's, whichever engine asks; each storyline's
        scenes with its own lamp groups, so a scene is written as `_mirror_one` writes it."""

        async def job() -> None:
            sets: list[tuple[list[LampScene], list[LampGroup]]] = []
            for sid in storyline_ids(self.store.base):
                view = scoped(self.store.base, sid)
                scenes = [LampScene(**d) for d in view.list(KIND_LAMP_SCENE)]
                sets.append((scenes, [LampGroup(**d) for d in view.list(KIND_LAMP_GROUP)]))
            await self.ha_scenes.reconcile(sets)

        self._mirror(job, "The lamp scenes")

    def _mirror(self, job: Callable[[], Any], what: str) -> None:
        """Run `job` (it writes Home Assistant's scenes) in the background, after the one before it; if it fails, `what`
        could not be kept in step. With no event loop running it does nothing: the reconcile at the next connect catches
        up. Returns at once."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        task = asyncio.create_task(self._mirroring(job, what, set(self._mirror_tasks)))
        for tasks in (self._mirror_tasks, self._mirror_own):
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    async def _mirroring(self, job: Callable[[], Any], what: str, before: set[asyncio.Task]) -> None:
        loop = asyncio.get_running_loop()
        if waiting := [t for t in before if not t.done() and t.get_loop() is loop]:
            await asyncio.wait(waiting)  # one change at a time, in order: a save then a delete arrive in that order
        try:
            await job()
        except Exception as exc:  # noqa: BLE001 — Home Assistant's scenes must never fail a save
            log.debug("Home Assistant's scenes not written", exc_info=True)
            why = str(exc) or type(exc).__name__
            self._log("error", "system", f"{what} could not be kept in step with Home Assistant: {why}", {"error": why})

    async def mirrored(self, timeout: float | None = None) -> None:
        """Wait, MIRROR_WAIT_S at most, for Home Assistant's scenes to be written (the lamp routes answer after). A
        failure is logged where it happens; running out of time is logged here, and the writing carries on."""
        loop = asyncio.get_running_loop()
        tasks = {task for task in self._mirror_tasks if task.get_loop() is loop}
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=MIRROR_WAIT_S if timeout is None else timeout)
        if pending:
            self._log("warning", "system", "Home Assistant's lamp scenes are still being written; they carry on in the background")

    def templates(self) -> dict[str, Template]:
        return {d["id"]: Template(**d) for d in self.store.list(KIND_TEMPLATE)}

    def plan(self, day: date) -> DayPlan | None:
        raw = self.store.get(KIND_PLAN, day.isoformat())
        return DayPlan(**raw) if raw else None

    def is_dry_run(self) -> bool:
        """Whether nothing may be sent: the add-on's switch or the site's is on, or, for another storyline than the first
        (which has none of its own), this storyline's. An engine whose storyline was removed never sends again."""
        return bool(self._removed or self.opts.dry_run or self.settings().dry_run) or self._own_dry_run()

    def _own_dry_run(self) -> bool:
        """Whether this storyline is in the dry run of its own. The first one has none, and its document is not asked."""
        return not self.primary and bool((self.store.base.get(KIND_STORYLINE, self.storyline) or {}).get("dry_run"))

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def monotonic(self) -> float:
        """Seconds by a clock that nothing puts forward or back, to tell when the host's was (`_clock_put_forward`)."""
        return time.monotonic()

    # ------------------------------------------------------------------ HA events
    def _on_connection(self, up: bool) -> None:
        self.publisher.reset()  # state-only entities vanish when Home Assistant restarts: post them again
        self.exec.forget_lutron_fades()
        if up:
            self.hands.connected()  # what Home Assistant did while Cadence was away is not known
            self._registry, self._devices = None, {}  # not read since this connection: `_lutron` leans the safe way
            self._load_registries_soon()
            try:
                self.lamps.resume()  # a lamp fade saved before a restart, or under way across a reconnect, carries on
            except Exception:  # noqa: BLE001 — the lamps must never stop the engine from starting
                log.warning("the lamp fade could not be resumed", exc_info=True)
            if self.primary:  # every storyline's scenes, once for the site
                self._mirror_all()  # changed while Cadence was away, or made by scene.create: lost with a restart
        # A Lutron fade is forgotten with the rest (at start-up too: none is tracked across a restart); a lamp fade
        # carries on, and the transition with it.
        if self.transition and not self.lamps.fading:
            self.transition = None
            self._persist_runtime()
        if up:
            cfg = self.ha.config or {}
            tzname = cfg.get("time_zone") or "UTC"
            try:
                self.tz = ZoneInfo(tzname)
            except Exception:  # noqa: BLE001
                self.tz = ZoneInfo("UTC")
            self._journal_live = True  # the clock reads local time from here on: the journal can record
            lat, lon = cfg.get("latitude"), cfg.get("longitude")
            if lat is not None and lon is not None:
                self.sun = Sun(float(lat), float(lon), tzname, float(cfg.get("elevation") or 0))
            place = {"time_zone": str(self.tz), "latitude": lat, "longitude": lon, "elevation": cfg.get("elevation")}
            if place != self._place:  # kept for the next start, whose first tick runs before this
                self._place = place
                self._persist_runtime()
            self._back_at = self.now().astimezone(UTC)  # (the building's place is known from here on: nothing is judged before it is)
            if self.primary:  # one connection for the whole site: said once
                self._log("info", "system", f"Connected to Home Assistant ({tzname}, {lat}, {lon})")
            # The coming days are worked out again with the calendars Home Assistant now answers for: a list made while
            # it was away reads calendar-rule days as the default.
            self.days_stale()
        elif self.primary:
            self._log("warning", "system", "Lost connection to Home Assistant")
        self.wake()

    # ------------------------------------------------------------------ where a change came from
    def _load_registries_soon(self) -> None:
        """Read Home Assistant's entity and device lists in the background (never inside a listener). Returns at once;
        with no event loop running it does nothing, and the next connection reads them."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        task = asyncio.create_task(self._load_registries())
        self._registry_tasks.add(task)
        task.add_done_callback(self._registry_tasks.discard)

    async def _load_registries(self) -> None:
        try:
            entities = await self.ha.command("config/entity_registry/list")
            devices = await self.ha.command("config/device_registry/list")
            if not isinstance(entities, list) or not isinstance(devices, list):  # not the lists: as good as not read
                raise ValueError("Home Assistant did not answer with its lists")
            registry = {e["entity_id"]: e for e in entities or [] if isinstance(e, dict) and e.get("entity_id")}
            areas = {d["id"]: d.get("area_id") for d in devices or [] if isinstance(d, dict) and d.get("id")}
        except Exception as exc:  # noqa: BLE001 — without them a change is judged on the entities a call names
            log.debug("the registries could not be read", exc_info=True)
            self._registry, self._devices = None, {}
            if not self._registry_failed and self.primary:  # the site's lists: said once, by the primary engine
                why = str(exc) or type(exc).__name__
                self._log(
                    "warning",
                    "system",
                    f"Home Assistant's device lists could not be read ({why}): any scene, switch or button pressed through Home "
                    "Assistant will count as the cause of a light change",
                    {"error": why},
                )
            self._registry_failed = True
            return
        self._registry, self._devices, self._registry_failed = registry, areas, False

    def _lutron(self, entity_id: str) -> bool:
        """Whether an entity is the Lutron system's (its integration's name has "lutron" in it). While the registries
        have not been read since the connection, any scene, switch or button counts: a tablet's press of a keypad scene
        must never be taken for a wall control, so when unsure a change leans towards "through Home Assistant"."""
        if self._registry is None:
            return entity_id.startswith(UNREAD_LUTRON)
        entry = self._registry.get(entity_id)
        return bool(entry) and "lutron" in str(entry.get("platform") or "").lower()

    def _expand_target(self, target: dict) -> set[str]:
        """The entities a call's target reaches: those it names, and those of the areas, devices and labels it names. An
        entity is in an area when it is set there, or when it has no area of its own and its device is there. What it
        cannot read (a number, a nested list, a registry entry of another shape) is passed over: it never raises."""
        named = {key: _strings(val) for key, val in target.items()} if isinstance(target, dict) else {}
        out = set(named.get("entity_id", set()))
        areas, devices, labels = (named.get(k, set()) for k in TARGET_KEYS[1:])
        if not self._registry or not (areas or devices or labels):
            return out
        for eid, entry in self._registry.items():
            device = entry.get("device_id")
            device = device if isinstance(device, str) else None
            area = entry.get("area_id")
            area = area if isinstance(area, str) and area else self._devices.get(device or "")
            area = area if isinstance(area, str) else None
            if (area and area in areas) or (device and device in devices) or labels & _strings(entry.get("labels")):
                out.add(eid)
        return out

    def _user_name(self, user_id: str) -> str | None:
        """The name of the person Home Assistant links to a user, if there is one."""
        for eid, state in self.ha.states.items():
            if eid.startswith("person."):
                attrs = state.get("attributes") or {}
                if attrs.get("user_id") == user_id:
                    return attrs.get("friendly_name") or eid.split(".", 1)[1]
        return None

    async def _on_state(self, entity_id: str, old: dict | None, new: dict | None) -> None:
        if entity_id.startswith(("light.", "switch.")):  # (the watch keeps only the switches of the look that is on)
            try:
                self.hands.note_state(entity_id, old, new)
            except Exception:  # noqa: BLE001 — the watch must never stop the rest of a state change
                log.warning("a light's change could not be noted: %s", entity_id, exc_info=True)
        try:
            if entity_id.startswith(("light.", "switch.")) and entity_id in self._lamps_heard():  # the prefix first: this runs on every change
                heard = self.lamps.on_state(entity_id, old, new)
                if heard == "by_hand":
                    was, live = read_level(old), read_level(new)
                    on = was is not None and live is not None and was.brightness == 0 < live.brightness
                    self._lamp_by_hand(entity_id, reported=was is not None, switched_on=on)  # (`reported`: not one coming back)
                elif heard == "left":
                    self._lamp_by_hand(entity_id, reported=False)  # the fade-off hears of it; it is never judged for a put-back
                if entity_id in self._off_lamps and ((old or {}).get("state") == "on") != ((new or {}).get("state") == "on"):
                    self.wake()  # on or off: the building may have gone dark, or stopped being dark
        except Exception:  # noqa: BLE001 — the lamps must never stop the rest of a state change
            log.warning("a lamp's state change could not be handled: %s", entity_id, exc_info=True)
        try:
            if entity_id.startswith("scene.") and was_activated(old, new):
                self._lamp_scene_activated(entity_id, new)
        except Exception:  # noqa: BLE001 — as above
            log.warning("a lamp scene's activation could not be handled: %s", entity_id, exc_info=True)
        s = self.settings()
        watched = {s.sky.lux_entity, s.asleep_entity, s.auto_entity, "sun.sun"}
        for rule in s.rules:
            for c in rule.conditions:
                if c.live and c.entity_id:
                    watched |= self._sensor_members(c.entity_id, s)
        today = self.now().date()
        yday = add_days(today, -1)
        running = self._chapters_for(today, s, live=True) + self._chapters_for(yday, s, live=True) if self._away_look() else []
        chapters = self._chapters_for(today, s) + self._chapters_for(yday, s) + running
        for ch in chapters:
            if ch.start.kind == "sensor" and ch.start.entity_id:
                watched |= self._sensor_members(ch.start.entity_id, s)
            if ch.hold:
                watched |= self._sensor_members(ch.hold.entity_id, s)
            if ch.end is not None and ch.end.kind in ("sensor", "quiet") and ch.end.entity_id:
                watched |= self._sensor_members(ch.end.entity_id, s)
        # The motion sensors, each an entity or a Cadence group: the global one, the chapters' (yesterday's, which may still run,
        # too) and the defaults', as `_what_runs` last found them. Someone seen is remembered here, between two ticks.
        for ref in {s.motion_entity, *(ch.motion_entity for ch in chapters), *self._beneath_watch}:
            members = self._sensor_members(ref, s)
            watched |= members
            if entity_id in members and new and new.get("state") == "on" and self._seen(ref, s).on:
                self.motion_last_on[ref] = time.time()
        if entity_id in self.expected_leds or entity_id in self._all_led_entities():
            self._check_led(entity_id, old, new)
            self.wake()
            return
        if entity_id in self._presence_members:
            p = self.presence
            if p and p.state == "in_use" and "on" in ((old or {}).get("state"), (new or {}).get("state")):
                p.last_activity = self.now().isoformat()  # someone was there until this moment, or is there now
            self.wake()
            return
        if entity_id in self._away_members:
            a = self.away
            if a and a.state == "visit" and "on" in ((old or {}).get("state"), (new or {}).get("state")):
                a.last_activity = self.now().isoformat()
            self.wake()
            return
        if entity_id in watched:
            self.wake()
            return

    def _lamps_heard(self) -> set[str]:
        """Every lamp in a group, for a light's or a switch's change. It never raises: with lamp groups that cannot be
        read it answers none, and says why once for each reason (as `_watch` does), not at every change."""
        try:
            lamps = self.lamps.watched()
        except Exception as exc:  # noqa: BLE001 — runs in the WebSocket reader, on every light's change
            why = f"{type(exc).__name__}: {exc}"
            if self._lamp_changes_failed != why:
                self._lamp_changes_failed = why
                log.warning("the lamp groups could not be read; a lamp's change is not handled until they can be", exc_info=True)
            return set()
        self._lamp_changes_failed = None
        return lamps

    def _chapters_for(self, day: date, s: Settings, *, live: bool = False) -> list[Chapter]:
        """A detached day's own chapters, else template chapters plus any added to this date only.
        `live` asks for what the building runs right now: the Away template's, while it is on away lights."""
        look = self._away_look() if live else None
        if look:
            return list(look.chapters)
        p = self.plan(day)
        if p and p.chapters is not None:
            return list(p.chapters)
        t = self._template_for(day, s)
        return list(t.chapters if t else []) + list(p.extra_chapters if p else [])

    def _music_choice(self, ch: Chapter | None, day: date, s: Settings, *, live: bool) -> MusicChoice | None:
        """Which of a chapter's music choices `day` gets: the first whose conditions all hold, top to bottom.
        None is the chapter's own music. `live` reads sensors as they are now; without it (another date) a
        condition on a sensor cannot be judged, and a choice that needs one is passed over."""
        if not ch or not ch.music or not ch.music.choices:
            return None
        named, read = self._named_conditions(s), self._day_read(day, s)
        conds = self._with_named((c for choice in ch.music.choices for c in choice.when), named)
        if any(c.kind == "calendar" for c in conds):
            self._music_reads_calendar = True
        events = self._events(read, s, conds, known=True)  # a choice whose calendar has no read that counts is passed over
        switches = self._switches(day, s, named, read, known=True)
        sensor = (lambda ref: self._sensor_state(ref, s)) if live else None
        numeric = self.ha.numeric if live else None
        for choice in ch.music.choices:
            if all(eval_condition(c, day, events, sensor, numeric, named, switches)[0] is True for c in choice.when):
                return choice
        return None

    @staticmethod
    def _music_rows(ch: Chapter | None, choice: MusicChoice | None) -> list[dict]:
        """A chapter's music actions in the order they run with `choice`, each with where it sits (`ref`)."""
        out: list[dict] = []
        for ref, m in ch.music.actions(choice) if ch and ch.music else []:
            d = m.model_dump(exclude_none=True)
            d["ref"] = ref  # as Executor.run_music_actions reports it
            out.append(d)
        return out

    @staticmethod
    def _choice_name(choice: MusicChoice | None) -> str | None:
        return (choice.name.strip() or "Other music") if choice else None

    def _enrich_music(self, chapters: list[ResolvedChapter], by_id: dict[str, Chapter], day: date, s: Settings) -> None:
        """Attach each chapter's music as it would run on `day`, for the planner's music strip and the timeline
        on sensor.cadence_status. Sensors are read for today only."""
        live = day == self.now().date()
        for r in chapters:
            ch = by_id.get(r.chapter_id)
            if ch:
                choice = self._music_choice(ch, day, s, live=live)
                r.music = self._music_rows(ch, choice)
                r.music_name = self._choice_name(choice)

    def _all_led_entities(self) -> set[str]:
        out = set()
        for sc in self.scenes().values():
            for link in sc.ha_scenes:
                if link.led_entity:
                    out.add(link.led_entity)
        return out

    # ------------------------------------------------------------------ override detection
    def _check_led(self, entity_id: str, old: dict | None, new: dict | None) -> None:
        if not new or not old:
            return
        ns, os_ = new.get("state"), old.get("state")
        if ns == os_ or ns in ("unknown", "unavailable") or os_ in ("unknown", "unavailable"):
            return
        now_ts = time.time()
        exp = self.expected_leds.get(entity_id)
        if exp:
            want, until = exp
            if ns == want:
                # Our scene landed (fade finished or immediate).
                self.expected_leds.pop(entity_id, None)
                if want == "on":
                    self.active_leds.add(entity_id)
                self._log("info", "scene", f"{entity_id} now {ns} as expected")
                self._emit_status_soon()
                return
            if now_ts < until:
                return  # transitional flicker inside the grace window
        if not self._running_the_look():
            return
        if (entity_id in self.active_leds and ns == "off") or (entity_id not in self.active_leds and ns == "on"):
            self._hand_changed(entity_id, ns)

    @property
    def _hold_chapter(self) -> Chapter | None:
        """The chapter whose choice a change by hand follows, and whose a hold begun now is: the one running."""
        return self._running.chapter if self._running is not None else None

    @property
    def _chapter_on(self) -> tuple[date, str] | None:
        """What tells one run of a chapter from another: the day and the id of the one running."""
        return (self._running.day, self._running.chapter.id) if self._running is not None else None

    def _running_the_look(self) -> bool:
        """Whether Cadence is running the look, so that a keypad change is someone's doing."""
        return self._not_running_the_look() is None

    def _not_running_the_look(self) -> str | None:
        """Why Cadence is not running the look (in plain words), or None when it is: it is switched on and auto mode is, the building is
        in use, the lights are not on their way back to the away look, nor to the default beneath, and a look is on."""
        if self.paused is not None:
            return "Cadence is off"
        if not (self.last_status and self.last_status.auto_active):
            return "auto mode is off"
        if self.presence and self.presence.state != "in_use":  # keypad LEDs follow the lights going off: nobody pressed anything
            return "the building is empty" if self.presence.state == "empty" else "the lights are fading off"
        if self.away and self.away.state == "returning":  # and here they follow the away look
            return "the away lights are coming back"
        if self._fading_out():  # a light changed now stays as set until the chapter has ended, and then goes with the rest
            return "the chapter is fading out"
        if self.applied is None:
            return "no look is on"
        return None

    def _hand_changed(self, led: str, state: str) -> None:
        """Someone changed the lights: the look's LED went off, or another scene's came on. On a chapter that holds,
        the hold begins here and now, as it always has, with a reason that names the look; which lights changed, and
        by whom or what, is worked out two seconds later by `_judge_hand_change`, which says it in Activity and acts
        on the chapter's choice. On a chapter that puts its lights back no hold begins here: the judging decides.
        Runs in the WebSocket reader: it never waits."""
        self._by_hand()
        pending = self._hand_pending
        if pending is None and self.hold.active:
            return  # a hold already in force stays as it is: a change during it is not judged
        mode = hand_mode(self._hold_chapter)
        began = False
        if mode in HOLDING_MODES and not self.hold.active:
            # Also for a change while a judging waits, when the hold the first change began has already ended (Resume, a
            # chapter change, a look applied by hand) or the first change was carried on: every change outside a hold
            # on a chapter that holds begins one, as it always has.
            self._begin_hold(self._look_words(), said=False)
            began = True
        if pending is not None:
            if began:
                pending.update(mode=mode, since=self.hold.since, said=False)  # judged as the hold now in force
            elif mode == "carry_on" and not self.hold.active:
                pending.update(mode=mode, since=None)  # the first change's hold has ended, and the chapter carries on
            elif mode == "put_back" and not self.hold.active and pending["mode"] != mode:
                # The first change's hold has ended, and the chapter now puts its lights back: judged as of now.
                pending.update(mode=mode, since=None, look=self._look_key(), holds=self._holds_begun)
        else:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                # No event loop (never so in a running add-on): nothing can be judged; the hold is said as it is.
                if began:
                    self._log("warning", "override", f"{self.hold.reason}: {self._holding_words()}")
                return
            pending = self._hand_pending = {
                "at": self.hands.clock(),
                "when": self.now().isoformat(timespec="seconds"),
                "mode": mode,
                "since": self.hold.since if began else None,
                "said": False,  # the Activity line of the hold it began has been written
                "pressed": [],
                # For a chapter that puts its lights back: the look that was on, and how many holds had begun.
                "look": self._look_key(),
                "holds": self._holds_begun,
            }
            self._hand_task = loop.create_task(self._judge_hand_change())
            self._hand_task.add_done_callback(self._hand_done)
        if state == "on" and led not in pending["pressed"]:
            pending["pressed"].append(led)  # another scene's LED: that scene was pressed

    def _hand_done(self, task: asyncio.Task) -> None:
        if self._hand_task is task:
            self._hand_task = None

    def _look_names(self) -> list[str]:
        """The names of the Cadence Scenes of the look that is on."""
        scenes = self.scenes()
        ids = (self.applied or {}).get("scenes") or []
        return [scenes[sid].name for sid in ids if isinstance(sid, str) and sid in scenes]

    def _look_words(self) -> str:
        """The reason a hold begins with, before the change is judged: "The lights of <the look> were changed by hand"."""
        try:
            return look_changed(self._look_names())
        except Exception:  # noqa: BLE001 — the hold must begin whatever the scenes say
            log.warning("the look's scenes could not be named", exc_info=True)
            return look_changed([])

    async def _judge_hand_change(self) -> None:
        """Wait `SETTLE_S` for the lights' own changes, work out which lights changed and where the change came from,
        then say so and act on the chapter's choice: hold (the hold began at once; its reason is set now), carry on, or
        put back (`_act_put_back`). A failure here is logged, and the change counts as made through Home Assistant and
        not known."""
        try:
            await asyncio.sleep(hands.SETTLE_S)
            pending = self._hand_pending
            if pending is None:
                return
            names: dict[str, str] = {}
            try:
                change = await self._what_changed(pending, names)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — lean towards "through Home Assistant": never put back on a guess
                log.warning("could not tell where a change by hand came from", exc_info=True)
                change = HandChange(lights=[], scene=None, source="home_assistant", by=None, known=False)
            self._act_on_hand_change(pending, change, names)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a task's failure must not go unseen
            log.exception("a change by hand could not be judged")
        finally:
            pending, self._hand_pending = self._hand_pending, None
            if pending is not None:
                self._say_unsaid_hold(pending)

    def _holds_for(self, pending: dict) -> bool:
        """Whether the hold in force is the one `pending`'s change began."""
        return bool(self.hold.active and pending.get("since") and self.hold.since == pending["since"])

    def _say_unsaid_hold(self, pending: dict) -> None:
        """A hold begun without its Activity line always gets one: when the judging was cancelled (the engine stopping)
        or failed before it wrote it, the line says the hold with the reason it has."""
        if pending.get("said") or not self._holds_for(pending):
            return
        pending["said"] = True
        try:
            self._log("warning", "override", f"{self.hold.reason}: {self._holding_words()}")
        except Exception:  # noqa: BLE001 — the store may be what failed, or already closed on the way out
            log.warning("the hold's Activity line could not be written", exc_info=True)

    async def _what_changed(self, pending: dict, names: dict[str, str]) -> HandChange:
        """The `HandChange` for `pending`. Fills `names` with the names of the scenes pressed."""
        if self._look_lights is None and (self.applied or {}).get("scenes"):
            # Not asked for since this look (a restart keeps the look, not its lights): asked for now.
            await self._learn_look_lights(list(self.applied["scenes"]), self._look_asked)
        pressed = None
        if pending["pressed"]:
            pressed, name = self._pressed_scene(pending["pressed"][0])
            names[pressed] = name
        return self.hands.judge(
            self._look_lights, pending["at"], pressed=pressed, lutron=self._lutron, expand=self._expand_target, user_name=self._user_name
        )

    def _pressed_scene(self, led: str) -> tuple[str, str]:
        """The Home Assistant scene a keypad LED belongs to, and its name: the Cadence Scene's that holds it, else Home
        Assistant's."""
        for sc in self.scenes().values():
            for link in sc.ha_scenes:
                if link.led_entity == led:
                    return link.entity_id, sc.name
        return led, self._ha_name(led)

    def _ha_name(self, entity_id: str) -> str:
        """An entity's name in Home Assistant; its id's own part, as words, when it has none."""
        name = self.ha.attr(entity_id, "friendly_name")
        return str(name) if name else entity_id.split(".", 1)[-1].replace("_", " ")

    def _change_words(self, change: HandChange, names: dict[str, str]) -> str:
        """The change in plain words; the look's words when it names nothing."""
        if not (change.lights or change.scene):
            return self._look_words()
        return change.words(lambda e: names.get(e) or self._ha_name(e), self.lamps.watched())  # a lamp: "by hand"

    def _change_detail(self, change: HandChange) -> dict:
        """The Activity line's detail for a change: every light, by name, and where it came from."""
        return {
            "lights": [{"entity_id": e, "name": self._ha_name(e), "change": k} for e, k in change.lights],
            "scene": change.scene,
            "source": change.source,
            "by": change.by,
            "known": change.known,
        }

    def _kept(self, when: str, text: str, outcome: str) -> None:
        """Keep the latest change for the Now page."""
        self.hand_change = {"at": when, "text": text, "outcome": outcome}
        self._persist_runtime()
        self._emit_status_soon()

    def _act_on_hand_change(self, pending: dict, change: HandChange, names: dict[str, str]) -> None:
        """Say the change in Activity, keep it for the Now page, and act on the chapter's choice."""
        text = self._change_words(change, names)
        detail = self._change_detail(change)
        mode = pending["mode"]
        if mode == "put_back":
            self._act_put_back(pending, change, names, text, detail)
            return
        if mode == "carry_on":
            outcome = "carry_on"
            self._log("info", "override", f"{text}: carrying on", {**detail, "outcome": outcome})
        else:  # hold, hold_for
            outcome = "hold"
            if not self._holds_for(pending):
                # The hold this change began has already ended (Resume, a chapter change in the two seconds): said as
                # such, and the latest change kept for the Now page stays as it was, since nothing holds now.
                self._log("info", "override", f"{text}: the hold had already ended", {**detail, "outcome": None})
                return
            self._set_hold_reason(text)
            self._log("warning", "override", f"{text}: {self._holding_words()}", {**detail, "outcome": outcome})
            pending["said"] = True
        self._kept(pending["when"], text, outcome)

    # ------------------------------------------------------------------ put them back
    def _act_put_back(self, pending: dict, change: HandChange, names: dict[str, str], text: str, detail: dict) -> None:
        """A change on a chapter that puts its lights back, once judged. Made at a wall control: put back once the look's
        lights have been still (`_wall_change`). Made through Home Assistant, or Cadence cannot tell: a hold begins now,
        two seconds later than on a chapter that holds, and the change is left as set. The template's own off scene
        pressed on a day that runs only when occupied: a hold too, as on a chapter that holds, and the presence logic
        does what it does today. No hold begins once Cadence no longer runs the look the change was made to."""
        off = self._off_scene_pressed(pending)
        if not change.through_ha and not off:
            self._wall_change(change, names, at=pending["at"], when=pending["when"], look=pending.get("look"), holds=pending.get("holds", 0))
            return
        if not self.hold.active and self._running_the_look() and pending.get("look") == self._look_key():
            self._begin_hold(text, said=False)
            pending["since"] = self.hold.since
        if not self._holds_for(pending):
            # A hold already in force, or Cadence no longer runs that look (the building emptied, auto mode went off, the
            # chapter changed): nothing begins, and the latest change kept for the Now page stays as it was.
            self._log("info", "override", f"{text}: left as set", {**detail, "outcome": None})
            return
        tail = self._holding_words() if off else f"left as set, {self._holding_words()}"
        self._log("warning", "override", f"{text}: {tail}", {**detail, "outcome": "hold"})
        pending["said"] = True
        self._kept(pending["when"], text, "hold")

    def _off_scene_pressed(self, pending: dict) -> bool:
        """Whether the change lit the keypad LED of the off scene of the day that runs only when occupied (its own off
        scene, while presence runs): how people leave, which is never put back."""
        sc = self.scenes().get(self._presence_off) if self._presence_off and self.presence else None
        leds = {ln.led_entity for ln in sc.ha_scenes if ln.led_entity} if sc else set()
        return bool(leds.intersection(pending["pressed"]))

    def _is_record_of(self, day: date, chapter_id: str) -> bool:
        """Whether `applied` is the record of `day`'s chapter `chapter_id`, whichever of its looks it holds, sent or not."""
        a = self.applied or {}
        return (a.get("date"), a.get("chapter_id")) == (day.isoformat(), chapter_id)

    def _look_sent(self) -> bool:
        """Whether `applied` is the record of a look really sent: not of a chapter only counted as current, in an empty building
        (`noted`) or waiting for the next one after a template change (`deferred`)."""
        a = self.applied
        return bool(a) and not (a.get("noted") or a.get("deferred"))

    def _look_is_on(self, src: date, chapter_id: str) -> bool:
        """Whether the look of `src`'s chapter `chapter_id` is on: `applied` is that chapter's record, the look was really sent, and
        "run only when occupied" has not emptied the building since, nor is fading it off. Every look that goes out writes a new
        record; a building that empties leaves the old one, so the record alone does not say that the lights are on. The mode's
        state goes when the mode ends: a tick that asks about the building it found asks before it steps or ends the mode."""
        return self._is_record_of(src, chapter_id) and self._look_sent() and (self.presence is None or self.presence.state == "in_use")

    def _look_key(self) -> tuple | None:
        """The look that is on, to tell whether it is still the one: its day, chapter, variant and Cadence Scenes. None
        when no look was sent (`_look_sent`)."""
        a = self.applied
        if not self._look_sent():
            return None
        return (a.get("date"), a.get("chapter_id"), a.get("variant_key"), tuple(a.get("scenes") or ()))

    def _put_back_stops(self, look: tuple | None, holds: int, since: float | None = None) -> str | None:
        """Why the look `look` may not be put back now (in plain words), or None when it may: no hold has begun since
        `holds` were counted, Home Assistant is connected (and has not reconnected since `since`, the wait's first change:
        what it did in between is not known), Cadence is running the look, as `_check_led` asks (`_not_running_the_look`), and
        it is still the look that was on."""
        if self.hold.active or holds != self._holds_begun:
            return "a hold began"
        if not self.ha.connected.is_set():
            return "Home Assistant is not connected"
        if since is not None and self.hands.blind_since(since):
            return "Home Assistant reconnected"
        return self._not_running_the_look() or self._look_moved(look, self._look_key())

    @staticmethod
    def _look_moved(look: tuple | None, now: tuple | None) -> str | None:
        """How the look `now` differs from `look`, in plain words; None when it is the same look."""
        if look is None or now is None:
            return "no look is on"
        if now[:2] != look[:2]:
            return "the chapter changed"
        if now != look:
            return "the look changed"
        return None

    def _not_put_back(self, w: dict, why: str) -> None:
        """Say that the change `w` waited with is not put back, and why."""
        text = self._change_words(w["change"], w["names"])
        self._log("info", "override", f"{text}: not put back, {why}", {**self._change_detail(w["change"]), "outcome": None})

    def _wall_change(
        self,
        change: HandChange,
        names: dict[str, str],
        *,
        at: float,
        when: str,
        look: tuple | None,
        holds: int,
        lamps: Iterable[str] = (),
        keypad: bool = True,
    ) -> None:
        """A change made at a wall control, on a chapter that puts its lights back, seen at `at` (the hand watch's clock):
        folded into the wait under way, if one waits for the same look, else a new wait begins, unless Cadence has put
        the lights back `RESTORES` times in the last `RESTORES_WITHIN_S` seconds, or `RESTORES_PER_CHAPTER` times since
        the chapter began: then it stops putting them back and holds. `keypad`: the look's keypad lights changed (its
        scenes are pressed when the wait ends); `lamps`: the lamps changed at their own switch (each re-sent its target).
        A lamp's change past the limits begins no hold: lamps never begin one, and it stays as it was set. Runs in a
        task, never in a listener."""
        if keypad:
            self._drop_landing()  # a keypad change by hand: the restore it follows is not checked any more
        w = self._put_back
        if w is not None and w["phase"] == "waiting":
            if w["look"] == look:
                w["change"] = _folded(w["change"], change)  # one wait, one message: the lights changed since the first
                w["names"].update(names)
                w["latest"] = max(w["latest"], at)
                w["lamps"] |= set(lamps)
                w["keypad"] = w["keypad"] or keypad
                return
            # A change to another look: the look changed during the wait, which ends; this change is a fresh one.
            self._not_put_back(w, self._look_moved(w["look"], look) or "the look changed")
            self._cancel_put_back()
        text = self._change_words(change, names)
        detail = self._change_detail(change)
        why = self._put_back_stops(look, holds)
        if why:
            self._log("info", "override", f"{text}: not put back, {why}", {**detail, "outcome": None})
            return
        self._cancel_put_back()  # a restore still being sent finishes (it is said and counted); its landing check is apart
        now = self.hands.clock()
        while self._restores and now - self._restores[0] >= RESTORES_WITHIN_S:
            self._restores.popleft()
        if len(self._restores) >= RESTORES or self._chapter_restores >= RESTORES_PER_CHAPTER:
            reason = f"{text}: keeps being changed, so Cadence has stopped putting it back"
            if not keypad:  # a lamp: left as it was set, marked by hand, and nothing holds
                self._log("warning", "override", reason, {**detail, "outcome": "gave_up"})
                self._kept(when, text, "gave_up")
                return
            self._begin_hold(reason, said=False)
            self._log("warning", "override", f"{reason}: {self._holding_words()}", {**detail, "outcome": "gave_up"})
            self._kept(when, text, "gave_up")
            return
        self._put_back = {
            "phase": "waiting",  # then "sending"
            "change": change,
            "names": dict(names),
            "first": at,  # the wait lasts no longer than STILL_MAX_S from here
            "latest": at,  # the latest change folded in
            "when": when,
            "look": look,
            "holds": holds,
            "lamps": set(lamps),  # lamps changed at their own switch: each re-sent its target
            "keypad": keypad,  # a keypad change is part of it: the look's keypad scenes are pressed
        }
        task = asyncio.get_running_loop().create_task(self._put_back_when_still(change))
        self._put_back_task = task
        self._put_back_tasks.add(task)
        task.add_done_callback(self._put_back_done)

    def _put_back_done(self, task: asyncio.Task) -> None:
        self._put_back_tasks.discard(task)
        if self._landing is task:
            self._landing = None
        if self._put_back_task is task:  # the current wait is over, however it ended: nothing can fold into it any more
            self._put_back_task, self._put_back = None, None

    def _cancel_put_back(self) -> None:
        """Drop the wait under way. A restore being sent is left to finish (it is said and counted). The landing check of
        an earlier restore is not the wait's: it is left alone."""
        task, w = self._put_back_task, self._put_back
        self._put_back_task, self._put_back = None, None
        if task is not None and task is not asyncio.current_task() and not (w and w["phase"] == "sending"):
            task.cancel()

    def _drop_landing(self) -> None:
        """End the landing check: a keypad change by hand came (its own wait presses the scenes again), or a newer
        restore checks its own."""
        task, self._landing = self._landing, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    def _check_landing(self, w: dict, leds: set[str], until: float) -> None:
        """Start the check that the keypad restore of the wait `w` landed (`_landing_check`), in place of any earlier."""
        self._drop_landing()
        rec = {
            "change": self._part_of(w["change"], w["lamps"], of_lamps=False),  # the lamps were put back by their own burst
            "names": w["names"],
            "look": w["look"],
            "holds": w["holds"],
            "since": self.hands.clock(),
            "leds": leds,
            "until": until,
        }
        task = asyncio.get_running_loop().create_task(self._landing_check(rec))
        self._landing = task
        self._put_back_tasks.add(task)  # (cancelled with the rest when the engine stops)
        task.add_done_callback(self._put_back_done)

    async def _landing_check(self, rec: dict) -> None:
        """When the restore's grace time ends: a restored LED still expected on and not lit means the restore was undone
        or did not land, and the keypad change is handed back as one more wall change, with the keypad lights' words.
        Nothing is done when what stops any restore holds now (`_put_back_stops`: a hold began, the look or chapter
        changed, auto mode off, the building emptying, Home Assistant away or reconnected meanwhile)."""
        try:
            await asyncio.sleep(max(0.0, rec["until"] - time.time()))
            self._landing = None
            if self._put_back_stops(rec["look"], rec["holds"], rec["since"]) is not None:
                return
            if not any(self.expected_leds.get(led) == ("on", rec["until"]) and not self.ha.is_on(led) for led in rec["leds"]):
                return  # it landed (a later change is judged as any other)
            when = self.now().isoformat(timespec="seconds")
            self._wall_change(rec["change"], rec["names"], at=self.hands.clock(), when=when, look=rec["look"], holds=rec["holds"])
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a task's failure must not go unseen
            log.exception("a restore's landing could not be checked")

    def _wait_ends(self, w: dict) -> bool:
        """Whether the wait `w` ends without a restore (`_put_back_stops`): said when it does."""
        why = self._put_back_stops(w["look"], w["holds"], w["first"])
        if why is None:
            return False
        if self._put_back is w:
            self._put_back = None
        self._not_put_back(w, why)
        return True

    def _through_ha_meanwhile(self, w: dict) -> HandChange | None:
        """A change made through Home Assistant to the look's lights since the wait `w`'s first change: one makes no
        keypad change while the look's LED is already off, so it was never judged. Only for a wait with a keypad change
        in it: while only lamps wait, the look's LED is lit, and a change to its lights is judged as any other."""
        if not w["keypad"]:
            return None
        return self.hands.through_ha_since(self._look_lights, w["first"], lutron=self._lutron, expand=self._expand_target, user_name=self._user_name)

    def _lamps_left_as_set(self, w: dict) -> bool:
        """Leave out of the wait `w` each of its lamps changed through Home Assistant since its first change (a lamp is
        marked by hand while it waits, so the runner reports nothing more of it): such a lamp is left as set, and said so.
        True when nothing is left to put back: the wait is over."""
        for lamp in sorted(w["lamps"]):
            change = self.hands.through_ha_since([lamp], w["first"], lutron=self._lutron, expand=self._expand_target, user_name=self._user_name)
            if change is None:
                continue
            w["lamps"].discard(lamp)
            w["change"] = replace(w["change"], lights=[(e, k) for e, k in w["change"].lights if e != lamp])
            text = self._change_words(change, {})
            self._log("info", "override", f"{text}: left as set", {**self._change_detail(change), "outcome": None})
        if w["keypad"] or w["lamps"]:
            return False
        if self._put_back is w:
            self._put_back = None
        return True

    def _hold_for_meanwhile(self, w: dict, change: HandChange) -> None:
        """The change `change` was made through Home Assistant during the wait `w`: it is left as set, and a hold begins,
        said as any change through Home Assistant on such a chapter is. The wait ends. Under the tick's lock."""
        text = self._change_words(change, {})
        self._begin_hold(text, said=False)
        self._log("warning", "override", f"{text}: left as set, {self._holding_words()}", {**self._change_detail(change), "outcome": "hold"})
        self._kept(self.now().isoformat(timespec="seconds"), text, "hold")
        if self._put_back is w:
            self._put_back = None
        self._not_put_back(w, "a hold began")

    def _name_the_rest(self, w: dict) -> None:
        """Name in the wait `w`'s change the look's lights changed at a wall control since its first change that it does
        not name yet: with the look's scene button already dark such a change makes no keypad change, so nothing judged
        it, but the restore puts it back with the rest. Only what the line says changes, not what is restored. Only for a
        wait with a keypad change in it (while only lamps wait, a change to the look's lights is judged as any other),
        and one that names lights: a scene pressed, said as such, may still be changing the lights it sets."""
        if not w["keypad"] or not w["change"].lights:
            return
        named = {e for e, _ in w["change"].lights}
        wall = self.hands.at_wall_since(self._look_lights, w["first"], lutron=self._lutron, expand=self._expand_target)
        more = [(e, k) for e, k in wall if e not in named]
        if more:
            w["change"] = replace(w["change"], lights=[*w["change"].lights, *more])

    def _still_for(self, w: dict) -> float:
        """How much longer the wait `w` lasts: until the look's lights and the latest change folded in are `STILL_S`
        old, and no longer than `STILL_MAX_S` from the first change. Zero or less: it is over."""
        last = self.hands.last_change(set(self._look_lights or ()) | w["lamps"])
        still_since = max(w["latest"], last if last is not None else w["latest"])
        return min(still_since + STILL_S, w["first"] + STILL_MAX_S) - self.hands.clock()

    def _judging_now(self) -> asyncio.Task | None:
        """The judging of a newer change still under way, if one is: a keypad change's, or a lamp's."""
        task = self._hand_task
        if self._hand_pending is not None and task is not None and not task.done():
            return task
        return next((t for t in self._lamp_judging if not t.done()), None)  # (each leaves it when it acts)

    async def _put_back_when_still(self, change: HandChange) -> None:
        """The wait of a change made at a wall control (`change`, with whatever is folded into it meanwhile), as long as
        `_still_for` says, and while a newer change is still being judged. Then, if Cadence may (`_wait_ends`), the look
        is restored (`_restore_look`). A change through Home Assistant to the look's lights meanwhile ends the wait with a
        hold instead (`_through_ha_meanwhile`). The hold and the restore happen only under the tick's lock, every check
        made again once it is held: neither can interleave with a look being applied or a fade-off starting. A restore
        that pressed its scenes is then checked for landing, apart from any wait (`_check_landing`; not in a dry run,
        which cannot light an LED). One that restarted the look's slow fade is not checked: during a fade a change by
        hand is the integration's override (`_on_lutron_released`)."""
        w = self._put_back
        if w is None:
            return
        try:
            while True:
                if self._wait_ends(w) or self._lamps_left_as_set(w):
                    return
                meanwhile = self._through_ha_meanwhile(w)
                if meanwhile is None:
                    left = self._still_for(w)
                    if left > 0:
                        await asyncio.sleep(left)
                        continue
                    judging = self._judging_now()
                    if judging is not None:
                        await asyncio.wait({judging})  # its result (a fold, a hold) is taken into account first
                        continue
                async with self._lock:
                    if self._wait_ends(w) or self._lamps_left_as_set(w):
                        return
                    # Found again, or as found before the lock (the tick may have held it long enough for it to age out).
                    ha_change = self._through_ha_meanwhile(w) or meanwhile
                    if ha_change is not None:
                        self._hold_for_meanwhile(w, ha_change)
                        return
                    if self._still_for(w) > 0 or self._judging_now() is not None:
                        continue  # the lights moved, or another change came, while the tick held the lock
                    self._name_the_rest(w)  # (before the restore's own changes come in)
                    w["phase"] = "sending"
                    lamps = await self.lamps.put_back(w["lamps"])  # marked and sent before anything else here waits
                    sent = await self._restore_look() if w["keypad"] else None
                    break
            if not self._said_put_back(w, lamps, sent):
                return
            if self._last_restore is None or self.is_dry_run() or sent != "pressed":
                return  # a dry run lights no LED; a fade's change is its override; lamps alone press nothing (their burst
                # checks them). A keypad change by hand while this was sent has its own wait, whose restore's check
                # replaces this one; should this one's grace end first, its change folds into that wait.
            self._check_landing(w, *self._last_restore)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a task's failure must not go unseen
            log.exception("a change could not be put back")

    @staticmethod
    def _part_of(change: HandChange, lamps: set[str], *, of_lamps: bool = True) -> HandChange:
        """The part of a wall change that is these `lamps`, or (not `of_lamps`) the rest: the keypad's, with the scene
        pressed."""
        return replace(change, lights=[(e, k) for e, k in change.lights if (e in lamps) == of_lamps], scene=None if of_lamps else change.scene)

    def _said_put_back(self, w: dict, lamps: set[str], sent: str | None) -> bool:
        """Say and count the restore of the wait `w`: its lamps that were sent (`lamps`) and its keypad scenes (`sent`,
        when a keypad change was part of it). All of it: "<text>: put back". None of it (Home Assistant refused, or the
        lamp could not be reached and is owed its level): "<text>: could not be put back", not counted. Some of it:
        "<what was>: put back; <what was not>: could not be put back", counted. In a dry run nothing was sent: "would be
        put back (dry run)" in place of "put back", nothing counted, and the latest change kept for the Now page stays as
        it was. False when nothing was put back."""
        change, names = w["change"], w["names"]
        failed = w["lamps"] - lamps
        ok_parts = [self._part_of(change, lamps)] + ([self._part_of(change, w["lamps"], of_lamps=False)] if sent is not None and w["keypad"] else [])
        bad_parts = [self._part_of(change, failed)] if failed else []
        if w["keypad"] and sent is None:
            bad_parts.append(self._part_of(change, w["lamps"], of_lamps=False))
        ok = [p for p in ok_parts if p.lights or p.scene]
        text = self._change_words(change, names)
        if not lamps and sent is None:
            if self._put_back is w:
                self._put_back = None
            self._log("warning", "override", f"{text}: could not be put back", {**self._change_detail(change), "outcome": None})
            return False
        dry = self.is_dry_run()
        did, outcome = ("would be put back (dry run)", None) if dry else ("put back", "put_back")
        if not dry:  # a dry run sent nothing: it counts toward neither limit
            self._restores.append(self.hands.clock())
            self._chapter_restores += 1
        if bad_parts:
            done = _merged(ok) if ok else change
            said = self._change_words(done, names)
            not_done = self._change_words(_merged(bad_parts), names)
            detail = {**self._change_detail(change), "outcome": outcome}
            self._log("warning", "override", f"{said}: {did}; {not_done}: could not be put back", detail)
        else:
            said = text
            self._log("info", "override", f"{text}: {did}", {**self._change_detail(change), "outcome": outcome})
        if not dry:
            self._kept(w["when"], said, "put_back")
        return True

    def _restore_grace(self) -> float:
        """How long a restore's LEDs may take to light after a press: the usual grace after Cadence's own press."""
        return float(self.settings().override_grace_seconds)

    def _fade_left(self) -> float:
        """Seconds left of the look's own slow fade, as the `transition` record has it; 0 when none is under way."""
        try:
            until = datetime.fromisoformat(self.transition["until"]) if self.transition else None
        except (KeyError, TypeError, ValueError):
            return 0.0
        return max(0.0, (until - self.now()).total_seconds()) if until else 0.0

    async def _restore_look(self) -> str | None:
        """Put the look that is on back: its keypad scenes (the Cadence Scenes in `applied`), and nothing else: no extra
        actions, no music, no day journal entry, no lamp's "by hand" mark cleared, and not through `apply`.

        While the look's own slow fade is under way (`transition`, with `MIN_LUTRON_FADE_S` or more left), each link that
        had a Lutron Scene Fade job running for it is faded again, from where the lights are now, over the time the fade
        has left (`Executor.fade_lutron_scene`, which presses the scene when it ends), so the look still arrives when it
        would have; `transition` stays as it was. Every other link (a look whose fade is only the lamps', a link the
        integration will not fade) is pressed at once (`scene.turn_on` with its own `transition`), a fade still running
        stopped first; with no fade restarted `transition` ends (unless a lamp fade runs). The LEDs are expected as
        `apply` expects them: by the fade's end plus a minute when a fade was restarted, never sooner than the usual
        grace. Dry run is honoured by the executor. "faded" when a fade was restarted, "pressed" when the scenes were
        only pressed, None when nothing was sent: no link to press, or Home Assistant refused every call."""
        scenes = self.scenes()
        ids = (self.applied or {}).get("scenes") or []
        links = [ln for sid in ids if isinstance(sid, str) and sid in scenes for ln in scenes[sid].ha_scenes]
        if not links:
            return None
        left = self._fade_left()
        running = {job.scene for job in self.exec.lutron_fades.values()}  # the links whose fade was under way
        if self.exec.lutron_fades:
            await self.exec.stop_lutron_fades()
        worked: list = []
        faded = False
        for link in links:
            if left >= MIN_LUTRON_FADE_S and link.entity_id in running and await self.exec.fade_lutron_scene(link.entity_id, left):
                faded = True
                worked.append(link)
                continue
            data = {"transition": link.transition} if link.transition is not None else None
            if await self.exec.call("scene", "turn_on", target={"entity_id": link.entity_id}, data=data):
                worked.append(link)
        if not faded and self.transition and not self.lamps.fading:
            self.transition = None  # the look is there at once: no fade of it is left
            self._persist_runtime()
        if not worked:
            return None
        leds = {ln.led_entity for ln in worked if ln.led_entity}
        grace = self._restore_grace()
        if faded:
            grace = max(grace, int(left) + 60)
        until = time.time() + grace
        self._expect_leds(leds, until)
        self._last_restore = (leds, until)
        return "faded" if faded else "pressed"

    def _holding_words(self) -> str:
        """ "holding until HH:MM", or "holding until the next chapter" when the hold's end is not known ("holding until the
        chapter ends" for one begun while a waiting end could come first)."""
        until = self.hold.until
        if until:
            try:
                end = datetime.fromisoformat(until)
                return f"holding until {(end.astimezone(self.tz) if end.tzinfo else end).strftime('%H:%M')}"
            except ValueError:
                pass
        if self._held_to_end is not None and self._held_to_end == self.hold.since:
            return "holding until the chapter ends"
        return "holding until the next chapter"

    def _by_hand(self) -> None:
        """Someone changed the lights: the hold is theirs from now on, even one a template change began, so whoever is
        seen next no longer gets the new template's look (see `PresenceRuntime.awaits_arrival`)."""
        if self.presence and self.presence.awaits_arrival:
            self.presence.awaits_arrival = False
            self._persist_runtime()

    def _begin_hold(self, reason: str, *, by_hand: bool = True, said: bool = True) -> None:
        """Start a manual hold. One begun by a change by hand, on a chapter that holds for a set time, ends after the
        chapter's `hold_minutes` (`timed`); any other ends at the next chapter, or at the running chapter's end when that
        comes first (`until` is then the fixed end, or None while a waiting end can come first: "until the chapter ends").
        `said` False leaves the Activity line to whoever begins it (a change by hand is said once it is judged); the day
        journal's event is written now either way. The reason never says how long the hold lasts: the pages add its end."""
        if self.hold.active:
            return
        self._holds_begun += 1
        self._resend = self._first_judging = None  # a look to be sent again after an outage: the lights are someone's now
        now = self.now()
        ch = self._hold_chapter
        timed = by_hand and hand_mode(ch) == "hold_for"
        to_end = False  # announced "until the chapter ends"
        if timed and ch is not None:
            until = (now + timedelta(minutes=ch.hold_minutes)).isoformat()
        else:
            nxt = self.last_status.next_chapter if self.last_status else None
            until = nxt.get("at") if nxt else None
            ahead = self._hold_end  # (only while the running chapter has an end)
            if ahead is not None:
                # As `_what_runs` last found it: an end that has passed since (a change by hand just after it, before the next
                # tick) is not named. The hold is then announced as for a chapter with no end, past starts not named either.
                last = ahead["until"] or ahead.get("by")
                if last is None or datetime.fromisoformat(last) > now:
                    until, to_end = ahead["until"], ahead["until"] is None
                elif until is not None and datetime.fromisoformat(until) <= now:
                    until = None
        self.hold = ManualHold(active=True, since=now.isoformat(), until=until, reason=reason, timed=timed)
        self._held_to_end = self.hold.since if to_end else None
        self._dry_hold = self.hold.since if self._own_dry_run() else None
        self._stop_fades()
        self._persist_runtime()
        if said:
            self._log("warning", "override", f"{reason[:1].upper()}{reason[1:]}: {self._holding_words()}")
        self._event("hold", reason=reason, until=datetime.fromisoformat(until).isoformat(timespec="seconds") if until else None)
        self._emit_status_soon()

    def _stop_fades(self) -> None:
        """Cadence lets go of the lights: what it still has under way, of the keypad scenes, the lamps and the music's volume, stops
        where it is. Whoever asks saves it."""
        self.exec.cancel_all_fades()
        self.exec.stop_lutron_fades_soon()
        self.lamps.stop()
        self.lamps.running = False  # the tick says so too; a lamp that comes back before it must not be sent to
        self.transition = None

    def _set_hold_reason(self, reason: str) -> None:
        """Give the hold in force its reason once the change that began it is known; the day journal's `hold` event
        for it carries the same words."""
        if not self.hold.active or self.hold.reason == reason:
            return
        before, self.hold.reason = self.hold.reason, reason
        self._persist_runtime()
        try:
            event = next((e for e in reversed(self.journal.events) if e.get("type") == "hold"), None)
            if event is not None and event.get("reason") == before:
                event["reason"] = reason
                self._save_journal()
        except Exception as exc:  # noqa: BLE001 — the journal is a record; it must never stop the lights
            self._journal_broke(exc)
        self._emit_status_soon()

    def release_hold(self, reason: str = "released", why: str = "other") -> None:
        """End a manual hold. `why` is the day journal's code for what ended it (see the hold_released event)."""
        if self.hold.active:
            self._log("info", "override", f"Manual hold {reason}")
            self._event("hold_released", why=why)
        self.hold = ManualHold()
        self._persist_runtime()
        self.wake()

    def _held_in_dry_run(self) -> bool:
        """Whether a manual hold is in force that began in this storyline's own dry run."""
        return self.hold.active and self._dry_hold is not None and self._dry_hold == self.hold.since

    async def end_dry_run(self) -> None:
        """This storyline's own dry run is about to be switched off (`Site.change`, which holds the lock): a manual hold begun
        in it ends first, as nothing real was being held. One begun before it stays. A tick follows while nothing can be
        sent yet: a look that changed under the hold counts as on from it, as every look of a dry run does, and is not sent
        by the first tick after."""
        if not self._held_in_dry_run():
            return
        self.release_hold("released: it began in the dry run, which is over")
        try:
            await self.tick()
        except Exception:  # noqa: BLE001 — the dry run ends all the same
            log.exception("the last tick of a dry run failed (storyline %s)", self.storyline)

    def resume_hold(self, reason: str) -> None:
        """A person's Resume (the `resume` command from Home Assistant and the cards, or the Now page): the hold ends as with
        `release_hold`, and the running chapter's look is put back at once on the next tick connected to Home Assistant,
        by the path a timed hold takes when its minutes are up, with its limits (that path keeps the chapter's fade). A
        release with no hold in force changes nothing, as before. It never waits for Home Assistant: the tick does the
        sending, as for a template change."""
        held = self.hold.active
        self.release_hold(reason, "resume")
        if held:
            self._resumed = "look"

    # ------------------------------------------------------------------ the switch
    async def use_switch(self, mode: Any, who: str | None = None) -> tuple[bool, str]:
        """Cadence's one switch, as the command `switch` and the app use it: `mode` (`SWITCH_MODES`) names how Cadence is then to be,
        and the answer says how it is. `who` is a person's Home Assistant account. (A script's `on` and `off` written without quotes
        reach here as true and false, and are taken as on and off.)"""
        given = ("on" if mode else "off") if isinstance(mode, bool) else str(mode or "").strip().lower()
        if given not in SWITCH_MODES:
            message = f"mode must be on, off or off_today, not {mode!r}"
            self._log("warning", "command", f"Cadence was not switched: {message}", {"mode": mode, "user_id": who})
            return False, message
        if given == "on":
            await self.switch_on(who)
        else:
            await self.switch_off(today=given == "off_today", who=who)
        return True, f"Cadence is {self.paused.off if self.paused is not None else 'on'}"

    async def switch_off(self, today: bool = False, who: str | None = None) -> None:
        """Cadence is off from now, until somebody switches it on, or with `today` for the rest of today. It then sends nothing that
        nobody asks for; what it has under way stops, as under a manual hold, and the clock goes on. Off already, in the other way:
        only that changes.

        It waits for a tick under way (the lock), so that a tick has one answer from beginning to end, and what that tick has only
        just begun is stopped with the rest."""
        async with self._lock:
            was = self.paused
            if was is not None and was.today == today:
                return
            off = Paused(since=self.now(), today=today)  # (the rest of today counts from now, however long it has been off)
            self.paused = replace(off, until=self._paused_until(off, self.settings()))
            if was is None:
                self._stop_fades()
                self.exec.drop_waiting_music()
                if self.applied:
                    self.applied.pop("closing", None)  # a fade-out to the default beneath stops too: the chapter runs on
            self._switched(who)

    async def switch_on(self, who: str | None = None) -> None:
        """Cadence is on again, and the look that is right now goes out at once on the next tick connected to Home Assistant, by the
        path a person's Resume takes, with its limits. It waits for a tick under way, as `switch_off` does."""
        async with self._lock:
            if self.paused is not None:
                self.paused, self._resumed = None, "chapter"
                self._switched(who)

    def _switched(self, who: str | None) -> None:
        self._persist_runtime()
        self._log("info", "switch", f"Cadence switched {self.paused.off if self.paused is not None else 'on'}", {"user_id": who})
        self.wake()

    def _paused_until(self, off: Paused, s: Settings, known: dict[date, list[ResolvedChapter]] | None = None) -> datetime | None:
        """When Cadence, switched off so, comes back on by itself. None: it does not. By the days' own chapters, never the Away
        template's; `known` are the rows of a day worked out already (`_resolve`, not `live`)."""
        if not off.today:
            return None
        day = off.since.astimezone(self.tz).date()
        days = (add_days(day, -1), day, add_days(day, 1))
        before, that_day, after = (known[d] if known and d in known else self._own_rows(d, s) for d in days)
        changes = fixed_changes(that_day, before, day, self.tz), fixed_changes(after, that_day, add_days(day, 1), self.tz)
        return ends_at(off.since, *changes, self.tz)

    def _own_rows(self, day: date, s: Settings) -> list[ResolvedChapter]:
        """A day's own chapters. A day whose template or plan cannot be read has none, as a default that cannot be read is none: nothing
        fixed is known of it. (That it cannot be read is said when that day comes.)"""
        with contextlib.suppress(ValidationError, TypeError):
            return self._resolve(day, s)[2]
        return []

    def _judge_paused(self, moment: Moment, rows: list[ResolvedChapter]) -> None:
        """Judge whether Cadence is still switched off at this moment (`paused`), once a tick, before any step of it asks: "for the
        rest of today" is over once its time has come, and says so. That time is worked out anew each time, since tomorrow's template
        can still change. `rows` are today's own."""
        if self.paused is None:
            return
        until = self._paused_until(self.paused, moment.s, {moment.day: rows})
        if until is None or moment.now < until:
            self.paused = replace(self.paused, until=until)
            return
        self.paused, self._resumed = None, "look"
        self._persist_runtime()
        self._log("info", "switch", "Cadence is back on")

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _named_conditions(s: Settings) -> dict[str, NamedCondition]:
        """The site's named conditions, by id, as the judging takes them."""
        return {n.id: n for n in s.named_conditions}

    def _switched_by_hand(self, day: date, named: dict[str, NamedCondition]) -> dict[str, bool]:
        """The site's named conditions switched on or off by hand, in the app, for `day`, by id: a person's switches alone. What
        judges a condition takes `_switches`. One that no longer exists (not in `named`) is left out. A site with no named
        condition never reads the switches."""
        if not named:
            return {}
        return {cid: v for cid, v in self.switches.on(day.isoformat()).items() if cid in named}

    @staticmethod
    def _pick_titles(read: Calendars, s: Settings) -> dict[str, list[str] | None]:
        """The titles of a day's events by calendar set up, for the calendar picks among them; None for one that was not read.
        For `_switches`, and for showing the picks (`day_views`, `try_event`, `coming_matches`): nothing else judges by them."""
        said = {cal: (read or {}).get(cal) for cal in s.calendars}
        return {cal: None if evs is None else [ev["summary"] for ev in evs] for cal, evs in said.items()}

    def _switches(
        self, day: date, s: Settings, named: dict[str, NamedCondition], read: DayRead, app: Mapping[str, bool] | None = None, *, known: bool = False
    ) -> dict[str, bool | Switch]:
        """What switches the site's named conditions for `day`, by id: what every call that judges one takes. The calendar
        picks on what was read now, or with `known` on that and what the calendars not read last said (as `_events`), and over them
        the app's switches (a plain bool): `app`, or the day's own. On what was read now, what a calendar not read last said is
        looked at too (`read.last`): where it would switch a condition otherwise than what was read does (on, off or not at all),
        the condition cannot be told, whatever its own conditions say (`picked`). A pick is part of what the calendar says, as an
        event is, never a person's switch: `_switch_step` and what it keeps as seen read `_switched_by_hand`."""
        if app is None:
            app = self._switched_by_hand(day, named)
        picks = picked(named, self._pick_titles(read.known if known else read.now, s), self._pick_titles(read.last, s))
        return {**picks, **{cid: on for cid, on in app.items() if cid in named}}

    @staticmethod
    def _with_named(conds: Iterable[RuleCondition], named: dict[str, NamedCondition]) -> list[RuleCondition]:
        """`conds` and, after each named condition, the conditions it is made of: what reads a calendar, for asking. One with
        words reads every calendar set up, as a plain calendar condition does: a pick could be on any."""
        out: list[RuleCondition] = []
        for c in conds:
            out.append(c)
            found = named.get(c.condition_id or "") if c.kind == "named" else None
            if found is not None:
                out.extend(found.conditions)
                if found.on_words or found.off_words:
                    out.append(RuleCondition(kind="calendar"))
        return out

    def _judge_named(self, day: date, s: Settings, read: DayRead, *, live: bool) -> list[tuple[NamedCondition, bool | None, str, bool | None]]:
        """Each of the site's named conditions judged for `day` with what is known now, in the site's order: (condition,
        answer, why, switched by hand for the date or None). The calendars, events and picks alike, as `read` has them
        (`_day_read`), one that cannot be read as it last said (no call, and no wish left to ask again: what is reported asks for
        nothing); today (`live`) in the one read the tick judges with (`connected_only`), so that none can tell while Home
        Assistant is away. The switches for the date, and the sensors only when `live`. Not live, one that reads a sensor cannot be
        told: the why says it is told on the day, or names a calendar it reads (for a pick too) that could not be read, which is
        what can be put right. A site with no named condition reads nothing."""
        named = self._named_conditions(s)
        if not named:
            return []
        asked = self._calendar_asked
        events = self._events(read, s, [c for n in s.named_conditions for c in n.conditions], known=True)
        self._calendar_asked = asked
        hand = self._switched_by_hand(day, named)
        switches = self._switches(day, s, named, read, hand, known=True)
        sensor = (lambda ref: self._sensor_state(ref, s)) if live else None
        numeric = self.ha.numeric if live else None
        out: list[tuple[NamedCondition, bool | None, str, bool | None]] = []
        for n in s.named_conditions:
            ref = RuleCondition(kind="named", condition_id=n.id)
            ok, why = eval_condition(ref, day, events, sensor, numeric, named, switches)
            if ok is None and not live and n.id not in hand:
                calendars = (eval_condition(c, day, events, None, None) for c in n.conditions if c.kind == "calendar")
                switch = switches.get(n.id)  # a `Switch` here names the calendar that could hold a pick: one with no read that counts
                unread = next((w for o, w in calendars if o is None), switch.by if isinstance(switch, Switch) else None)
                if unread is not None:
                    why = unread
                elif reads_sensor(ref, named) and not any(c.kind == "named" for c in n.conditions):
                    why = ON_THE_DAY
            out.append((n, ok, why, hand.get(n.id)))
        return out

    def _open_until(self, day: date, today: date, s: Settings, plan: DayPlan | None, dec: dict) -> str | None:
        """The storyline's "decide by" time while the day's decision may still change (rule 11): today's decision as stored,
        or the one predicted for a day ahead, was made from calendars and dates alone (or today's as last known), and "decide
        by" has not passed. None for a day planned by hand, a decision that read a sensor, a day with no decision, a past
        day, a site with no rule."""
        if not s.rules or dec["kind"] != "rule" or day < today:
            return None
        if dec.get("decided"):
            ahead = bool(plan and plan.decision and plan.decision.may_change)
        else:
            ahead = self._ahead(s, dec["rule_id"])
        if not ahead or (day == today and not self._scan_open(s)):
            return None
        return s.rule_scan_until

    def rule_reads_sensor(self, rule: TemplateRule) -> bool:
        """Whether the rule reads a sensor, directly or through a named condition it uses: the rule preview's `live`."""
        return reads_sensor(rule, self._named_conditions(self.settings()))

    def _match_rules(self, day: date, s: Settings, *, live: bool) -> tuple[list[RuleMatch], list[RuleMatch]]:
        """(matches, pending): enabled rules whose conditions hold on `day`, in priority order, and rules none of whose
        conditions is false but one cannot be told: when not judging live, one that reads sensors, so can only be settled
        on the day itself; or one that a calendar not read for `day` leaves to be told, by an event or a pick, whatever that
        calendar last said (`_judge_rules`)."""
        judged = self._judge_rules(day, s, live=live)
        return judged.matches, judged.pending

    def _judge_day(self, day: date, s: Settings, *, live: bool, hand: dict[str, bool] | None = None) -> Judging:
        """The one judging of a day's rules, today's and a coming day's: on what the calendars are read to say now; and where a
        calendar not read keeps a rule above the first that holds (any rule, when none holds) from being told, once more with
        what it last said, its events and its picks, exactly as if that were the read (`DayRead.known`: while it counts,
        `LAST_KNOWN_HOURS`). `last_known` says whether that told the first rule, or one above it. A rule that still cannot tell (a
        calendar with no read that counts, a named condition's sensor with no answer) holds the day: `held`. A rule that waits
        only on a plain sensor never does, as before.
        `live`: today as it stands, sensors read now. `hand`: other switches by hand than the day's own (a switch judged by its
        own effect); the calendar picks are the same either way."""
        read = self._day_read(day, s, connected_only=live)
        now = self._judge_rules(day, s, live=live, hand=hand, read=read)
        if read.known is read.now or not self._reaches(s, now.matches, now.waits):
            return now
        known = self._judge_rules(day, s, live=live, hand=hand, read=DayRead(read.known, read.known))
        return known._replace(last_known=self._reaches(s, known.matches, now.waits - known.waits))

    def _judge_rules(
        self,
        day: date,
        s: Settings,
        *,
        live: bool,
        hand: dict[str, bool] | None = None,
        names: bool = True,
        read: DayRead | None = None,
    ) -> Judging:
        """The rules judged once for `day`, on what was read now (`read.now`; the day's own read, when none is given). What the
        calendars not read last said decides nothing here; it is looked at (`read.last`) only for the picks that would switch a
        condition otherwise than what was read does, which then cannot be told (`_switches`). When not live, no sensor is read,
        and only a calendar not read holds the day (`waits`). `names`: false leaves the matches without their template's name, and
        the templates unread. For `_judge_day`; by itself only where what was last said must not count, or to check the rules on a
        read given as the day's (`try_event`, `coming_matches`)."""
        read = read or self._day_read(day, s)
        named = self._named_conditions(s)
        switches = self._switches(day, s, named, read, hand)
        events = self._events(read, s, self._with_named((c for r in s.rules if r.enabled for c in r.conditions), named))
        templates = self.templates() if names else {}
        sensor = (lambda ref: self._sensor_state(ref, s)) if live else None
        numeric = self.ha.numeric if live else None
        matches: list[RuleMatch] = []
        pending: list[RuleMatch] = []
        cannot: set[str] = set()
        waits: set[str] = set()
        whys: dict[str, str] = {}
        for rule in s.rules:
            ok, why = match_rule(rule, day, events, sensor, numeric, named=named, by_hand=switches)
            whys[rule.id] = why
            if ok is False:
                continue
            t = templates.get(rule.template_id) if rule.template_id else None
            m = RuleMatch(rule_id=rule.id, rule_name=rule.name, template_id=rule.template_id, template_name=t.name if t else None, why=why)
            (matches if ok else pending).append(m)
            if ok is None and cannot_tell(rule, day, events, sensor, numeric, named, switches):
                cannot.add(rule.id)
                if waits_on_calendar(rule, day, events, named, switches):
                    waits.add(rule.id)
        return Judging(matches, self._reaches(s, matches, cannot if live else waits), whys, pending, waits)

    def _decide(self, day: date, s: Settings, plan: DayPlan | None, *, details: bool = True) -> dict:
        """How a day's template is chosen. Precedence: the day's own chapters > a manual template choice >
        the rule that already took the day > (today: nothing more, the default is provisional until a rule
        takes it; a day ahead: a prediction from calendar and date rules) > the default template.

        A past day no rule took ran on the default, and that is what it is: its rules are not judged again, so that a booking
        added after the day was fixed does not change the night that runs on from it past midnight.

        A day ahead that a calendar not read leaves to be told is judged on what that calendar last said of it, and the reason
        says so (`LAST_KNOWN`) when that told a rule, the winner or one above it. So does today's while the day is open and
        the default stands; once it is fixed nothing judges it, and the reason is "default". Nothing is written here."""
        if plan and plan.chapters is not None:
            return {"kind": "own", "template_id": None, "reason": "own chapters"}
        if plan and plan.template_id:
            return {"kind": "custom", "template_id": plan.template_id, "reason": "chosen for this day"}
        if plan and plan.decision:
            d = plan.decision
            return {
                "kind": "rule",
                "template_id": d.template_id,
                "reason": " · ".join([d.rule_name, *([d.why] if d.why else []), *([LAST_KNOWN] if d.last_known else [])]),
                "rule_id": d.rule_id,
                "rule_name": d.rule_name,
                "decided": True,
                "conflicts": [
                    RuleMatch(rule_id=r, rule_name=next((x.name for x in s.rules if x.id == r), r), template_id=None)
                    for r in d.matched
                    if r != d.rule_id
                ],
            }
        today = self.now().date()
        out = {"kind": "default" if s.default_template_id else "none", "template_id": s.default_template_id, "reason": "default"}
        if day < today:
            return out
        if day > today:
            judged = self._judge_day(day, s, live=False)
            as_known = f" · {LAST_KNOWN}" if judged.last_known else ""
            m = judged.first
            if m is None:
                return {**out, "reason": f"default{as_known}", "pending": judged.pending, "predicted": True}
            order = [r.id for r in s.rules]
            return {
                "kind": "rule",
                "template_id": m.template_id,
                "reason": f"{m.rule_name} · {m.why}{as_known}",
                "rule_id": m.rule_id,
                "rule_name": m.rule_name,
                "predicted": True,
                "conflicts": judged.matches[1:],
                "pending": [p for p in judged.pending if order.index(p.rule_id) < order.index(m.rule_id)],  # only a higher rule can still win
            }
        # Today: the default is provisional while rules may still take the day.
        pending: list[RuleMatch] = []
        reason = "default"
        if details and self._scan_open(s):
            now = self._judge_rules(day, s, live=False)
            pending = now.pending
            if now.waits:  # (only a rule that waits on a calendar can have been told by what one last said)
                judged = self._judge_day(day, s, live=True)
                if judged.first is None and judged.last_known:
                    reason = f"default · {LAST_KNOWN}"
            matches, _ = self._match_rules(day, s, live=True)
            pending = [p for p in pending if p.rule_id not in {m.rule_id for m in matches}] + matches
        return {**out, "reason": reason, "pending": pending}

    def _scan_open(self, s: Settings, now: datetime | None = None) -> bool:
        now = now or self.now()
        return now < at(now.date(), s.rule_scan_until, self.tz)

    def _template_kind(self, day: date, s: Settings, plan: DayPlan | None = None) -> tuple[str, str | None]:
        p = plan if plan is not None else self.plan(day)
        d = self._decide(day, s, p, details=False)
        return d["kind"], d["template_id"]

    def _template_for(self, day: date, s: Settings) -> Template | None:
        _, tid = self._template_kind(day, s)
        if not tid:
            return None
        raw = self.store.get(KIND_TEMPLATE, tid)
        return Template(**raw) if raw else None

    def _scan_rules(self, moment: Moment) -> bool:
        """Day-of rule check. When the building's place is known and today's rules give the day, which no rule has yet, to one
        (`_rules_for_today`), record the decision on the day plan, with whether it was made from calendars and dates alone
        (`ahead`) and as last known, and apply the rule's extras, recording what they set (`set`). Home Assistant need not be
        connected, as before: while it is not, no calendar is taken as read, nor as it last read (a rule above that is left to be
        told by one holds the day), and the sensors read as they last did. Returns True when a rule took the day."""
        day, s = moment.day, moment.s
        plan = self.plan(day)
        if self._place is None:
            return False  # the clock may not be the building's yet
        judged = self._rules_for_today(moment, plan)
        if judged is None or judged.held or not judged.matches:
            return False
        matches = judged.matches
        m, others = matches[0], [x.rule_name for x in matches[1:]]
        plan = plan or DayPlan(date=day.isoformat())
        dropped, self._reset_set = self._reset_set, None
        if dropped is not None and dropped[0] == plan.date:
            self._take_back(plan, dropped[1])  # what a decision dropped by a Reset set: the new decision sets its own
        self._decide_by(moment, judged, plan)
        self.store.put(KIND_PLAN, plan.date, plan.model_dump())
        self._judged = self._judged_by(day, s)  # judged again only on newer answers or rules
        detail = {"date": plan.date, "rule": m.rule_id, "template": m.template_id, "why": m.why, "also_matched": others}
        tname = self._day_called(m.template_name or m.template_id or None, s).bare
        self._log("info", "rule", f"'{m.rule_name}' takes {plan.date}: {tname} ({m.why})" + (f", {LAST_KNOWN}" if judged.last_known else ""), detail)
        if others:
            self._log("warning", "rule", f"{plan.date}: {len(matches)} rules matched; '{m.rule_name}' wins. Also: {', '.join(others)}", detail)
        return True

    def _decide_by(self, moment: Moment, judged: Judging, plan: DayPlan) -> None:
        """Put on the day what a judging gives it: the first rule's decision, and what that rule sets beside its template. The
        caller saves the plan."""
        m, s = judged.matches[0], moment.s
        plan.decision = TemplateDecision(
            template_id=m.template_id,
            rule_id=m.rule_id,
            rule_name=m.rule_name,
            why=m.why,
            at=moment.now.isoformat(),
            matched=[x.rule_id for x in judged.matches],
            ahead=self._ahead(s, m.rule_id),
            last_known=judged.last_known,
        )
        plan.decision.set = self._apply_rule_extras(plan, next(r for r in s.rules if r.id == m.rule_id))

    def _rules_for_today(self, moment: Moment, plan: DayPlan | None) -> Judging | None:
        """Today's rules judged, for a day that is still to be given to one; None when it is not: a rule has it, a person has it
        in hand (own chapters, a template chosen), or its time has passed.

        While the day is open it is judged on every tick (`_judge_day`). While Home Assistant is not connected it waits where a
        calendar rule stands above: nothing can be sent, and the first connected tick asks for the calendars.

        Once "decide by" has passed it is judged once more, on the first connected tick, when nobody could judge it while it was
        open (the calendars not read, Home Assistant away, Cadence stopped). Only calendars and dates count then: a sensor can
        no longer take today. `_judged_on`, set here alone, tells such a day: an earlier date. Never when nothing is known of the
        days before, nor for a storyline that leaves its days no open time, nor for one whose rules read no calendar."""
        day, s, now = moment.day, moment.s, moment.now
        if not s.rules:
            return None
        iso, before, judged = day.isoformat(), self._judged_on, None
        reads, connected, is_open = self._rules_read_calendar(s), self.ha.connected.is_set(), self._scan_open(s, now)
        if plan is not None and (plan.decision or plan.chapters is not None or plan.template_id):
            done = is_open or plan.decision is not None
        elif is_open:
            judged = self._judge_day(day, s, live=True)
            done = connected and not judged.last_known and not self._reaches(s, judged.matches, judged.waits)  # no calendar is waited for
        else:
            done = connected
            if reads and connected and before is not None and before < iso and self._scan_open(s, at(day, "00:00", self.tz)):
                judged = self._judge_day(day, s, live=False)
        if reads and done:
            self._judged_on = iso
        return judged

    def _still_counts(self, when: datetime) -> bool:
        """Whether what a calendar said at `when` still counts now. Not when that is still to come: the host's clock has been put
        back since, and how long ago it was cannot be told."""
        return timedelta(0) <= self.now() - when <= timedelta(hours=LAST_KNOWN_HOURS)

    def _day_read(self, day: date, s: Settings, now: Calendars = None, *, connected_only: bool = False) -> DayRead:
        """The one reader of a day's calendars: whatever judges by them or shows them takes them from here, the events and the
        calendar picks among them alike. A calendar not read is taken as it last read, for `LAST_KNOWN_HOURS` (`known`). `now`: a
        read just made, in place of the cached one. `connected_only`: while Home Assistant is away no calendar is taken as read,
        nor as it last read, to say how today stands by its rules and conditions: what was read may no longer be so, nothing can
        be sent, and the first connected tick asks for them.
        On purpose the rule preview (`preview_rule`) goes by `now` for events: a day whose calendar cannot be read is shown so."""
        last = self._last_read.get(day.isoformat(), {})
        said = {cal: x.events for cal, x in last.items() if cal in s.calendars and self._still_counts(x.when)}  # (a read of now is in it)
        if connected_only and not self.ha.connected.is_set():
            return DayRead(None, None, said)
        now = self._cached_events(day) if now is None else now
        return DayRead(now, said if any((now or {}).get(cal) is None for cal in said) else now, said)

    @staticmethod
    def _read_date(raw: Any) -> str | None:
        """A date the runtime record kept, or None when it kept none or not that."""
        try:
            return raw if isinstance(raw, str) and date.fromisoformat(raw).isoformat() == raw else None
        except ValueError:
            return None

    def _tidy_last_read(self, day: date) -> None:
        """At the end of a tick: the days before yesterday, and what no longer counts, are dropped from `_last_read`. Yesterday
        stays: its last chapter runs on past midnight, or starts after it, and its looks and music are judged for that day."""
        first = add_days(day, -1).isoformat()
        counts = {
            iso: {cal: said for cal, said in read.items() if self._still_counts(said.when)}
            for iso, read in self._last_read.items()
            if iso >= first
        }
        self._last_read = {iso: read for iso, read in counts.items() if read}

    def _keep_judged_on(self, s: Settings) -> None:
        """At the end of a tick: the last date judged is written when it is new; none is kept for a storyline whose rules read no
        calendar."""
        if not self._rules_read_calendar(s):
            self._judged_on = None
        if self._judged_on != self._judged_saved:
            self._persist_runtime()

    def _passes_for_the_one_on(self, t: Today, tmpl: Template | None, current: ResolvedChapter, *, lit_when_empty: bool) -> bool:
        """Whether the chapter that is current today, of a template a rule has just given the day where none had, would be
        taken for the one that counts as on though its look is not: nothing would be sent. It has that one's id, the template
        is another than the day ran, and that one was only noted (an empty building, never sent), or was sent and the
        building has emptied since, or uses another shared chapter (a duplicated template keeps the ids of its places). The
        same shared chapter already on is left on. The default beneath is no chapter of the template, and is left as it was.
        A chapter that waits for the next one (`deferred`: a template change "from the next chapter") goes on waiting.

        What the day ran is what the last tick ran, not always the default: after the Planner's Reset the same rule takes the
        day again. (No tick since a start: the default, as for any day no rule has.) `lit_when_empty`: the new day does not
        run only when occupied. One that does leaves an emptied building dark, and whoever comes in gets the look."""
        if tmpl is None or not self._is_record_of(t.day, current.chapter_id) or self.applied.get("deferred"):
            return False
        ran = self.last_status.template_id if self.last_status is not None else t.s.default_template_id
        chapter = next((c for c in tmpl.chapters if c.id == current.chapter_id), None)
        if tmpl.id == ran or chapter is None:
            return False
        # (An emptied building that the new day leaves dark too is as it should be, when its look had been sent.)
        if not self._look_is_on(t.day, current.chapter_id) and (lit_when_empty or not self._look_sent()):
            return True
        raw = self.store.get(KIND_TEMPLATE, ran) if ran else None
        before = next((c for c in Template(**raw).chapters if c.id == chapter.id), None) if raw else None
        return before is not None and before.ref != chapter.ref

    def _take(self, day: date, s: Settings, hand: dict[str, bool] | None = None) -> Judging:
        """Today's rules judged live (`_judge_day`), for a day that is judged again."""
        return self._judge_day(day, s, live=True, hand=hand)

    @staticmethod
    def _reaches(s: Settings, matches: list[RuleMatch], ids: set[str]) -> bool:
        """Whether one of the rules `ids` is the first that holds or stands above it (is any rule at all, when none holds)."""
        first = matches[0].rule_id if matches else None
        for rule in s.rules:
            if rule.id in ids:
                return True
            if rule.id == first:
                return False
        return False

    def _ahead(self, s: Settings, rule_id: str) -> bool:
        """Whether a decision for `rule_id` is made from calendars and dates alone: no sensor read in that rule nor in any
        enabled rule above it, through their named conditions too."""
        named = self._named_conditions(s)
        for rule in s.rules:
            if rule.id == rule_id:
                return not reads_sensor(rule, named)
            if rule.enabled and reads_sensor(rule, named):
                return False
        return True

    def _read_at(self, day: date) -> float | None:
        """When the calendars were last read for `day` (the cache's stamp), or None when they never were."""
        c = self.calendar_cache.get(day.isoformat())
        return c[0] if c else None

    def _judged_by(self, day: date, s: Settings) -> tuple[str, float | None, tuple]:
        """What a judging of today made now rests on: the day, the calendars' read, and as set up this storyline's rules, the
        site's named conditions and its calendars. Today is judged again only once one of them is new (no store read: the tick
        reads Settings)."""
        return (day.isoformat(), self._read_at(day), (s.rules, s.named_conditions, s.calendars))

    def _still_to_start(self, moment: Moment) -> bool:
        """Whether the day's template, as it resolves now, has a chapter still to start today: one that has not started (a
        chapter waiting for its condition counts, and so does one marked after midnight when tomorrow lets it run, `lets_run`:
        tomorrow is resolved only for such a row, on this path where a decision is being replaced)."""
        day, s, now = moment.day, moment.s, moment.now
        after: list[ResolvedChapter] | None = None
        for r in self._resolve(day, s)[2]:
            if not r.enabled or not ((r.start is None and r.pending_condition) or datetime.fromisoformat(r.start or r.nominal) > now):
                continue
            if r.tail:
                if after is None:
                    after = self._resolve(add_days(day, 1), s, live=True)[2]
                if not lets_run(r, after):
                    continue
            return True
        return False

    @staticmethod
    def _read_hand_seen(raw: Any) -> tuple[str, dict[str, bool]] | None:
        """What the runtime record kept of the switches seen (`[date, {condition id: bool}]`), or None when it kept none or
        not that."""
        if isinstance(raw, list) and len(raw) == 2 and isinstance(raw[0], str) and isinstance(raw[1], dict):
            return raw[0], {k: v for k, v in raw[1].items() if isinstance(k, str) and isinstance(v, bool)}
        return None

    def _hand_kept(self) -> list | None:
        """What the runtime record keeps of the switches seen: only while they hold a switch, so a site that never switched
        anything writes no more than before. None is read back as nothing seen switched."""
        seen = self._hand_seen
        return [seen[0], dict(seen[1])] if seen and seen[1] else None

    def _see_hand(self, iso: str, hand: dict[str, bool]) -> None:
        """Remember today's switches as this storyline has judged its day with them; the runtime record is written when what
        it keeps of them changes."""
        self._hand_seen = (iso, dict(hand))
        if self._hand_kept() != self._hand_saved:
            self._persist_runtime()

    def _switch_step(self, moment: Moment, when: str | None = None) -> str | None:
        """Rule 15: a named condition an enabled rule of this storyline uses, switched on or off by hand for today (or put back
        to its own rules) since the day was last judged with its switches, judges today's day again by the switch's own
        effect (`_judge_switch`): also after "decide by", also a decision that read a sensor, and also a day no rule
        has taken. It waits (it is not taken as seen) while Home Assistant has not said where the building is, is not
        connected, or a rule above the one that would win cannot tell, and is tried on each tick until it can be judged;
        what was seen is kept across a restart (`_hand_kept`). A change only to conditions no enabled rule uses is taken as
        seen. A day's switches are new to it until it is judged with them: one set days ahead, or seen only on another day,
        is judged like one made today (the scan's first decision counts it, and a day held past "decide by" judges it once
        it can tell). Returns how the day's template changes, as `_judge_again` does."""
        day, s = moment.day, moment.s
        named = self._named_conditions(s)
        if not named:
            return None  # nothing can be switched: the switches are never read
        iso, hand = day.isoformat(), self._switched_by_hand(day, named)
        seen = self._hand_seen
        if seen is not None and seen[0] != iso and not hand:
            self._see_hand(iso, hand)
            return None
        # None seen (none kept), or only another day's: whatever is switched today is new to this storyline.
        was = seen[1] if seen is not None and seen[0] == iso else {}
        if was == hand:
            self._hand_seen = (iso, hand)
            return None
        used = {c.condition_id for r in s.rules if r.enabled for c in r.conditions if c.kind == "named"}
        if not {cid for cid in set(was) | set(hand) if was.get(cid) != hand.get(cid)} & used:
            self._see_hand(iso, hand)
            return None
        return self._judge_switch(moment, when, hand, was)

    def _winner(self, matches: list[RuleMatch], s: Settings) -> tuple | None:
        """What a judging gives the day: the winning rule, its template and what it sets beside it; None for no rule."""
        if not matches:
            return None
        m = matches[0]
        rule = next((r for r in s.rules if r.id == m.rule_id), None)
        extras = (rule.set_occupied, rule.auto, rule.note.strip()) if rule else None
        return (m.rule_id, m.template_id, extras)

    @staticmethod
    def _as_decided(dec: TemplateDecision | None, new: RuleMatch | None, s: Settings, plan: DayPlan | None) -> bool:
        """Whether the rule that wins now gives the day what its stored decision gave it: the same rule, its template, and
        what the rule sets beside it (occupied, auto mode, its note) as the decision recorded it (`set`) against the rule as it
        now stands. A field the decision did not set differs only when the rule now sets it and the day leaves it free (as
        `_apply_rule_extras` would write it); a field it set and a person changed since is not the rule's edit. No rule and no
        decision are the same."""
        if dec is None or new is None or plan is None:
            return dec is None and new is None
        rule = next((r for r in s.rules if r.id == new.rule_id), None)
        if rule is None or (new.rule_id, new.template_id) != (dec.rule_id, dec.template_id):
            return False
        note = rule.note.strip()
        sets = (
            ("occupied", rule.set_occupied, plan.occupied is None),
            ("auto", None if rule.auto == "default" else rule.auto, plan.auto == "default"),
            ("note", note or None, note not in plan.notes),
        )
        return all(dec.set[key] == wants if key in dec.set else wants is None or not free for key, wants, free in sets)

    def _judge_again(self, moment: Moment, when: str | None = None) -> str | None:
        """Today's decision, when it may still change (`TemplateDecision.may_change`), judged again until the "decide by" time
        (`_scan_open`, the meaning `_scan_rules` gives it): each time the calendars have been read since it was last judged,
        and when this storyline's rules, the site's named conditions or its calendars were saved changed since
        (`_judged_by`), on any site and also while no calendar can be read. The same rule winning as it decided
        (`_as_decided`: its template and what it sets beside it unedited) changes nothing, and nothing is said; judged on what
        is read, it is no longer as last known. Another rule winning, none, or the same rule edited, replaces the decision
        (`_replace_decision`). While a rule above the one that would win cannot tell, the decision stays: also with what the
        calendars not read last said, which does not count for a decision that read a sensor (it is settled, but for the read
        that was missing: judged on that too, it would follow its sensor at every read). Never a day with a template chosen or
        chapters of its own, never before the building's place is known nor while Home Assistant is not connected.
        Returns how the day's template changes (`_replace_decision`), None when it stays."""
        day, s, now = moment.day, moment.s, moment.now
        if self._place is None or not self.ha.connected.is_set() or not self._scan_open(s, now):
            return None
        plan = self.plan(day)
        dec = plan.decision if plan else None
        if dec is None or not dec.may_change or plan.chapters is not None or plan.template_id:
            return None
        was, self._judged = self._judged, self._judged_by(day, s)
        if self._judged == was:
            return None  # the same answers and the same rules are never judged twice
        edited = was is not None and was[2] != self._judged[2]
        if s.calendars and self._day_read(day, s).now is None and not edited:
            return None  # the calendars not read yet: judged on their answers once they are, or once the rules are saved changed
        judged = self._take(day, s)
        if judged.held or (judged.last_known and not dec.ahead):
            return None
        if self._as_decided(dec, judged.first, s, plan):
            if not judged.last_known:
                self._no_longer_last_known(plan)
            return None  # the same rule, unedited: nothing to change
        return self._replace_decision(moment, when, plan, judged)

    def _judge_switch(self, moment: Moment, when: str | None, hand: dict[str, bool], was: dict[str, bool]) -> str | None:
        """Today judged for its switches by hand, now `hand`, changed from `was`, the ones this storyline last judged it with
        (`_switch_step`). A person did it, so the switch is judged by its own effect whatever the decision and the time: the
        day is judged twice with everything else as it is now, once with `was` and once with `hand`, and only when the two
        winners differ (rule, template or what the rule sets beside it) does the new one come in (`_replace_decision`): the
        day is then brought up to date with everything as it is now. Otherwise nothing is said; and a decision made as last
        known is one like any other only when it took the switch to make it certain: a day that was so without it, by a
        calendar that has answered since the day was fixed, keeps its words. Also after "decide by", also a decision that read
        a sensor, and also a day with no decision. Before "decide by" a day no rule has taken is left to the ordinary scan
        (`_scan_rules`), which makes a first decision at once, as for a calendar; while that scan is held the switch is not
        taken as seen, so a day still held at "decide by" judges it by its own effect. A day planned by hand is never touched,
        and its switches are left unjudged: putting it back to automatic judges them (`swap_template`). Once judged they are
        taken as seen; while the switch cannot be judged now (a rule above the winner cannot tell with the new switches: once
        "decide by" has passed, what a calendar not read last said does not tell it; the place not known, not connected) they
        are not, and the next tick tries again. Returns as `_judge_again` does."""
        day, s, now = moment.day, moment.s, moment.now
        if self._place is None or not self.ha.connected.is_set():
            return None
        plan, iso, is_open = self.plan(day), day.isoformat(), self._scan_open(s, now)
        dec = plan.decision if plan else None
        if plan is not None and (plan.chapters is not None or plan.template_id):
            return None
        if dec is None and is_open:
            if not self._take(day, s).held:
                self._see_hand(iso, hand)
            return None  # a first decision: the scan takes the day, at once; held, the switch waits unseen
        before, after = self._take(day, s, was), self._take(day, s)

        def told(judged: Judging) -> bool:
            return not judged.held and (is_open or not judged.last_known)

        if not told(after):
            return None
        self._see_hand(iso, hand)
        same = told(before) and self._winner(before.matches, s) == self._winner(after.matches, s)
        if self._as_decided(dec, after.first, s, plan):
            if not after.last_known and (before.last_known or not same):
                self._no_longer_last_known(plan)
            return None  # the day already runs what the switch gives it
        if same:
            return None  # the switch changes no winner: nothing else gets in through it
        return self._replace_decision(moment, when, plan, after)

    def _replace_decision(self, moment: Moment, when: str | None, plan: DayPlan | None, judged: Judging) -> str | None:
        """Today brought up to date with a judging that gives it something else than it has: what the old rule set is taken
        back where the day still holds it (`_take_back`), the new rule's decision and extras are recorded, or no decision when
        no rule holds, and one Activity line says so and how the new template comes in.
        Returns how the day's template changes, as a template changed by hand does: from its next chapter today, or at once
        ("now") when it has none still to start today; `when` is how a person asked for it, when one did. None when the
        template stays."""
        day, s = moment.day, moment.s
        self._judged = self._judged_by(day, s)
        plan = plan or DayPlan(date=day.isoformat())
        dec, new = plan.decision, judged.first
        was_tid = dec.template_id if dec else s.default_template_id
        was_by = dec.rule_name if dec else "the default"
        if dec is not None:
            self._take_back(plan, dec.set)
        if new is None:
            plan.decision = None
            now_tid, by, why = s.default_template_id, "the default", judged.whys.get(dec.rule_id) or "no rule takes the day"
        else:
            self._decide_by(moment, judged, plan)
            now_tid, by, why = new.template_id, new.rule_name, new.why
        self._save_plan(plan)
        changes = now_tid != was_tid
        if changes and when is None:
            when = "next_chapter" if self._still_to_start(moment) else "now"
        name = partial(self._name_in, self.templates(), s)
        detail = {
            "date": plan.date,
            "rule": new.rule_id if new else None,
            "template": now_tid,
            "was_rule": dec.rule_id if dec else None,
            "was_template": was_tid,
            "why": why,
            "when": when if changes else None,
        }
        comes = {"now": ", at once", "next_chapter": ", from the next chapter"}.get(when or "", "") if changes else ""
        line = f"{plan.date}: now {name(now_tid)} ({by}), was {name(was_tid)} ({was_by}): {why}{comes}"
        self._log("info", "rule", line + (f", {LAST_KNOWN}" if judged.last_known else ""), detail)
        return when if changes else None

    def _no_longer_last_known(self, plan: DayPlan | None) -> None:
        """A decision made as last known that a judging now bears out is one like any other: saved, and nothing said."""
        if plan is not None and plan.decision is not None and plan.decision.last_known:
            plan.decision.last_known = False
            self._save_plan(plan)

    def _day_called(self, name: str | None, s: Settings) -> DayCalled:
        """What Activity and the answers call what a day runs: the template's `name`, or for none (None) "nothing"; but "no
        template, with Night beneath", never in quotation marks, while the storyline has a default that can be read, since that
        one then runs."""
        beneath = self._beneath_of(self._pick_of_no_template(), s) if name is None else None
        if beneath is not None:
            said = f"no template, with {beneath['name']} beneath"
            return DayCalled(said, said, f"{said},")
        said = "nothing" if name is None else name
        return DayCalled(said, f"'{said}'", f"'{said}'")

    def _name_in(self, templates: dict[str, Template], s: Settings, tid: str | None) -> str:
        """The template `tid` as the rules' lines quote it (`_day_called`): by its id when it is gone."""
        t = templates.get(tid) if tid else None
        return self._day_called(t.name if t else tid or None, s).quoted

    def _compare_fixed(self, moment: Moment, plan: DayPlan | None) -> None:
        """Today, once "decide by" has passed, held against what the calendar and the rules would now give it: when that is
        another template, the Planner's today says so (`DayView.calendar_says`) and Activity says it once. It decides,
        changes and sends nothing.

        What they give is the first rule that holds with the sensors not read (a sensor rule can no longer take today), else
        the default. What stands is the decision's template, or the default on a day no rule took. The same template by
        another rule changes no light, so nothing is said. Compared only when something is new since it last was: the
        calendars' read, the rules, named conditions and calendars as set up, what stands, the app's switches for the day, or the
        storyline's default beneath every day, which the text names where no template is given.
        While a rule above the one that holds waits on a calendar not read (all are unread once the last read has run out),
        and while Home Assistant is not connected, the text stays as it is. What a calendar last said, which decides an open day,
        tells nothing here; a pick it held only keeps a condition it would switch otherwise from being told (`_judge_rules`). A
        day planned by hand and a decision that read a sensor, which the calendar alone cannot be held against, say nothing; so
        does a day that is open again, and a storyline none of whose rules reads a calendar. The text goes with its date.

        `plan`: the day's plan as this tick read it. With it, and with no template read before there is a name to write, a
        day whose calendar agrees with it costs no store read."""
        day, s, now = moment.day, moment.s, moment.now
        if self._place is None:
            return  # the date may not be the building's yet
        iso = day.isoformat()
        fixed = not self._scan_open(s, now) and self._rules_read_calendar(s)
        if not fixed or (self._calendar_says is not None and self._calendar_says[0] != iso):
            self._say_of_fixed(iso, "")
        if not fixed or not self.ha.connected.is_set():
            return
        dec = plan.decision if plan else None
        if (plan is not None and (plan.chapters is not None or plan.template_id)) or (dec is not None and not dec.ahead):
            self._compared = None  # given back to its rules, it is compared again
            self._say_of_fixed(iso, "")
            return
        hand = self._switched_by_hand(day, self._named_conditions(s))
        new = (*self._judged_by(day, s), s.default_template_id, s.default_chapter, dec, hand)
        if self._compared == new:
            return
        self._compared = new
        judged = self._judge_rules(day, s, live=False, names=False)
        if judged.held:
            return  # (also when the last read has run out: a rule that is left to be told by a calendar waits then)
        first = judged.first
        gives = first.template_id if first else s.default_template_id
        stands = dec.template_id if dec else s.default_template_id
        if gives == stands:
            self._say_of_fixed(iso, "")
            return
        by = first.rule_name if first else "the default"
        text = f"the calendar and the rules now give {self._name_in(self.templates(), s, gives)} ({by}); today stays as decided"
        self._say_of_fixed(iso, text, {"date": iso, "rule": first.rule_id if first else None, "template": gives, "stands": stands})

    def _say_of_fixed(self, iso: str, text: str, detail: dict | None = None) -> None:
        """Keep what the fixed day says of the calendar ("": nothing), and say it in Activity when it becomes another text."""
        says = (iso, text) if text else None
        if says == self._calendar_says:
            return
        self._calendar_says = says
        self._persist_runtime()
        if says is not None:
            self._log("warning", "rule", f"{iso}: {text}", detail)

    @staticmethod
    def _read_calendar_says(raw: Any) -> tuple[str, str] | None:
        """What the runtime record kept of it (`[date, text]`), or None when it kept none or not that."""
        if isinstance(raw, list) and len(raw) == 2 and all(isinstance(x, str) for x in raw):
            return raw[0], raw[1]
        return None

    @staticmethod
    def _apply_rule_extras(plan: DayPlan, rule: TemplateRule) -> dict:
        """The rule's extras, on what the day has not set itself; returns what was set, for `TemplateDecision.set`."""
        done: dict = {}
        if rule.set_occupied is not None and plan.occupied is None:
            plan.occupied = done["occupied"] = rule.set_occupied
        if rule.auto != "default" and plan.auto == "default":
            plan.auto = done["auto"] = rule.auto
        if rule.note.strip() and rule.note.strip() not in plan.notes:
            plan.notes = (plan.notes + "\n" if plan.notes else "") + rule.note.strip()
            done["note"] = rule.note.strip()
        return done

    @staticmethod
    def _take_back(plan: DayPlan, done: dict) -> None:
        """Undo what `_apply_rule_extras` set (`done`), only where the day still holds it: a rule sets a field only while it
        is at its default (occupancy automatic, auto mode the template's, the note not there), so taking back puts the
        default again. A field a person changed since (another value, the note reworded or removed) is theirs: left alone."""
        if "occupied" in done and plan.occupied == done["occupied"]:
            plan.occupied = None
        if "auto" in done and plan.auto == done["auto"]:
            plan.auto = "default"
        if done.get("note"):
            plan.notes = without_line(plan.notes, done["note"])

    async def preview_rule(self, rule: TemplateRule, start: date, end: date) -> list[dict]:
        """Days in [start, end] the rule would take on its calendar and date conditions alone (live sensor
        conditions are reported as 'day-of', those read through a named condition too, and so is a day whose calendar
        could not be read; a named condition switched for the date, by hand or by a calendar pick, is judged). Other rules
        are ignored: this previews the rule by itself."""
        s = self.settings()
        named = self._named_conditions(s)
        conds = self._with_named(rule.conditions, named)
        per_day = await self.fetch_events(start, end)
        out: list[dict] = []
        d = start
        while d <= end:
            read = self._day_read(d, s, per_day[d.isoformat()])
            ok, why = match_rule(rule, d, self._events(read, s, conds), named=named, by_hand=self._switches(d, s, named, read, known=True))
            if ok is not False:
                out.append({"date": d.isoformat(), "why": why, "day_of": ok is None})
            d = add_days(d, 1)
        return out

    @staticmethod
    def _none_paused(s: Settings) -> Settings:
        """The settings with every rule on: what the two checking tools judge, so that a paused rule can be checked first."""
        return s.model_copy(update={"rules": [r.model_copy(update={"enabled": True}) for r in s.rules]})

    def try_event(
        self, title: str, day: date, *, location: str = "", description: str = "", calendar: str | None = None, all_day: bool = True
    ) -> dict:
        """What the rules as saved make of an event: each judged on a `day` with that event alone, on `calendar` or on every one
        set up, with no switch in the app and no sensor read. A paused rule is judged as if it were on, and never wins. `pick`:
        what the title switches as a calendar pick (None when it is none); it is an event for the rules all the same. `counts`:
        whether it counts for the rule as one (`rules.rule_events`), whatever the rule's other conditions say. Nothing is
        decided, stored or sent."""
        s = self.settings()
        named, names = self._named_conditions(s), {tid: t.name for tid, t in self.templates().items()}
        event = {"summary": title, "all_day": all_day, "location": location, "description": description}
        said = {cal: [{**event, "calendar": cal}] if calendar in (None, cal) else [] for cal in s.calendars}
        asked = self._calendar_asked
        judged = self._judge_rules(day, self._none_paused(s), live=False, hand={}, names=False, read=DayRead(said, said))
        self._calendar_asked = asked
        word, switched = pick_word(title), picked(named, self._pick_titles(said, s))
        answers = {**{m.rule_id: True for m in judged.matches}, **{m.rule_id: None for m in judged.pending}}
        rules = []
        for r in s.rules:
            ok = answers.get(r.id, False)
            why = ON_THE_DAY if ok is None and reads_sensor(r, named) else judged.whys[r.id]
            told = {"answer": ANSWERS[ok], "why": why, "counts": bool(rule_events(r, said, named))}
            rules.append({"id": r.id, "name": r.name, "enabled": r.enabled, "template": names.get(r.template_id), **told})
        winner = next((r for r in s.rules if r.enabled and answers.get(r.id)), None)
        switches = [{"id": n.id, "name": n.name, "on": switched[n.id].on} for n in s.named_conditions if n.id in switched]
        return {
            "date": day.isoformat(),
            "pick": {"word": spelt(word, s.named_conditions), "switches": switches} if word is not None else None,
            "rules": rules,
            "winner": winner.id if winner else None,
            "runs": names.get(winner.template_id if winner else s.default_template_id),
        }

    def coming_matches(self) -> dict:
        """What each rule made of the calendars, from today to the last of the coming days: the events that count for it
        (`rules.rule_events`) on the days it does not fail, and whether it has the day (`takes`: `_decide`); the days it has
        through a calendar pick, with no event that counts for it (`by_pick`: a condition it uses goes by the pick); and every
        calendar pick with what it switched. A paused rule is judged as if it were on; it takes no day to come, but has today when
        it took it before it was paused. The days are those of `_day_read`, a calendar that cannot be read as it last said
        (`as_last_known` on what comes from there); `unread`: the calendars of which nothing is known for one of the days. No
        sensor is read, no calendar asked for, now or by the next tick, and nothing is stored."""
        s = self.settings()
        named, tried = self._named_conditions(s), self._none_paused(s)
        today = self.now().date()
        days = [add_days(today, n) for n in range(DAYS_AHEAD + 1)]
        events: dict[str, list[dict]] = {r.id: [] for r in s.rules}
        by_pick: dict[str, list[str]] = {r.id: [] for r in s.rules}
        picks: list[dict] = []
        unread: set[str] = set()
        asked = self._calendar_asked
        for d in days:
            iso, read = d.isoformat(), self._day_read(d, s)
            unread |= self._unread(read.known or {}, s)
            kept = {cal: {"as_last_known": True} for cal in self._unread(read.now or {}, s)}
            known = DayRead(read.known, read.known)
            judged = self._judge_rules(d, tried, live=False, names=False, read=known)
            stands = {m.rule_id for m in (*judged.matches, *judged.pending)}
            has_day = self._decide(d, s, self.plan(d), details=False).get("rule_id")
            on_day = self._events(known, s, [])
            day_picks = self._picks_on(d, self._pick_titles(read.known, s), s)
            goes_by = {x["id"] for p in day_picks for x in p["switches"] if x["used"]}  # the conditions that go by a pick
            for r in (r for r in s.rules if r.id in stands):
                found = rule_events(r, on_day, named)
                if r.id == has_day and not found and any(c.kind == "named" and c.condition_id in goes_by for c in r.conditions):
                    by_pick[r.id].append(iso)
                for ev in found:
                    entry = {"date": iso, "calendar": ev["calendar"], "title": ev["summary"], "all_day": ev["all_day"], "takes": r.id == has_day}
                    events[r.id].append({**entry, **kept.get(ev["calendar"], {})})
            picks += [{"date": iso, **p, **kept.get(p["calendar"], {})} for p in day_picks]
        self._calendar_asked = asked
        return {
            "from": days[0].isoformat(),
            "to": days[-1].isoformat(),
            "unread": [cal for cal in s.calendars if cal in unread],
            "rules": [{"id": r.id, "name": r.name, "enabled": r.enabled, "events": events[r.id], "by_pick": by_pick[r.id]} for r in s.rules],
            "picks": picks,
        }

    def _picks_on(self, day: date, titles: Mapping[str, list[str] | None], s: Settings) -> list[dict]:
        """Every calendar pick among a day's titles (`_pick_titles`), one twice on a calendar said once, with each condition it
        switches and whether that goes by it (`_day_picks`). One whose word no condition has switches nothing, and is there."""
        hand = self._switched_by_hand(day, self._named_conditions(s))
        of = [(n, self._day_picks(n, titles, hand.get(n.id))) for n in s.named_conditions]
        out: list[dict] = []
        for calendar, listed in titles.items():
            for title in dict.fromkeys(listed or []):
                word = pick_word(title)
                if word is None:
                    continue
                switches = []
                for n, picks in of:
                    pick = next((p for p in picks if (p.calendar, p.title) == (calendar, title)), None)  # (of two alike, the first is gone by)
                    if pick is not None:
                        switches.append({"id": n.id, "name": n.name, "on": pick.on, "used": pick.used})
                out.append({"calendar": calendar, "title": title, "word": spelt(word, s.named_conditions), "switches": switches})
        return out

    def _lux(self, s: Settings) -> tuple[float | None, float | None]:
        """The light sensor's reading and its age in seconds. None when it is unavailable, unknown or not a number."""
        eid = s.sky.lux_entity
        if not eid:
            return None, None
        val = self.ha.numeric(eid)
        if val is not None and not math.isfinite(val):
            val = None
        st = self.ha.states.get(eid) or {}
        age = None
        lu = st.get("last_updated") or st.get("last_changed")
        if lu:
            try:
                age = max(0.0, (datetime.now(ZoneInfo("UTC")) - datetime.fromisoformat(lu)).total_seconds())
            except ValueError:
                age = None
        return val, age

    def _elevation(self) -> float | None:
        el = self.ha.attr("sun.sun", "elevation")
        if el is not None:
            try:
                return float(el)
            except (TypeError, ValueError):
                pass
        if self.sun:
            return self.sun.elevation_now(self.now())
        return None

    def _rising(self, now: datetime) -> bool | None:
        """Whether the sun is climbing: Home Assistant's word for it, else the sun's own geometry."""
        r = self.ha.attr("sun.sun", "rising")
        if isinstance(r, bool):
            return r
        return self.sun.rising(now) if self.sun else None

    def _sky_ctx(self, key: str | None) -> dict:
        """The sky's part of a variant's context: the level's key, and whether it is light (any level but the first).
        Before a level is known, or for a key the level list no longer has, it is neither light nor dark."""
        i = self.sky.cfg.index(key) if key is not None else None
        return {"sky": key, "light": None if i is None else i > 0}

    def _sky_quiet(self, now: datetime, chapter: Chapter, nxt: ResolvedChapter | None, s: Settings, ends_at: str | None = None) -> str | None:
        """Why a change of light level must not move the lights right now, else None.
        "transition": a fade Cadence started on purpose is under way (a chapter's, a variant's, a template change's, the
        fade back to the away lights). Once it has landed the look follows the level as it then is, with no extra wait.
        "chapter_end": the next chapter can start within `quiet_end_minutes` (the chapter's own, if it has a pace of its
        own, else the building's), or within this chapter's fade if that is longer; or the running chapter stops being
        current within that time at a moment already known, `ends_at` (its fixed end, or another default taking over at
        midnight), whichever comes first. A waiting end is not known until it comes, and does not count.
        It comes up on the look for the level as it then is, so nothing is lost; a step now would only be a
        second change minutes before the first. A next chapter that is armed and waiting for its condition counts from
        its hard start (`latest`): it could start any moment, but a chapter waiting for motion all day must not keep the
        sky quiet all day. With no hard start, or while a chapter hold keeps this chapter on past the next one's start,
        the end is unknown and the rule does not apply."""
        if self.transition and now < datetime.fromisoformat(self.transition["until"]):
            return "transition"
        if self.away and self.away.state == "returning":
            return "transition"
        if ends_at is not None:  # (only for a chapter with a fixed end, or the default with another after it at midnight)
            quiet = chapter.pace.quiet_end_minutes if chapter.pace else s.sky.quiet_end_minutes
            if datetime.fromisoformat(ends_at) - now < timedelta(minutes=max(quiet, chapter.fade_minutes)):
                return "chapter_end"
        if nxt is not None and self.active_hold is None:
            armed = nxt.start is None and now >= datetime.fromisoformat(nxt.nominal)
            ends = nxt.latest if armed else nxt.start or nxt.nominal
            quiet = chapter.pace.quiet_end_minutes if chapter.pace else s.sky.quiet_end_minutes
            if ends and datetime.fromisoformat(ends) - now < timedelta(minutes=max(quiet, chapter.fade_minutes)):
                return "chapter_end"
        return None

    def _motion(self, s: Settings, chapter: Chapter | None, *, ask: bool = False) -> tuple[bool | None, str | None]:
        """Whether there is motion for the chapter: its sensor (an entity or a Cadence group) is on, or was within its hold.
        `ask`: only answer (a start by light asking whether an end on motion would come): the time motion was last seen is
        not remembered."""
        ref = (chapter.motion_entity if chapter and chapter.motion_entity else None) or s.motion_entity
        if not ref:
            return None, None
        seen = self._seen(ref, s)
        if seen.on:
            if not ask:
                self.motion_last_on[ref] = time.time()
            return True, ref
        hold = (chapter.motion_hold_minutes if chapter else 5) * 60
        last = self.motion_last_on.get(ref)
        if last is None and seen.on is False:
            # Nothing is remembered: from the last change of a sensor that can be read. (Not `since`: one that has just dropped out
            # keeps a building from being quiet, but it has not seen anybody come.)
            cleared = self._last_change(e for e in self._sensor_members(ref, s) if self.ha.is_on(e) is not None)
            last = cleared.timestamp() if cleared is not None else None
        if last is not None and time.time() - last < hold:
            return True, ref
        return seen.on, ref

    def _occupied(self, day: date, s: Settings, plan: DayPlan | None) -> bool:
        return self._occupancy(day, s, plan)[0]

    def _occupancy(self, day: date, s: Settings, plan: DayPlan | None) -> tuple[bool, str]:
        """Is the day occupied, for variant conditions? Forced in the planner > set by the rule that took the
        day (recorded on the plan) > occupied whenever it has a template or chapters of its own. A day with neither is vacant,
        also while the storyline's default runs."""
        if plan and plan.occupied is not None:
            return (True, "forced") if plan.occupied else (False, "forced_off")
        kind, tid = self._template_kind(day, s, plan)
        if kind == "rule":
            return bool(tid), "rule"
        if kind == "own" or tid:
            return True, "template"
        return False, "none"

    async def _refresh_calendar(self, moment: Moment) -> None:
        """Keep calendar events fresh from yesterday to the last of the coming days, so occupancy works without the
        planner open and calendar rules can decide sensor.cadence_days. One fetch for the lot when any day is stale (at
        once, every time: a day never read or past its 15 minutes, a new date, a failed call). Also, while a condition
        that reads a calendar was judged on a day of the stretch that calendar was not read for, again once a minute on
        this engine's clock (`RETRY_UNREAD_S` after its last call), so "cannot tell" ends within a minute of the calendar
        answering and a calendar gone for good costs a call a minute. A site that judges no such condition is asked for
        exactly as before."""
        day, s, now = moment.day, moment.s, moment.now
        if not s.calendars or not self.ha.connected.is_set():
            return
        days = [add_days(day, n) for n in range(-1, DAYS_AHEAD + 1)]
        cached = [self._cached_events(d) for d in days]
        if all(c is not None for c in cached):
            if not self._calendar_asked or self._place is None or not any(self._unread(c, s) for c in cached if c is not None):
                self._calendar_asked = False
                return
            last = self._calendar_tried_at
            if last is not None and 0 <= (now - last).total_seconds() < RETRY_UNREAD_S:
                return  # asked for under a minute ago: the wish is kept for a later tick
        self._calendar_asked = False
        self._calendar_tried_at = now
        await self.fetch_events(days[0], days[-1])

    def _cached_events(self, day: date) -> dict[str, list[dict] | None] | None:
        """The day's calendars as last read (each one's events, or None when it was not read), or None when the day was
        not read in the last 15 minutes. (A stamp still to come, the host's clock having been put back since, is not fresh.)"""
        c = self.calendar_cache.get(day.isoformat())
        if c and 0 <= time.time() - c[0] < 900:
            return c[1]
        return None

    @staticmethod
    def _unread(per: Mapping[str, list[dict] | None], s: Settings) -> set[str]:
        """The calendars set up now that were not read for the day (also one set up since it was read)."""
        return {cal for cal in s.calendars if per.get(cal) is None}

    def _events(self, read: DayRead, s: Settings, conds: list[RuleCondition], *, known: bool = False) -> Events:
        """What the calendar conditions in `conds` are given of a day (`rules.Events`): of what was read now, or with `known` of
        that and what the calendars not read last said. With no calendar set up, an empty list. None: the day was not read at
        all. Every calendar set up was read: the one list of the day's events, in the order Home Assistant gave them.
        Otherwise, per calendar, its events or None when it was not read; a calendar a condition names that is no longer set up
        reads as no event. All as before. A calendar condition that reads a calendar not read now (one it lists, or any when it
        lists none) asks for the calendars again (`_refresh_calendar`)."""
        if not s.calendars:
            return []
        reads = [c for c in conds if c.kind == "calendar"]
        unread = self._unread(read.now, s) if read.now is not None else set()
        if unread and any(not c.calendars or unread.intersection(c.calendars) for c in reads):
            self._calendar_asked = True
        per = read.known if known else read.now
        if per is None:
            return None
        if not self._unread(per, s):
            return [ev for evs in per.values() if evs for ev in evs]
        out = {cal: evs for cal, evs in per.items() if evs is not None or cal in s.calendars}
        for cal in s.calendars:
            out.setdefault(cal, None)
        for c in reads:
            for cal in c.calendars:
                out.setdefault(cal, [])
        return out

    def _reads_calendars(self, s: Settings) -> bool:
        """Whether this storyline judges a calendar condition: in an enabled rule (directly or in a named condition it uses),
        or in a music choice or a look it has judged."""
        return self._music_reads_calendar or self._look_reads_calendar or self._rules_read_calendar(s)

    def _rules_read_calendar(self, s: Settings) -> bool:
        """Whether an enabled rule of this storyline reads a calendar, directly or through a named condition it uses."""
        named = self._named_conditions(s)
        return any(r.enabled and reads_calendar(r, named) for r in s.rules)

    async def fetch_events(self, start: date, end: date) -> dict[str, dict[str, list[dict] | None]]:
        """Pull events for [start, end] from every configured HA calendar: for each day, each calendar's events, or None
        for one that was not read (Home Assistant not connected, the call failed, the calendar left out of the answer, or
        its state unavailable or unknown). An event is on every local date it covers (`rules.event_days`). Each day is cached
        as read, and what each calendar that answered said of it kept (`_last_read`); nothing is cached nor kept while Home
        Assistant is not connected, nor when the call fails."""
        s = self.settings()
        days: list[str] = []
        d = start
        while d <= end:
            days.append(d.isoformat())
            d = add_days(d, 1)
        if not s.calendars:
            for k in days:
                self.calendar_cache[k] = (time.time(), {})
            return {k: {} for k in days}
        unread: dict[str, dict[str, list[dict] | None]] = {k: dict.fromkeys(s.calendars) for k in days}
        if not self.ha.connected.is_set():
            return unread
        start_dt = at(start, "00:00", self.tz)
        end_dt = at(add_days(end, 1), "00:00", self.tz)
        try:
            res = await self.ha.call_service(
                "calendar",
                "get_events",
                target={"entity_id": s.calendars},
                data={"start_date_time": start_dt.isoformat(), "end_date_time": end_dt.isoformat()},
                return_response=True,
            )
        except Exception as exc:  # noqa: BLE001
            if not self._reads_calendars(s):
                self._log("warning", "calendar", f"calendar.get_events failed: {exc}")  # each time, as before
            elif not self._calendars_out.issuperset(s.calendars):
                self._calendars_out = set(s.calendars)
                self._log("warning", "calendar", f"The calendars could not be read: {exc}")
            return unread
        got: dict[str, dict[str, list[dict]]] = {k: {} for k in days}
        resp = (res or {}).get("response") or {}
        for cal_id, body in resp.items():
            for read in got.values():
                read[cal_id] = []
            for ev in body.get("events") or []:
                st = ev.get("start") or ""
                en = ev.get("end") or ""
                covers = event_days(st, en, self.tz)
                if covers is None:
                    continue
                d, last = covers
                while d <= last:
                    k = d.isoformat()
                    if k in got:
                        got[k][cal_id].append(
                            {
                                "calendar": cal_id,
                                "summary": ev.get("summary"),
                                "start": st,
                                "end": en,
                                "all_day": len(st) == 10,
                                "location": ev.get("location"),
                                "description": ev.get("description"),
                            }
                        )
                    d = add_days(d, 1)
        # Not read: a calendar Home Assistant left out of its answer (it leaves out one that is unavailable or missing),
        # and one whose state is unavailable or unknown, whatever it answered.
        silent = {cal for cal in s.calendars if cal not in resp or self.ha.state(cal) in ("unavailable", "unknown")}
        self._say_calendars_out(s, silent)
        out: dict[str, dict[str, list[dict] | None]] = {}
        when = self.now().astimezone(UTC)
        for k, read in got.items():
            per: dict[str, list[dict] | None] = {cal: (None if cal in silent else evs) for cal, evs in read.items()}
            for cal in s.calendars:
                per.setdefault(cal, None)
            out[k] = per
            self.calendar_cache[k] = (time.time(), per)
            if self._place is not None:  # (else the dates may not be the building's yet)
                self._last_read.setdefault(k, {}).update({cal: LastRead(when, evs) for cal, evs in per.items() if evs is not None})
        return out

    def _say_calendars_out(self, s: Settings, silent: set[str]) -> None:
        """Once an outage each, in Activity: the calendars that a call which answered left out (`silent`), by a storyline that
        judges a calendar condition, and those that are back. When every one was out, by a call that failed or each said by itself,
        and some are back, that is said as one line; one that is still out then is said only when it is back too."""
        out = self._calendars_out.intersection(s.calendars)  # (one no longer set up is not back)
        if out and out == set(s.calendars) and silent < out:
            self._log("info", "calendar", "The calendars are being read again")
        else:
            for cal in sorted(out - silent):
                self._log("info", "calendar", f'The calendar "{cal}" is being read again')
        new = silent - out if self._reads_calendars(s) else set()
        for cal in sorted(new):
            self._log("warning", "calendar", f'The calendar "{cal}" could not be read')
        self._calendars_out = (out & silent) | new

    # ------------------------------------------------------------------ variant selection
    def choose_variant(
        self, chapter: Chapter, forced: str | None, ctx: dict, day: date | None = None, s: Settings | None = None
    ) -> Variant | None:
        """The look `chapter` gets in `ctx`. `day` is the chapter's own day (a chapter carried past midnight, or one
        marked after it, is its night's), for a look's own conditions (`_look_holds`); `s` the settings the caller
        already has, read only when a look has such conditions and none was given."""
        if not chapter.variants:
            return None
        if forced:
            for v in chapter.variants:
                if v.key == forced:
                    return v
        # The looks with conditions, top to bottom: the first that matches. Then the default, the look with no
        # condition (the last such, as the editor lists it), wherever it sits in the list. Then the first look.
        for v in chapter.variants:
            if not v.when.is_empty() and self._cond_matches(v.when, ctx) and self._look_holds(v.when.conditions, day, s):
                return v
        for v in reversed(chapter.variants):
            if v.when.is_empty():
                return v
        return chapter.variants[0]

    @staticmethod
    def _cond_matches(c: VariantCondition, ctx: dict) -> bool:
        if c.sky is not None and ctx.get("sky") not in c.sky:
            return False
        if c.light is not None:
            light = ctx.get("light")
            if light is None or (c.light == "light") != light:
                return False
        if c.motion is not None and bool(ctx.get("motion")) != c.motion:
            return False
        if c.asleep is not None and bool(ctx.get("asleep")) != c.asleep:
            return False
        if c.occupied is not None and bool(ctx.get("occupied")) != c.occupied:
            return False
        return True

    def _look_holds(self, conds: list[RuleCondition], day: date | None, s: Settings | None) -> bool:
        """Whether a look's own conditions (`VariantCondition.conditions`: named conditions above all) all hold. Judged as a
        music choice's are: for `day`, the chapter's own day, with the site's named conditions, what is switched by hand or
        by a calendar pick for that day, the calendars as read for that day (one not read is asked for again, as for a
        rule, and counts as it last said meanwhile), and sensors as they are now. One that cannot be told (a calendar with no
        read that counts, a condition since removed, no day, the building not placed yet) does not hold: the look is passed
        over. With none, True, and nothing is read."""
        if not conds:
            return True
        if day is None or self._place is None:
            return False
        s = s or self.settings()
        named, read = self._named_conditions(s), self._day_read(day, s)
        every = self._with_named(conds, named)
        if any(c.kind == "calendar" for c in every):
            self._look_reads_calendar = True
        events = self._events(read, s, every, known=True)
        switches = self._switches(day, s, named, read, known=True)
        return all(eval_condition(c, day, events, lambda ref: self._sensor_state(ref, s), self.ha.numeric, named, switches)[0] is True for c in conds)

    # ------------------------------------------------------------------ main loop
    async def run(self) -> None:
        self._log("info", "system", f"Cadence engine starting (dry run: {self.is_dry_run()})")
        while not self._stop:
            # Cleared before the tick, not after: a sensor that changes while the tick runs must start the
            # next one at once, not after the idle wait (someone walking into a dark building is waiting).
            self._wake.clear()
            try:
                async with self._lock:
                    await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("engine tick failed")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=max(5, self.settings().tick_seconds))
            except TimeoutError:
                pass

    def _resolve(
        self, day: date, s: Settings, *, with_music: bool = False, live: bool = False, away: Template | None = None
    ) -> tuple[Template | None, DayPlan | None, list[ResolvedChapter]]:
        """The day's template, its plan and its chapters with their start times. `live` asks for what the
        building runs right now: on away lights that is the Away template on every day, and the day's own
        plan (its chapters, moved starts, forced variants) plays no part in the chapters. `away` asks for the
        Away template's chapters on `day` the same way, whatever the building runs now."""
        look = away or (self._away_look() if live else None)
        t = look or self._template_for(day, s)
        p = self.plan(day)
        chapters = resolve_day(day, t, None if look else p, s, self.tz, self.sun)
        for r in chapters:
            if r.start_entity:
                r.start_entity = self._sensor_label(r.start_entity, s)
            if r.hold:
                r.hold["label"] = self._sensor_label(r.hold.get("entity_id"), s)
        if with_music:
            # _chapters_for: a day with its own chapters (detached) has music too
            self._enrich_music(chapters, {c.id: c for c in self._chapters_for(day, s, live=live)}, day, s)
        # Apply previously triggered conditional starts, starts by light, and waiting ends that came.
        for r in chapters:
            key = self._ck(day, r.chapter_id, away=look is not None)
            if r.pending_condition and key in self.triggered:
                r.start = self.triggered[key]
                r.pending_condition = False
            if r.light_from and r.start and key in self.triggered and datetime.fromisoformat(self.triggered[key]) < datetime.fromisoformat(r.start):
                r.start = self.triggered[key]  # a start by light that came before its sun time (one at or after it: the sun's stands)
                r.by = "light"
            if r.end_pending and key in self.ended:
                r.end = self.ended[key]
                r.end_pending = False
        return t, p, chapters

    def _ck(self, day: date, chapter_id: str, *, away: bool | None = None) -> str:
        """Where a chapter's start or hold release is remembered. The Away template's chapters get keys of
        their own, so a chapter it shares an id with on the day's template does not start with it."""
        if away is None:
            away = self._away_look() is not None
        return f"{day.isoformat()}|{'away:' if away else ''}{chapter_id}"

    def _arm_conditional(self, moment: Moment, src: date, chapters: list[ResolvedChapter], asleep: bool | None) -> bool:
        """Start motion/asleep chapters whose condition has come true. Returns True if any fired. `src` is the rows' own day, whose
        key a start is remembered under: today, or yesterday for last night's starts marked after midnight."""
        s, now = moment.s, moment.now
        fired = False
        by_id = {c.id: c for c in self._chapters_for(src, s, live=True)}
        for r in chapters:
            if not r.pending_condition or not r.enabled:
                continue
            ch = by_id.get(r.chapter_id)
            if not ch:
                continue
            nominal = datetime.fromisoformat(r.nominal)
            if now < nominal:
                continue
            latest = datetime.fromisoformat(r.latest) if r.latest else None
            cond = False
            if ch.start.kind == "asleep":
                cond = bool(asleep)
            elif ch.start.kind == "motion":
                m, _ = self._motion(s, ch)
                cond = bool(m)
            elif ch.start.kind == "sensor":
                st = self._sensor_state(ch.start.entity_id, s)
                cond = st is not None and st == ch.start.to_state
            start_at: datetime | None = None
            if cond:
                start_at = now
            elif latest and now >= latest:
                start_at = latest
            if start_at:
                key = self._ck(src, r.chapter_id)
                self.triggered[key] = start_at.isoformat()
                r.start = start_at.isoformat()
                r.pending_condition = False
                fired = True
                what = ch.start.kind if ch.start.kind != "sensor" else f"{self._sensor_label(ch.start.entity_id, s)} → {ch.start.to_state}"
                self._log("info", "chapter", f"'{r.name}' triggered by {what}" + ("" if cond else " (hard start reached)"))
                self._started_by[r.chapter_id] = self._start_cause(ch, s) if cond else "hard start"
        if fired:
            self._prune_runtime(moment.day)
            self._persist_runtime()
        return fired

    def _arm_light(
        self,
        t: Today,
        src: date,
        rows: list[ResolvedChapter],
        reading: SkyReading | None,
        *,
        carried: ResolvedChapter | None = None,
        night: list[ResolvedChapter] | None = None,
        bound: datetime | None = None,
    ) -> bool:
        """Start sooner, by light, a chapter whose start by the sun carries a light level: a row with `light_from` (its window
        opens then and closes at its sun time, the row's `start` until it fires). Returns at once unless some row is one, so a
        template with none runs nothing below its first test.

        Called once the tick has applied the chapter holds, on the rows as the holds left them, and before the current chapter
        is chosen, so a start it makes is the current chapter at once. `src` is the rows' own day. For today's: `carried` is the
        row carried from last night (it is current while none of today's has started), `night` last night's rows and `bound` the
        night's bound as it stands without the early start (both only from the night's step). For last night's rows marked after
        midnight (`src` yesterday, from the night's step): only their tails may start, and the row running is `of_the_night`'s.

        It fires on a tick where Home Assistant is connected, the building's place is known (the clock is not UTC), the light
        reading is trusted (`steady`: live on every reading for a whole smoothing time since the tracker started, loaded, was
        held or last read nothing live; `fresh`: the sensor reported within the smoothing time, or the stale time when smoothing is off,
        and never longer ago than the stale time, however low the sun),
        `now` is inside the window, the row is switched on, and the smoothed light is past the level the way the start looks
        (`light_says`, read from the start as the day's overrides leave it). And only as the NEXT chapter, on a tick where
        nothing else moves: no other switched-on row is still to come before its sun time (a start at or after `now`; a row
        waiting for its condition from before then, or kept waiting by a hold; for today's list, last night's tails that the
        night will still run before the bound); the chapter running did not start on this tick (since the last tick's time: a
        row a hold let go, a start that came between ticks; any, on a first tick); its own waiting end would not come at once
        (asked of `_arm_end` itself, `ask`: read only; a fixed end is read against the sun time, so it is never due inside the
        window); and, asked last, when nothing else stands in
        the way, the chapter running has no hold that would keep it waiting. That is asked of `_hold_release` itself (`ask`:
        read only), with this start as the next one due: while it holds nothing is recorded; when it would let go, the release
        is recorded through `_hold_release` as at any start of the next chapter, and the chapter starts by light on that tick
        (the hold held only this chapter: no other row is to come before it). (A hold the holds found active is
        the running row's, as every row after it waits: today's, the carried row's, or the night's
        running row's.) Two starts by light in a row never start on the same tick, and none jumps over a chapter before it.
        It is remembered as a waiting start is (`triggered`, under `src`'s key, which `_resolve` replays), said in Activity and
        given `by: "light"` in the journal."""
        if not any(r.light_from for r in rows):
            return False
        if reading is None or not (reading.steady and reading.fresh) or self._place is None or not self.ha.connected.is_set():
            return False
        since = datetime.fromisoformat(self.last_status.now) if self.last_status is not None else None  # (the last tick's time)
        now, last_night = t.now, src != t.day

        if not last_night:
            candidates = [r for r in rows if not r.tail]
            others = list(rows)
            if night is not None:  # last night's tails the night will still run (a row its hold keeps waiting: the running row holds)
                others += [x for x in night if x.tail and (bound is None or (now < bound and datetime.fromisoformat(x.start or x.nominal) < bound))]
            running = latest_before(rows, now) or carried
        else:
            candidates = [r for r in rows if r.tail]
            others = [x for x in rows if x.tail]  # (last night's own rows still waiting: not armed after midnight, or held by the running row)
            running = of_the_night(rows, now, bound)

        def to_come(x: ResolvedChapter, before: datetime) -> bool:
            """Whether row `x` is still to come before `before`: it starts now or later (one that starts on this very tick has not
            run yet), or it waits, for its condition or for a hold, from before then."""
            if not x.enabled:
                return False
            if x.start is None:
                return x.pending_condition and datetime.fromisoformat(x.nominal) < before
            return now <= datetime.fromisoformat(x.start) < before

        def came_now(x: ResolvedChapter | None) -> bool:
            """Whether row `x` started on this tick: after the last tick's time (any start, on a first tick) and by now. (Asked
            of the running row: any other started since is before it, and one starting at `now` is still to come.)"""
            if x is None or not x.enabled or x.start is None:
                return False
            start = datetime.fromisoformat(x.start)
            return start <= now and (since is None or start > since)

        for r in candidates:
            if not (r.light_from and r.start and r.enabled):
                continue
            sun_at = datetime.fromisoformat(r.start)
            if not datetime.fromisoformat(r.light_from) <= now < sun_at:
                continue  # (not open yet, or past: the sun time is the start, or it has started)
            if any(to_come(x, sun_at) for x in others if x is not r):
                continue  # not the next chapter: one placed before it has still to start
            if came_now(running):
                continue  # the chapter running started on this tick: it is entered first
            plan = None if self._away_look() is not None else self.plan(src)
            pairs = apply_overrides(self._chapters_for(src, t.s, live=True), plan.chapter_overrides if plan else [])
            start = next((ch.start for ch, _ in pairs if ch.id == r.chapter_id), None)
            if start is None or not light_says(start, reading.smoothed):
                continue
            own = next((ch for ch in self._chapters_for(src, t.s, live=True) if ch.id == r.chapter_id), None)
            # Asked as the ends step would judge it once the row has started: of last night's, the night is still its own day's while
            # another row of it is to come. (The ask may be what says, once per start, that the night's own default cannot be
            # read, `_default_for`: the ends step, which reads the same one on this tick, then does not say it again.)
            then = Night(owns=last_night and _tail_to_come([x for x in rows if x is not r], now, bound))
            if own is not None and r.end_pending and self._arm_end(t, src, r, own, then, ask=True):
                continue  # its own waiting end would come at once: it would start and end on this tick (asked: nothing recorded)
            if running is not None and running.start:
                rday = date.fromisoformat(running.day) if running.day else src
                ch = next((c for c in self._chapters_for(rday, t.s, live=True) if c.id == running.chapter_id), None)
                if ch is not None and ch.hold and self._ck(rday, ch.id) not in self.released:
                    if self._hold_release(t.moment, rday, running, ch, now, ask=True)[0]:
                        return False  # (asked only now, when nothing else stands in the way: it holds, nothing is recorded)
                    self._hold_release(t.moment, rday, running, ch, now)  # it lets go: recorded as at any start of the next chapter
            self.triggered[self._ck(src, r.chapter_id)] = now.isoformat()
            r.start = now.isoformat()
            r.by = "light"
            said = f"{round(reading.smoothed or 0)} lx (the sun time was {sun_at.astimezone(self.tz).strftime('%H:%M')})"
            self._log("info", "chapter", f"'{r.name}' started by light: {said}")
            self._started_by[r.chapter_id] = "light"
            self._prune_runtime(t.day)
            self._persist_runtime()
            return True  # (one a tick: any other is after it)
        return False

    def _arm_end(
        self,
        t: Today,
        src: date,
        r: ResolvedChapter,
        ch: Chapter,
        night: Night | None,
        *,
        ask: bool = False,
    ) -> bool:
        """The running chapter's waiting end: from its `earliest` (from the chapter's start when it has none) it comes when
        its condition holds, or at its hard end (`end_latest`). `src` is the chapter's own day (yesterday's, for the
        chapter carried past midnight), and the end is remembered under that day's key, so a restart does not bring the
        chapter back. Asleep: the asleep sensor is on; sensor: it reads `to_state` (groups included); motion: the
        chapter's motion has gone quiet. A sensor that cannot be read ends nothing. Returns True when the end came.

        Quiet: the building has been quiet for the end's minutes, and the lights have then faded to the default beneath
        (`quiet_step` says what comes now; with no default, or slow fades off, there is nothing to fade to and it ends at once).
        That the fade-out is to begin, or the look to come back, is only handed to the tick (`_quiet_act`), which sends when it
        can: until it has, the answer is the same on the next tick. The end is at the fade's own end. `night` is what the night's
        step found, for which default is beneath.

        `ask`: only answer whether the end would come now, by the same rules: nothing is remembered in `ended` or of the
        motion seen, changed on the row, handed on, saved or logged (a start by light asks before it starts, so as not to
        start a chapter that ends at once)."""
        end, s, now = ch.end, t.s, t.now
        if end is None or r.start is None:
            return False
        earliest = self._end_earliest(t.moment, r, src)
        latest = datetime.fromisoformat(r.end_latest) if r.end_latest else None
        late = latest is not None and now >= latest
        if end.kind == "quiet":
            seen, closing = self._seen(end.entity_id, s), self._closing(src, r.chapter_id)
            fade = self._fade_out_to(self._default_beneath(t, night)[0], s)
            act = quiet_step(now, earliest=earliest, latest=latest, quiet=quiet_for(end), fade=fade, on=seen.on, since=seen.since, closing=closing)
            if act in ("close", "reopen") and not ask:
                self._quiet_act = (act, self._seen_by(end.entity_id, s))
            if act != "end":
                return False
            came = closing[1] if closing is not None else latest if late else now
            how = "ended at its latest time" if late and closing is None else "ended: the building stayed quiet"
        else:
            if now < earliest:
                return False
            if end.kind == "asleep":
                cond = bool(t.asleep)
            elif end.kind == "motion":
                cond = self._motion(s, ch, ask=ask)[0] is False
            elif end.kind == "sensor":
                st = self._sensor_state(end.entity_id, s)
                cond = st is not None and st == end.to_state
            else:
                return False
            if not cond and not late:
                return False
            came = now if cond else latest
            what = end.kind if end.kind != "sensor" else f"{self._sensor_label(end.entity_id, s)} → {end.to_state}"
            how = f"ended by {what}" + ("" if cond else " (hard end reached)")
        if ask:
            return True
        came = max(came, datetime.fromisoformat(r.start))  # (a hard end passed before the chapter began: it ends as it begins)
        self.ended[self._ck(src, r.chapter_id)] = came.isoformat()
        r.end, r.end_pending = came.isoformat(), False
        self._log("info", "chapter", f"'{r.name}' {how}")
        self._prune_runtime(t.day)
        self._persist_runtime()
        return True

    def _closing(self, src: date, chapter_id: str) -> tuple[datetime, datetime] | None:
        """The fade-out under way of `src`'s chapter `chapter_id`, as (since, until): its look is the one `applied` says is on,
        and the lights are fading to the default beneath. None when it is not fading out."""
        if self._is_record_of(src, chapter_id):
            with contextlib.suppress(KeyError, TypeError, ValueError):  # (no mark, or one that cannot be read)
                mark = self.applied["closing"]
                return datetime.fromisoformat(mark["since"]), datetime.fromisoformat(mark["until"])
        return None

    def _fading_out(self) -> bool:
        """Whether the running chapter, as `_what_runs` last found it, is fading out to the default beneath."""
        return self._chapter_on is not None and self._closing(*self._chapter_on) is not None

    def _chapter_ends(
        self,
        t: Today,
        chapters: list[ResolvedChapter],
        current: ResolvedChapter | None,
        carried: bool,
        ylast: ResolvedChapter | None,
        carry_over: CarryOver | None,
        nxt: ResolvedChapter | None,
        *,
        night: Night | None,
    ) -> tuple[list[ResolvedChapter], ResolvedChapter | None, bool, CarryOver | None, ResolvedChapter | None, Beneath | None, Night | None]:
        """The tick's one step for chapters that end before the next one starts, and for the default. Entered only when a
        row of today's, or yesterday's last chapter, has an end, or when today or yesterday has a default (`_picked`): a
        day whose chapters have no ends, where neither day has a default, never comes here.

        The running chapter's waiting end is armed (`_arm_end`); a chapter that started first has taken over, so an end
        is never armed for a chapter no longer running. Once the running chapter's end has come, nothing is current: the
        tick goes on exactly as before a day's first chapter with nothing carried over (nothing is sent, the status is
        idle, the lamp runner is told nothing runs), and a manual hold begun before the end is released as at any chapter
        change. The chapter the tick carries over from yesterday is judged by yesterday's row.

        A waiting end that comes on the chapter whose own hold keeps the next one waiting ends that hold too: the day's
        rows and holds are worked out again on this tick with the end in place, so the chapter kept waiting is current
        now, starting at the end, and nothing of the ended chapter is chosen or sent. The chapter that becomes current so
        is judged as any current chapter is, on the same tick: its own waiting end is armed, and may end it at once.

        When, once all that is settled, nothing is current, the default may be (`_beneath_step`): then the current chapter
        is the default's row, on this same tick.

        `night` is what the night's step found (`_the_night`), for a night with a start marked after midnight (None for a day
        and a day before that mark nothing): the day is then worked out again by that step, last night's rows and holds
        included, so a hold of the night that an end lets go of lets the row it kept waiting start, a tail too.

        Before Home Assistant has ever said where the building is (a first start: `self._place` is None), the clock reads
        UTC and the chapter and day it names are not the building's: no waiting end is armed, judged or remembered, a fixed
        end that has passed by that clock releases nothing and says nothing, and the default does not take over.

        Returns today's rows, the current chapter, whether it is carried, the carry-over (which ends when yesterday's
        last chapter does), the next chapter, what was found of the default (None: nothing), and the night as it was last
        worked out."""
        known = self._place is not None  # the building's clock (not UTC on a first start, before the connection)
        day, now = t.day, t.now
        yday = add_days(day, -1)
        passes = 0
        nightly = 0  # (last night's rows, when the night's step works the day out again: its holders can end in a chain too)
        while True:
            # Arm and judge the running chapter's waiting end. When it comes on the chapter whose own hold keeps the next
            # one waiting, that hold ends with it (`_hold_release`); the holds were worked out before the end came, so
            # the day is worked out again here, as the tick does (`_arm_conditional`'s starts are replayed), and the
            # chapter now current is judged the same way on this same tick. Each pass ends a chapter that had not ended.
            src = yday if carried else day
            holder_ended = False
            if known and current is not None and current.end_pending:
                ch = next((c for c in self._chapters_for(src, t.s, live=True) if c.id == current.chapter_id), None)
                if ch is not None and self._arm_end(t, src, current, ch, night):
                    holder_ended = bool(self.active_hold and self.active_hold["chapter_id"] == current.chapter_id)
            if not holder_ended:
                break
            passes += 1
            if passes > len(chapters) + nightly + 1:  # (cannot happen: an end that came is never armed again)
                log.warning("the chapters' ends could not be settled in %d passes; the next tick goes on", passes - 1)
                break
            # (last night's rows too: its holds first, since the end lets the row it kept waiting start, a tail of the night included)
            _, _, chapters = self._resolve(day, t.s, with_music=True, live=True)
            _, _, ych = self._resolve(yday, t.s, live=True)
            that_day, nightly = (self._the_night, len(ych)) if night is not None else (self._the_day, 0)
            ylast, current, carried, carry_over, nxt, night = that_day(t, chapters, ych)
        if carry_over is not None and ylast is not None:
            if ylast.end is not None and datetime.fromisoformat(ylast.end) <= midnight(day, self.tz):
                carry_over = None  # it ended last night: nothing runs on into this day
            else:  # (until here `until` is when another takes over from it; a chapter with an end of its own always comes to this step)
                until = carried_until(ylast, datetime.fromisoformat(carry_over.until) if carry_over.until else None)
                carry_over = carry_over.model_copy(update={"until": until.isoformat() if until else None})
        ended: ResolvedChapter | None = None  # the chapter whose end has come
        was_carried = carried
        if current is not None and current.end is not None and datetime.fromisoformat(current.end) <= now:
            if known and current.end_kind in ("clock", "sun") and self._chapter_on == (src, current.chapter_id):
                self._log("info", "chapter", f"'{current.name}' ended")  # (a waiting end said so when it came)
            since = self.hold.since
            if self.hold.active and known and (not since or datetime.fromisoformat(since) < datetime.fromisoformat(current.end)):
                self.release_hold("released at chapter change", "chapter")
            ended, current, carried = current, None, False
        if not known:
            return chapters, current, carried, carry_over, nxt, None, night  # (the default does not take over on the UTC clock)
        beneath = self._beneath_step(t, chapters, current, src, ended, was_carried, ylast, nxt, night)
        if beneath is not None and beneath.running is not None:
            current, carried = beneath.row, beneath.carried
            if beneath.night_of is not None and beneath.row is not None and night is not None:
                # The default filling a gap of the night is what runs on into this day, until the night's next row (or today's
                # first chapter). It began after 00:00 when a row of the night ended after it.
                late = datetime.fromisoformat(beneath.row.start or beneath.row.nominal) > midnight(day, self.tz)
                carry_over = CarryOver(
                    chapter_id=beneath.running.id,
                    name=beneath.running.name,
                    color=beneath.running.color,
                    until=night.until.isoformat() if night.until else None,
                    since=(beneath.row.start or beneath.row.nominal) if late else None,
                )
        return chapters, current, carried, carry_over, nxt, beneath, night

    def _beneath_step(
        self,
        t: Today,
        chapters: list[ResolvedChapter],
        current: ResolvedChapter | None,
        src: date,
        ended: ResolvedChapter | None,
        was_carried: bool,
        ylast: ResolvedChapter | None,
        nxt: ResolvedChapter | None,
        night: Night | None,
    ) -> Beneath | None:
        """The default, once the ends are settled. `current` is the chapter running (None: nothing is), `src` its day,
        `ended` the chapter whose end came (`was_carried`: it was yesterday's, carried over). `night` is what the night's step
        found, for a night with a start marked after midnight (None for a day and a day before that mark nothing: everything
        below is then as it always was).

        A day's default is what `_picked` says: its template's, else the storyline's, which a day that runs no template has too.
        When nothing is current, and the day runs a template or has a default, the default is current:
        - after a chapter of today ends, or yesterday's carried over ends after midnight: today's default, from the end;
        - before today's first chapter, with nothing carried: whatever default ran at midnight runs on (one run: its id has
          no date) when today's template picks the same chapter, or picks none and has chapters (until the first, as a
          chapter carried over would); otherwise today's default, from midnight. Yesterday's default ran at midnight when
          yesterday's last chapter ended before it, or none of yesterday's chapters started. Only yesterday is looked at.
        A default that ran across midnight keeps the date it took over on (its `applied` date), so nothing at midnight is a
        chapter change. While a chapter that will end runs and its end comes before the next start, the status's next
        chapter is the default after it (tomorrow's, for an end that cannot come before midnight); while the default runs
        and tomorrow's template picks another, with no chapter before it, that one at 00:00.

        A night with a start marked after midnight is its own day's while a row of it is still to come before the bound
        (`night.owns`): from 00:00 the default beneath it is that day's, whatever today's template picks (or whether today
        runs one), in a gap before a row of the night (one run with the one that ran at midnight, or from an end after
        midnight); it is carried and dated by that day, as the rows of the night are. Once none is to come the night is
        over: today's default takes over, dated by today, from the end of the night's last row, or, when a row that was to
        come no longer is while the night's default runs (switched off, or the template changed), from the tick that finds
        it so (`_night_gone`); none, when today picks none: nothing is current until today's first chapter. Which default
        ran at midnight is read from the row of the night at 00:00. When a row of tonight marked so will run after midnight
        (`night.keeps`), today's default runs on past midnight: no other is next at 00:00, and an end after midnight is
        followed by today's."""
        day, s, now, dflt = t.day, t.s, t.now, t.dflt
        mid = midnight(day, self.tz)
        yday = add_days(day, -1)
        owns = night is not None and night.owns
        keeps = night is not None and night.keeps
        # The default beneath such a night is its own day's, not the new date's that takes over when it is over.
        beneath = self._default_beneath(t, night)[0]
        out = Beneath(info={"id": beneath.ref, "name": beneath.name, "color": beneath.color} if beneath is not None else None)
        gone: datetime | None = None  # (the night's default ran and none of the night is to come any more: since when)
        if owns:
            self._night_went = None
        elif night is not None and current is None:
            gone = self._night_gone(day, now)
        # (whether the day could run a default at all, asked first to be done with one that could not: `dflt` is there for a day
        # that runs no template, and is no case of its own)
        if current is None and (owns or t.pick.own is not None or dflt is not None):
            take: tuple[Chapter, datetime, bool] | None = None  # (the default, when it took over, whether yesterday's carried)
            one_run = False  # the default that ran at midnight runs on
            dated: date | None = None  # (the night's own day, for the night's default)
            if ended is not None and ended.end is not None and (not was_carried or datetime.fromisoformat(ended.end) > mid):
                if owns and was_carried:
                    # A row of last night ended after midnight, and another of it is still to come: the night's own day's
                    # default fills the gap, from the end (a night whose day picks none: nothing, as on a day with none).
                    if beneath is not None:
                        take, dated = (beneath, datetime.fromisoformat(ended.end), True), yday
                elif dflt is not None:
                    take = (dflt, gone or datetime.fromisoformat(ended.end), False)
            else:
                ymid = night.covering if night is not None else ylast  # (last night's row at 00:00)
                yend = datetime.fromisoformat(ymid.end) if ymid is not None and ymid.end is not None else None
                ydflt = None
                if ymid is None or (yend is not None and yend < mid):
                    ydflt = t.ydflt  # it was running at midnight
                if owns:  # (it runs on, whatever today picks: the night is its day's, one run; none: nothing)
                    if ydflt is not None:
                        take, one_run, dated = (ydflt, yend if yend is not None else mid, True), True, yday
                elif gone is not None:
                    if dflt is not None:  # (the night is over: today's takes over from when that was found; none: nothing)
                        take = (dflt, gone, False)
                elif ydflt is not None and (dflt is None or dflt.id == ydflt.id):
                    # When it took over: at yesterday's last chapter's end; with none started yesterday that is not known,
                    # and a run first found today reads 00:00 today (one seen running before keeps its start, below).
                    took = yend if yend is not None else mid
                    if dflt is not None:
                        take, one_run = (dflt, took, False), True  # the same chapter: one run
                    elif chapters:
                        take, one_run = (ydflt, took, True), True  # today's picks none: yesterday's runs on until today's first
                elif dflt is not None:
                    take = (dflt, mid, False)
            if take is not None:
                running, took, out.carried = take
                if one_run:
                    took = self._run_began(running, took, day)
                out.running, out.src = running, dated or took.date()
                self._beneath_took = (running.id, out.src, took)
                if dated is not None:
                    self._night_default = dated
                    out.night_of = dated
                out.row = ResolvedChapter(
                    chapter_id=running.id,
                    ref=running.ref,
                    name=running.name,
                    kind="clock",
                    start=took.isoformat(),
                    nominal=took.isoformat(),
                    fade_minutes=running.fade_minutes,
                    color=running.color,
                    variants=[v.model_dump() for v in running.variants],
                    note=running.note,
                    day=dated.isoformat() if dated else None,  # (the night's default: its look is dated by the night's day)
                )
                # Another default that takes over at 00:00 (tomorrow's template picks it, and no chapter starts first) is next.
                upto = midnight(add_days(day, 1), self.tz)
                if not keeps and (nxt is None or datetime.fromisoformat(nxt.start or nxt.nominal) > upto):
                    ahead = self._default_ahead(add_days(day, 1), s)
                    if ahead is not None and ahead["id"] != running.id:
                        out.next = {**ahead, "at": upto.isoformat(), "kind": "clock", "beneath": True}
        elif current is not None and has_own_end(current):
            after = {"id": beneath.id, "name": beneath.name} if beneath is not None else None
            # An end that comes tomorrow, or a waiting one that cannot come before tomorrow: tomorrow's default follows it.
            ends = datetime.fromisoformat(current.end) if current.end is not None else self._end_earliest(t.moment, current, src)
            if ends >= midnight(add_days(day, 1), self.tz) and not keeps:
                after = self._default_ahead(add_days(day, 1), s)
            if after is not None and self._end_comes_first(t.moment, current, src, nxt):
                if current.end is not None:
                    out.next = {**after, "at": current.end, "kind": current.end_kind, "beneath": True}
                else:  # a waiting end: shown as a waiting start is, from its earliest, pending
                    out.next = {**after, "at": ends.isoformat(), "kind": current.end_kind, "beneath": True, "pending_condition": True}
        out.watch = {c.motion_entity for c in (dflt, out.running) if c is not None and c.motion_entity}
        if out.running is None and out.info is None and out.next is None and not out.watch:
            return None
        return out

    def _run_began(self, running: Chapter, took: datetime, day: date) -> datetime:
        """When the run of the default that ran at midnight (`_beneath_step`'s one run) began: it is one run, however many
        midnights it has crossed, and keeps the date it took over on, so nothing at midnight is a chapter change.

        As `_what_runs` itself last found it: when it found this default running then (`_chapter_on`), the start it found
        with it (`_beneath_took`), whatever has been applied since (a chapter's look by hand, or `applied` cleared by a template
        change that could not be applied): a look applied by hand never begins or ends a run, nor a night. After a restart
        (nothing in memory), from its `applied` record when that is this default's: 00:00 of the date it took over on.
        Otherwise `took`, as `_beneath_step` worked it out (only here: a default that did not run at midnight, after a day
        that ran nothing or while it could not be read, takes over again, a chapter change)."""
        kept = self._beneath_took
        if kept is not None and kept[0] == running.id and self._chapter_on == (kept[1], running.id) and kept[1] <= day:
            return kept[2]
        have = self.applied or {}
        if have.get("chapter_id") == running.id:
            with contextlib.suppress(TypeError, ValueError):
                first = date.fromisoformat(have.get("date"))  # type: ignore[arg-type]
                if first != took.date() and first <= day:
                    return midnight(first, self.tz)
        return took

    def _night_gone(self, day: date, now: datetime) -> datetime | None:
        """When the night (last night's, with a row marked after midnight) was found over while its own default ran: a row
        of it that was to come no longer is (switched off, or the template changed), with no end to say when. The moment
        `_what_runs` first finds it so, while the default it last found running is the night's own (`_night_default`); that
        moment again each time after. None: not so. In memory only: after a restart the default beneath is as for a night
        with no mark."""
        went = self._night_went
        if went is not None and went[0] == day:
            return went[1]
        on = self._chapter_on
        yday = add_days(day, -1)
        if self._night_default == yday and on is not None and on[0] == yday and _is_default(on[1]):
            self._night_went = (day, now)
            return now
        return None

    def _end_first(self, moment: Moment, current: ResolvedChapter, src: date, nxt: ResolvedChapter | None) -> dict | None:
        """When a manual hold begun now ends, for a running chapter with an end: {"until": whichever comes first, its fixed
        end or the next chapter's start}; {"until": None} ("until the chapter ends") for a waiting end that can come first.
        A next chapter armed and waiting for its condition counts from its hard start (`latest`), as the sky's quiet time
        does: it has started by then at the latest; unless the running chapter has a chapter hold of its own, which can
        keep it back past that, so its hard start bounds nothing and the end is named. A next start already past otherwise
        (a chapter kept waiting by a hold) is not known, so it is never named. `by` is a waiting end's hard latest, when it
        has one: once that has passed, the end has come. None when the end has passed (the chapter is not running)."""
        now = moment.now
        nxt_at: str | None = None
        if nxt is not None:
            armed = nxt.start is None and now >= datetime.fromisoformat(nxt.nominal)
            nxt_at = nxt.latest if armed and current.hold is None else nxt.start or nxt.nominal
        if nxt_at is not None and datetime.fromisoformat(nxt_at) <= now:
            nxt_at = None
        if current.end is not None:
            end = datetime.fromisoformat(current.end)
            if end <= now:
                return None
            return {"until": nxt_at if nxt_at is not None and datetime.fromisoformat(nxt_at) < end else current.end}
        if nxt_at is not None and not self._end_comes_first(moment, current, src, nxt):
            return {"until": nxt_at}
        return {"until": None, **({"by": current.end_latest} if current.end_latest else {})}

    def _end_comes_first(self, moment: Moment, current: ResolvedChapter, src: date, nxt: ResolvedChapter | None) -> bool:
        """Whether the running chapter's end can come before the next chapter starts. A fixed end: it is before the next
        start. A waiting end: its earliest moment (`_end_earliest`) is."""
        if nxt is None:
            return True
        next_at = datetime.fromisoformat(nxt.start or nxt.nominal)
        if current.end is not None:
            return datetime.fromisoformat(current.end) < next_at
        return self._end_earliest(moment, current, src) < next_at

    def _end_earliest(self, moment: Moment, current: ResolvedChapter, src: date) -> datetime:
        """The first moment the running chapter's waiting end can come: its `earliest`, as the schedule reads it (at or
        before the chapter's start, the next morning), else the chapter's start."""
        # (now, for a start still to come: a start by light asks about a row, `_arm_end(ask=True)`, as if it started now)
        first = min(datetime.fromisoformat(current.start), moment.now) if current.start else moment.now
        ch = next((c for c in self._chapters_for(src, moment.s, live=True) if c.id == current.chapter_id), None)
        if ch is not None and ch.end is not None and ch.end.earliest:
            earliest = at(self._end_base(src, current), ch.end.earliest, self.tz)
            if earliest <= datetime.fromisoformat(current.nominal):
                earliest += timedelta(days=1)
            first = max(first, earliest)
        return first

    @staticmethod
    def _end_base(src: date, r: ResolvedChapter) -> date:
        """The date a waiting end's `earliest` is read on, as the schedule reads it: the chapter's own day, or for a row
        marked after midnight the date its start falls on (the day after its own); at or before the start, the day after."""
        return datetime.fromisoformat(r.nominal).date() if r.tail else src

    def _day_pick(self, day: date, s: Settings) -> Pick:
        """What picks `day`'s default as the building runs it now (`_pick_from`), read from the store."""
        look = self._away_look()
        return self._pick_from(look, self.plan(day) if look is None else None, lambda: self._template_for(day, s))

    @staticmethod
    def _pick_from(look: Template | None, plan: DayPlan | None, template: Callable[[], Template | None]) -> Pick:
        """What picks a day's default: the Away template on away lights (`look`); the day itself, when it has chapters of its
        own; else the day's template, asked for only then."""
        if look is not None:
            return Pick(look)
        return Pick(plan if plan is not None and plan.detached else template())

    def _pick_of_no_template(self) -> Pick:
        """What picks the default of a day that runs no template: nothing does, so it has the storyline's alone."""
        return self._pick_from(None, None, lambda: None)

    @staticmethod
    def _picked(pick: Pick, s: Settings) -> str | None:
        """Which default a day has: the shared chapter's id, unread, that what picks it names, else the storyline's. The
        storyline's alone for a day that runs no template."""
        return (pick.own.default_chapter if pick.own is not None else None) or s.default_chapter or None

    def _picks_default(self, pick: Pick, s: Settings) -> bool:
        """Whether a day with this pick has a default, its own or the storyline's. Reads no chapter."""
        return self._picked(pick, s) is not None

    def _read_default(self, ref: str) -> ChapterDef | None:
        """The storyline's shared chapter `ref`, as a default reads it: None when it is gone or does not read. Says nothing."""
        raw = self.store.get(KIND_CHAPTER, ref)
        with contextlib.suppress(ValidationError, TypeError):
            return ChapterDef(**raw) if isinstance(raw, dict) else None
        return None

    def _default_ahead(self, day: date, s: Settings) -> dict | None:
        """{id (`default:<chapter id>`), name} of the default `day` picks, as the building runs it now, for a status that
        looks ahead to it. Read quietly: that it cannot be read is said when that day's own tick finds it."""
        info = self._beneath_of(self._day_pick(day, s), s)
        return {"id": f"{DEFAULT_PREFIX}{info['id']}", "name": info["name"]} if info is not None else None

    def _beneath_of(self, pick: Pick, s: Settings) -> dict | None:
        """{id, name, color} of the default of a day with this pick, read as the tick reads it, for the pages and tomorrow on the
        status: None when there is none, or its chapter is gone or does not read. Says nothing (the tick says, once, on the day
        it runs)."""
        ref = self._picked(pick, s)
        d = self._read_default(ref) if ref is not None else None
        return {"id": ref, "name": d.name, "color": d.color} if d is not None else None

    @staticmethod
    def _default_beneath(t: Today, night: Night | None) -> tuple[Chapter | None, date]:
        """The default that takes over if the running chapter ends now (None: nothing is beneath), and the day it is of: the
        night's own while a row of that night is still to come (`Night.owns`), else today."""
        if night is None or not night.owns:
            return t.dflt, t.day
        return t.ydflt, add_days(t.day, -1)

    @staticmethod
    def _fade_out_to(beneath: Chapter | None, s: Settings) -> timedelta:
        """How long a fade-out to the default beneath takes: that default's own fade. Zero with none, or with slow fades off."""
        return timedelta(minutes=beneath.fade_minutes if beneath is not None and s.lutron_fade else 0)

    def _default_for(self, pick: Pick, s: Settings) -> Chapter | None:
        """The default of a day with this pick, read from the storyline's shared chapters and made a chapter: id
        `default:<chapter id>`, an empty start, switched on, with its looks, fade, motion sensor and what a change by hand does,
        and no music. A pick whose chapter is gone or does not read is no default at all (never "every lamp off", nor the
        storyline's in place of a template's), and Activity says so once per start for whoever picked it."""
        ref = self._picked(pick, s)
        if ref is None:
            return None
        d = self._read_default(ref)
        if d is None:
            own = pick.own
            if own is None or not own.default_chapter:
                key, whose = "storyline", "The storyline's default chapter"
            elif isinstance(own, DayPlan):
                key, whose = f"plan:{own.date}", f"The default chapter of '{own.date}'"
            else:
                key, whose = f"template:{own.id}", f"The default chapter of '{own.name}'"
            if key not in self._default_warned:
                self._default_warned.add(key)
                self._log("warning", "chapter", f"{whose} cannot be read: running without one")
            return None
        return Chapter(
            id=f"{DEFAULT_PREFIX}{ref}",
            ref=ref,
            name=d.name,
            note=d.note,
            color=d.color,
            enabled=True,
            start=ChapterStart(),
            fade_minutes=d.fade_minutes,
            variants=d.variants,
            motion_entity=d.motion_entity,
            motion_hold_minutes=d.motion_hold_minutes,
            reevaluate=d.reevaluate,
            music=None,
            pace=d.pace,
            on_hand_change=d.on_hand_change,
            hold_minutes=d.hold_minutes,
            leave_on=d.leave_on,
        )

    def _start_cause(self, ch: Chapter, s: Settings) -> str:
        """What started a conditional chapter, for the day journal: the start sensor by name, or motion / asleep."""
        if ch.start.kind != "sensor":
            return ch.start.kind
        eid = ch.start.entity_id
        if eid and not eid.startswith("group:"):
            return str(self.ha.attr(eid, "friendly_name") or eid)
        return self._sensor_label(eid, s) or "sensor"

    def _prune_runtime(self, day: date) -> None:
        keep = {day.isoformat(), add_days(day, -1).isoformat()}
        self.triggered = {k: v for k, v in self.triggered.items() if k.split("|")[0] in keep}
        self.released = {k: v for k, v in self.released.items() if k.split("|")[0] in keep}
        self.ended = {k: v for k, v in self.ended.items() if k.split("|")[0] in keep}
        self.music_failed = {k: v for k, v in self.music_failed.items() if k.split("|")[0] in keep}

    # ------------------------------------------------------------------ sensor references
    def _sensor_state(self, ref: str | None, s: Settings | None = None) -> str | None:
        """State of a sensor reference: a Home Assistant entity or a Cadence sensor group (group:<id>)."""
        if not ref:
            return None
        if ref.startswith("group:"):
            s = s or self.settings()
            g = next((g for g in s.sensor_groups if g.id == ref[6:]), None)
            if not g or not g.entities:
                return None
            states = [self.ha.is_on(e) for e in g.entities]
            known = [x for x in states if x is not None]
            if not known:
                return None
            on = any(known) if g.mode == "any" else all(known)
            return "on" if on else "off"
        return self.ha.state(ref)

    def _seen(self, ref: str | None, s: Settings) -> Seen:
        """Whether a sensor reference sees someone, and since when not. While Home Assistant is not connected the states kept
        from before say nothing of now."""
        state = self._sensor_state(ref, s) if self.ha.connected.is_set() else None
        if state in (None, "unknown", "unavailable"):
            return Seen(None, None)
        if state == "on":
            return Seen(True, None)
        # A member that dropped out counts from when it did: it may have seen someone until then.
        return Seen(False, self._last_change(self._sensor_members(ref, s)))

    def _last_change(self, entities: Iterable[str]) -> datetime | None:
        """When one of these last changed state, dropping out and coming back included. None: not known of any."""
        changed: list[datetime] = []
        for e in entities:
            with contextlib.suppress(KeyError, TypeError, ValueError):  # (no time given, or one that cannot be read)
                changed.append(datetime.fromisoformat(self.ha.states[e]["last_changed"]))
        return max(changed, default=None)

    def _seen_by(self, ref: str | None, s: Settings) -> str:
        """Who a sensor reference sees, for people: the name of the first of its members that is on, else its own label."""
        for e in sorted(self._sensor_members(ref, s)):
            if self.ha.is_on(e):
                return str(self.ha.attr(e, "friendly_name") or e)
        return self._sensor_label(ref, s) or "sensor"

    def _sensor_label(self, ref: str | None, s: Settings | None = None) -> str | None:
        if not ref:
            return None
        if ref.startswith("group:"):
            s = s or self.settings()
            g = next((g for g in s.sensor_groups if g.id == ref[6:]), None)
            return f"{g.name} (group)" if g else ref
        return ref

    def _sensor_members(self, ref: str | None, s: Settings) -> set[str]:
        if not ref:
            return set()
        if ref.startswith("group:"):
            g = next((g for g in s.sensor_groups if g.id == ref[6:]), None)
            return set(g.entities) if g else set()
        return {ref}

    # ------------------------------------------------------------------ chapter holds
    def _hold_release(
        self, moment: Moment, src: date, r: ResolvedChapter, ch: Chapter, next_start: datetime | None, *, ask: bool = False
    ) -> tuple[bool, datetime | None, datetime | None]:
        """Evaluate a chapter's hold. `src` is the chapter's own day. Returns (active_now, release_time, hard_end).

        `ask`: only answer whether the hold would let the next chapter start now: the same rules, but nothing is remembered in
        `released`, saved, logged or sent (a start by light asks before it starts; the release is recorded when it does)."""
        if not ch.hold or not r.start:
            return False, None, None
        now = moment.now
        start = datetime.fromisoformat(r.start)
        # A chapter that started by light reads its hard end against its sun time (`nominal`), as its end is read: a template
        # means the same on a dark day as on a clear one. Every other row counts from its start, as always.
        base = datetime.fromisoformat(r.nominal) if r.by == "light" else start
        end = hold_end(src, base, ch.hold.latest, self.tz, tail=r.tail)  # (a row marked after midnight: from its start's date)
        key = self._ck(src, ch.id)
        rel = self.released.get(key)
        if rel:
            return False, datetime.fromisoformat(rel), end
        if next_start is None or now < next_start:
            # The following chapter isn't due yet — the hold has nothing to hold back.
            return False, None, end
        cut = datetime.fromisoformat(r.end) if r.end is not None else None
        if self._place is not None and cut is not None and cut <= now and (end is None or cut < end):
            # The chapter's own end ends its hold: what it kept waiting starts at the end (or when it was due, if later).
            # Not before Home Assistant has said where the building is (a first start): the clock reads UTC then, and an
            # end passed by it is not the building's. The hold's own sensor and hard end, below, are as they always were.
            release = max(cut, next_start)
            if ask:
                return False, release, end
            self.released[key] = release.isoformat()
            self._persist_runtime()
            self._log("info", "chapter", f"'{ch.name}' hold ended with the chapter")
            if self.active_hold and self.active_hold["chapter_id"] == ch.id:
                self._event("chapter_hold_released", name=ch.name, why="hard_end")
            return False, release, end
        st = self._sensor_state(ch.hold.entity_id, moment.s)
        cond = st is not None and st == ch.hold.while_state
        if cond and (end is None or now < end):
            return True, None, end
        # Released: either the sensor cleared or the hard end passed. Remember when.
        release = now if (end is None or now < end) else end
        release = max(release, next_start)
        if ask:
            return False, release, end
        self.released[key] = release.isoformat()
        self._persist_runtime()
        self._log(
            "info",
            "chapter",
            f"'{ch.name}' hold released" + ("" if cond else f" ({ch.hold.entity_id} {st})")
            if (end is None or now < end)
            else f"'{ch.name}' hold reached its hard end",
        )
        if self.active_hold and self.active_hold["chapter_id"] == ch.id:
            # Only a hold that was holding is released: one whose sensor was clear when the next chapter came due
            # never held anything back.
            self._event("chapter_hold_released", name=ch.name, why="sensor_cleared" if (end is None or now < end) else "hard_end")
        return False, release, end

    def _apply_holds(
        self,
        moment: Moment,
        src: date,
        chapters: list[ResolvedChapter],
        by_id: dict[str, Chapter],
        carried: tuple[ResolvedChapter, Chapter, date] | None,
        *,
        past_midnight: bool = False,
        bound: datetime | None = None,
    ) -> dict | None:
        """Defer chapters that are held back by an earlier chapter's hold. `src` is the rows' own day. Returns the active hold, if any.

        A chapter whose hold lets go only after `src` has ended stays waiting for good: the next day's chapters take over
        instead. Except for last night's rows when they hold a start marked after midnight (`past_midnight`): the night
        runs on past midnight, so a row kept waiting starts when the hold lets go, up to `bound` (today's first own start;
        None: none known); at or after it, today's chapters take over instead."""
        now = moment.now
        active: dict | None = None
        release: datetime | None = None
        holder_name = ""
        started = [r for r in chapters if r.enabled and r.start]

        def first_due(after: datetime) -> datetime | None:
            for r in chapters:
                if r.enabled and r.start and datetime.fromisoformat(r.start) > after:
                    return datetime.fromisoformat(r.start)
            return None

        # Yesterday's last chapter may still be holding into this morning.
        if carried:
            cr, cch, cday = carried
            if cch.hold and cr.start:
                nxt = min((datetime.fromisoformat(r.start) for r in started), default=None)
                act, rel, end = self._hold_release(moment, cday, cr, cch, nxt)
                if act:
                    active = {
                        "chapter": cch.name,
                        "chapter_id": cch.id,
                        "entity_id": cch.hold.entity_id,
                        "label": self._sensor_label(cch.hold.entity_id, moment.s),
                        "while_state": cch.hold.while_state,
                        "until": end.isoformat() if end else None,
                    }
                    holder_name = cch.name
                release = rel

        for r in chapters:
            if not r.enabled or not r.start:
                continue
            start = datetime.fromisoformat(r.start)
            if active and start <= now:
                r.start = None
                r.pending_condition = True
                r.held_by = holder_name
                continue
            if release and start < release:
                if (bound is not None and release >= bound) if past_midnight else release.date() != src:
                    # Released only after this day ended (or its night): the next day's chapters take over instead.
                    r.start = None
                    r.pending_condition = True
                    r.held_by = holder_name or "hold"
                    continue
                r.start = release.isoformat()
                start = release
            ch = by_id.get(r.chapter_id)
            if ch and ch.hold and start <= now:
                act, rel, end = self._hold_release(moment, src, r, ch, first_due(start))
                if act:
                    active = {
                        "chapter": ch.name,
                        "chapter_id": ch.id,
                        "entity_id": ch.hold.entity_id,
                        "label": self._sensor_label(ch.hold.entity_id, moment.s),
                        "while_state": ch.hold.while_state,
                        "until": end.isoformat() if end else None,
                    }
                    holder_name = ch.name
                    release = None
                else:
                    active = None
                    release = rel
        return active

    def _auto_state(
        self, day: date, s: Settings, plan: DayPlan | None, now: datetime, *, presence: bool = False, away: bool = False
    ) -> tuple[bool, str]:
        if self.auto_override != "none" and self.auto_override_date != day.isoformat():
            self.auto_override = "none"
            self._persist_runtime()
        return self._auto_decision(day, s, plan, now, presence=presence, away=away)

    def _auto_decision(
        self, day: date, s: Settings, plan: DayPlan | None, now: datetime, *, presence: bool = False, away: bool = False
    ) -> tuple[bool, str]:
        """What `_auto_state` decides, without clearing a stale override: safe to ask about any template."""
        if self.paused is not None:
            return False, f"Cadence is {self.paused.off}"
        if self.auto_override != "none" and self.auto_override_date == day.isoformat():
            return self.auto_override == "on", f"manual override: {self.auto_override} for today"
        mode, wins = auto_windows_for(day, s, plan)
        if mode == "on":
            return True, "day plan: auto on"
        if mode == "off":
            return False, "day plan: auto off"
        if (presence or away) and not (plan and plan.auto == "windows"):
            # their timeouts cover the whole day; the weekly schedule does not apply
            return True, "away mode" if away else "run only when occupied"
        sched = window_active(wins, now)
        ent = self.ha.is_on(s.auto_entity) if s.auto_entity else None
        if s.auto_source == "always":
            return True, "always on"
        if s.auto_source == "schedule":
            return sched, "schedule window" if sched else "outside schedule"
        if s.auto_source == "entity":
            return bool(ent), f"{s.auto_entity} is {'on' if ent else 'off'}"
        if sched:
            return True, "schedule window"
        if ent:
            return True, f"{s.auto_entity} is on"
        if not wins and not s.auto_entity:
            return False, "no schedule or entity configured"
        return False, "outside schedule" + (f", {s.auto_entity} off" if s.auto_entity else "")

    def template_outlook(self, s: Settings, now: datetime) -> dict[str, dict]:
        """For each template, whether Cadence would be driving under it right now and, if not, when the weekly
        schedule next turns auto on today. A template that runs only when occupied keeps auto on all day."""
        day = now.date()
        plan = self.plan(day)
        mode, wins = auto_windows_for(day, s, plan)
        overridden = self.paused is not None or self.auto_override != "none" and self.auto_override_date == day.isoformat()
        starts = sorted(w.start for w in wins if parse_hhmm(w.start) > now.time())
        out: dict[str, dict] = {}
        for tid, t in self.templates().items():
            occupied_only = self._presence_check(t, None, s)[0] is not None  # (no warning: today's tick gives it)
            on, _ = self._auto_decision(day, s, plan, now, presence=occupied_only, away=self._away_on)
            auto_at = None
            if not on and not overridden and mode == "windows" and s.auto_source in ("schedule", "either") and starts:
                auto_at = starts[0]
            out[tid] = {"occupied_only": occupied_only, "auto_now": on, "auto_at": auto_at}
        return out

    def _the_day(
        self, t: Today, chapters: list[ResolvedChapter], ych: list[ResolvedChapter]
    ) -> tuple[ResolvedChapter | None, ResolvedChapter | None, bool, CarryOver | None, ResolvedChapter | None, None]:
        """What runs of today's rows (`chapters`) and yesterday's (`ych`), on a day and after a day before that mark no start after
        midnight: the one rule for that, for the tick and for the ends step, which has the day worked out again when an end lets go
        of a chapter kept waiting. (With a mark in either, `_the_night` is asked instead, and answers the same and what it finds of
        the night.) Sets `self.active_hold`. Returns yesterday's last chapter, the current chapter, whether it is yesterday's, the
        carry-over (until today's first start, as the holds leave it; the ends step cuts it to its own end), the next chapter, and
        None: there is no `Night`."""
        day, s, now = t.day, t.s, t.now
        yday = add_days(day, -1)
        self._apply_holds(t.moment, yday, ych, {c.id: c for c in self._chapters_for(yday, s, live=True)}, None)
        ystarted = [r for r in ych if r.enabled and r.start]
        ylast = ystarted[-1] if ystarted else None
        ych_obj = next((c for c in self._chapters_for(yday, s, live=True) if ylast and c.id == ylast.chapter_id), None)
        by_id = {c.id: c for c in self._chapters_for(day, s, live=True)}
        self.active_hold = self._apply_holds(t.moment, day, chapters, by_id, (ylast, ych_obj, yday) if ylast and ych_obj else None)
        # A start by the sun may come sooner by light, from the rows as the holds left them (nothing below the step's first
        # test for a day with no such start)
        self._arm_light(t, day, chapters, self.sky_reading, carried=ylast)

        # Current chapter: latest started today, else carry over yesterday's last
        # (Into a day with no chapters only one with an end: else its default runs all day, or, with none, Cadence simply
        # leaves the building alone.)
        current = latest_before(chapters, now)
        carried = False
        carries = ylast is not None and runs_on_into(chapters, ylast, runs_default=t.dflt is not None)
        if current is None and carries:
            current = ylast
            carried = True
        carry_over = None
        if carries:
            first_today = min((datetime.fromisoformat(r.start) for r in chapters if r.enabled and r.start), default=None)
            if first_today is None or first_today > at(day, "00:00", self.tz):
                carry_over = CarryOver(
                    chapter_id=ylast.chapter_id, name=ylast.name, color=ylast.color, until=first_today.isoformat() if first_today else None
                )
        nxt = next_after(chapters, now)
        if nxt is None:
            nxt = next((r for r in self._resolve(add_days(day, 1), s, live=True)[2] if r.enabled), None)
        return ylast, current, carried, carry_over, nxt, None

    def _the_night(
        self, t: Today, chapters: list[ResolvedChapter], ych: list[ResolvedChapter]
    ) -> tuple[ResolvedChapter | None, ResolvedChapter | None, bool, CarryOver | None, ResolvedChapter | None, Night]:
        """The tick's carry-over for a night that runs past midnight. Entered only when yesterday's rows (`ych`) or today's
        (`chapters`) hold a start marked after midnight: a *tail*, a row of its own day that starts on the day after. A day
        and a day before that mark nothing never come here: `_the_day` is theirs.

        The two lists stay apart. Last night's rows, its tails included, run in order until today's first own chapter
        starts: the night's *bound*, the earliest start of today's rows that are not tails, once today's own waiting starts
        are armed (a first chapter still waiting for its condition bounds nothing until it starts). A tail at or after the
        bound never runs, so a tail and today's chapter both at 00:00 go to today. The bound is read before the holds: when
        the row that ran up to it holds today's first chapter back, that row runs on until the hold lets it start, and no
        later tail of the night runs meanwhile (the chapters after a holder wait); the carry-over then runs, as for any
        carried holder, until today's first own start as the holds leave it. A row of the night kept waiting by an earlier
        row's hold starts when the hold lets go, after midnight too, as long as that is before the bound, and the hold is
        the status's chapter hold while it holds. When today has no chapter of its own
        switched on (it runs no template, or one with only a default) nothing bounds the night: a tail with an end runs to
        its end, and one with none is not carried at all, so nothing runs for ever. Last night's own rows carry by the
        same rule as on any night (`runs_on_into`). Today's tails start tomorrow: they are never current today, nor armed, and
        are "next" only after today's own rows, and only when tomorrow's chapters let them run.

        Last night's tails that wait for a condition are armed after midnight, until the bound, under yesterday's key; the
        running row is `of_the_night`'s. A tail that has ended is still handed on as the carried row, as the tick hands on
        any carried chapter: the ends step ends it (nothing of it is sent, a hold begun before the end is released, a default
        follows it from its end: the night's own day's while a tail of it is still to come, else today's, see `Night`), and
        the row before it never comes back. Before Home Assistant has said where the building is (`self._place` is None:
        the clock reads UTC) no tail is armed, carried or named next: the night reads as a list with no mark.

        Sets `self.active_hold`. Returns what the tick's own lines work out: the night's row (the row carried now, or the
        last to run before the bound: the tick's `ylast`), the current chapter, whether it is carried, the carry-over (that
        row, until the night's next tail or today's first start, whichever comes first; the ends step cuts it to its own end,
        as on any night), the next chapter (the earlier of the night's next tail and today's next) and what the ends and the
        default need of the night (`Night`)."""
        day, s, now = t.day, t.s, t.now
        yday = add_days(day, -1)
        own = [r for r in chapters if not r.tail]
        runs_own = any(r.enabled for r in own)
        # Last night's rows that may run today at all: its own, and (once the building's clock is known) its tails, but on a
        # day with no chapter of its own only those with an end. The bound is `of_the_night`'s to judge.
        known = self._place is not None
        yrows = [r for r in ych if not r.tail or (known and (runs_own or has_own_end(r)))]
        bound = min((datetime.fromisoformat(r.start) for r in own if r.enabled and r.start), default=None)
        runs = bound is None or now < bound  # the night runs on
        upto = now if runs else bound  # (once the bound has passed: the night as it stood then)
        if runs:  # last night's waiting tails (none before the building's clock is known: `night` holds no tail then)
            self._arm_conditional(t.moment, yday, [r for r in yrows if r.tail], t.asleep)
        # Last night's holds, of the rows that may run (so no tail's before the place is known: its release is not judged,
        # remembered or logged by the UTC clock, and is still there for its real night). When the night holds a tail, a row
        # its hold keeps waiting starts when the hold lets go, however long after midnight, as long as that is before the
        # bound; and the hold is the status's while it holds.
        tails = has_tails(yrows)
        yby_id = {c.id: c for c in self._chapters_for(yday, s, live=True)}
        yhold = self._apply_holds(t.moment, yday, yrows, yby_id, None, past_midnight=tails, bound=bound)
        if runs:  # and those by light, as the night's holds left them
            self._arm_light(t, yday, yrows, self.sky_reading, bound=bound)
        ylast = of_the_night(yrows, upto, bound)
        if ylast is None:  # a tail that has ended (else nothing has started): handed on, for the ends step to end
            came = [r for r in yrows if r.tail and r.enabled and r.start and datetime.fromisoformat(r.start) <= upto]
            came = [r for r in came if bound is None or datetime.fromisoformat(r.start) < bound]
            ylast = came[-1] if came else None
        ych_obj = next((c for c in self._chapters_for(yday, s, live=True) if ylast and c.id == ylast.chapter_id), None)
        by_id = {c.id: c for c in self._chapters_for(day, s, live=True)}
        self.active_hold = self._apply_holds(t.moment, day, chapters, by_id, (ylast, ych_obj, yday) if ylast and ych_obj else None)
        if self.active_hold is None and tails:
            self.active_hold = yhold  # (the row it holds back is last night's; the holder is the night's running row)
        # Today's own start by light, as the holds left today's rows and last night's (the bound as it stood without it)
        self._arm_light(t, day, chapters, self.sky_reading, carried=ylast, night=yrows, bound=bound)

        # Current chapter: the latest of today's own started, else last night's row. (Today's tails start tomorrow.)
        current = latest_before(chapters, now)
        carried = False
        carries = ylast is not None and runs_on_into(chapters, ylast, runs_default=t.dflt is not None)
        if current is None and carries:
            current, carried = ylast, True
        carry_over = None
        # The carry-over runs until today's first own start as the holds left it, as the tick reads a carried holder: while
        # the night's row holds that chapter back, it runs on (its `until` is then the next own start the holds leave).
        first = min((datetime.fromisoformat(r.start) for r in own if r.enabled and r.start), default=None)
        if carries and ylast is not None and (first is None or first > midnight(day, self.tz)):
            ahead = next_of_the_night(yrows, upto, bound)
            stops = [first, datetime.fromisoformat(ahead.start or ahead.nominal) if ahead is not None else None]
            until = min((x for x in stops if x is not None), default=None)
            # A row marked after midnight began after 00:00: the cards in buildings cannot be told when, `since` is for those that can
            late = ylast.tail and ylast.start is not None and datetime.fromisoformat(ylast.start) > midnight(day, self.tz)
            carry_over = CarryOver(
                chapter_id=ylast.chapter_id,
                name=ylast.name,
                color=ylast.color,
                until=until.isoformat() if until else None,
                since=ylast.start if late else None,
            )

        # Next: today's next (tonight's tails after today's own rows, and only when tomorrow lets them run), or tomorrow's
        # first; but last night's next tail while the night runs, when it comes first (one armed and waiting: at once).
        nxt = next_after(chapters, now)
        tch: list[ResolvedChapter] | None = None
        if nxt is not None and nxt.tail:
            tch = self._resolve(add_days(day, 1), s, live=True)[2]
            later = [r for r in chapters if r.tail and r.enabled and datetime.fromisoformat(r.start or r.nominal) > now]
            nxt = next((r for r in later if lets_run(r, tch)), None)
        if nxt is None:
            if tch is None:
                tch = self._resolve(add_days(day, 1), s, live=True)[2]
            nxt = next((r for r in tch if r.enabled), None)
        coming: ResolvedChapter | None = None  # the night's next row, while the night runs
        if runs:
            armed = (r for r in yrows if r.tail and r.enabled and r.pending_condition and datetime.fromisoformat(r.nominal) <= now)
            ahead = coming = next(armed, None) or next_of_the_night(yrows, now, bound)
            if ahead is not None and (
                nxt is None or datetime.fromisoformat(ahead.start or ahead.nominal) < datetime.fromisoformat(nxt.start or nxt.nominal)
            ):
                nxt = ahead

        # For the ends and the default. Last night is its own day's while a tail of it is still to come before the bound (one
        # that starts later, or one armed that waits for its condition): a gap before it is under that day's default. Once
        # none is, the night is over and today's default takes over, as after any end. On a day with no chapter of its own
        # the tails it lets run are those with an end (`yrows` holds only those), and nothing bounds them. Tonight is
        # today's past midnight when a tail of it can run: tomorrow lets it (rules 5 and 6, `lets_run`).
        def first_own(rows: list[ResolvedChapter]) -> datetime | None:
            starts = (datetime.fromisoformat(r.start) for r in rows if r.enabled and not r.tail and r.start)
            return min((x for x in starts if x <= now), default=None)

        found = Night(covering=latest_before(yrows, midnight(day, self.tz)), first=first_own(chapters), yfirst=first_own(yrows))
        stops = [first, datetime.fromisoformat(coming.start or coming.nominal) if coming is not None else None]
        found.until = min((x for x in stops if x is not None), default=None)
        found.owns = runs and _tail_to_come(yrows, now, bound)
        if any(r.tail and r.enabled for r in chapters):
            if tch is None:
                tch = self._resolve(add_days(day, 1), s, live=True)[2]
            found.keeps = any(r.tail and r.enabled and lets_run(r, tch) for r in chapters)
        return ylast, current, carried, carry_over, nxt, found

    def _what_runs(self, moment: Moment, tmpl: Template | None, plan: DayPlan | None, chapters: list[ResolvedChapter]) -> Found:
        """What runs at this moment: the one answer there is to that, for the tick and for a look applied by hand. Sets `_running`
        and, with it, how long a hold begun now lasts; returns what else it found, for the rest of the tick. `tmpl`, `plan` and
        `chapters` are today's (`_resolve`, `live`).

        It is not only a question: a start or an end that has come is remembered, said in Activity, and lets go of what it lets
        go of (a chapter's hold, a manual hold), as it does on any tick. A tick can come at any moment, so this can be asked at any
        moment, under the lock; the next tick finds the same and does not say it twice. It sends nothing. What the tick settles
        before it is taken as it stands: which template the day runs, Away, and the light as last read."""
        day, s = moment.day, moment.s
        asleep = self.ha.is_on(s.asleep_entity) if s.asleep_entity else None

        # Conditional chapters may start right now (before `Today` is made: reading today's default can say that it cannot be read,
        # and that line comes after these)
        self._arm_conditional(moment, day, chapters, asleep)

        # Yesterday's last chapter (it may still be running, or holding this morning back)
        yday = add_days(day, -1)
        ytmpl, yplan, ych = self._resolve(yday, s, live=True)
        # What picks today's default and yesterday's (as `_day_pick` has it, from what is read already), and today's, read: worked
        # out here once, with what else is known of today, and handed to whatever asks.
        away = self._away_look() is not None
        pick = self._pick_from(tmpl if away else None, plan, lambda: tmpl)
        ypick = self._pick_from(ytmpl if away else None, yplan, lambda: ytmpl)
        t = Today(moment, asleep, pick, self._default_for(pick, s), ypick, self._default_for)
        # A start marked after midnight, last night's or tonight's: the night has a step of its own. Never for a day and a day before
        # that mark nothing.
        that_day = self._the_night if has_tails(ych) or has_tails(chapters) else self._the_day
        ylast, current, carried, carry_over, nxt, night = that_day(t, chapters, ych)
        beneath: Beneath | None = None  # the default, as the step below finds it (never entered: none)
        if has_ends(chapters) or (ylast is not None and has_ends([ylast])) or t.dflt is not None or self._picks_default(ypick, s):
            chapters, current, carried, carry_over, nxt, beneath, night = self._chapter_ends(
                t, chapters, current, carried, ylast, carry_over, nxt, night=night
            )
        if carried and carry_over is not None and ytmpl is not None:
            carry_over = carry_over.model_copy(update={"template": ytmpl.name, "template_id": ytmpl.id})
        self._beneath_watch = beneath.watch if beneath is not None else set()

        # The day the current chapter is of: yesterday's for one carried over; for the default, the day its run took over.
        src_day = yday if carried else day
        chapter_obj: Chapter | None = None
        if beneath is not None and beneath.running is not None and beneath.src is not None:
            chapter_obj, src_day = beneath.running, beneath.src
        elif current:
            chapter_obj = next((c for c in self._chapters_for(src_day, s, live=True) if c.id == current.chapter_id), None)
        last_on = self._chapter_on
        self._running = None
        if current is not None and chapter_obj is not None:
            self._running = Running(chapter_obj, current, src_day, carried=carried, of_the_night=night is not None and carried)
        if self._chapter_on != last_on:
            self._chapter_restores = 0  # a chapter run begins: its restores count from 0
        # How long a hold begun from now on lasts, while the running chapter can end (None: until the next chapter). Set
        # with what runs, before anything can begin a hold, so that one begun as an end passes never reads the last chapter's.
        self._hold_end = None
        if current is not None and has_own_end(current):
            self._hold_end = self._end_first(moment, current, src_day, nxt)
        return Found(
            today=t,
            chapters=chapters,
            carry_over=carry_over,
            nxt=nxt,
            beneath=beneath,
            night=night,
            ytmpl=ytmpl,
            yplan=yplan,
        )

    async def tick(self) -> None:
        moment, mono = Moment(self.settings(), self.now()), self.monotonic()
        day, s, now = moment.day, moment.s, moment.now
        self.sky.cfg = s.sky
        was_connected = self.ha.connected.is_set()  # for `_watch_the_look_on`, and to judge an outage
        swap, self._swap = self._swap, None
        self._quiet_act = None
        self._journal_failed_now = False
        await self._refresh_calendar(moment)
        # A named condition switched by hand for today judges the day first, whatever the time (rule 15).
        comes = self._switch_step(moment, swap["when"] if swap else None)
        taken = False  # a rule takes the day on this tick, where none had
        if comes is None:
            taken = self._scan_rules(moment)
            if taken:
                self.exec.cancel_all_fades()
            else:
                comes = self._judge_again(moment, swap["when"] if swap else None)
        if comes and swap is None:
            # Today's decision was replaced: the new template comes in as a template changed by hand does (`swap_template`),
            # from its next chapter today, or at once when it has none still to start today; a person's own change on this
            # tick keeps what they asked for.
            swap = self._rules_change(self._template_for(day, s), comes)
        # Today's own chapters, now that the rules have had their say: what the building runs, unless it is on away lights (below).
        # From them it is judged whether Cadence is switched off, before anything asks.
        tmpl, plan, chapters = self._resolve(day, s)
        self._judge_paused(moment, chapters)
        # Away mode: step the period first. It decides which template the building runs on right now.
        move = await self._away_step(moment)
        on_away = self._away_look() is not None
        if move:
            if swap:
                swap["outcome"] = "away"
            swap = {"when": "now", "music": "auto", "changed": True, "away": True, **move}
        elif swap and on_away:
            swap["outcome"] = "away"  # the choice is saved; the away lights stay until someone is there
            swap = None
        if on_away:
            tmpl, plan, chapters = self._resolve(day, s, live=True)
        self._enrich_music(chapters, {c.id: c for c in self._chapters_for(day, s, live=True)}, day, s)
        self._compare_fixed(moment, plan)  # (what the day runs is settled: what the calendar would now give is only said)

        # Senses
        if self.ha.connected.is_set():
            lux, lux_age = self._lux(s)
            el = self._elevation()
            self.sky_reading = self.sky.update(
                now, lux, lux_age, el, self._rising(now), configured=bool(s.sky.lux_entity), min_stay=self._chapter_stay
            )
            if self.sky.dump() != self._sky_saved:  # a new level (the first pick too), armed bands, the sensor offline or back, the sun's mode
                self._persist_runtime()
            self._sky_sensor(self.sky_reading, now)
        else:
            # Home Assistant is not answering (at start-up, the first tick runs before it does): no states, or stale
            # ones, are not the light sensor going offline. The level holds as it is until there is a reading, and the
            # readings from before start afresh after it.
            self.sky_reading = self.sky.held("waiting for Home Assistant")
        found = self._what_runs(moment, tmpl, plan, chapters)
        t, chapters, nxt, beneath = found.today, found.chapters, found.nxt, found.beneath
        run = self._running
        current, chapter_obj = (run.row, run.chapter) if run is not None else (None, None)
        src_day, carried = (run.day, run.carried) if run is not None else (day, False)

        # The day whose occupancy settings count now ("run only when occupied", and whether the day is occupied): today, but for a
        # chapter carried from yesterday that has an end of its own, which keeps its own day's until it ends. One with none takes the
        # new day's at 00:00 because that is what 0.29.0 did, and a building with no such end is promised no change; stage 4 rebuilds
        # this.
        occupancy_day, occupancy_tmpl, occupancy_plan = day, tmpl, plan
        if carried and has_own_end(current):
            occupancy_day, occupancy_tmpl, occupancy_plan = add_days(day, -1), found.ytmpl, found.yplan
        occupied, occupied_reason = (False, "none") if on_away else self._occupancy(occupancy_day, s, occupancy_plan)

        # Whether the running chapter's look was on as this tick began: asked before run only when occupied is stepped, or ended by
        # the very template change that asks.
        look_was_on = chapter_obj is not None and self._look_is_on(src_day, chapter_obj.id)

        # Run only when occupied: step the building's state before anything is chosen or applied.
        # Set aside during an away period: Away decides what an empty building looks like, and when.
        pcfg = None if self.away else self._presence_config(occupancy_tmpl, occupancy_plan, s)
        self._presence_members = self._sensor_members(pcfg.sensor, s) | self._sensor_members(pcfg.keep_awake, s) if pcfg else set()
        auto_active, auto_reason = self._auto_state(day, s, plan, now, presence=pcfg is not None, away=self._away_on)
        self._presence_off = pcfg.off_scene_id if pcfg and auto_active else None  # its press is never put back
        if taken and swap is None and not on_away and current and not carried:
            # A first decision needs no template change: its chapter comes on because it is another than the one on. One the
            # tick could not tell from that comes in at once, by the change a replaced decision with nothing left to start makes.
            if self._passes_for_the_one_on(t, tmpl, current, lit_when_empty=pcfg is None):
                swap = self._rules_change(tmpl, "now")
        try:
            if self._journal_live:
                self._journal_detect(t, run, tmpl, auto_active, auto_reason)
        except Exception as exc:  # noqa: BLE001 — the journal is a record; it must never stop the lights
            self._journal_broke(exc)
        finally:
            self._started_by = {}
        # The swap as away left it: a change "from the next chapter" has its template chosen, not yet running.
        self._note_run(t, run, tmpl, plan, auto_active, waits=bool(swap and swap.get("when") == "next_chapter"))
        pickup: str | None = None
        started = self.presence is None  # run only when occupied starts on this tick, if it runs
        if pcfg and auto_active:
            if self.ha.connected.is_set():
                pickup = await self._presence_step(pcfg, s, now)
        elif self.presence:
            half_way = self.presence.state == "fading_off"
            half_faded = self.presence.snapshot if half_way else {}
            half_lamps = self.presence.lamp_snapshot if half_way else {}
            off = "Cadence is off" if self.paused is not None else "auto mode is off"
            await self._presence_end(off if pcfg else "away mode is on" if self.away else "the day no longer runs only when occupied")
            if (half_faded or half_lamps) and self.paused is None and swap and (carried or swap["when"] == "next_chapter"):
                # "Nothing changes until the next chapter" must not leave the lights stopped part-way down, nor the lamps.
                self._restore_lamps(half_lamps, set())  # returns at once: the lamps leave with the Lutron lights
                await self._restore(half_faded, set())
        presence = self.presence if pcfg and auto_active else None
        # Whether this tick's template change is about the chapter running. A change of today's template is not about one still
        # running from yesterday; a change Away makes is, whatever the hour: the building is moving to another template altogether.
        about_it = bool(swap and (not carried or swap.get("away")))
        swap_applies = bool(about_it and swap["when"] == "now" and current and auto_active and self.ha.connected.is_set())

        # What the looks take for motion: the building in use, or a visit, in the two modes; else whether someone is seen on the
        # chapter's own sensor, which nobody asks in the modes (`seen` is None then, as when the sensor cannot tell).
        seen: bool | None = None
        if presence:
            motion, motion_entity = presence.state == "in_use", self._sensor_label(pcfg.sensor, s)
        elif self.away:
            motion, motion_entity = self.away.state == "visit", self._sensor_label(s.away.sensor, s)
        else:
            seen, motion_entity = self._motion(s, chapter_obj)
            motion = seen
        ctx = {**self._sky_ctx(self.sky.state), "motion": motion, "asleep": t.asleep, "occupied": occupied}
        src_iso = src_day.isoformat()
        # The sky is held back: during a deliberate fade, or near the chapter's end, the running chapter's look keeps
        # the light level it was chosen with. Only the level: motion, asleep and occupied still change the look at once.
        # A look that is not on yet is not held: a new chapter, a template change, someone walking into an empty
        # building get the look for the sky as it is now, and so do a fade-out and a look that comes back from one.
        held: str | None = None
        live_ctx = ctx
        applied = self.applied or {}
        its_record = chapter_obj is not None and self._is_record_of(src_day, chapter_obj.id)
        can_apply = bool(auto_active and current and chapter_obj and self.ha.connected.is_set())
        in_use = presence is None or presence.state == "in_use"
        fading = self._fading_out()
        # What this tick sends for the running chapter's end "when the building is quiet" (`_arm_end`): the fade-out to the default
        # beneath ("close"), or the look back ("reopen", with who was seen). Nothing beside another look that goes out (a
        # template change, someone who just walked in), nor for a chapter that waits for the next one, whose look was never sent,
        # unless it is fading out.
        quiet_act: str | None = None
        seen_by: str | None = None
        if can_apply and in_use and swap is None and not pickup and not (its_record and applied.get("deferred") and not fading):
            quiet_act, seen_by = self._quiet_act or (None, None)
            if fading and quiet_act is None and not self.hold.active and (chapter_obj.end is None or chapter_obj.end.kind != "quiet"):
                quiet_act = "reopen"  # a fade-out belongs to a quiet end: this chapter's was taken away or changed meanwhile
        # When the running chapter stops being current, if that is known and may come before the next start: its fixed end,
        # or another default taking over at midnight. None for a chapter with no end (the next start alone counts).
        ends_at = current.end if current is not None and current.end is not None else None
        if beneath is not None and beneath.running is not None and beneath.next is not None:
            ends_at = beneath.next["at"]
        if (
            chapter_obj
            and chapter_obj.reevaluate
            and not swap_applies
            and not pickup
            and quiet_act is None
            and "sky" in applied  # (a look applied before light levels were remembered: not held)
            and isinstance(applied["sky"], str)
            and self.sky.cfg.index(applied["sky"]) is not None  # (a level since taken out of Settings: not held)
            and its_record
            and self._look_sent()
        ):
            held = self._sky_quiet(now, chapter_obj, nxt, s, ends_at)
            if held:
                ctx = {**ctx, **self._sky_ctx(applied["sky"])}
        forced = current.forced_variant if current else None
        variant = self.choose_variant(chapter_obj, forced, ctx, src_day, s) if chapter_obj else None  # judged for its own day
        if held and chapter_obj:
            # Now says "holding" only when it changes something people would see: the live level would choose another
            # look, and the building's lights are on (run only when occupied keeps them off while it is empty).
            live = self.choose_variant(chapter_obj, forced, live_ctx, src_day, s)
            if (live.key if live else None) == (variant.key if variant else None) or (presence is not None and presence.state != "in_use"):
                held = None

        # A template change into a day that runs only when occupied lets the sensors decide. It comes up only when the
        # building is in use: not into an empty building (whoever walks in gets it at once), not over a fade-off (it
        # carries on), and not over lights found on with nobody on the sensors (they get the usual quiet time, under a
        # hold, as when run only when occupied starts on a lit building). Why it waits is the swap's outcome.
        swap_waits: str | None = None
        if presence and swap_applies:
            if presence.state in ("empty", "fading_off"):
                swap_waits = presence.state
            elif self._presence_hold_pending:
                swap_waits = "quiet"
        if swap and self.presence and self.presence.awaits_arrival:
            self.presence.awaits_arrival = False  # a later switch settles what an earlier one left waiting
            self._persist_runtime()
        # (a night with a start marked after midnight: the row marked so that comes next, if one does)
        self._night_at_change(current, src_iso, found.night, day)
        if presence and run is not None and (presence.state != "in_use" or self._presence_hold_pending):
            # Nothing is sent to an empty building, and lights someone set by hand are theirs: the chapter
            # counts as current without being applied, so it is neither applied late nor releases their hold.
            if swap_waits and swap and swap["changed"]:
                # The new template's chapter, even with the old one's id (Duplicate keeps them): its look is the one
                # counted as current, and its music is left for whoever comes in, unless the switch keeps what plays.
                music = {**self._music_on(), "key": f"{src_iso}|{current.chapter_id}" if swap["music"] == "keep" else None}
                self._note_current(run, variant, now, ctx["sky"], music=music)
            else:
                self._note_current(run, variant, now, ctx["sky"])
        if self._presence_hold_pending:
            reason, self._presence_hold_pending = self._presence_hold_pending, None
            if presence:
                self._begin_hold(reason, by_hand=reason != LIGHTS_FOUND_ON)

        judging = bool(self._hand_pending and self._hand_pending.get("mode") == "put_back")  # a change to put back, or hold
        vkey = variant.key if variant else None
        # A template change that does not apply now never rewrites or forgets the record of a chapter it is not about and whose look
        # is on (`_look_is_on`, as the tick began): that chapter goes on as it was. A chapter of yesterday's is one, and so is a
        # default beneath that is still the day's default after the change.
        keeps_record = bool(swap and look_was_on and (not about_it or (t.dflt is not None and chapter_obj.id == t.dflt.id)))
        if swap and not can_apply:
            off = "off" if self.paused is not None else "auto_off" if not auto_active else None
            swap["outcome"] = off or ("disconnected" if not self.ha.connected.is_set() else "nothing")
            if swap["changed"] and swap["outcome"] != "nothing" and not keeps_record:
                # Not applied now. Forget what was applied, so the new template's look comes up as soon as
                # Cadence can act again, even when its chapter has the same id as the old one.
                self.applied = None
                self._persist_runtime()
        elif swap and not swap_applies:
            # From the next chapter, or the new template has not started yet today: the chapter counts as current without being
            # applied, and stays that way through variant changes until a chapter starts. Nothing is sent, so a fade-out of it that
            # is under way goes on, and the record still says so.
            if not keeps_record:
                self.applied = {
                    "date": src_iso,
                    "chapter_id": current.chapter_id,
                    "variant_key": vkey,
                    "at": now.isoformat(),
                    "scenes": [],
                    "music": self._music_on(),
                    "deferred": True,
                    **({"closing": applied["closing"]} if fading else {}),
                }
                self._persist_runtime()
            swap["outcome"] = "not_started" if carried else "next_chapter"
            if carried and next_after(chapters, now) is None and (has_own_end(current) or self._picks_default(self._pick_of_no_template(), s)):
                # Nothing of today's is still to start: what is on from yesterday runs on, to its own end when it has one, and only
                # then what is beneath today, if anything. (A storyline with neither an end nor a default is told what it was.)
                swap.update(outcome="runs_on", runs_on={"name": current.name, "ends": has_own_end(current)})
            if swap["outcome"] == "next_chapter":
                # Where the new template takes over: its own next chapter today (the answer names it).
                upcoming = next_after(chapters, now)
                if upcoming is not None and upcoming.tail:
                    # A row marked after midnight starts tomorrow, and runs only if tomorrow lets it: the new template does not
                    # take over at it otherwise, and the answer says "from the next chapter".
                    after = self._resolve(add_days(day, 1), s, live=True)[2]
                    later = (r for r in chapters if r.tail and r.enabled and datetime.fromisoformat(r.start or r.nominal) > now)
                    upcoming = next((r for r in later if lets_run(r, after)), None)
                if upcoming:
                    start = datetime.fromisoformat(upcoming.start).strftime("%H:%M") if upcoming.start else None
                    swap["next"] = {"name": upcoming.name, "start": start}

        # Chapter boundary => release a hold
        chapter_changed = current is not None and not self._is_record_of(src_day, current.chapter_id)
        # (Not on a first start, before Home Assistant has ever said where the building is: the clock is UTC then,
        # and the chapter it names is not the building's.)
        hold_over = chapter_changed and self._place is not None
        # A timed hold (a chapter that holds for a set time) also ends when its minutes are up. The lights then fade back
        # to the chapter's look, below, by the same path and on the same conditions as any look. While Home Assistant is
        # not connected (the first tick after a start runs before it is) the hold waits, so the fade back is not lost.
        timed_out = bool(
            self.hold.timed and self.hold.until and now >= datetime.fromisoformat(self.hold.until) and self.ha.connected.is_set()
        )
        fade_back: str | None = None
        resumed = False  # the fade back is a person's Resume: the look at once (below)
        if self.hold.active and (hold_over or timed_out):
            if hold_over:
                self.release_hold("released at chapter change", "chapter")
            else:
                since, until = self.hold.since, self.hold.until
                self.release_hold("timeout elapsed", "timeout")
                lasted = (datetime.fromisoformat(until) - datetime.fromisoformat(since)).total_seconds() / 60 if since and until else 0
                fade_back = f"Hold over after {round(lasted, 1):g} minutes: fading back to "
        at_once = False  # a chapter that comes on goes at once
        if self._resumed and self.ha.connected.is_set():
            # A person's Resume since the last tick (`resume_hold`), or Cadence is on again (`switch_on`): the look goes back by the
            # fade back's path, below, on the same conditions (a hold begun again since is one of them), but at once, as a look
            # applied by hand is. When the chapter changed meanwhile its own look comes up, as at any chapter change, and at once
            # only for a person who switched Cadence on. Taken once; while Home Assistant is not connected it waits, as a timed
            # hold's end does.
            at_once, self._resumed = self._resumed == "chapter", None
            if not chapter_changed:
                fade_back, resumed = "Resumed: back to ", True
        # After an outage the look goes out again by the fade back's path, below, on the same conditions, once its keypads are
        # there. What sends a look of its own on this tick, or is to, ends that: a hold's end, a Resume, a template change, or a
        # chapter that changed meanwhile, whose own look comes up as at any chapter change. So does a fade-out: the default's
        # look goes out when it is over, as after a restart.
        look = self._look_to_go_back_to(run, variant) if run is not None else None
        ended = chapter_changed or swap is not None or fade_back is not None or fading
        here = was_connected and self.ha.connected.is_set()
        after_outage = self._after_outage(s, now, look, mono=mono, here=here, ended=ended, judging=judging)
        fade_back = after_outage or fade_back

        fades_to, default_day = self._default_beneath(t, found.night) if quiet_act == "close" else (None, day)

        if can_apply and swap and swap_applies and swap_waits:
            # Nothing is sent and a manual hold stays: "empty", "fading_off" or "quiet".
            swap["outcome"] = swap_waits
            if presence and swap_waits == "quiet" and swap["changed"] and started:
                # Lights found on as the switch started run only when occupied: the hold just begun is the switch's,
                # and the first person seen gets the new look (`_presence_step`).
                presence.awaits_arrival = True
                self._persist_runtime()
                swap["arrival"] = True
            elif swap_waits == "quiet" and not started:
                swap["by_hand"] = True  # someone switched or touched a light: the hold is theirs, and is left alone
        elif can_apply and swap and swap_applies:
            # (Someone who walked in on this tick gets the new template's look here, with the fade that was asked for.)
            if self.hold.active:
                if swap.get("away"):
                    self.release_hold("released by away mode", "away")
                else:
                    self.release_hold("released by template change", "template")
            # music auto: when the new chapter's music is what already plays, it is left playing
            wanted = chapter_obj.music.actions(self._music_choice(chapter_obj, src_day, s, live=True)) if chapter_obj.music else []
            same_music = self._music_signature(wanted) == self._music_on().get("sig")
            keep_music = swap["music"] == "keep" or (swap["music"] == "auto" and same_music)
            swap.update(outcome="applied", chapter=current.chapter_id, variant=vkey)
            await self.apply(
                t,
                run,
                variant,
                entering_chapter=True,
                ctx=ctx,
                fade_seconds_override=swap["fade_seconds"],
                music="keep" if keep_music else "run",
                prefix=swap.get("prefix") or "Template change → ",
                transition=swap.get("transition", True),
            )
        elif can_apply and pickup:
            if self.hold.active:
                self.release_hold("released: the building is in use again", "in_use")
            self._event("lights_on", cause=pickup)
            await self.apply(
                t,
                run,
                variant,
                entering_chapter=True,
                ctx=ctx,
                quick=True,
                prefix=f"In use ({pickup}) → ",
            )
        elif fades_to is not None:
            # The building has been quiet for the end's minutes: the lights fade to the default beneath, over its own fade. The
            # chapter is still the one on until that is over, and the record says so (`closing`).
            if self.hold.active:
                self.release_hold("released: the building is quiet", "quiet")
            quiet = quiet_for(chapter_obj.end) / timedelta(minutes=1)
            fade = self._fade_out_to(fades_to, s)
            was_on = vkey if chapter_changed else self.applied.get("variant_key")  # (the chapter's look, which the record keeps)
            await self.apply(
                t,
                replace(run, chapter=fades_to, day=default_day),  # (the default's look, under the row of the chapter that fades out)
                self.choose_variant(fades_to, None, ctx, default_day, s),
                entering_chapter=True,
                ctx=ctx,
                music="keep",
                prefix=f"'{current.name}' has been quiet for {quiet:g} min: fading to ",
                closing={"chapter_id": current.chapter_id, "variant_key": was_on, "until": (now + fade).isoformat()},
            )
            self._event("fading_off", quiet=_minutes(quiet), fade=_minutes(fade / timedelta(minutes=1)))
        elif quiet_act == "reopen" and (seen_by or not self.hold.active):
            # Someone seen ends a manual hold, as someone who walks in does. When nobody was, and it is the chapter's end that is
            # gone, the look waits for the hold, also for one that began on this very tick.
            if self.hold.active:
                self.release_hold("released: the building is in use again", "in_use")
            why = f"Someone is here ({seen_by})" if seen_by else f"'{current.name}' no longer ends when the building is quiet"
            await self.apply(
                t,
                run,
                look,
                entering_chapter=True,
                ctx=ctx,
                music="keep",
                quick=True,
                prefix=f"{why}: back to ",
            )
            if seen_by:
                self._event("lights_on", cause=seen_by)
        elif can_apply and in_use and not self.hold.active and not fading:
            # (While the chapter fades out none of its looks is sent but the one brought back above: not a new look of it, nor
            # the one a hold's end or a Resume puts back, for a keypad pressed in the moment the fade-out was being sent.)
            want = {"date": src_iso, "chapter_id": current.chapter_id, "variant_key": vkey}
            have = {k: (self.applied or {}).get(k) for k in want}
            waiting = bool((self.applied or {}).get("deferred")) and not chapter_changed  # a swap "from the next chapter"
            if fade_back and not waiting:
                # The hold's minutes are up, a person resumed, or Cadence is back after an outage: the chapter's look again, its
                # music left as it is; at the chapter's own fade, but at once for a person's Resume (`quick`: only the fade and
                # what follows from it, the slow fade's `transition`, change; it is not a look applied by hand), and after an
                # outage over what is left of the look's own fade when it would still be under way.
                # A look only noted was never on (an empty building, a template change that waited): there is nothing to go
                # back to.
                if not (self.applied or {}).get("noted"):
                    # (a chapter with no look of its own fades the lamps of the default beneath: None is that look)
                    same = (look.key if look else None) == have["variant_key"]
                    left = self._look_fade_left(now) if after_outage and same else None
                    returning = self.away is not None and self.away.state == "returning"
                    await self.apply(
                        t,
                        run,
                        look,
                        entering_chapter=True,
                        ctx=ctx,
                        music="keep",
                        quick=resumed,
                        prefix=fade_back,
                        fade_left=left,
                        transition=not (left and returning),  # (the fade back to the away lights has its own state)
                    )
            elif have != want and not waiting and self._resend is None and not (judging and not chapter_changed):
                # (While a change on a chapter that puts its lights back is judged, no new look of the chapter is sent,
                # as none would be under the hold a chapter that holds begins at once. While the look to send again after an
                # outage waits, neither: the look that goes out then is the one wanted then.)
                if chapter_changed or chapter_obj.reevaluate or self.applied is None:
                    # A change of look inside the running chapter goes at once, as for whoever walks in, when someone is seen now,
                    # nobody was at the last tick, and the look would be another with nobody seen. Any other change, and a chapter
                    # that comes on, takes the chapter's fade. It compares with the last tick, not with when the look was chosen:
                    # people come and go without the look changing. The last tick must have found nobody. One that could not tell
                    # (none yet after a start, Home Assistant away, a sensor not answering, a mode that had its own idea of motion)
                    # does not say that anyone has just come: someone found by the first tick that can tell gets the look at the
                    # chapter's pace, and once a tick has found nobody, whoever comes next gets it at once.
                    just_seen = False
                    if seen is True and self._last_sighting is False and not chapter_changed:
                        unseen = self.choose_variant(chapter_obj, forced, {**ctx, "motion": False}, src_day, s)
                        just_seen = (unseen.key if unseen else None) != vkey
                    await self.apply(t, run, variant, entering_chapter=chapter_changed, ctx=ctx, quick=just_seen or at_once)
        self._last_sighting = seen  # (not before: whoever came on a tick that broke while sending has still just come on the next)
        if here and self._resend is None:
            # The outage is dealt with: its look went out, or something stopped it on the tick it was due, for good. (With the
            # first judging still kept, the host's clock may yet be put right.)
            self._left_too, self._cut = None, self._cut and self._first_judging is not None
        if self._look_unwatched:
            look_on = (src_day, current.chapter_id, vkey, chapter_obj.reevaluate) if current and chapter_obj else None
            self._watch_the_look_on(was_connected, look_on)
        # Cadence is running the look: a lamp that comes back is sent its level.
        self.lamps.running = can_apply and not self.hold.active and not judging and in_use
        try:
            self.lamps.ensure_stepping()  # a fade resumed at start-up, before the event loop ran, steps from the first tick
            self.lamps.catch_up()
            self.lamps.say_kept_back()
        except Exception:  # noqa: BLE001 — the lamps must never stop the tick
            log.warning("the lamp fade could not be carried on", exc_info=True)

        if current and chapter_obj and not carried:
            # The running chapter's row shows the music that was started for it: a condition on a sensor may no
            # longer hold, and the music does not change while the chapter runs. While the chapter's music has not
            # run (auto mode off, an empty building, a template change that kept what was playing), the row keeps
            # the music Cadence would run now.
            on = self._music_on()
            if on.get("ran") and on.get("key") == f"{src_iso}|{current.chapter_id}" and chapter_obj.music:
                ran = next((c for c in chapter_obj.music.choices if c.id == on.get("choice")), None)
                if ran or on.get("choice") is None:
                    current.music = self._music_rows(chapter_obj, ran)
                    current.music_name = self._choice_name(ran)
        self._mark_failed_music(day, chapters)

        self.last_status = self._build_status(
            t,
            run,
            variant,
            tmpl=tmpl,
            chapters=chapters,
            nxt=nxt,
            motion=motion,
            motion_entity=motion_entity,
            occupied=occupied,
            auto_active=auto_active,
            auto_reason=auto_reason,
        )
        if beneath is not None:
            self._beneath_status(beneath)
        fading = self._fading_out()  # (as this tick leaves it)
        self.last_status.closing = self.applied["closing"] if fading else None
        self.last_status.occupied_reason = occupied_reason  # type: ignore[assignment]
        self.last_status.sky["held"] = held
        # The running chapter's own minimum stay, for the tracker's next reading (the tracker runs before the tick
        # knows which chapter is current, so a new chapter's stay counts from the tick after it came on).
        self._chapter_stay = chapter_obj.pace.stay_minutes if chapter_obj and chapter_obj.pace else None
        self.last_status.carried = carried
        self.last_status.carry_over = found.carry_over
        self.last_status.chapter_hold = self.active_hold
        self.last_status.presence = self._presence_status(pcfg, s, now) if presence else None
        self.last_status.away = self._away_status(s, now, day)
        if self.transition and now >= datetime.fromisoformat(self.transition["until"]):
            self.transition = None
            self._persist_runtime()
        self.last_status.transition = self.transition
        # The day starts with an event, and so does every start-up (once Home Assistant has connected). Before
        # then the journal is left as it was stored, and the status shows it as it is.
        try:
            if self._journal_live:
                self.journal.settle(now, self._band(auto_active, current), force=self._first_tick or not self.journal.events)
                self._first_tick = False
                self._save_journal()
        except Exception as exc:  # noqa: BLE001 — the journal is a record; it must never stop the lights
            self._journal_broke(exc)
        try:
            self.last_status.events = self.journal.published()
            self.last_status.events_dropped = self.journal.dropped
        except Exception as exc:  # noqa: BLE001
            self._journal_broke(exc)
        if not self._journal_failed_now:
            self._journal_failed = None  # working again: a new failure is logged
        try:
            self.last_status.tomorrow = self._tomorrow(day, s)
            self._tomorrow_failed = None
        except Exception as exc:  # noqa: BLE001 — a preview of tomorrow must never break a tick
            if self._tomorrow_failed != str(exc):
                self._tomorrow_failed = str(exc)
                log.warning("could not work out tomorrow's chapters", exc_info=True)
        self._days_step(day, s, now)
        self.emit({"type": "status", "status": self.last_status.model_dump()})
        self._publish(day, s, plan)
        if was_connected and self.ha.connected.is_set() and self._place is not None:
            self._note_alive(s)
        if not self.ha.connected.is_set() or self._resend is not None:
            self._note_up(s)
        if self._place is not None:  # (else the date may not be the building's yet)
            self._tidy_last_read(day)
            self._keep_judged_on(s)

    async def first_status(self) -> EngineStatus | None:
        """The latest status. When nothing has looked at the building yet (a start, or a storyline just added) it is worked out
        now, under the lock: one tick at a time, the site's own passes included."""
        if self.last_status is None:
            async with self._lock:
                if self.last_status is None:  # (unless a tick ran while this waited)
                    await self.tick()
        return self.last_status

    # ------------------------------------------------------------------ after an outage
    @staticmethod
    def _read_alive(raw: Any, key: str = "at") -> datetime | None:
        """The stored time Cadence was last there (`up`: when it last ran, cut off). One that cannot be read is none: nothing is
        judged against it."""
        try:
            return datetime.fromisoformat(raw[key]).astimezone(UTC)
        except (KeyError, TypeError, ValueError):
            return None

    def _note_alive(self, s: Settings) -> None:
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
        self._alive = self.now().astimezone(UTC)
        saved = self._alive_saved
        if self._resend is None and (saved is None or not timedelta(0) <= self._alive - saved < ALIVE_EVERY):  # (a clock set back: written at once)
            self._write_alive()

    @staticmethod
    def _sees_to_left_alone(s: Settings) -> bool:
        """Whether the storyline has the lights left alone set right too after a power cut."""
        return s.resend_after_minutes is not None and s.resend_left_alone

    def _note_up(self, s: Settings) -> None:
        """A tick is over and Cadence runs, while the time it was last there stands still: Home Assistant is away, or a look waits
        to be sent after an outage. For a storyline that sets the lights left alone right after a power cut that is kept beside
        that time, at most once a minute (the next connected tick's time replaces both), so that a restart meanwhile counts its
        own stop alone; and whether a power cut is still to be dealt with (`cut`), which the restart then does."""
        if not self._sees_to_left_alone(s) or self._alive is None or self._alive_saved is None:
            return
        now = self.now().astimezone(UTC)
        if self._up is not None and timedelta(0) <= now - self._up < ALIVE_EVERY:
            return
        at = self._alive_saved if self._resend is not None else self._alive
        self.store.put(KIND_RUNTIME, "alive", {"at": at.isoformat(), "up": now.isoformat(), **({"cut": True} if self._cut else {})})
        self._up, self._alive_saved = now, at

    def _write_alive(self) -> None:
        if self._alive is not None and self._alive != self._alive_saved:
            self.store.put(KIND_RUNTIME, "alive", {"at": self._alive.isoformat()})
            self._alive_saved, self._up = self._alive, None

    def _keep_alive_time_at_stop(self) -> None:
        """The last write, when the add-on stops: the last connected tick's time, not the time now, so that an outage no tick has
        judged yet, or whose look still waits, is judged at the next start."""
        if self._resend is None and self.settings().resend_after_minutes is not None:
            self._write_alive()

    @staticmethod
    def _away_for(s: Settings, alive: datetime | None, now: datetime) -> timedelta | None:
        """How long Cadence was away, when that is longer than the setting says: from `alive`, the end of the last tick
        connected to Home Assistant, to `now`, whether it was stopped or cut off. None when it was not, when the setting is off
        or no time was kept to judge by (it was switched on since), or when the clock has gone backwards."""
        if s.resend_after_minutes is None or alive is None:
            return None
        away = now - alive
        return away if away > timedelta(minutes=s.resend_after_minutes) else None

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

    def _after_outage(
        self, s: Settings, now: datetime, look: Variant | None, *, mono: float, here: bool, ended: bool, judging: bool
    ) -> str | None:
        """The tick's step for sending the running chapter's look again after an outage: "Back after 42 minutes: " on the tick
        that is to send it, else None. The first tick connected to Home Assistant from its beginning (`here`) after a start or a
        lost connection judges for how long Cadence was away, once. The look then waits while Home Assistant does not know the
        state of one of its keypad LEDs (it answers before it has loaded the keypads, after a power cut above all), or while a
        change on a chapter that puts its lights back is judged (`judging`), but not longer than `RESEND_WAIT` after the
        connection. What sends a look, or has one to send, meanwhile ends it: `ended`, a hold begun (`_begin_hold`), any look that
        goes out (`apply`). The fade back's own limits are the tick's, asked when it is due: what stops it then stops it for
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
        if self._cut and self._resend is not None:
            self._left_too = self._resend.away
        if ended or (self.applied or {}).get("noted") or s.resend_after_minutes is None:
            self._resend = self._first_judging = None
        if self._resend is None or not here:
            return None
        waits = judging or self._keypads_unknown(look)
        if waits and timedelta(0) <= now - self._resend.since < RESEND_WAIT:
            return None
        away, self._resend = self._resend.away, None
        self._first_judging = None  # asked once
        return self._back_after(away)

    @staticmethod
    def _back_after(away: timedelta) -> str:
        minutes = int(away / timedelta(minutes=1) + 0.5)
        if minutes >= 120:
            return f"Back after {int(minutes / 60 + 0.5)} hours: "
        return f"Back after {minutes} minute{'' if minutes == 1 else 's'}: "

    def _long_stop(self, s: Settings, up: datetime | None, now: datetime, mono: float) -> bool:
        """Whether Cadence itself was stopped for longer than the minutes: from when it last ran (`up`) to its start, which is
        `now` less the time it had run by then (`mono`, the monotonic clock at `now`). However long Home Assistant was away
        before the stop, or takes to answer after the start, is not part of it."""
        return self._sees_to_left_alone(s) and self._away_for(s, up, now - timedelta(seconds=mono - self._began)) is not None

    def _look_at_stop(self, s: Settings, up: datetime | None, now: datetime, mono: float) -> None:
        """Take note of a long stop before this start (`_long_stop`): a power cut, as far as Cadence can tell. Every mark of the
        lights left alone from before it is then nobody's, and the look that comes up sets them right."""
        if self._long_stop(s, up, now, mono):
            self._cut = True
            self.lamps.power_was_cut()

    def _may_be_set_right(self) -> bool:
        """Whether a look that sets the lights left alone right may still come up after this start, so that nothing is said yet of
        those found away from it: a power cut is still to be dealt with. Or the machine had been up for minutes only when
        Cadence started (the monotonic clock counts from its boot): its clock may be behind, a stop then reads as a short one,
        and that is known when the clock is put right, or after `CLOCK_WITHIN`."""
        s = self.settings()
        if not self._sees_to_left_alone(s):
            return False
        starting = self._found_alive is not None
        if self._cut or (starting and self._long_stop(s, self._found_up, self.now().astimezone(UTC), self.monotonic())):
            return True
        return self._began < CLOCK_WITHIN.total_seconds() and (starting or self._first_judging is not None)

    def _left_alone_too(self, s: Settings) -> timedelta | None:
        """Asked as a look goes out: how long the outage was, when that look sets the lights left alone right too, else None.
        A look that goes out before any tick has judged the outage (one the tick that connected part-way brings up, or one
        applied by hand) has it judged here: no tick will."""
        if not self._sees_to_left_alone(s) or not self.ha.connected.is_set():
            return None
        if self._left_too is None and self._found_alive is not None:
            now = self.now().astimezone(UTC)
            self._look_at_stop(s, self._found_up, now, self.monotonic())
            return self._away_for(s, self._found_alive, now) if self._cut else None
        return self._left_too

    def _set_left_right(self, away: timedelta) -> None:
        """The look that comes up after a power cut, just before its lamps are sent: the marks of the lights left alone that are
        nobody's since the cut are forgotten, so the look takes them. Said once, by a storyline that leaves any alone. In a dry
        run nothing is sent, so nothing changes: what would be is said."""
        dry = self.is_dry_run()
        if any(g.leave_alone and g.entities for g in self.lamp_groups()):
            did = "would be set right too (dry run)" if dry else "are set right too"
            self._log("info", "chapter", f"{self._back_after(away)}the lights left alone {did}")
        if not dry:
            self.lamps.set_right()

    def _judged_away(self, away: timedelta | None, since: datetime) -> None:
        """An outage was judged: `away` long, or none. The look waits from the connection at `since`; one that waits already
        keeps the longer time away."""
        if self._resend is not None:
            away = max(self._resend.away, away or self._resend.away)
        self._resend = Resend(away, since) if away is not None else None

    def _keypads_unknown(self, look: Variant | None) -> bool:
        """Whether Home Assistant does not know the state of an LED of one of the look's keypad scenes."""
        scenes = self.scenes()
        links = [ln for sid in (look.scene_ids if look else ()) if sid in scenes for ln in scenes[sid].ha_scenes]
        return any(self.ha.is_on(ln.led_entity) is None for ln in links if ln.led_entity)

    def _look_to_go_back_to(self, run: Running, variant: Variant | None) -> Variant | None:
        """The look a fade back sends: the one the tick picks now (`variant`), but on a chapter that does not change look while
        it runs the look it had."""
        if not run.chapter.reevaluate and self._is_record_of(run.day, run.chapter.id):
            return next((v for v in run.chapter.variants if v.key == self.applied.get("variant_key")), variant)
        return variant

    def _look_fade_left(self, now: datetime) -> float | None:
        """Seconds left of the fade of the look that is on, had nothing come between; None when it would be over. Known across
        a lost connection and a restart, which both clear `transition`: from the `applied` record (`fade_ends`, kept while the
        look is sent again after an outage), or, for a look from before the setting was on, from its lamps' saved fade."""
        raw = (self.applied or {}).get("fade_ends")
        try:
            left = (datetime.fromisoformat(raw) - now).total_seconds() if raw else None
        except (TypeError, ValueError):
            left = None
        if left is None and self.lamps.fade is not None:
            left = self.lamps.fade.ends - self.lamps.clock()
        return left if left is not None and left > 0 else None

    def _tomorrow(self, day: date, s: Settings) -> dict | None:
        """The day after `day` for the status entity: its template and enabled chapters as the planner
        predicts them now. Inside an away period, with Away set up, they are the Away template's: what an
        empty building runs. None for a day with no template and no chapters of its own, also when the storyline's default
        runs all day: the cards read null as "no template"."""
        nxt = add_days(day, 1)
        cfg, away_tmpl, _ = self._away_setup(s)
        away = away_tmpl if cfg and self._away_period(nxt) else None
        tmpl, plan, chapters = self._resolve(nxt, s, away=away)
        if tmpl is None and not chapters:
            return None
        dec = {"kind": "away"} if away else self._decide(nxt, s, plan)
        beneath = self._beneath_of(self._pick_from(away, plan, lambda: tmpl), s)
        return {
            "date": nxt.isoformat(),
            "template": tmpl.name if tmpl else None,
            "template_id": tmpl.id if tmpl else None,
            "template_kind": dec["kind"],
            "pending": bool(dec.get("pending")),  # a rule may still change the template
            "away": away is not None,
            "chapters": [
                {
                    "id": r.chapter_id,
                    "name": r.name,
                    "color": r.color,
                    "kind": r.kind,
                    "nominal": r.nominal,
                    "latest": r.latest,
                    "fade": _minutes(r.fade_minutes),
                    # Only for a chapter with an end, as on today's rows.
                    **({"end": r.end, "end_pending": r.end_pending} if has_own_end(r) else {}),
                    # Only for a start by light: `nominal` is its sun time, the latest it starts; the window opens at `light_from`.
                    **({"light_from": r.light_from} if r.light_from else {}),
                }
                for r in chapters
                if r.enabled and not r.tail  # (a row marked after midnight is the day after's, as on today's timeline)
            ],
            # Only when the day has a default that can be read: {id, name, color}.
            **({"beneath": beneath} if beneath is not None else {}),
        }

    def _coming_days(self, day: date, s: Settings) -> list[dict]:
        """The DAYS_AHEAD days after `day` for sensor.cadence_days, in date order: the template each runs as the planner
        predicts it now, how that was decided (`_decide`'s kind), whether a rule judged only on the day may still take
        it, and whether it is inside an away period Away will run on. Inside one the day still names its own template,
        what someone walking in gets (unlike `_tomorrow`, which names the Away template). A day on which named conditions
        hold also names them (`holds`)."""
        templates = self.templates()
        periods = self.away_periods() if self._away_setup(s)[0] else []  # only days Away will really run on
        out = []
        for n in range(1, DAYS_AHEAD + 1):
            d = add_days(day, n)
            iso = d.isoformat()
            dec = self._decide(d, s, self.plan(d))
            t = templates.get(dec["template_id"]) if dec["template_id"] else None
            entry = {
                "date": iso,
                "template": t.name if t else None,
                "template_id": t.id if t else None,
                "kind": dec["kind"],
                "pending": bool(dec.get("pending")),
                "away": any(p.start <= iso <= p.end for p in periods),
            }
            # Only when some named condition holds on the day (switched on counts; one that cannot be told does not): their
            # names, in the site's order. A site with none posts what it always did. Nothing is judged on a tick before
            # Home Assistant has said where the building is (its first answer works the days out again).
            named = self._judge_named(d, s, self._day_read(d, s), live=False) if self._place is not None else []
            holds = [n.name for n, ok, _, _ in named if ok is True]
            if holds:
                entry["holds"] = holds
            out.append(entry)
        return out

    def days_stale(self) -> None:
        """A plan, a template or the settings were saved: work out sensor.cadence_days again on the next tick, not up to
        a minute later. Call it beside every such save, the web routes' included."""
        self._days_made = None

    def _every_days_stale(self) -> None:
        """Something of the whole site's was saved: `days_stale` for every storyline."""
        for eng in (self, *self.others()):
            eng.days_stale()

    def _days_step(self, day: date, s: Settings, now: datetime) -> None:
        """Work out the coming days again when the date has changed, a plan was saved or DAYS_EVERY has passed; else
        keep the last list, so the tick is not slowed. A failure is logged once and leaves the last good list posted."""
        made = self._days_made
        if made and made[0] == day and timedelta(0) <= now - made[1] < DAYS_EVERY:
            return
        self._days_made = (day, now)
        try:
            days = self._coming_days(day, s)
            self._days_entities = build_days(days, storyline=self.storyline, storyline_name=self.storyline_name())
            self._days_failed = None
        except Exception as exc:  # noqa: BLE001 — the coming days must never break a tick
            if self._days_failed != str(exc):
                self._days_failed = str(exc)
                log.warning("could not work out the coming days", exc_info=True)

    def _publish(self, day: date, s: Settings, plan: DayPlan | None) -> None:
        if not self.last_status or not self.ha.connected.is_set():
            return
        mode, wins = auto_windows_for(day, s, plan)
        try:
            outlook = self.template_outlook(s, self.now())
            self._outlook_failed = None
        except Exception as exc:  # noqa: BLE001 — what a switch would do is extra: the status entity is still posted
            outlook = {}
            if self._outlook_failed != str(exc):
                self._outlook_failed = str(exc)
                log.warning("could not work out the template outlook", exc_info=True)
        entities: dict[str, tuple[str, dict]] = {}
        try:
            name = self.storyline_name()
            entities = build_entities(
                self.last_status,
                version=__version__,
                auto_mode=mode,
                auto_windows=wins,
                auto_source=s.auto_source,
                auto_entity=s.auto_entity,
                show=self.show_request,
                templates=sorted(
                    (
                        {
                            "id": t.id,
                            "name": t.name,
                            "color": t.color,
                            "description": t.description,
                            "default": t.id == s.default_template_id,
                            **outlook.get(t.id, {}),
                        }
                        for t in self.templates().values()
                    ),
                    key=lambda t: t["name"].lower(),
                ),
                day_detached=bool(plan and plan.chapters is not None),
                last_command=self.last_command,
                storyline=self.storyline,
                storyline_name=name,
            )
            entities.update(self._days_entities or {})
            entities.update(self._sky_entity(s, name))
        except Exception:  # noqa: BLE001 — publishing must never break a tick
            log.exception("could not build Home Assistant entities")
        if entities:  # (those built before one that failed too)
            self.publisher.update(entities)

    def _sky_entity(self, s: Settings, name: str) -> dict[str, tuple[str, dict]]:
        """sensor.cadence_sky: dark or light, as a look's condition reads it (`_sky_ctx`), whatever level a quiet rule holds a look
        at. The readings it shows are taken when the answer changes (dark or light, the level, or whether it is the light sensor
        that is followed, also while a short dropout is waited out, or the sun), so a reading that only moves posts nothing. In
        memory only: after a restart they are the first tick's."""
        r, light = self.sky_reading, self._sky_ctx(self.sky.state)["light"]
        state = "unknown" if light is None else "light" if light else "dark"
        source = "sun" if self.sky.sun_leads or not s.sky.lux_entity else "sensor"
        answer = (state, self.sky.state, source)
        if self._sky_said is None or self._sky_said[0] != answer:
            readings = {"lux": r.lux if r else None, "elevation": r.elevation if r else None}
            self._sky_said = answer, {**readings, "since": self.now().isoformat(timespec="seconds")}
        return build_sky(
            state,
            level=r.name if r else None,
            level_key=self.sky.state,
            source=source,
            **self._sky_said[1],
            storyline=self.storyline,
            storyline_name=name,
        )

    # ------------------------------------------------------------------ commands from Home Assistant
    def _on_command(self, event: dict) -> None:
        """`cadence_command` events: fired by the Lovelace card (through script.cadence_command for
        non-admin accounts) or by any automation. Run off the websocket reader: handlers take the
        engine lock, and a tick holding it may be waiting on a reply that same reader delivers.
        Each engine takes the commands for its own storyline; the primary engine also answers one naming a storyline
        that does not exist, so whoever sent it hears why nothing happened."""
        data = event.get("data") or {}
        named = _named_storyline(data)
        if (
            self.primary
            and self.running is not None
            and named in storyline_ids(self.store.base)
            and named not in self.running
        ):
            message = f"Storyline '{named}' is not running"  # listed, but the site has no engine for it
            who = (event.get("context") or {}).get("user_id")
            self._log("warning", "command", message, {"data": data, "user_id": who})
            cmd = str(data.get("command") or "").strip().lower()
            now = self.now().isoformat()
            self.last_command = {"command": cmd, "ok": False, "message": message, "at": now, "user_id": who}
            self.wake()
            return
        if named != self.storyline and not (self.primary and named not in storyline_ids(self.store.base)):
            return  # another storyline's engine takes it
        task = asyncio.create_task(self.handle_command(data, event.get("context") or {}))
        self._command_tasks.add(task)
        task.add_done_callback(self._command_tasks.discard)

    async def handle_command(self, data: dict, context: dict | None = None) -> bool:
        cmd = str(data.get("command") or "").strip().lower()
        who = (context or {}).get("user_id")
        # Called directly, the caller has already chosen this engine: no storyline named means this one. (The event from
        # Home Assistant is routed by `_on_command`, where none named means main.)
        named = str(data.get("storyline") or "").strip() or self.storyline
        try:
            if named != self.storyline:  # never acted on here: only the storyline's own engine acts on it
                ok = False
                known = named in storyline_ids(self.store.base)
                message = f"Storyline '{named}' has an engine of its own" if known else f"Unknown storyline '{named}'"
                self._log("warning", "command", message, {"command": cmd, "data": data, "user_id": who})
            else:
                ok, message = await self._run_command(cmd, data, who)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — whoever asked still gets an answer
            log.exception("command %r failed", cmd)
            self._log("error", "command", f"Command {cmd!r} failed: {exc}", {"command": cmd, "data": data, "user_id": who})
            ok, message = False, f"Cadence hit an error: {exc}"
        # The event returns nothing to whoever fired it: the outcome is published for a card to show.
        self.last_command = {"command": cmd, "ok": ok, "message": message, "at": self.now().isoformat(), "user_id": who}
        self.wake()
        return ok

    async def _run_command(self, cmd: str, data: dict, who: str | None) -> tuple[bool, str]:
        detail = {"command": cmd, "data": data, "user_id": who}
        if cmd == "auto":
            mode = str(data.get("mode") or "").strip().lower()
            mode = {"schedule": "none", "default": "none", "": "none"}.get(mode, mode)
            if mode not in ("on", "off", "none"):
                self._log("warning", "command", f"Ignored auto command with mode {data.get('mode')!r}", detail)
                return False, f"Unknown auto mode {data.get('mode')!r}"
            self.set_auto_override(mode)
            return True, {"on": "Auto mode on for today", "off": "Auto mode off for today", "none": "Auto mode back on its schedule"}[mode]
        if cmd == "switch":
            return await self.use_switch(data.get("mode"), who)
        if cmd in ("resume", "release"):
            self.resume_hold("released from Home Assistant")
            return True, "Hold released"
        if cmd == "apply":
            ok = await self.manual_apply(data.get("chapter_id") or None, data.get("variant_key") or data.get("variant") or None)
            if not ok:
                self._log("warning", "command", "Apply from Home Assistant: nothing to apply", detail)
            return ok, "Applied" if ok else "Nothing to apply"
        if cmd == "template":
            return await self.swap_template(data, who)
        if cmd == "away":
            return await self._away_command(data, who)
        if cmd == "condition":
            return self._condition_command(data, who)
        if cmd == "recompute":
            self.wake()
            return True, "Recomputed"
        if cmd == "show":
            screens = str(data.get("screens") or "all").lower()
            self.show_request = {
                "at": self.now().isoformat(),
                "tab": data.get("tab") or None,
                "screens": screens if screens in ("all", "tablets", "phones") else "all",
            }
            self.wake()
            return True, "Card shown"
        self._log("warning", "command", f"Unknown Cadence command {cmd!r}", detail)
        return False, f"Unknown command {cmd!r}"

    async def apply(
        self,
        t: Today,
        run: Running,
        variant: Variant | None,
        *,
        entering_chapter: bool,
        ctx: dict,
        manual: bool = False,
        quick: bool = False,
        prefix: str | None = None,
        fade_seconds_override: float | None = None,
        fade_left: float | None = None,
        music: str = "once",
        transition: bool = True,
        closing: dict | None = None,
    ) -> None:
        """Apply a chapter's variant, and start the chapter's music if it is due. `run` is that chapter with its row and its day:
        the one running, or one of today's started by hand.

        `music` says when the chapter's music runs: "once" (the default) runs it unless this chapter's music is
        the music already on, so it starts when the chapter comes on and a change of look, someone walking back
        in or a look picked by hand leaves it alone; "run" starts it whatever is on; "keep" leaves what plays.
        `transition` False keeps a slow fade out of the status's `transition` (the fade back to the away
        lights, which has its own state); it changes nothing in what is sent. `fade_left`: this is the look that is on,
        sent again while its fade would still be under way (after an outage): over these seconds, so that it ends when it
        would have, with the lamps going on from where their fade has them.
        `closing` ({chapter_id, variant_key, until}): this look is what follows a chapter that is fading out, whose row
        `run` has. The record written is still that chapter's, with its look and its music, and says since and until when
        it fades out: that mark is all there is to know of a fade-out, so a restart keeps it, and any other look that goes
        out ends it."""
        chapter, resolved = run.chapter, run.row
        scenes = self.scenes()
        chosen = [scenes[sid] for sid in (variant.scene_ids if variant else []) if sid in scenes]
        label = f"'{chapter.name}'" + (f" · {variant.label}" if variant else "")
        self._log(
            "info",
            "chapter",
            (prefix or ("Manual apply " if manual else "Entering " if entering_chapter else "Variant change → ")) + label,
            {
                "chapter_id": chapter.id,
                "variant": variant.key if variant else None,
                "scenes": [c.name for c in chosen],
                "ctx": ctx,
                "dry_run": self.is_dry_run(),
            },
        )
        if manual:
            self._event("applied", name=chapter.name, variant=variant.label if variant else None)
        elif not entering_chapter:
            # The chapter is the one already applied (else it would be an entry): its applied variant is the one left.
            was = (self.applied or {}).get("variant_key")
            left = next((v.label for v in chapter.variants if v.key == was), None)
            self._event("variant", **{"from": left, "to": variant.label if variant else None})  # `from` is a keyword
        s = t.s
        # A look applied by hand should be there at once; the schedule's own changes take the chapter's fade.
        # So should the look for someone who has just walked into an empty building or just been seen, and the look a
        # person's Resume puts back (quick).
        fade_seconds = chapter.fade_minutes * 60 if s.lutron_fade and not manual and not quick else 0.0
        if fade_seconds_override is not None:  # a template swap says how fast it wants the change
            fade_seconds = fade_seconds_override if s.lutron_fade else 0.0
        if fade_left is not None:
            fade_seconds = fade_left if s.lutron_fade else 0.0
        fade_ends = self.now().astimezone(UTC) + timedelta(seconds=fade_seconds)
        # Keypad LEDs move for as long as the lights do: the chapter's fade, or a longer one asked for here.
        grace = max(s.override_grace_seconds, int(max(chapter.fade_minutes * 60, fade_seconds)) + 60)
        # They are expected before anything is sent: while the sends below are waited for, those of the look that is leaving may
        # already go off, and those of this one come on.
        self._expect_leds({ln.led_entity for sc in chosen for ln in sc.ha_scenes if ln.led_entity}, time.time() + grace)
        await self.exec.stop_lutron_fades()
        applied_on = resolved.start[:10] if resolved.start else self.now().date().isoformat()
        default = _is_default(chapter.id)
        if (resolved.tail or default or run.of_the_night) and resolved.day:
            # A row marked after midnight starts on the day after its own, and is of its own day: its look, its music and
            # the lamps' night are dated by that day, as the tick reads the row it carries (`src_iso`); so is the default
            # beneath such a night after midnight (only its row has a day), and any row of last night the night's step
            # carries: one its night's hold kept waiting starts after midnight too, and is of its night as the marked rows
            # it runs beside. (Any other row keeps the date of its start: the default's row is dated by the day it took over on.)
            applied_on = resolved.day
        lamp_fading = False
        try:
            # (by hand: no night; the default's look neither, so it never ends the marks of the night it runs in: the tick
            # ends the night when the chapter changes to or from the default, `_night_at_change`)
            targets = self._look_lamps(run, chosen, ctx, t)
            night = None if manual or default else applied_on
            send = self.lamps.apply if fade_left is None else self.lamps.apply_again
            away = self._left_alone_too(s)
            if away is not None:
                self._set_left_right(away)
            lamp_fading = send(targets, fade_seconds, night=night)
            if away is not None and not self.is_dry_run():
                self.lamps.recover()  # (after the look: one of a later night ends an earlier recovery)
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the rest of the look
            self._lamps_broke(exc)
        for sc in chosen:
            await self.exec.apply_scene(sc, fade_seconds=fade_seconds)
        self._learn_look_lights_soon([c.id for c in chosen])  # for telling which lights a change by hand touched
        # A slow fade is under way only when the Lutron Scene Fade integration took one on or the lamps started one:
        # not in a dry run, nor when everything was sent directly (the integration is missing, or the lights were
        # already there).
        self.transition = None
        if transition and fade_seconds >= MIN_LUTRON_FADE_S and (self.exec.lutron_fades or lamp_fading):
            since = self.now().replace(microsecond=0)
            if fade_seconds_override is not None:
                what = "template"
            elif manual or quick:
                what = "other"
            else:
                what = "chapter" if entering_chapter else "variant"
            self.transition = {
                "since": since.isoformat(),
                "until": (since + timedelta(seconds=fade_seconds)).isoformat(timespec="seconds"),
                "what": what,
                "label": variant.label if what == "variant" and variant else chapter.name,
            }
        # The chapter and look the record is of: the ones fading out, while this look is only what follows them.
        of, look = (closing["chapter_id"], closing["variant_key"]) if closing else (chapter.id, variant.key if variant else None)
        music_on = self._start_music(chapter, f"{applied_on}|{of}", s, music)
        if self.presence:
            self.presence.awaits_arrival = False  # the look is up: nothing waits for someone to be seen any more
        self.applied = {
            "date": applied_on,
            "chapter_id": of,
            "variant_key": look,
            "at": self.now().isoformat(),
            "scenes": [c.id for c in chosen],
            "music": music_on,
            "sky": ctx.get("sky"),  # the light level the look was chosen with: what it is held at while the sky is quiet
        }
        if closing:
            self.applied["closing"] = {"since": self.applied["at"], "until": closing["until"]}
        if s.resend_after_minutes is not None and fade_seconds >= MIN_LUTRON_FADE_S:
            self.applied["fade_ends"] = fade_ends.isoformat()  # for sending it again after an outage (`_look_fade_left`)
        if self.ha.connected.is_set():
            # A look has gone out since the connection: none is sent for the outage before it, however long that turns out to be.
            self._back_at = self._resend = self._found_alive = self._first_judging = self._left_too = None
        self._persist_runtime()

    def _watch(self, lights: Iterable[str]) -> None:
        """What the hand watch holds: the switches of the look that is on, and every switch that is a lamp (the watch drops
        any other switch's change, and each look applied resets what it holds). It never raises: with lamp groups that
        cannot be read it holds the look's lights alone, and says why once (the lamps never stop the lights)."""
        try:
            lamps = {e for e in self.lamps.watched() if e.startswith("switch.")}
        except Exception as exc:  # noqa: BLE001 — called from `apply`, before the look is recorded
            why = f"{type(exc).__name__}: {exc}"
            if self._watch_failed != why:  # once per problem, not at every look
                self._watch_failed = why
                log.warning("the lamp groups could not be read; the hand watch holds the look's lights alone", exc_info=True)
            lamps = set()
        else:
            self._watch_failed = None
        self.hands.watch(set(lights) | lamps)

    def _learn_look_lights_soon(self, scene_ids: list[str]) -> None:
        """Ask, in the background, for the lights of the look just applied (`_look_lights`). Until the answer comes they
        are not known. Returns at once; with no event loop running it does nothing."""
        self._look_asked += 1
        self._look_lights = None
        self._watch(())
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._learn_look_lights(scene_ids, self._look_asked))
        self._look_tasks.add(task)
        task.add_done_callback(self._look_tasks.discard)

    async def _learn_look_lights(self, scene_ids: list[str], asked: int) -> None:
        """The lights and switched loads of the keypad scenes of `scene_ids`, from the Lutron Scene Fade integration. Kept
        only if no other look was applied meanwhile; none found (not Lutron scenes, the integration missing) leaves them
        not known."""
        try:
            scenes = self.scenes()
            lights: set[str] = set()
            for sid in scene_ids:
                sc = scenes.get(sid)
                for link in sc.ha_scenes if sc else []:
                    lights.update(await self.exec.lutron_scene_lights(link.entity_id))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — then they are not known, and a change by hand names the look
            log.warning("the look's lights could not be asked for", exc_info=True)
            return
        if asked == self._look_asked:
            self._look_lights = lights or None
            self._watch(lights)

    def _start_music(self, chapter: Chapter, key: str, s: Settings, mode: str) -> dict:
        """Start the chapter's music if it is due (see `apply`), and return what is on for the applied record, which is
        `key`'s ("<date>|<chapter id>"): `key` is the chapter whose music has been settled, `ran` whether that chapter's own
        music was started, `choice` the music choice it ran with, `sig` what plays (see `_music_signature`).

        The music choice is judged here, once: on the chapter's own date, with sensors as they are now."""
        on = self._music_on()
        if mode == "keep" or (mode != "run" and on.get("key") == key):
            return {**on, "key": key}
        try:
            day_of = date.fromisoformat(key.split("|")[0])
        except ValueError:
            day_of = self.now().date()
        choice = self._music_choice(chapter, day_of, s, live=True)
        actions = chapter.music.actions(choice) if chapter.music else []
        if not actions:
            # A chapter with no music of its own: whatever was playing carries on, and is still what is on.
            return {**on, "key": key, "ran": False, "choice": None}
        self._music_tries += 1
        name = self._choice_name(choice)
        self._log(
            "info",
            "music",
            f"Music for '{chapter.name}'" + (f" · {name}" if name else ""),
            {"chapter_id": chapter.id, "choice": choice.id if choice else None, "actions": len(actions), "dry_run": self.is_dry_run()},
        )
        self.exec.run_music_actions(actions, partial(self._music_result, key, self._music_tries))
        return {"key": key, "ran": True, "choice": choice.id if choice else None, "sig": self._music_signature(actions)}

    @staticmethod
    def _music_ref(where: str, kind: str, entity_id: str) -> str:
        """One music action of a scene: its place in the scene, plus what it is, so that a mark does not move
        to another action when the scene is edited during the day."""
        return f"{where}|{kind}|{entity_id}"

    def _music_result(self, key: str, attempt: int, where: str, m: MusicAction, error: str | None) -> None:
        """A chapter's music action has run. Remember a refusal for the timeline; forget it once the action works."""
        mk = self._music_ref(where, m.kind, m.entity_id)
        if attempt < self._music_heard.get((key, mk), 0):
            return  # an older try answering late (a call can hang for a minute): the newer answer stands
        self._music_heard[(key, mk)] = attempt
        failed = self.music_failed.get(key, {})
        if error:
            error = error if len(error) <= MAX_MUSIC_ERROR else error[: MAX_MUSIC_ERROR - 1] + "…"
            if failed.get(mk) == error:
                return
            failed[mk] = error
            self.music_failed[key] = failed
            self._event("music_failed", entity_id=m.entity_id, label=m.label, error=error)
        elif mk in failed:
            del failed[mk]
            if not failed:
                self.music_failed.pop(key, None)
        else:
            return
        self._persist_runtime()
        self.wake()  # the status entity should say so now, not at the next tick

    def _mark_failed_music(self, day: date, chapters: list[ResolvedChapter]) -> None:
        """Put `failed` and `error` on the music actions of today's rows that Home Assistant refused."""
        keep = {day.isoformat(), add_days(day, -1).isoformat()}
        if any(k.split("|")[0] not in keep for k in self.music_failed):
            self._prune_runtime(day)
            self._music_heard = {k: v for k, v in self._music_heard.items() if k[0].split("|")[0] in keep}
            self._persist_runtime()
        for r in chapters:
            failed = self.music_failed.get(f"{day.isoformat()}|{r.chapter_id}")
            for m in r.music if failed else []:
                error = failed.get(self._music_ref(m.get("ref", ""), m.get("kind", ""), m.get("entity_id", "")))
                if error:
                    m["failed"] = True
                    m["error"] = error

    def _expect_leds(self, new_leds: set[str], until: float) -> None:
        """Our LEDs should light; LEDs of scenes we're leaving should go dark. Whatever sends them (a look, a restore,
        a fade-off) sets them for what is on now: nothing is taken up after a start any more (`_watch_the_look_on`)."""
        self._look_unwatched = False
        for led in new_leds:
            if self.ha.is_on(led):
                self.active_leds.add(led)
            else:
                self.expected_leds[led] = ("on", until)
        for led in list(self.active_leds):
            if led not in new_leds:
                self.active_leds.discard(led)
                self.expected_leds[led] = ("off", until)

    def _watch_the_look_on(self, connected: bool, want: tuple | None) -> None:
        """After a start, the look that was on before it is watched again, so the look's own LED going off is noticed
        as it is after an apply. Once per start, on a tick connected to Home Assistant from its beginning (an earlier one
        has no states, and may read the wrong clock), until something sends the LEDs (`_expect_leds` ends it): when the
        `applied` record is a look really sent (not only noted, not deferred) that is the look on now (`want`: the day,
        chapter and variant the tick picks, and whether the chapter changes look while it runs; one that does not keeps
        the recorded look all chapter, whatever its conditions pick now), its keypad LEDs that are lit are taken as
        active, as if they had just been seen to land, and its lights are asked for as an apply asks. While any of its
        LEDs has no known state yet (the Lutron integration still loading), the next tick tries again. An LED that is
        off is not taken: nothing is judged about what happened while Cadence was stopped. Nothing is sent, held or said
        here; whether a later change is judged is `_check_led`'s, as always."""
        if not (connected and self.ha.connected.is_set()):
            return  # (a later tick, the first connected one, does it)
        a = self.applied
        on_now = bool(
            want
            and self._look_sent()
            and self._is_record_of(want[0], want[1])
            and (a.get("variant_key") == want[2] or not want[3])
        )
        if not on_now:
            self._look_unwatched = False
            return
        scenes = self.scenes()
        ids = [sid for sid in a.get("scenes") or () if sid in scenes]
        known = {ln.led_entity: self.ha.is_on(ln.led_entity) for sid in ids for ln in scenes[sid].ha_scenes if ln.led_entity}
        if None in known.values():
            return  # not known yet: taken on a later tick, if nothing has sent them by then
        self._look_unwatched = False
        lit = {led for led, on in known.items() if on}
        self.active_leds |= lit
        if ids:
            self._learn_look_lights_soon(ids)
        log.info("after the start, watching the keypad LEDs of the look that is on: %s", sorted(lit) or "none lit")

    def _note_current(self, run: Running, variant: Variant | None, now: datetime, sky: str | None, *, music: dict | None = None) -> None:
        """Count the chapter as current without applying it. A record for the same chapter is left as it is, unless
        `music` is given (a template change that waits): then the record is written afresh with that music, because
        the new template's chapter can have the old one's id and still another look and other music."""
        if music is None and self._is_record_of(run.day, run.chapter.id):
            return
        self.applied = {
            "date": run.day.isoformat(),
            "chapter_id": run.chapter.id,
            "variant_key": variant.key if variant else None,
            "at": now.isoformat(),
            "scenes": [],
            "music": music if music is not None else self._music_on(),
            "noted": True,  # counted as current, never applied
            "sky": sky,
        }
        self._persist_runtime()

    def _music_on(self) -> dict:
        """The music that is on, as far as Cadence knows (see `_start_music` for the keys). It is carried from one
        applied record to the next, so a chapter that is only noted (an empty building) or waiting (a template
        change from the next chapter) still knows what plays and has not had its own music yet."""
        have = self.applied or {}
        rec = have.get("music")
        if isinstance(rec, dict):
            return dict(rec)
        # A record from before chapters had music. A look that was really applied had its music run with it, so
        # that chapter's music is settled; what it was is not known.
        if have.get("chapter_id") and self._look_sent():
            return {"key": f"{have.get('date')}|{have.get('chapter_id')}", "ran": False, "choice": None, "sig": None}
        return {"key": None, "ran": False, "choice": None, "sig": None}

    # ------------------------------------------------------------------ swapping today's template
    async def swap_template(self, data: dict, who: str | None = None, source: str = "Home Assistant") -> tuple[bool, str]:
        """The `template` command: change the template a day runs on and, for today, apply the result.
        Writes DayPlan.template_id, the field the planner sets, so the day shows as "chosen for this day".
        The applying is the tick's: it alone knows which chapter is current (holds, carry-over, chapters
        waiting for a sensor, run only when occupied), so the swap can never disagree with it.
        The answer says what the switch did, which whoever asked cannot work out: `source` names them in the log."""

        def given(key: str) -> Any:
            v = data.get(key)  # the Home Assistant script sends '' for every field left blank
            return None if v is None or (isinstance(v, str) and not v.strip()) else v

        detail: dict = {"command": "template", "data": data, "user_id": who}

        def refuse(message: str) -> tuple[bool, str]:
            self._log("warning", "command", f"Template change refused: {message}", detail)
            return False, message

        async with self._lock:
            now = self.now()
            today = now.date()
            key = str(given("template_id") or "").strip()
            templates = self.templates()
            target = templates.get(key)  # an id always wins, even a template whose id is "default"
            if not target and key.lower() not in ("", "default"):
                target = next((t for t in templates.values() if t.name.strip().lower() == key.lower()), None)
                if not target:
                    return refuse(f"No template called {key!r}")
            when = str(given("when") or "now").strip().lower()
            if when not in ("now", "next_chapter"):
                return refuse(f"when must be now or next_chapter, not {when!r}")
            music = str(given("music") or "auto").strip().lower()
            if music not in ("auto", "keep", "restart"):
                return refuse(f"music must be auto, keep or restart, not {music!r}")
            fade_minutes: float | None = None
            if given("fade_minutes") is not None:
                try:
                    fade_minutes = float(given("fade_minutes"))
                except (TypeError, ValueError):
                    fade_minutes = -1
                if not math.isfinite(fade_minutes) or fade_minutes < 0:
                    return refuse(f"fade_minutes must be a number of minutes, not {data.get('fade_minutes')!r}")
            replace_own = data.get("replace_own") is True or str(given("replace_own") or "").strip().lower() in ("true", "1", "yes", "on")
            day = today
            if given("date") is not None:
                try:
                    day = date.fromisoformat(str(given("date")).strip())
                except ValueError:
                    return refuse(f"date must be YYYY-MM-DD, not {data.get('date')!r}")

            plan = self.plan(day) or DayPlan(date=day.isoformat())
            if plan.chapters is not None and not replace_own:
                return refuse(f"{day.isoformat()} runs its own chapters; send replace_own to drop them")
            before = self._template_for(day, self.settings())
            plan.template_id = target.id if target else None
            if plan.chapters is not None:
                plan.chapters, plan.chapter_overrides, plan.extra_chapters, plan.presence = None, [], [], None
                plan.default_chapter, plan.unnamed_lamps = None, None
            self._save_plan(plan)
            if day == today and not target:
                # The choice was cleared while a rule can still take the day: it takes it now, not a tick later. A decision
                # made from the calendar is judged now on a read made while the day was chosen, so this change and its
                # answer are about the template the day will run. A switch by hand made while the day was chosen is judged
                # now by its own effect, as the tick would, so the answer names what runs and the next tick changes nothing.
                moment = Moment(self.settings(), now)
                if self._switch_step(moment, when) is None:
                    if self._scan_rules(moment):
                        self.exec.cancel_all_fades()
                    else:
                        self._judge_again(moment, when)
            plan = self.plan(day) or DayPlan(date=day.isoformat())
            after = self._template_for(day, self.settings())
            # Tweaks made for the old template's chapters: keep the ones the day can still use.
            chapters = {c.id: c for c in [*(after.chapters if after else []), *plan.extra_chapters]}
            kept = []
            for o in plan.chapter_overrides:
                if o.chapter_id not in chapters:
                    continue
                if o.variant_key and o.variant_key not in {v.key for v in chapters[o.chapter_id].variants}:
                    o.variant_key = None
                if o.start is not None or o.variant_key is not None or o.enabled is not None:
                    kept.append(o)
            plan.chapter_overrides = kept
            self._save_plan(plan)

            called = self._day_called(after.name if after else None, self.settings())
            name, into = called.bare, called.midway  # "to 'Vacant' from the app", "to no template, with Night beneath, from the app"
            unchanged = (before.id if before else None) == (after.id if after else None)
            detail.update(old=before.id if before else None, new=after.id if after else None, when=when, music=music, date=day.isoformat())
            if day != today:
                self._log("info", "plan", f"{day.isoformat()} set to {into} from {source}", detail)
                self.wake()
                return True, f"{day.isoformat()} set to {name}"

            if after and not unchanged:
                self._say_template(after, when)
            fade_seconds = fade_minutes * 60 if fade_minutes is not None else None
            request = {"when": when, "music": music, "fade_seconds": fade_seconds, "changed": not unchanged}
            self._swap = request
            try:
                await self.tick()
            finally:
                self._swap = None
            detail.update({k: request[k] for k in ("outcome", "chapter", "variant", "fade_seconds") if k in request})
            note = " (unchanged template, re-applied)" if unchanged and request.get("outcome") == "applied" else ""
            self._log("info", "plan", f"{day.isoformat()} switched to {into} from {source}{note}", detail)
            # What the change did, which the card and the app cannot work out for themselves: where the new template
            # takes over, until when Cadence is off, why nothing was sent.
            outcome = request.get("outcome") or ""
            # (With no template there is no chapter of today's to wait for, and the default beneath is not sent before one starts.)
            takes_over = " from the next chapter" if after else "; the lights stay as they are until the next chapter"
            if outcome == "next_chapter" and request.get("next"):
                nxt = request["next"]
                takes_over = f"; it takes over at its next chapter, {nxt['name']}" + (f", at {nxt['start']}" if nxt["start"] else "")
            runs_on = ""
            if on := request.get("runs_on"):
                runs_on = f"; {on['name']} runs on from yesterday" + (" until it ends" if on["ends"] else "")
            switched_off = f" (saved, Cadence is {self.paused.off})" if self.paused is not None else ""
            auto_off = " (saved, auto mode is off)"
            if outcome == "auto_off" and after:
                auto_at = self.template_outlook(self.settings(), self.now()).get(after.id, {}).get("auto_at")
                if auto_at:
                    auto_off = f" (saved, auto mode is off until {auto_at})"
            tail = {
                "next_chapter": takes_over,
                "not_started": "; its first chapter has not started yet",
                "runs_on": runs_on,
                "off": switched_off,
                "auto_off": auto_off,
                "disconnected": " (saved, Home Assistant is not connected)",
                "nothing": "; nothing runs right now",
                "away": " (Away mode is on: it applies while someone is in the building)",
                "empty": "; nobody is in the building, so the lights stay off until someone comes in",
                "quiet": "; lights were set by hand, so they stay as they are until the quiet time runs out"
                if request.get("by_hand")
                else "; nobody has been seen, so the lights fade off after the quiet time",
                "fading_off": "; nobody is in the building, so the lights carry on fading off",
            }.get(outcome, "")
            if outcome == "quiet" and request.get("arrival"):
                tail += "; if someone comes in first, they get the new look"
            return True, (f"Today already runs {name}" if unchanged else f"Today switched to {name}") + tail

    def _say_template(self, after: Template | None, when: str) -> None:
        """A template change, recorded in the day journal with how it comes in; the mark keeps the tick from recording it again."""
        if after and self._journal_live:
            self._event("template", name=after.name, when=when)
            self.journal.marks["template"] = after.id

    def _rules_change(self, after: Template | None, when: str) -> dict:
        """A template change the rules make on this tick, said, as the tick carries out one a person asks for (`_swap`)."""
        self._say_template(after, when)
        return {"when": when, "music": "auto", "fade_seconds": None, "changed": True}

    def _save_plan(self, plan: DayPlan) -> None:
        if self._plan_is_empty(plan):
            self.store.delete(KIND_PLAN, plan.date)
        else:
            self.store.put(KIND_PLAN, plan.date, plan.model_dump())
        self.days_stale()

    def _lamps_broke(self, exc: Exception) -> None:
        """The lamps could not be sent their levels: say so, and let the keypad scenes carry on. Call from an except."""
        log.debug("lamp levels not sent", exc_info=True)
        self._log("warning", "action", f"Lamps not sent their levels: {type(exc).__name__}: {exc}")

    def _lamp_targets(self, scenes: list[CadenceScene]) -> dict[str, LampTarget]:
        """Every lamp's target for these Cadence scenes: their lamp scenes in order, later ones winning."""
        lamp_scenes = self.lamp_scenes()
        chosen = [lamp_scenes[i] for sc in scenes for i in sc.lamp_scene_ids if i in lamp_scenes]
        return resolve(chosen, self.lamp_groups())

    def _look_lamps(self, run: Running, chosen: list[CadenceScene], ctx: dict, t: Today) -> dict[str, LampTarget]:
        """The lamps' targets for a look applied for the current chapter (`apply` only: a Test, the off scene, the
        fade-off and the mirrored scenes ask `_lamp_targets`, as before).
        - The default's own look: every lamp of this storyline's groups off, the look laid over that.
        - A chapter's look on a template that gives the lamps a look does not name the default (`unnamed_lamps`
          "default") and has a default that can be read: every lamp off, then the default's look, chosen with the
          chapter's context at this apply, then the chapter's look, later winning. Only the lamps: the default's keypad
          scenes, extra calls and music are not run.
        - Otherwise, as before: the look's own lamps, and a lamp it does not name is not touched."""
        if _is_default(run.chapter.id):
            beneath: list[CadenceScene] = []
        else:
            dflt = self._lamps_beneath(t, yesterdays=run.carried)
            if dflt is None:
                return self._lamp_targets(chosen)
            look = self.choose_variant(dflt, None, ctx, run.day, t.s)
            scenes = self.scenes()
            beneath = [scenes[sid] for sid in (look.scene_ids if look else []) if sid in scenes]
        off = {e: LampTarget(0, None) for g in self.lamp_groups() for e in g.entities}
        return {**off, **self._lamp_targets([*beneath, *chosen])}

    @staticmethod
    def _lamps_beneath(t: Today, *, yesterdays: bool) -> Chapter | None:
        """The default a chapter of today (or of yesterday, `yesterdays`) lays its look over, for lamps: the default of what
        runs that day when it gives the lamps a look does not name the default and that default can be read; else None, and
        the look's own lamps alone are sent."""
        own = (t.ypick if yesterdays else t.pick).own
        if own is None or own.unnamed_lamps != "default":
            return None
        return t.ydflt if yesterdays else t.dflt

    @staticmethod
    def _music_signature(actions: list[tuple[str, MusicAction]]) -> str:
        """Everything a chapter's music does, to tell whether a swap would change what plays. Empty for no music."""
        if not actions:
            return ""
        each = sorted(json.dumps(m.model_dump(exclude={"label", "image"}), sort_keys=True, default=str) for _, m in actions)
        return hashlib.sha1("\n".join(each).encode()).hexdigest()[:16]  # noqa: S324 — a fingerprint, not a secret

    # ------------------------------------------------------------------ run only when occupied
    def _presence_config(self, tmpl: Template | None, plan: DayPlan | None, s: Settings) -> PresenceConfig | None:
        """The day's "run only when occupied" settings: its own when the day runs its own chapters, else its
        template's. None when the mode is off or cannot work."""
        cfg, problem = self._presence_check(tmpl, plan, s)
        if problem:
            if self._presence_warned != problem:
                self._presence_warned = problem
                self._log("warning", "presence", f"Run only when occupied is switched on but {problem}; it is not running")
            return None
        self._presence_warned = None
        return cfg

    def _presence_check(self, tmpl: Template | None, plan: DayPlan | None, s: Settings) -> tuple[PresenceConfig | None, str | None]:
        """`_presence_config` without its warning: (the settings, None) when the mode can run, (None, why not) when it
        is switched on but cannot, (None, None) when it is off. Writes nothing, so it can be asked about any template."""
        cfg = plan.presence if plan and plan.chapters is not None else (tmpl.presence if tmpl else None)
        if not cfg or not cfg.enabled:
            return None, None
        if cfg.off_scene_id not in self.scenes():
            return None, "its off scene no longer exists"
        if cfg.sensor and cfg.sensor.startswith("group:") and not self._sensor_members(cfg.sensor, s):
            return None, "its sensor group is empty or gone"
        return cfg, None

    def _kept_awake(self, cfg: PresenceConfig, s: Settings) -> bool:
        """Is someone on the keep-awake sensor? Unavailable counts as no: it must never hold the lights on."""
        return bool(cfg.keep_awake) and self._sensor_state(cfg.keep_awake, s) == "on"

    def _presence_in_use(self, now: datetime, cause: str) -> None:
        p = self.presence
        assert p
        iso = now.isoformat()
        p.state, p.since, p.last_activity, p.cause = "in_use", iso, iso, cause
        p.by_hand, p.led_confirmed, p.fade_ends, p.snapshot, p.touched, p.touched_at = False, False, None, {}, [], None
        p.lit, p.lamp_snapshot, p.awaits_arrival = False, {}, False

    def _lamps_turned_off(self, scene: CadenceScene) -> set[str]:
        """The lamps a Cadence scene's lamp scenes turn off (those in a group). A lamp the off scene leaves on, a night
        light say, is not among them: it never keeps the building from being dark."""
        try:
            lamps = {e for e, t in self._lamp_targets([scene]).items() if t.brightness == 0}
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the building's state from moving on
            why = f"{type(exc).__name__}: {exc}"
            if self._off_lamps_failed != why:  # once per problem, not every tick
                self._off_lamps_failed = why
                log.warning("the off scene's lamps could not be worked out", exc_info=True)
                said = f"The off scene's lamps could not be worked out ({why}); whether the building is dark reads its LED alone"
                self._log("warning", "presence", said)
            return set()
        self._off_lamps_failed = None
        return lamps

    def _is_dark(self, off_led: str | None) -> bool | None:
        """Is the building dark? Not while any lamp the off scene turns off is on (one unreachable counts as off); else
        what the off scene's LED says: lit means every Lutron light is off. None when the LED is unknown or missing."""
        if any(self.ha.is_on(e) for e in self._off_lamps if e not in self.lamps.left):  # a lamp left alone is nobody's to turn off
            return False
        return self.ha.is_on(off_led) if off_led else None

    async def _presence_step(self, cfg: PresenceConfig, s: Settings, now: datetime) -> str | None:
        """Advance empty / in use / fading off. Returns what brought the building into use when the current
        look should come up right now (a pickup), else None."""
        scene = self.scenes()[cfg.off_scene_id]
        off_led = next((ln.led_entity for ln in scene.ha_scenes if ln.led_entity), None)
        self._off_lamps = self._lamps_turned_off(scene)
        dark = self._is_dark(off_led)
        st = self._sensor_state(cfg.sensor, s)
        on = True if st == "on" else False if st == "off" else None
        awake = self._kept_awake(cfg, s)  # counts only while the building is in use or fading off
        iso = now.isoformat()
        p = self.presence

        if p is None:
            if on:
                p = PresenceRuntime(state="in_use", since=iso, last_activity=iso, cause=self._seen_by(cfg.sensor, s))
                self._log("info", "presence", f"Run only when occupied: in use ({p.cause})")
                if dark:
                    # Someone is there and the building is dark: they get the look now, like any arrival.
                    self.presence = p
                    self._persist_runtime()
                    return p.cause
            elif dark:
                p = PresenceRuntime(state="empty", since=iso, last_activity=iso, led_confirmed=True)
                self._log("info", "presence", "Run only when occupied: empty, lights off")
            else:
                p = PresenceRuntime(state="in_use", since=iso, last_activity=iso, cause="lights already on", lit=dark is False)
                self._log("info", "presence", "Run only when occupied: lights are on with nobody on the sensors; they get the usual timeout")
                self._presence_hold_pending = LIGHTS_FOUND_ON
            self.presence = p
            self._persist_runtime()
            return None

        if on is None and not p.sensor_down:
            p.sensor_down = True
            self._log("warning", "presence", "The presence sensor is unavailable; lights will not fade off until it is back")
            self._persist_runtime()
        elif on is not None and p.sensor_down:
            p.sensor_down = False
            if p.state == "in_use":
                p.last_activity = iso
            self._log("info", "presence", "The presence sensor is back")
            self._persist_runtime()
        self._sensor_trouble("presence", on is None, now)

        if p.state == "empty":
            if on:
                cause = self._seen_by(cfg.sensor, s)
                self._presence_in_use(now, cause)
                self._persist_runtime()
                return cause
            if dark and not p.led_confirmed:
                p.led_confirmed = True
                self._persist_runtime()
            elif dark is False and p.led_confirmed:
                # The building stopped being dark with nobody on the sensors: someone switched a light (or a lamp) on.
                self._presence_in_use(now, "a light was switched on")
                p.lit = True
                if off_led:
                    self.active_leds.discard(off_led)
                    self.expected_leds.pop(off_led, None)
                self._presence_hold_pending = "lights switched on in the empty building"
                self._log("info", "presence", "In use (a light was switched on by hand)")
                self._event("lights_on", by_hand=True)
                self._persist_runtime()
            return None

        if p.state == "in_use":
            if dark is False and not p.lit:
                p.lit = True
                self._persist_runtime()
            if on and p.awaits_arrival:
                # The first person seen since a template change found the lights on with nobody there: they get the
                # new template's look now, as anyone walking into an empty building does (the tick ends the hold).
                cause = self._seen_by(cfg.sensor, s)
                self._presence_in_use(now, cause)
                self._persist_runtime()
                return cause
            # A lamp that cannot be reached was not switched off: lamps dropping off the network together (a Wi-Fi drop,
            # Home Assistant restarting) must not read as everyone leaving. The timeout takes the building off as usual.
            unreachable = any(self.ha.is_on(e) is None for e in self._off_lamps)
            if p.lit and dark and not on and not unreachable:
                # Everything on the off button (and its lamps) is off again and nobody is on the sensors: whoever switched
                # lights on has switched them off and gone. Back to empty, so the next arrival gets the look.
                self._log("info", "presence", "Everything was switched off by hand")
                self._presence_empty(now, off_led, by_hand=True)
                return None
            if on or awake:
                p.last_activity = iso
                if self._presence_saved is None or (now - datetime.fromisoformat(self._presence_saved)).total_seconds() >= 60:
                    self._persist_runtime()
                return None
            if on is None:
                return None
            limit = timeout_minutes(cfg.timeouts, now.time())
            if now >= datetime.fromisoformat(p.last_activity) + timedelta(minutes=limit):
                await self._start_fade_off(cfg, s, scene, off_led, now, limit)
            return None

        # fading_off
        if on or awake:
            return await self._presence_return(cfg, s, now, cfg.sensor if on else cfg.keep_awake)
        if p.touched and p.touched_at and now >= datetime.fromisoformat(p.touched_at) + timedelta(seconds=2):
            await self._presence_hand_return(now)
            return None
        if p.fade_ends is None or now >= datetime.fromisoformat(p.fade_ends):
            self.exec.forget_lutron_fades()
            try:
                # The off scene is pressed again as a backstop; so are its lamps, if their fade was lost (a broken
                # step, a dry run). Not while it is still fading or its landing is being checked: that would stop it.
                if not self.lamps.look_under_way and (lamps := self._lamp_targets([scene])):
                    self.lamps.apply(lamps, 0)
            except Exception as exc:  # noqa: BLE001 — the lamps must never stop the off scene
                self._lamps_broke(exc)
            await self.exec.apply_scene(scene)
            self._presence_empty(now, off_led)
        return None

    async def _start_fade_off(self, cfg: PresenceConfig, s: Settings, scene: CadenceScene, off_led: str | None, now: datetime, limit: float) -> None:
        p = self.presence
        assert p
        await self.exec.stop_lutron_fades()
        self.transition = None  # the look's own fade stops here, and the fade-off is not a transition
        seconds = cfg.fade_off_minutes * 60
        snapshot: dict[str, int | str] = {}
        lamp_snapshot: dict[str, dict] = {}
        pressed = []
        started = lamps_fading = False
        if seconds >= MIN_LUTRON_FADE_S:
            lights: list[str] = []
            for link in scene.ha_scenes:
                lights += await self.exec.lutron_scene_lights(link.entity_id)
            snapshot = self._levels(lights)
            try:
                lamps = self._lamp_targets([scene])
                lamp_snapshot = self._lamp_levels(lamps)
                lamps_fading = self.lamps.apply(lamps, seconds)  # returns at once: a fade, or a burst if no lamp has far to go
            except Exception as exc:  # noqa: BLE001 — the lamps must never stop the Lutron side of the fade-off
                self._lamps_broke(exc)
            for link in scene.ha_scenes:
                if await self.exec.fade_lutron_scene(link.entity_id, seconds, land=False):
                    started = True
                else:
                    pressed.append(link)
        self._expect_leds({off_led} if off_led else set(), time.time() + seconds + max(s.override_grace_seconds, 60))
        if not started and not lamps_fading:
            if seconds < MIN_LUTRON_FADE_S:  # (from a minute they were sent above, as a burst: none had far to go)
                try:
                    self.lamps.apply(self._lamp_targets([scene]), 0)  # a burst, alongside the off scene
                except Exception as exc:  # noqa: BLE001 — the lamps must never stop the off scene
                    self._lamps_broke(exc)
            await self.exec.apply_scene(scene)
            self._log("info", "presence", f"Quiet for {limit:g} min → lights off")
            self._presence_empty(now, off_led, quiet=limit)
            return
        for link in pressed:
            data = {"transition": link.transition} if link.transition is not None else None
            await self.exec.call("scene", "turn_on", target={"entity_id": link.entity_id}, data=data)
        p.state, p.since, p.awaits_arrival = "fading_off", now.isoformat(), False
        p.fade_ends = (now + timedelta(seconds=seconds + LAND_MARGIN_S)).isoformat()
        p.by_hand, p.snapshot, p.touched, p.touched_at = self.hold.active, snapshot, [], None
        p.lamp_snapshot = lamp_snapshot
        detail = {"lights": len(snapshot), "lamps": len(lamp_snapshot)}
        self._log("info", "presence", f"Quiet for {limit:g} min → fading off over {cfg.fade_off_minutes:g} min", detail)
        self._event("fading_off", quiet=_minutes(limit), fade=_minutes(cfg.fade_off_minutes))
        self._persist_runtime()

    def _lamp_levels(self, lamps: Iterable[str]) -> dict[str, dict]:
        """What the lamps are at right now, with their tone or colour, to put them back if someone turns up during the
        fade-off. A lamp that cannot be reached is left out: there is nothing to put back."""
        snap: dict[str, dict] = {}
        for e in lamps:
            level = read_level(self.ha.states.get(e))
            if level is not None:
                snap[e] = level.model_dump()
        return snap

    def _restore_lamps(self, snapshot: dict[str, dict], skip: set[str]) -> None:
        """Put the lamps back from the fade-off's snapshot, but for those in `skip`. Returns at once."""
        if not snapshot:
            return
        try:
            self.lamps.restore({e: LampLevel(**level) for e, level in snapshot.items()}, skip)
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the Lutron lights coming back
            self._lamps_broke(exc)

    def _levels(self, entities: list[str]) -> dict[str, int | str]:
        """What the lights are at right now, to put them back if someone turns up during the fade-off."""
        snap: dict[str, int | str] = {}
        for e in entities:
            st = self.ha.state(e)
            if st not in ("on", "off"):
                continue
            if e.startswith("light."):
                b = self.ha.attr(e, "brightness")
                snap[e] = (int(b) if b is not None else 255) if st == "on" else 0
            else:
                snap[e] = st
        return snap

    async def _restore(self, snapshot: dict[str, int | str], skip: set[str]) -> None:
        by_level: dict[int, list[str]] = {}
        others: dict[tuple[str, str], list[str]] = {}
        for e, v in snapshot.items():
            if e in skip:
                continue
            if isinstance(v, int):
                by_level.setdefault(v, []).append(e)
            else:
                others.setdefault((e.split(".")[0], f"turn_{v}"), []).append(e)
        for level, ents in sorted(by_level.items(), reverse=True):
            if level:
                await self.exec.call("light", "turn_on", {"entity_id": ents}, {"brightness": level, "transition": 2})
            else:
                await self.exec.call("light", "turn_off", {"entity_id": ents}, {"transition": 2})
        for (domain, service), ents in others.items():
            await self.exec.call(domain, service, {"entity_id": ents})

    def _presence_empty(self, now: datetime, off_led: str | None, *, quiet: float | None = None, by_hand: bool | None = None) -> None:
        """The building is empty. `quiet` (the timeout that ran out) or `by_hand` say why, for the day journal."""
        p = self.presence
        assert p
        p.state, p.since, p.awaits_arrival = "empty", now.isoformat(), False
        p.by_hand, p.fade_ends, p.snapshot, p.touched, p.touched_at, p.lamp_snapshot = False, None, {}, [], None, {}
        # Darkness has to be seen before a light coming on counts: after a fade-off a lamp that missed its off command
        # keeps the building from being dark, so it cannot bring it back into use either.
        p.led_confirmed = bool(self._is_dark(off_led))
        self.transition = None  # the lights are off, by the off scene or by hand: no fade of the look is left
        if self.hold.active:
            self.release_hold("released: the building is empty", "empty")
        self._log("info", "presence", "Empty · lights off")
        self._event("empty", quiet=_minutes(quiet), by_hand=by_hand)
        self._persist_runtime()

    async def _presence_return(self, cfg: PresenceConfig, s: Settings, now: datetime, ref: str | None = None) -> str | None:
        """Someone turned up while the lights were fading off (on the sensor `ref`; the main one by default)."""
        p = self.presence
        assert p
        await self._stop_off_fade()
        cause = self._seen_by(ref or cfg.sensor, s)
        by_hand, snapshot, lamp_snapshot = p.by_hand and self.hold.active, p.snapshot, p.lamp_snapshot
        self._presence_in_use(now, cause)
        self._persist_runtime()
        if not by_hand:
            return cause  # the look comes back, its lamps with it
        self._restore_lamps(lamp_snapshot, set())  # returns at once: the lamps leave with the Lutron lights
        await self._restore(snapshot, set())
        self._log("info", "presence", f"In use ({cause}) → lights back as they were set by hand")
        self._event("lights_on", cause=cause)
        return None

    async def _presence_hand_return(self, now: datetime) -> None:
        """Someone changed a light during the fade-off: their lights stay, the rest go back to where they were."""
        p = self.presence
        assert p
        touched, snapshot, lamp_snapshot = set(p.touched), p.snapshot, p.lamp_snapshot
        await self._stop_off_fade()
        self._presence_in_use(now, "a light was changed by hand")
        self._restore_lamps(lamp_snapshot, touched)  # returns at once: the lamps leave with the Lutron lights
        await self._restore(snapshot, touched)
        n = len(touched)
        self._presence_hold_pending = f"{n} light{'s' if n != 1 else ''} changed by hand during the fade-off"
        self._log("info", "presence", "In use (a light was changed by hand) → fade-off stopped, the other lights are back as they were")
        self._event("lights_on", by_hand=True)
        self._persist_runtime()
        self.wake()

    def _presence_status(self, cfg: PresenceConfig, s: Settings, now: datetime) -> dict:
        p = self.presence
        assert p
        seen = self._sensor_state(cfg.sensor, s) == "on"
        awake = p.state != "empty" and not seen and self._kept_awake(cfg, s)
        active = seen or awake
        limit = timeout_minutes(cfg.timeouts, now.time())
        off_at = None
        if p.state == "in_use" and not active and not p.sensor_down:
            off_at = (datetime.fromisoformat(p.last_activity) + timedelta(minutes=limit)).isoformat()
        return {
            "state": p.state,
            "since": p.since,
            "last_activity": p.last_activity,
            "active": active,  # someone is on the sensors right now (the keep-awake one counts unless the building is empty)
            "kept_awake_by": self._seen_by(cfg.keep_awake, s) if awake else None,  # only that sensor holds the lights on
            "timeout_minutes": limit,
            "off_at": off_at,  # when the fade-off starts if it stays quiet
            "fade_ends_at": p.fade_ends if p.state == "fading_off" else None,
            "by_hand": self.hold.active if p.state == "in_use" else p.by_hand,
            "sensor": self._sensor_label(cfg.sensor, s),
            "sensor_down": p.sensor_down,
            "cause": p.cause,
        }

    async def _stop_off_fade(self) -> None:
        """Stop the fade-off. After a restart or a reconnect Cadence no longer tracks the fade, but Home
        Assistant is still running it: stop it by the lights it was started on. The lamps stop where they are."""
        p = self.presence
        try:
            self.lamps.stop()
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the Lutron fade from being stopped
            log.debug("lamp fade not stopped", exc_info=True)
            self._log("warning", "action", f"The lamp fade could not be stopped: {type(exc).__name__}: {exc}")
        if self.exec.lutron_fades:
            await self.exec.stop_lutron_fades()
        elif p and p.snapshot:
            await self.exec.call(LUTRON_FADE, "stop", None, {"entity_id": sorted(p.snapshot)})

    async def _presence_end(self, why: str) -> None:
        p = self.presence
        if p and p.state == "fading_off":
            await self._stop_off_fade()
        self.presence = None
        self._presence_hold_pending = None
        self._off_lamps = set()
        self._log("info", "presence", f"Run only when occupied stopped: {why}")
        self._persist_runtime()

    def _on_lutron_released(self, event: dict) -> None:
        data = event.get("data") or {}
        job_id = str(data.get("job_id"))
        job = self.exec.lutron_fades.get(job_id)
        self.exec.lutron_released(data)
        p, eid = self.presence, data.get("entity_id")
        if job is not None and isinstance(eid, str) and eid in job.entities:
            self._let_go.add((job_id, eid))  # the integration no longer steps it: no longer under Cadence's fade
            self.hands.let_go(eid)  # at once, before `fading` is told: a job's end leaves a tail, a release none
            self._fades_changed()
        # Not tied to a job Cadence tracks: after a restart it tracks none, and the fade-off is the only fade there is.
        if p and p.state == "fading_off" and data.get("reason") == "override" and eid in p.snapshot:
            self._touched(eid)
        elif data.get("reason") == "override" and isinstance(eid, str) and hand_mode(self._hold_chapter) == "put_back":
            # On a chapter that puts its lights back, a light of the look changed during its slow fade: the look's LED is
            # not lit yet, so this is how the change is seen. Judged as any change by hand (with no scene pressed).
            if self._running_the_look() and not self.hold.active and (eid in (self._look_lights or ()) or (job and eid in job.entities)):
                self._hand_changed(eid, "off")

    def _fades_changed(self) -> None:
        """The Lutron fades Cadence tracks changed, or let go of a light: tell the hand watch which lights they still
        step (`HandWatch.fading`)."""
        jobs = self.exec.lutron_fades
        self._let_go = {(j, e) for j, e in self._let_go if j in jobs}
        self.hands.fading({e for j, job in jobs.items() for e in job.entities if (j, e) not in self._let_go})

    def _lamp_scene_activated(self, entity_id: str, new: dict | None) -> None:
        """Something other than Cadence activated a lamp scene's Home Assistant scene (Cadence never does): check its
        lamps get there, and leave them as it set them until the next look. During the fade-off, each lamp it turns on
        counts as a lamp changed by hand there (the fade-off stops); one that only turns lamps off, an off button's
        script say, lets the fade-off carry on to empty."""
        scene_id = self.ha_scenes.lamp_scene_id(entity_id, new)
        scene = self.lamp_scenes().get(scene_id) if scene_id is not None else None
        if scene is None:
            return
        targets = resolve([scene], self.lamp_groups())
        said = f"'{scene.name}' was activated in Home Assistant: its lamps stay as it set them until the next look"
        self._log("info", "scene", said, {"entity_id": entity_id, "lamps": sorted(targets), "dry_run": self.is_dry_run()})
        with self.exec.deliberate():  # its check's re-sends finish what someone else did: not a look Cadence applied
            self.lamps.activated(targets)
        # Home Assistant writes the scene's state before it sends the lamps: their reports will find them already
        # changed by hand, so they are taken as touched here. Not in a dry run, where the reports still count.
        self._lamps_handed_over(targets)

    def _lamps_handed_over(self, targets: dict[str, LampTarget]) -> None:
        """These lamps were just given levels by something other than the look (an activated scene, a preview, a try)
        and now count as changed by hand. During the fade-off each one turned on counts as a lamp changed by hand there
        (the fade-off stops); one turned off touches nothing."""
        for entity, target in targets.items():
            if target.brightness > 0 and entity in self.lamps.by_hand:
                self._lamp_by_hand(entity)

    def _lamp_by_hand(self, entity_id: str, *, reported: bool = False, switched_on: bool = False) -> None:
        """A lamp was newly changed by hand. During the fade-off that counts as a light changed by hand. `reported`: the
        lamp's own report made it so (not a Try, a preview or an activated scene handing it over, nor a lamp coming back
        from unreachable): on a chapter that puts its lights back (`_puts_lamps_back`), where the change came from is
        judged (`_lamp_changed`). `switched_on`: that report was of a lamp going from off to on."""
        p = self.presence
        if p and p.state == "fading_off" and entity_id in p.lamp_snapshot:
            self._touched(entity_id)
        if reported and self._puts_lamps_back():
            self._lamp_changed(entity_id, switched_on)

    def _puts_lamps_back(self) -> bool:
        """Whether a lamp of the look changed by hand now is judged, to be put back or left as set: the chapter puts its
        lights back, no hold is in force, and Cadence runs the look (`_running_the_look`). Otherwise it is left until
        the next look, as on any chapter. The lamp runner asks it too, to leave the saying to the engine."""
        return hand_mode(self._hold_chapter) == "put_back" and not self.hold.active and self._running_the_look()

    def _lamp_changed(self, entity_id: str, switched_on: bool) -> None:
        """A lamp of the look was changed by hand on a chapter that puts its lights back: judged `hands.SETTLE_S` later
        (`_judge_lamp_change`), in a task, so that Cadence's own call just before it is known as its own by then. The lamp
        stays marked by hand meanwhile. Runs in the WebSocket reader: it never waits."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # (never so in a running add-on) nothing can be judged: the lamp is left as set
        at, when = self.hands.clock(), self.now().isoformat(timespec="seconds")
        task = loop.create_task(self._judge_lamp_change(entity_id, at, when, self._look_key(), self._holds_begun, switched_on))
        self._lamp_judging[task] = entity_id
        task.add_done_callback(lambda done: self._lamp_judging.pop(done, None))

    async def _judge_lamp_change(self, entity_id: str, at: float, when: str, look: tuple | None, holds: int, switched_on: bool) -> None:
        """Where a lamp's change seen at `at` came from (`HandWatch.judge` with the lamp alone). At its own switch, a
        remote or anything else with no Home Assistant call behind it: a wall change, put back with the look's lights in
        the one wait (`_wall_change`), unless the chapter leaves on a lamp somebody switched on (`_lamp_left_on`). Through
        Home Assistant, or not known: left as set, marked by hand, with no hold (lamps never begin one). A failure here
        leans towards "through Home Assistant"."""
        try:
            await asyncio.sleep(hands.SETTLE_S)
            try:
                change = self.hands.judge([entity_id], at, pressed=None, lutron=self._lutron, expand=self._expand_target, user_name=self._user_name)
            except Exception:  # noqa: BLE001 — never put back on a guess
                log.warning("could not tell where a lamp's change came from", exc_info=True)
                change = HandChange(lights=[], scene=None, source="home_assistant", by=None, known=False)
            self._lamp_judging.pop(asyncio.current_task(), None)  # judged: what it does next is said by what it does
            if self.hands.own_change(entity_id, at):
                # A late report of Cadence's own send (a look's, a fade's): nobody's doing, so nothing to put back and
                # nothing counted. The lamp stays as the runner left it, said as on any chapter.
                self.lamps.say_by_hand(entity_id)
                return
            if not change.through_ha:
                if not (switched_on and self._lamp_left_on(entity_id, change, look, holds)):
                    self._wall_change(change, {}, at=at, when=when, look=look, holds=holds, lamps={entity_id}, keypad=False)
                return
            if change.lights or change.known:
                text = self._change_words(replace(change, lights=change.lights or [(entity_id, "changed")]), {})
            else:
                text = f"{self._ha_name(entity_id)} was changed by hand"
            self._log("info", "override", f"{text}: left as set", {**self._change_detail(change), "outcome": None})
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — a task's failure must not go unseen
            log.exception("a lamp's change could not be judged")

    def _lamp_left_on(self, entity_id: str, change: HandChange, look: tuple | None, holds: int) -> bool:
        """A lamp somebody switched on at its own switch, on a chapter that leaves such a lamp on (`leaves_on`): when the look
        has it off it is not put back and counts toward no limit. It stays marked by hand, as a lamp changed on a chapter that
        carries on, until the next look, or until it is switched off again (`LampRunner.leave_on`): off by now, there is
        nothing to say either. False when it is to go by the wall change's own way: the chapter puts every lamp back, the look
        has this one on, or something stops any put-back now, which is then said."""
        if not leaves_on(self._hold_chapter) or self._put_back_stops(look, holds) is not None:
            return False
        kept = self.lamps.leave_on(entity_id)
        if kept:
            on = replace(change, lights=[(entity_id, "on")])  # (not "changed", for one Cadence switched off a moment before)
            self._log("info", "override", f"{self._change_words(on, {})}: left on", {**self._change_detail(on), "outcome": None})
        return kept is not None

    def _touched(self, entity_id: str) -> None:
        """A light or lamp was changed by hand during the fade-off. Others changed with it are gathered for two seconds;
        then the fade-off stops (see `_presence_hand_return`)."""
        p = self.presence
        assert p
        if entity_id in p.touched:
            return
        p.touched.append(entity_id)
        if not p.touched_at:
            p.touched_at = self.now().isoformat()
            with contextlib.suppress(RuntimeError):
                asyncio.get_running_loop().call_later(2.2, self.wake)
        self._persist_runtime()

    # ------------------------------------------------------------------ away mode
    def _away_setup(self, s: Settings) -> tuple[AwayConfig | None, Template | None, str | None]:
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
        if cfg.sensor.startswith("group:") and not self._sensor_members(cfg.sensor, s):
            return None, None, "its sensor group is empty or gone"
        if not cfg.timeouts:
            return None, None, "no quiet time is set"
        return cfg, tmpl, None

    def _away_elsewhere(self) -> bool:
        """Whether another storyline of the site is set up for Away. One that cannot be read is not: its trouble is its own."""
        for eng in self.others():
            with contextlib.suppress(Exception):
                if eng._away_setup(eng.settings())[0]:
                    return True
        return False

    def _away_look(self) -> Template | None:
        """The Away template while the building is on away lights (or fading back to them), else None."""
        if not self.away or self.away.state == "visit":
            return None
        tid = self.settings().away.template_id
        raw = self.store.get(KIND_TEMPLATE, tid) if tid else None
        return Template(**raw) if raw else None

    def away_periods(self) -> list[AwayPeriod]:
        """The current and the coming away periods, soonest first. Ones that are over are dropped."""
        today = self.now().date().isoformat()
        out = []
        for raw in self.store.list(KIND_AWAY):
            p = AwayPeriod(**raw)
            if p.end < today:
                self.store.delete(KIND_AWAY, p.id)
            else:
                out.append(p)
        return sorted(out, key=lambda p: (p.start, p.end))

    def _away_period(self, day: date) -> AwayPeriod | None:
        iso = day.isoformat()
        return next((p for p in self.away_periods() if p.start <= iso <= p.end), None)

    def _day_label(self, d: date) -> str:
        """ "Sep 30", with the year when it is not this one."""
        return f"{d:%b} {d.day}" + ("" if d.year == self.now().year else f", {d.year}")

    def away_add(self, start: date | str, end: date | str, note: str = "", who: str | None = None) -> tuple[bool, str]:
        """Schedule an away period of whole days, for the whole site: it covers each storyline that is set up for Away, and it
        is refused only when none is. One that touches or overlaps others is joined with them."""
        try:
            start = date.fromisoformat(start) if isinstance(start, str) else start
            end = date.fromisoformat(end) if isinstance(end, str) else end
        except ValueError:
            return False, "Dates must be YYYY-MM-DD"
        s = self.settings()
        cfg, _, problem = self._away_setup(s)
        if not cfg and not self._away_elsewhere():
            return False, f"Away mode is not set up yet ({problem}). Set it up in Cadence under Settings → Away mode."
        today = self.now().date()
        if end < start:
            return False, "The end date is before the start date"
        if end < today:
            return False, "That period is already in the past"
        if (end - start).days >= MAX_AWAY_DAYS:
            return False, f"That is too long: a period can be at most {MAX_AWAY_DAYS} days"
        notes = [note.strip()] if note.strip() else []
        for p in self.away_periods():
            ps, pe = date.fromisoformat(p.start), date.fromisoformat(p.end)
            if ps <= add_days(end, 1) and pe >= add_days(start, -1):
                start, end = min(start, ps), max(end, pe)
                if p.note and p.note not in notes:
                    notes.append(p.note)
                self.store.delete(KIND_AWAY, p.id)
        period = AwayPeriod(
            id=uuid.uuid4().hex[:10],
            start=start.isoformat(),
            end=end.isoformat(),
            note="; ".join(notes),
            created_at=self.now().isoformat(),
            created_by=who,
        )
        self.store.put(KIND_AWAY, period.id, period.model_dump())
        if start <= today:
            message = f"Away is on until {self._day_label(end)}"
        else:
            message = f"Away from {self._day_label(start)} to {self._day_label(end)}"
        own = sum(
            1
            for raw in self.store.list_range(KIND_PLAN, start.isoformat(), end.isoformat())
            if raw.get("template_id") or raw.get("chapters") is not None
        )
        if own and cfg:  # (a storyline that is not set up has no away lights on any day)
            days = "1 day in it has" if own == 1 else f"{own} days in it have"
            message += f". {days} a hand-picked template or chapters: on those too, the away lights return whenever the building is quiet"
        self._say_for_site("info", "away", message, {"period": period.model_dump(), "user_id": who})
        self._every_days_stale()
        self.wake()
        return True, message

    def away_remove(self, period_id: str) -> tuple[bool, str]:
        raw = self.store.get(KIND_AWAY, period_id) if period_id else None
        if not raw:
            return False, "No such away period"
        p = AwayPeriod(**raw)
        self.store.delete(KIND_AWAY, period_id)
        message = f"Away period {self._day_label(date.fromisoformat(p.start))} to {self._day_label(date.fromisoformat(p.end))} removed"
        self._say_for_site("info", "away", message, {"period": raw})
        self._every_days_stale()
        self.wake()
        return True, message

    def away_end(self) -> tuple[bool, str]:
        """End the period that is running now, for the whole site: each storyline it covers hands its lights back on its next
        tick. Periods still to come are kept."""
        period = self._away_period(self.now().date())
        if not period:
            return False, "Away mode is not on"
        self.store.delete(KIND_AWAY, period.id)
        self._say_for_site("info", "away", "Away ended early", {"period": period.model_dump()})
        if self.away:
            self._away_event("ended", "ended early")
        self._every_days_stale()
        self.wake()
        return True, "Away ended"

    async def away_go(self) -> tuple[bool, str]:
        """Go to the away lights now, for someone on their way out: the sensors are ignored for a while. In every storyline
        that has a visit; the answer is the first one's, this storyline's own when it has one."""
        engines = (self, *self.others())
        visited = [eng for eng in engines if eng.away and eng.away.state == "visit"]
        if not visited:
            return (True, "Already on the away lights") if any(eng.away for eng in engines) else (False, "Away mode is not on")
        for eng in visited:
            eng._away_go = True  # taken on its next tick
        minutes = visited[0].settings().away.fade_back_minutes
        return True, f"Going to the away lights over {minutes:g} min" if minutes >= 1 else "Going to the away lights"

    async def _away_command(self, data: dict, who: str | None) -> tuple[bool, str]:
        """The `away` command. action: add (the default; start, and end / until / days), remove (period_id),
        end (the period running now) or now (go to the away lights at once)."""

        def given(key: str) -> Any:
            v = data.get(key)  # the Home Assistant script sends '' for every field left blank
            return None if v is None or (isinstance(v, str) and not v.strip()) else v

        detail = {"command": "away", "data": data, "user_id": who}

        def refuse(message: str) -> tuple[bool, str]:
            self._log("warning", "command", f"Away command refused: {message}", detail)
            return False, message

        action = str(given("action") or "add").strip().lower()
        async with self._lock:
            if self._removed:  # its storyline went while this waited: the periods are the site's, and are left alone
                return False, "This storyline was removed"
            today = self.now().date()
            if action == "add":
                start, end = today, None
                try:
                    if given("start") is not None:
                        start = date.fromisoformat(str(given("start")).strip()[:10])
                    last = given("end") if given("end") is not None else given("until")
                    if last is not None:
                        end = date.fromisoformat(str(last).strip()[:10])
                except ValueError:
                    return refuse("Start and end must be dates, YYYY-MM-DD")
                if end is None and given("days") is not None:
                    try:
                        days = float(given("days"))
                    except (TypeError, ValueError):
                        days = 0
                    if not math.isfinite(days) or days < 1:
                        return refuse(f"Days must be 1 or more, not {data.get('days')!r}")
                    end = add_days(start, math.ceil(days) - 1)
                if end is None:
                    return refuse("Away needs an end date: send end, until or days")
                ok, message = self.away_add(start, end, str(given("note") or ""), who)
            elif action == "remove":
                ok, message = self.away_remove(str(given("period_id") or given("id") or "").strip())
            elif action in ("end", "off", "cancel"):
                ok, message = self.away_end()
            elif action in ("now", "go"):
                ok, message = await self.away_go()
            else:
                return refuse(f"Unknown away action {action!r}")
            if not ok:
                return refuse(message)
            await self.tick()
            return True, message

    # ------------------------------------------------------------------ named conditions switched by hand
    def switch_condition(self, condition_id: str, day: date, value: bool | None, who: str | None = None) -> tuple[bool, str]:
        """Switch a named condition on (True) or off (False) by hand for `day`, for the whole site, or put it back to its own
        rules (None). Refused for a condition that does not exist and for a date more than a week before today (in the
        building's zone); none is too far ahead. A change is said once, in the site's main log; every storyline's engine
        judges with it from its next tick, today's day again (`_switch_step`). The same value again changes nothing."""
        named = self._named_conditions(self.settings())
        cond = named.get(condition_id)
        if cond is None:
            return False, f"Unknown condition '{condition_id}'"
        oldest = add_days(self.now().date(), -BY_HAND_KEPT_DAYS)
        if day < oldest:
            return False, f"{day.isoformat()} is more than {BY_HAND_KEPT_DAYS} days ago"
        how = "switched on by hand" if value else "switched off by hand" if value is False else "back to its own rules"
        message = f"{cond.name}: {how} for {self._day_label(day)}"
        if self.switches.switch(day.isoformat(), condition_id, value, oldest=oldest.isoformat(), known=set(named)):
            self._say_for_site("info", "condition", message, {"condition": condition_id, "date": day.isoformat(), "value": value, "user_id": who})
            self.wake()
        return True, message

    def switched_by_hand(self, first: date, last: date) -> dict[str, dict[str, bool]]:
        """What is switched by hand from `first` to `last`, by date, conditions that no longer exist left out."""
        named = self._named_conditions(self.settings())
        if not named:
            return {}
        out = {d: {cid: v for cid, v in ids.items() if cid in named} for d, ids in self.switches.between(first.isoformat(), last.isoformat()).items()}
        return {d: ids for d, ids in out.items() if ids}

    def _condition_command(self, data: dict, who: str | None) -> tuple[bool, str]:
        """The `condition` command: `id`, or the condition's `name` (matched exactly, and refused when two conditions share it)
        when no id is given; `date`, YYYY-MM-DD, today in the building's zone when not given (refused while that zone is not
        known yet); `value`: on, off, or auto (back to its own rules). A script's `on` and `off` written without quotes reach
        here as true and false, and are taken as on and off."""

        def given(key: str) -> Any:
            v = data.get(key)  # the Home Assistant script sends '' for every field left blank
            return None if v is None or (isinstance(v, str) and not v.strip()) else v

        detail = {"command": "condition", "data": data, "user_id": who}

        def refuse(message: str) -> tuple[bool, str]:
            self._log("warning", "command", f"Condition command refused: {message}", detail)
            return False, message

        if given("id") is not None:
            cid = str(given("id")).strip()
        elif given("name") is not None:
            name = str(given("name"))
            ids = [n.id for n in self.settings().named_conditions if n.name == name]
            if not ids:
                return refuse(f"Unknown condition '{name}'")
            if len(ids) > 1:
                return refuse(f"Two conditions are called '{name}': send the id of the one you mean")
            cid = ids[0]
        else:
            return refuse("Send the condition's id or name")
        raw = given("value")
        values = {"on": True, "off": False, "auto": None}
        if isinstance(raw, bool):
            value = raw
        elif isinstance(raw, str) and raw.strip().lower() in values:
            value = values[raw.strip().lower()]
        elif raw is None:
            return refuse("value is missing: send on, off or auto")
        else:
            return refuse(f"value must be on, off or auto, not {raw!r}")
        if given("date") is not None:
            try:
                day = date.fromisoformat(str(given("date")).strip())
            except ValueError:
                return refuse(f"date must be YYYY-MM-DD, not {data.get('date')!r}")
        elif self._place is None:
            return refuse("The building's place is not known yet, so today cannot be told: send a date")
        else:
            day = self.now().date()
        ok, message = self.switch_condition(cid, day, value, who)
        return (True, message) if ok else refuse(message)

    async def _away_step(self, moment: Moment) -> dict | None:
        """Advance away lights / a visit / fading back. Returns how the building should change template right
        now ({fade_seconds, prefix}), which the tick carries out like any other template change, else None."""
        day, s, now = moment.day, moment.s, moment.now
        cfg, _, problem = self._away_setup(s)
        period = self._away_period(day)
        self._away_on = bool(cfg and period)
        self._away_members = self._sensor_members(cfg.sensor, s) if cfg and period else set()
        if period and not cfg and (self.primary or s.away.template_id):  # (another storyline with no Away template: not covered)
            if self._away_warned != problem:
                self._away_warned = problem
                self._log("warning", "away", f"Away is scheduled but {problem}; it is not running")
        else:
            self._away_warned = None
        go, self._away_go = self._away_go, False
        a = self.away
        if not self._away_on:
            return self._away_finish(s, day, "the period is over" if not period else str(problem)) if a else None
        if not self.ha.connected.is_set() or not self._auto_state(day, s, self.plan(day), now, away=True)[0]:
            return None  # Cadence is not driving the building: the period keeps its place until it is

        st = self._sensor_state(cfg.sensor, s)
        on = True if st == "on" else False if st == "off" else None
        iso = now.isoformat()
        fade = cfg.fade_back_minutes * 60
        until = self._day_label(date.fromisoformat(period.end))
        if a is None:
            if on:
                cause = self._seen_by(cfg.sensor, s)
                self.away = AwayRuntime(state="visit", since=iso, last_activity=iso, cause=cause)
                self._log("info", "away", f"Away until {until}: someone is here ({cause}); the away lights come up once it has been quiet")
                self._persist_runtime()
                self._away_event("visit", cause)  # the away lights wait for them to leave
                return None
            self.away = AwayRuntime(state="away", since=iso, last_activity=iso)
            self._log("info", "away", f"Away until {until} → away lights")
            self._persist_runtime()
            self._away_event("started")
            return {"fade_seconds": fade, "prefix": "Away → "}

        if on is None and not a.sensor_down:
            a.sensor_down = True
            self._log("warning", "away", "The Away sensor is unavailable; the building stays as it is until it is back")
            self._persist_runtime()
        elif on is not None and a.sensor_down:
            a.sensor_down = False
            if a.state == "visit":
                a.last_activity = iso
            self._log("info", "away", "The Away sensor is back")
            self._persist_runtime()
        self._sensor_trouble("away", on is None, now)

        if a.state == "visit":
            if go:
                self._log("info", "away", "Going to the away lights now, as asked")
                return self._away_return(a, now, fade, leaving=True)
            if on:
                a.last_activity = iso
                if self._away_saved is None or (now - datetime.fromisoformat(self._away_saved)).total_seconds() >= 60:
                    self._persist_runtime()
                return None
            if on is None:
                return None
            limit = timeout_minutes(cfg.timeouts, now.time())
            if now >= datetime.fromisoformat(a.last_activity) + timedelta(minutes=limit):
                over = f" over {cfg.fade_back_minutes:g} min" if fade >= MIN_LUTRON_FADE_S else ""
                self._log("info", "away", f"Quiet for {limit:g} min → back to the away lights{over}")
                return self._away_return(a, now, fade, leaving=False)
            return None

        # on away lights, or on the way back to them
        leaving = bool(a.exit_until and now < datetime.fromisoformat(a.exit_until))
        if on and not leaving:
            cause = self._seen_by(cfg.sensor, s)
            a.state, a.since, a.last_activity, a.cause, a.fade_ends, a.exit_until = "visit", iso, iso, cause, None, None
            self._log("info", "away", f"Away: someone is here ({cause})")
            self._persist_runtime()
            self._away_event("visit", cause)
            return {"fade_seconds": 0.0, "prefix": f"Someone is here ({cause}) → "}
        if a.state == "returning" and (a.fade_ends is None or now >= datetime.fromisoformat(a.fade_ends)):
            a.state, a.since, a.fade_ends = "away", iso, None
            self._persist_runtime()
        return None

    def _away_return(self, a: AwayRuntime, now: datetime, fade: float, *, leaving: bool) -> dict:
        a.state, a.since, a.cause = "returning", now.isoformat(), ""
        a.fade_ends = (now + timedelta(seconds=fade + LAND_MARGIN_S)).isoformat()
        a.exit_until = (now + timedelta(seconds=max(fade, AWAY_EXIT_GRACE_S))).isoformat() if leaving else None
        self._persist_runtime()
        self._away_event("returning")
        # Not a `transition`: the fade back has its own state (`returning`, the `fading` band), as the fade-off has.
        return {"fade_seconds": fade, "prefix": "Back to away lights → ", "transition": False}

    def _away_event(self, what: str, cause: str | None = None) -> None:
        """Journal a step of the away period. `marks["away_step"]` is the last step recorded, so a period
        ended early is one `ended`, not a second one when the next tick hands the building back."""
        if not self._journal_live:
            return
        marks = self.journal.marks
        if what == "ended" and marks.get("away_step") == "ended":
            return
        marks["away_step"] = what
        self._event("away", what=what, cause=cause)

    def _away_finish(self, s: Settings, day: date, why: str) -> dict | None:
        """The away period is over (or can no longer run): hand the building back to the day's own template."""
        a, self.away = self.away, None
        self._log("info", "away", f"Away ended: {why}")
        self._persist_runtime()
        if a is not None:
            self._away_event("ended", why)
        if a is None or a.state == "visit":
            return None  # someone is there, on the day's own template already
        if self._presence_config(self._template_for(day, s), self.plan(day), s):
            return None  # the day runs only when occupied: its own timeout takes the lights off an empty building
        return {"fade_seconds": s.away.fade_back_minutes * 60, "prefix": "Away ended → "}

    def _away_status(self, s: Settings, now: datetime, day: date) -> dict:
        """Away mode for the status entity, the cards and the app: whether it is set up, the queue of
        periods, and where the running period stands."""
        cfg, tmpl, problem = self._away_setup(s)
        today = day.isoformat()
        periods = self.away_periods()
        a = self.away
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
            sensor=self._sensor_label(cfg.sensor, s),
            timeout_minutes=limit,
            fade_back_minutes=cfg.fade_back_minutes,
        )
        period = next((p for p in periods if p.start <= today <= p.end), None)
        if not a or not period:
            return out
        normal = self._template_for(day, s)
        active = self._sensor_state(cfg.sensor, s) == "on"
        back_at = None
        if a.state == "visit" and not active and not a.sensor_down:
            back_at = (datetime.fromisoformat(a.last_activity) + timedelta(minutes=limit)).isoformat()
        out.update(
            since=a.since,
            period={"id": period.id, "start": period.start, "end": period.end, "note": period.note},
            until=midnight(add_days(date.fromisoformat(period.end), 1), self.tz).isoformat(),
            # what someone walking in gets today: the day's own template (None on a day with its own chapters)
            normal_template=normal.name if normal else None,
            normal_template_id=normal.id if normal else None,
            normal_template_kind=self._decide(day, s, self.plan(day))["kind"],  # custom, rule, default, own or none
            sensor_active=active,
            sensor_down=a.sensor_down,
            back_at=back_at,  # when the away lights return if it stays quiet
            fade_ends_at=a.fade_ends if a.state == "returning" else None,
            cause=a.cause,
        )
        return out

    def away_view(self) -> dict:
        """Away mode as the app's Settings page shows it."""
        now = self.now()
        return self._away_status(self.settings(), now, now.date())

    # ------------------------------------------------------------------ manual controls
    async def manual_apply(self, chapter_id: str | None, variant_key: str | None) -> bool:
        """Apply a look by hand. With no chapter named, or the id of the one running, it goes to the chapter running at this
        moment (`_what_runs`), with its row and its day: after midnight that can be yesterday's, though today has one of the
        same id. Any other id is one of today's. False: there is nothing to apply."""
        async with self._lock:
            moment = Moment(self.settings(), self.now())
            day, s, now = moment.day, moment.s, moment.now
            found = self._what_runs(moment, *self._resolve(day, s, live=True))
            run = self._running
            if chapter_id and (run is None or chapter_id != run.chapter.id):
                # (The default is not started by hand while a chapter runs: its id is not among the day's chapters.)
                tmpl, _, chapters = self._resolve(day, s, live=True)
                row = next((r for r in chapters if r.chapter_id == chapter_id), None)
                ch = next((c for c in self._chapters_for(day, s, live=True) if c.id == chapter_id), None)
                run = Running(ch, row, day, carried=False, of_the_night=False) if row is not None and ch is not None else None
                if run is not None and run.row.pending_condition:
                    # Manually starting a waiting chapter counts as its trigger and releases any hold on it.
                    if run.row.held_by and self.active_hold:
                        hday = day if self.active_hold["chapter_id"] in {c.id for c in tmpl.chapters} else add_days(day, -1)
                        self.released[self._ck(hday, self.active_hold["chapter_id"])] = now.isoformat()
                    else:
                        self.triggered[self._ck(day, chapter_id)] = now.isoformat()
                    run.row.start = now.isoformat()
            if run is None:
                return False
            self.release_hold("released by manual apply", "other")
            self._resumed = None  # the look picked by hand stands: no look put back after a Resume just before it
            if self.presence:
                # A look applied by hand counts as someone being there: the timeout starts from now.
                self._presence_in_use(now, "a look was applied by hand")
            ctx = {**self._sky_ctx(self.sky.state), "motion": True if self.presence else None, "asleep": None, "occupied": None}
            variant = self.choose_variant(run.chapter, variant_key or run.row.forced_variant, ctx, run.day, s)
            # Starting a chapter by hand starts its music too (and tries again music that was refused). Picking one of
            # its looks is a change of look: the music is left alone if it is this chapter's that is on.
            music = "once" if variant_key else "run"
            await self.apply(found.today, run, variant, entering_chapter=True, ctx=ctx, manual=True, music=music)
            self.wake()
            return True

    async def test_scene(self, scene: CadenceScene) -> None:
        """Fire one Cadence Scene right now, outside the schedule (respects dry run)."""
        self._log("info", "scene", f"Test: firing '{scene.name}'", {"scene_id": scene.id, "dry_run": self.is_dry_run()})
        await self.exec.stop_lutron_fades()
        if self.transition:
            self.transition = None
            self._persist_runtime()
        try:
            with self.exec.deliberate():  # as the scene's own press below
                self.lamps.try_now(self._lamp_targets([scene]))
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the rest of the test
            self._lamps_broke(exc)
        with self.exec.deliberate():  # someone's press: a change it makes is theirs, not a look Cadence applied
            leds = await self.exec.apply_scene(scene)
        until = time.time() + self.settings().override_grace_seconds
        for led in leds:
            if not self.ha.is_on(led):
                self.expected_leds[led] = ("on", until)
        self.wake()

    def set_auto_override(self, mode: str) -> None:
        self.auto_override = mode
        self.auto_override_date = self.now().date().isoformat()
        self._persist_runtime()
        self._log("info", "auto", f"Auto mode override set to {mode} for today")
        self.wake()

    # ------------------------------------------------------------------ spotify
    def spotify_entity(self, s: Settings | None = None) -> str | None:
        s = s or self.settings()
        if s.spotify_entity:
            return s.spotify_entity
        for eid, st in self.ha.states.items():
            if eid.startswith("media_player.") and "sp_user_id" in (st.get("attributes") or {}):
                return eid
        return None

    async def spotify_search(self, query: str, kind: str, limit: int = 12) -> list[dict]:
        """Search playlists / albums / artists through the SpotifyPlus integration (read-only)."""
        eid = self.spotify_entity()
        if not eid:
            raise RuntimeError("no SpotifyPlus media_player configured (Settings → System → Connections)")
        service = {"playlist": "search_playlists", "album": "search_albums", "artist": "search_artists"}.get(kind)
        if not service:
            raise ValueError("type must be playlist, album or artist")
        res = await self.ha.call_service(
            "spotifyplus", service, data={"entity_id": eid, "criteria": query, "limit_total": max(1, min(limit, 50))}, return_response=True
        )
        body = (res or {}).get("response") or {}
        items = ((body.get("result") or {}).get("items")) or []
        out: list[dict] = []
        for it in items:
            if not it:
                continue
            images = it.get("images") or []
            if kind == "playlist":
                sub = (it.get("owner") or {}).get("display_name") or ""
                extra = f"{it.get('tracks', {}).get('total', '')} tracks" if isinstance(it.get("tracks"), dict) else ""
            elif kind == "album":
                sub = ", ".join(a.get("name", "") for a in it.get("artists") or [])
                extra = str(it.get("release_date") or "")[:4]
            else:
                sub = ", ".join((it.get("genres") or [])[:3])
                extra = f"{(it.get('followers') or {}).get('total', '')} followers" if it.get("followers") else ""
            out.append(
                {
                    "uri": it.get("uri"),
                    "name": it.get("name"),
                    "type": kind,
                    "subtitle": sub,
                    "extra": extra,
                    "image": images[-1].get("url") if images else None,  # smallest image last
                    "image_large": images[0].get("url") if images else None,
                }
            )
        return [o for o in out if o["uri"]]

    # ------------------------------------------------------------------ status
    def _emit_status_soon(self) -> None:
        self.wake()

    def _build_status(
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
        auto_active: bool,
        auto_reason: str,
    ) -> EngineStatus:
        day, s = t.day, t.s
        current = run.row if run is not None else None
        scenes = self.scenes()
        chosen = [scenes[sid] for sid in (variant.scene_ids if variant else []) if sid in scenes]
        decision = self._decide(day, s, self.plan(day))
        if self._away_look():
            period = self._away_period(day)
            until = f" until {self._day_label(date.fromisoformat(period.end))}" if period else ""
            decision = {"kind": "away", "reason": f"Away mode{until}"}
        sun_attrs = (self.ha.states.get("sun.sun") or {}).get("attributes") or {}
        sunrise = sunset = None
        if self.sun:
            sr = self.sun.event(day, "sunrise")
            ss = self.sun.event(day, "sunset")
            sunrise = sr.isoformat() if sr else None
            sunset = ss.isoformat() if ss else None
        fading = [
            {"led": led, "want": want, "until": datetime.fromtimestamp(until, self.tz).isoformat()}
            for led, (want, until) in self.expected_leds.items()
            if want == "on"
        ]
        sky = self.sky_reading
        return EngineStatus(
            ha_connected=self.ha.connected.is_set(),
            dry_run=self.is_dry_run(),
            now=t.now.isoformat(),
            timezone=str(self.tz),
            auto_active=auto_active,
            auto_reason=auto_reason,
            auto_override=self.auto_override if self.auto_override_date == day.isoformat() else "none",  # type: ignore[arg-type]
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
                    datetime.fromtimestamp(self.motion_last_on[motion_entity], self.tz).isoformat()
                    if motion_entity and motion_entity in self.motion_last_on
                    else None
                ),
            },
            asleep=t.asleep,
            occupied=occupied,
            hold=self.hold,
            paused=self.paused.shown() if self.paused is not None else None,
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
            last_apply=self.applied,
            hand_change=self.hand_change,
        )

    def _night_at_change(self, current: ResolvedChapter | None, src_iso: str, night: Night | None = None, day: date | None = None) -> None:
        """A change the schedule makes to or from the default ends the night for the lamps left alone (by day, too, under
        the default): the default taking over, and a chapter starting while the default is current. It ends whether the
        new chapter's look is sent now or only noted (an empty building), once, as the tick first finds the new chapter
        current. A look applied by hand neither ends nor begins a night, nor does the tick's return from it to the chapter
        the schedule has current: the change is judged against the chapter the tick last found current, never against
        what was last applied. Sends nothing. Never for a day with no default: neither chapter is a default. Nothing on a
        tick before Home Assistant has ever said where the building is (a first start): the clock is UTC then, and the
        chapter it finds is not the building's, so it is neither noted nor judged.

        With a start marked after midnight (a *tail*) in today's list or yesterday's (`night`, what the night's step found;
        None for a day and a day before that mark nothing, which end it as above), a tail's start never ends a night, and a
        day's night begins at its first own chapter and runs until its last tail. Before that first chapter all is as
        above: the first chapter starting under the default ends the night. From it, while a tail of the day of the chapter
        before is still to come (last night's, `night.owns`; today's, before midnight, one tomorrow lets run,
        `night.keeps`), neither the default taking over nor a later chapter of that same day (its own, or the night's
        default after midnight, dated by that day) ends it. With none of that day to come, all is as above again; and a
        chapter of a later day starting under the default ends it. A day with only tails has no first chapter: nothing
        but the default after its last tail ends its night. When a day's first own chapter started is read from the lists
        and the clock (`night.first`, `night.yfirst`), so a restart at any hour reads the same."""
        if current is None or self._place is None:
            return  # (nothing current is no change: the next chapter is judged against the last one current)
        now_on, before = (src_iso, current.chapter_id), self._night_seen
        self._night_seen = now_on  # (in memory only: the first tick after a start ends no night)
        if before is None or before == now_on or not (_is_default(current.chapter_id) or _is_default(before[1])):
            return
        if night is not None and day is not None:
            if current.tail:
                return  # (a tail's start never ends a night)
            # When the night of the chapter before began (its day's first own chapter's start), and whether a tail of that
            # day is still to come: the night's gaps and later chapters keep it only from the one and while the other.
            began = {day.isoformat(): night.first, add_days(day, -1).isoformat(): night.yfirst}.get(before[0])
            to_come = (night.owns and before[0] == add_days(day, -1).isoformat()) or (night.keeps and before[0] == day.isoformat())
            if began is not None and to_come:
                if _is_default(current.chapter_id):
                    return  # (a gap inside the night)
                if current.day == before[0] and current.start is not None and datetime.fromisoformat(current.start) > began:
                    return  # (a later chapter of the same day)
        try:
            self.lamps.end_night()
        except Exception as exc:  # noqa: BLE001 — the lamps must never stop the tick
            self._lamps_broke(exc)

    def _beneath_status(self, beneath: Beneath) -> None:
        """The default on the status: `beneath` names the day's default; while the default runs, the chapter
        is marked as it (`beneath: True`); while a chapter whose end comes first runs, the next chapter is the default."""
        st = self.last_status
        if st is None:
            return
        st.beneath = beneath.info
        if beneath.running is not None and st.chapter is not None:
            st.chapter["beneath"] = True
        if beneath.next is not None:
            st.next_chapter = dict(beneath.next)

    # ------------------------------------------------------------------ day plan operations
    def _snapshot_chapters(self, day: date, s: Settings, plan: DayPlan | None) -> tuple[list[Chapter], list]:
        """The chapters a day effectively runs, as standalone copies, with start/enabled overrides folded in.
        Variant overrides are returned separately (a Chapter has no forced-variant field)."""
        chapters = [c.model_copy(deep=True) for c in self._chapters_for(day, s)]
        overrides = list(plan.chapter_overrides) if plan else []
        by_id = {o.chapter_id: o for o in overrides}
        for c in chapters:
            o = by_id.get(c.id)
            if not o:
                continue
            if o.start is not None:
                c.start = o.start.model_copy(deep=True)
            if o.enabled is not None:
                c.enabled = o.enabled
        ids = {c.id for c in chapters}
        keep = [o.model_copy(update={"start": None, "enabled": None}) for o in overrides if o.variant_key and o.chapter_id in ids]
        return chapters, keep

    def detach_day(self, day: date, *, force_occupied: bool = True) -> DayPlan:
        """Give a day its own copy of the chapters it currently follows. Idempotent. The copy belongs to
        this date only: it is not a template and nothing else can reference it."""
        plan = self.plan(day) or DayPlan(date=day.isoformat())
        if plan.chapters is None:
            s = self.settings()
            if force_occupied and not self._occupancy(day, s, plan)[0]:
                plan.occupied = True  # refining a day that runs nothing: it now counts as occupied
                self.store.put(KIND_PLAN, plan.date, plan.model_dump())
            chapters, keep = self._snapshot_chapters(day, s, plan)
            tmpl = self._template_for(day, s)
            plan.presence = tmpl.presence.model_copy(deep=True) if tmpl and tmpl.presence else None
            plan.default_chapter = tmpl.default_chapter if tmpl else None
            plan.unnamed_lamps = tmpl.unnamed_lamps if tmpl else None
            plan.chapters = chapters
            plan.chapter_overrides = keep
            plan.extra_chapters = []
            self.store.put(KIND_PLAN, plan.date, plan.model_dump())
            self._log("info", "plan", f"{plan.date} now runs its own chapters", {"date": plan.date, "chapters": len(chapters)})
            self.days_stale()
            self.wake()
        return plan

    def reset_day(self, day: date) -> DayPlan | None:
        """Drop a day's own chapters, tweaks and any rule decision so rules and the default decide it again.
        Keeps occupancy, auto, notes; but what today's dropped decision set is remembered (`_reset_set`): when the scan takes
        the day again, it takes that back where the day still holds it (`_take_back`) before it applies its own rule's, so a
        later replacement can take that back. When no rule takes the day again, they stay, as before."""
        plan = self.plan(day)
        if not plan:
            return None
        if plan.decision is not None and day == self.now().date():
            self._reset_set = (plan.date, dict(plan.decision.set))
        plan.chapters = None
        plan.extra_chapters = []
        plan.chapter_overrides = []
        plan.decision = None
        plan.presence = None
        plan.default_chapter, plan.unnamed_lamps = None, None
        if self._plan_is_empty(plan):
            self.store.delete(KIND_PLAN, plan.date)
            plan = None
        else:
            self.store.put(KIND_PLAN, plan.date, plan.model_dump())
        self._log("info", "plan", f"{day.isoformat()} back on its template", {"date": day.isoformat()})
        self.days_stale()
        self.wake()
        return plan

    def set_occupied(self, day: date, value: bool | None) -> DayPlan | None:
        plan = self.plan(day) or DayPlan(date=day.isoformat())
        plan.occupied = value
        if self._plan_is_empty(plan):
            self.store.delete(KIND_PLAN, plan.date)
            plan = None
        else:
            self.store.put(KIND_PLAN, plan.date, plan.model_dump())
        how = "forced on" if value else "forced off" if value is False else "automatic"
        self._log("info", "plan", f"{day.isoformat()} occupancy: {how}", {"date": day.isoformat()})
        self.days_stale()
        self.wake()
        return plan

    def copy_day(self, source: date, targets: list[date]) -> list[DayPlan]:
        """Paste one day's chapters (and its auto-mode choice) onto other days. Targets become detached
        and forced occupied; their notes and any explicit template choice are left alone."""
        s, src_plan = self.settings(), self.plan(source)
        chapters, keep = self._snapshot_chapters(source, s, src_plan)
        src_tmpl = self._template_for(source, s)
        src_presence = src_plan.presence if src_plan and src_plan.chapters is not None else (src_tmpl.presence if src_tmpl else None)
        src_own = src_plan is not None and src_plan.chapters is not None
        src_default = src_plan.default_chapter if src_own else (src_tmpl.default_chapter if src_tmpl else None)
        src_lamps = src_plan.unnamed_lamps if src_own else (src_tmpl.unnamed_lamps if src_tmpl else None)
        out: list[DayPlan] = []
        for t in targets:
            if t == source:
                continue
            plan = self.plan(t) or DayPlan(date=t.isoformat())
            plan.chapters = [c.model_copy(deep=True) for c in chapters]
            plan.chapter_overrides = [o.model_copy() for o in keep]
            plan.extra_chapters = []
            plan.presence = src_presence.model_copy(deep=True) if src_presence else None
            plan.default_chapter, plan.unnamed_lamps = src_default, src_lamps
            plan.occupied = True
            if src_plan:
                plan.auto = src_plan.auto
                plan.auto_windows = [w.model_copy() for w in src_plan.auto_windows]
            self.store.put(KIND_PLAN, plan.date, plan.model_dump())
            out.append(plan)
        detail = {"source": source.isoformat(), "targets": [p.date for p in out]}
        self._log("info", "plan", f"Copied {source.isoformat()} onto {len(out)} day(s)", detail)
        self.days_stale()
        self.wake()
        return out

    @staticmethod
    def _plan_is_empty(p: DayPlan) -> bool:
        return (
            p.chapters is None
            and not p.template_id
            and not p.chapter_overrides
            and not p.extra_chapters
            and p.auto == "default"
            and p.occupied is None
            and not p.notes
            and p.decision is None
        )

    # ------------------------------------------------------------------ planner support
    def preview_template(self, t: Template, day: date) -> dict:
        """A template that may not be saved, laid out on `day` as the Planner would draw it from that template alone:
        its chapters joined with the stored shared chapters, with their start times, their ends and their music, and the
        default it names (`beneath`: {id, name, color}, or None when it names none or a chapter that is gone). Writes and
        says nothing."""
        s = self.settings()
        template = Template(**join(t.model_dump(), self.store.chapter_defs()))
        chapters = resolve_day(day, template, None, s, self.tz, self.sun)
        for r in chapters:  # sensors by the names the Planner shows them by, as in _resolve
            if r.start_entity:
                r.start_entity = self._sensor_label(r.start_entity, s)
            if r.hold:
                r.hold["label"] = self._sensor_label(r.hold.get("entity_id"), s)
        self._enrich_music(chapters, {c.id: c for c in template.chapters}, day, s)
        sr = self.sun.event(day, "sunrise") if self.sun else None
        ss = self.sun.event(day, "sunset") if self.sun else None
        return {
            "date": day.isoformat(),
            "chapters": chapters,
            "sunrise": sr.isoformat() if sr else None,
            "sunset": ss.isoformat() if ss else None,
            # the default the draft names (else the storyline's), read from the stored chapters
            "beneath": self._beneath_of(self._pick_from(None, None, lambda: t), s),
        }

    def _night_carry_over(self, day: date, rows: list[ResolvedChapter], ych: list[ResolvedChapter], *, runs_default: bool) -> CarryOver | None:
        """What the Planner draws carried into `day` when its rows, or the day before's, hold a row marked after midnight: the
        row of the day before that covers 00:00 (`of_the_night`, so a tail only when it starts at 00:00), until the first of
        its end (a waiting end not come, its hard latest), the night's next row after midnight and the day's first chapter of
        its own. What is carried is the tick's rule (`runs_on_into`); `runs_default`: the day has a default. Where a day and
        the day before mark nothing, the caller reads it, by the same rule."""
        mid = midnight(day, self.tz)
        own = [r for r in rows if not r.tail]
        runs_own = any(r.enabled for r in own)
        yrows = [r for r in ych if not r.tail or runs_own or has_own_end(r)]
        bound = min((datetime.fromisoformat(r.start or r.nominal) for r in own if r.enabled), default=None)
        # (a chapter that waits for its condition counts from the time it is armed at, as the days' other readings do)
        known = [r.model_copy(update={"start": r.start or r.nominal}) for r in yrows if r.enabled]
        yl = of_the_night(known, mid, bound)
        if yl is None or not runs_on_into(rows, yl, runs_default=runs_default):
            return None
        if bound is not None and bound <= mid:
            return None
        ahead = next_of_the_night(yrows, mid, bound)
        stops = [bound, datetime.fromisoformat(ahead.start or ahead.nominal) if ahead is not None else None]
        until = carried_until(yl, min((x for x in stops if x is not None), default=None))
        if until is not None and until <= mid:
            return None  # it ended last night: nothing runs on into this day
        return CarryOver(chapter_id=yl.chapter_id, name=yl.name, color=yl.color, until=until.isoformat() if until else None)

    @staticmethod
    def _day_picks(cond: NamedCondition, titles: Mapping[str, list[str] | None], by_hand: bool | None) -> list[DayPick]:
        """The calendar picks for a condition on one day (`titles`: `_pick_titles`), each with whether the condition goes by it:
        none while it is switched in the app (`by_hand`)."""
        picks = condition_picks(cond, titles)
        goes_by = winning_pick(picks) if by_hand is None else None
        return [DayPick(on=p.on, title=p.title, calendar=p.calendar, used=p is goes_by) for p in picks]

    async def day_views(self, start: date, end: date) -> list[DayView]:
        s = self.settings()
        per_day = await self.fetch_events(start, end)  # each calendar's events by day; a calendar not read shows none
        out: list[DayView] = []
        d = start
        today = self.now().date()
        periods = self.away_periods() if self._away_setup(s)[0] else []  # only days Away will really run on
        while d <= end:
            tmpl, plan, chapters = self._resolve(d, s, with_music=True)
            if d == today and self.last_status is not None and not self._away_look():
                # today reflects live holds/triggers: its own rows, then the rows marked after midnight that start tomorrow
                chapters = [*self.last_status.timeline, *self.last_status.after_midnight]
            chapters = [*(r for r in chapters if not r.tail), *(r for r in chapters if r.tail)]  # a day's tails come after its own rows
            mode, wins = auto_windows_for(d, s, plan)
            sr = self.sun.event(d, "sunrise") if self.sun else None
            ss = self.sun.event(d, "sunset") if self.sun else None
            carry = None
            _, _, ych = self._resolve(add_days(d, -1), s)
            pick = self._pick_from(None, plan, lambda tmpl=tmpl: tmpl)
            beneath = self._beneath_of(pick, s)  # the day's own template's default, the day's own, or the storyline's
            marked = has_tails(ych) or has_tails(chapters)
            if marked:  # a night with a row marked after midnight: its own reading (nothing else reads it)
                carry = self._night_carry_over(d, chapters, ych, runs_default=beneath is not None)
            else:
                ystarted = [r for r in ych if r.enabled and (r.start or r.nominal)]
                yl = ystarted[-1] if ystarted else None
                if yl is not None and runs_on_into(chapters, yl, runs_default=beneath is not None):
                    first = min((datetime.fromisoformat(r.start or r.nominal) for r in chapters if r.enabled), default=None)
                    until = carried_until(yl, first)
                    if until is None or until > midnight(d, self.tz):  # (else it ended last night, or a chapter starts at 00:00)
                        carry = CarryOver(chapter_id=yl.chapter_id, name=yl.name, color=yl.color, until=until.isoformat() if until else None)
            occ, why = self._occupancy(d, s, plan)
            dec = self._decide(d, s, plan)
            read = self._day_read(d, s, connected_only=d == today)
            titles = self._pick_titles(read.known, s)
            conditions = [
                DayCondition(id=n.id, name=n.name, answer=ANSWERS[ok], why=w, by_hand=hand, picks=self._day_picks(n, titles, hand))  # type: ignore[arg-type]
                for n, ok, w, hand in self._judge_named(d, s, read, live=d == today)
            ]
            says = self._calendar_says if d == today and dec["kind"] not in ("own", "custom") else None
            out.append(
                DayView(
                    date=d.isoformat(),
                    template_id=tmpl.id if tmpl else None,
                    template_name=tmpl.name if tmpl else None,
                    plan=plan,
                    chapters=chapters,
                    auto_windows=wins,
                    auto_mode=mode,
                    occupied=occ,
                    occupied_reason=why,  # type: ignore[arg-type]
                    detached=bool(plan and plan.chapters is not None),
                    template_kind=dec["kind"],
                    template_reason=dec["reason"],
                    rule_id=dec.get("rule_id"),
                    rule_name=dec.get("rule_name"),
                    decided=bool(dec.get("decided")),
                    predicted=bool(dec.get("predicted")),
                    conflicts=dec.get("conflicts", []),
                    pending_rules=dec.get("pending", []),
                    events=[ev for evs in per_day.get(d.isoformat(), {}).values() if evs for ev in evs],
                    sunrise=sr.isoformat() if sr else None,
                    sunset=ss.isoformat() if ss else None,
                    carry_over=carry,
                    away=any(p.start <= d.isoformat() <= p.end for p in periods),
                    beneath=beneath,
                    conditions=conditions,
                    open_until=self._open_until(d, today, s, plan, dec),
                    calendar_says=says[1] if says is not None and says[0] == d.isoformat() else "",
                )
            )
            d = add_days(d, 1)
        return out
