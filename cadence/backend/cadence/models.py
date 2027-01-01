"""Cadence domain model.

Vocabulary
----------
* **Cadence Scene** — a named look for the building. Maps to one or more Home Assistant scenes
  (RA2 phantom-button scenes, native HA scenes for WiZ bulbs, ...). It carries no music.
  Each linked HA scene may name the RA2 keypad LED switch that lights when that scene is active,
  which is how Cadence tracks fades and detects manual changes.
* **Lamp** — any Home Assistant `light.` or `switch.` entity that is not a Lutron zone.
* **Lamp group** — a named set of lamps with one shared floor: the lowest brightness (percent) at which
  the lamps in it still work. A lamp belongs to at most one group.
* **Lamp scene** — a named look for lamps: a brightness (and optionally a colour) per lamp, plus an
  optional **tone**, the colour the whole scene is drawn in. A Cadence Scene lists the lamp scenes it uses.
* **Variant** — one of the sub-looks of a chapter ("Sunny", "Cloudy", "Dark", "Motion", ...),
  chosen by a condition on the outside world. A variant activates one or more Cadence Scenes.
* **Shared chapter** — one entry in a storyline's list of chapters: its name, variants, fade and music.
* **Chapter** — a block of the day with a start trigger (clock, sun, motion, asleep), its variants and its music.
  On a template it is a use of a shared chapter, placed with its own start, hold and on/off switch.
* **Chapter music** — what a chapter plays and how the zones are set, run once when the chapter comes on.
  It may hold **music choices**: other music for the days that pass their conditions (a date range, a weekday,
  a calendar event, a sensor). The first that matches is used; otherwise the chapter's own.
* **Template** — a full day's ordered list of chapters.
* **DayPlan** — per-date override: a different template, tweaked chapter starts, forced variants.
"""

from __future__ import annotations

import math
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_serializer, model_validator

HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
# A lamp scene's or lamp group's id: a slug, so a lamp scene's Home Assistant scene (`scene.cadence_lamps_<id>`) can be
# made with scene.create and found again by its entity id.
LAMP_ID = r"^[a-z0-9_]{1,64}$"


def _check_hhmm(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    if not HHMM.match(v):
        raise ValueError(f"expected HH:MM, got {v!r}")
    return v


# ----------------------------------------------------------------------------- scenes


class HAAction(BaseModel):
    """A raw Home Assistant service call for anything the built-in actions don't cover."""

    domain: str
    service: str
    target: dict | None = None
    data: dict | None = None
    label: str = ""


class SceneLink(BaseModel):
    entity_id: str  # scene.keypad_day_sunny, scene.lounge_lamps, ...
    led_entity: str | None = None  # switch.keypad_day_sunny_led — lit while active
    transition: float | None = None  # seconds, passed to scene.turn_on for HA-native scenes


MusicKind = Literal[
    "spotify_context",  # SpotifyPlus: play a playlist / album / artist context on a Spotify Connect device
    "volume_fade",  # ramp volume_level to `volume` over `minutes`
    "volume_set",
    "mute",
    "unmute",
    "source",
    "play_playlist",  # media_player.play_media with a Spotify (or other) URI
    "play",
    "pause",
    "stop",
    "service",  # arbitrary media_player service (e.g. spotifyplus.*)
]


class MusicAction(BaseModel):
    kind: MusicKind
    entity_id: str
    volume: float | None = Field(default=None, ge=0, le=1)
    from_volume: float | None = Field(default=None, ge=0, le=1)
    from_zero: bool = False  # fade: start from 0 instead of the current level
    minutes: float | None = Field(default=None, ge=0)
    label: str | None = None  # human name of the playlist / album / artist (display only)
    image: str | None = None  # cover art URL (display only)
    device: str | None = None  # spotify_context: Spotify Connect device name or id; None = active device
    source: str | None = None
    media_content_id: str | None = None
    media_content_type: str | None = "playlist"
    shuffle: bool | None = None
    enqueue: str | None = None  # "replace" by default in HA
    service: str | None = None  # for kind == service, e.g. "spotifyplus.player_media_play_context"
    data: dict | None = None
    delay_seconds: float = 0  # wait before running this action


class LampColour(BaseModel):
    """A lamp's colour: a white temperature in kelvin, or a hue and saturation. Exactly one."""

    kelvin: int | None = Field(default=None, ge=1000, le=10000)
    hs: tuple[float, float] | None = None

    @model_validator(mode="after")
    def _one_of(self) -> LampColour:
        if (self.kelvin is None) == (self.hs is None):
            raise ValueError("a colour is either kelvin or hue and saturation, not both or neither")
        if self.hs is not None and not (0 <= self.hs[0] <= 360 and 0 <= self.hs[1] <= 100):
            raise ValueError("hue is 0-360 and saturation 0-100")
        return self


class LampLevel(BaseModel):
    brightness: int = Field(ge=0, le=100)  # 0 = off
    colour: LampColour | None = None


class LampScene(BaseModel):
    id: str = Field(pattern=LAMP_ID)
    name: str
    description: str = ""
    color: str | None = None
    tone: LampColour | None = None
    levels: dict[str, LampLevel] = Field(default_factory=dict)  # lamp (light or switch) entity id -> level


class LampGroup(BaseModel):
    id: str = Field(pattern=LAMP_ID)
    name: str
    entities: list[str] = Field(default_factory=list)
    min_percent: int = Field(default=1, ge=1, le=100)
    leave_alone: bool = False  # a lamp changed by hand is left as it was set until the night ends, not the next look

    @field_validator("entities")
    @classmethod
    def _v_entities(cls, v: list[str]) -> list[str]:
        if any(not e.startswith(("light.", "switch.")) for e in v):
            raise ValueError("a lamp group holds lights and switches only")
        if len(v) != len(set(v)):
            raise ValueError("a lamp is listed twice")
        return v


class CadenceScene(BaseModel):
    id: str
    name: str
    description: str = ""
    color: str | None = None
    ha_scenes: list[SceneLink] = Field(default_factory=list)
    extra_actions: list[HAAction] = Field(default_factory=list)
    lamp_scene_ids: list[str] = Field(default_factory=list)  # lamp scenes this look also applies


# ----------------------------------------------------------------------------- conditions on a day

RuleConditionKind = Literal["calendar", "weekday", "date_range", "entity", "numeric", "named"]
DATE_OR_MMDD = re.compile(r"^(\d{4}-)?\d{2}-\d{2}$")


def _check_rule_date(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    if not DATE_OR_MMDD.match(v):
        raise ValueError(f"expected YYYY-MM-DD or MM-DD, got {v!r}")
    return v


class RuleCondition(BaseModel):
    """One test a day must pass for a rule to apply. ``negate`` flips it ("no matching event today")."""

    kind: RuleConditionKind = "calendar"
    negate: bool = False
    # calendar: an event on the day whose `field` matches any of `terms` (empty terms = any event)
    calendars: list[str] = Field(default_factory=list)  # empty = every configured calendar
    field: Literal["summary", "location", "description"] = "summary"
    match: Literal["contains", "exact", "regex"] = "contains"
    terms: list[str] = Field(default_factory=list)  # regex: terms[0] is the pattern
    all_day: bool | None = None  # None = all-day or timed
    # weekday: Monday == 0
    weekdays: list[int] = Field(default_factory=list)
    # date_range: inclusive; YYYY-MM-DD, or MM-DD to recur every year (end before start wraps the new year)
    start: str | None = None
    end: str | None = None
    # entity: a binary entity or sensor group (group:<id>) in `state`; numeric: a sensor above / below
    entity_id: str | None = None
    state: str = "on"
    above: float | None = None
    below: float | None = None
    # named: one of the site's named conditions (`Settings.named_conditions`), by its id; `negate` applies as to any kind
    condition_id: str | None = None

    _v = field_validator("start", "end")(classmethod(lambda cls, v: _check_rule_date(v)))

    @property
    def live(self) -> bool:
        """True when the condition reads a live sensor and so can only be judged on the day itself."""
        return self.kind in ("entity", "numeric")


def _tidy_words(words: list[str]) -> list[str]:
    """Each word trimmed, with its inner spaces joined to one; blanks and repeats (capitals aside) are dropped."""
    tidy: dict[str, str] = {}
    for w in words:
        word = " ".join(w.split())
        if word:
            tidy.setdefault(word.casefold(), word)
    return list(tidy.values())


class NamedCondition(BaseModel):
    """A condition the site defines once and uses by name in rules, looks and music choices ("Group in", "Wedding").
    Its `conditions` must all hold, and none of them is itself a named one. With `by_hand` it may have none: it then holds
    only where it is switched on by hand. The `id` is made once and never changed by a save; the `name` is free.
    A calendar event titled `Cadence: <word>` switches the condition for the event's dates: on by one of `on_words`, off by
    one of `off_words` (a calendar pick, `rules.picked`). A stored word in both lists still loads: the save refuses it."""

    id: str
    name: str
    description: str = ""
    conditions: list[RuleCondition] = Field(default_factory=list)
    by_hand: bool = False
    on_words: list[str] = Field(default_factory=list)
    off_words: list[str] = Field(default_factory=list)

    _v_words = field_validator("on_words", "off_words")(classmethod(lambda cls, v: _tidy_words(v)))


# ----------------------------------------------------------------------------- chapter music

# What plays: these start or stop the music. Everything else sets up where and how loud it is heard.
PLAY_KINDS: tuple[str, ...] = ("spotify_context", "play_playlist", "play", "pause", "stop")


def _sorted_music(plays: list[MusicAction], setup: list[MusicAction]) -> tuple[list[MusicAction], list[MusicAction]]:
    """Each action in the list its kind belongs to, whichever list it was written in. Order is kept."""
    both = [*setup, *plays]
    return [m for m in both if m.kind in PLAY_KINDS], [m for m in both if m.kind not in PLAY_KINDS]


def spotify_action(plays: list[MusicAction]) -> MusicAction | None:
    """The playlist or album a chapter's or a choice's own music starts on Spotify. None: it starts none there."""
    return next((m for m in plays if m.kind == "spotify_context"), None)


class MusicChoice(BaseModel):
    """Other music for a chapter on the days that pass every condition. With no conditions it always applies."""

    id: str
    name: str = ""
    when: list[RuleCondition] = Field(default_factory=list)
    plays: list[MusicAction] = Field(default_factory=list)  # what plays instead of the chapter's own
    inherit_plays: bool = False  # True: play what the chapter plays (only the set-up differs)
    setup: list[MusicAction] = Field(default_factory=list)  # its own zones, fades and inputs, when inherit_setup is off
    inherit_setup: bool = True  # True: use the chapter's zones, fades and inputs

    @model_validator(mode="after")
    def _sort(self) -> MusicChoice:
        self.plays, self.setup = _sorted_music(self.plays, self.setup)
        return self


class ChapterMusic(BaseModel):
    """A chapter's music. It runs once, when the chapter comes on; a change of look never touches it.

    `plays` is what plays (a playlist, play, pause, stop). `setup` is where and how loud: zone fades, volumes, mutes,
    inputs. `choices` are checked top to bottom on the day; the first whose conditions all hold is used in place of
    the chapter's own, and it inherits whichever half it does not set itself."""

    plays: list[MusicAction] = Field(default_factory=list)
    setup: list[MusicAction] = Field(default_factory=list)
    choices: list[MusicChoice] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sort(self) -> ChapterMusic:
        self.plays, self.setup = _sorted_music(self.plays, self.setup)
        ids = [c.id for c in self.choices]
        if len(ids) != len(set(ids)):
            raise ValueError("two music conditions share an id")
        return self

    def is_empty(self) -> bool:
        return not (self.plays or self.setup or self.choices)

    def actions(self, choice: MusicChoice | None) -> list[tuple[str, MusicAction]]:
        """What runs with `choice` (None: the chapter's own), in order: the set-up, then what plays. Each action comes
        with where it sits (`<choice id, or empty>/<setup or plays>#<position>`), which tells two actions on one
        player apart and stays the same while the list is not edited."""
        own_setup = choice is not None and not choice.inherit_setup
        own_plays = choice is not None and not choice.inherit_plays
        setup, setup_of = (choice.setup, choice.id) if own_setup else (self.setup, "")
        plays, plays_of = (choice.plays, choice.id) if own_plays else (self.plays, "")
        return [(f"{setup_of}/setup#{i}", m) for i, m in enumerate(setup)] + [(f"{plays_of}/plays#{i}", m) for i, m in enumerate(plays)]


# ----------------------------------------------------------------------------- chapters

SkyState = str  # a light level key (see SkyConfig.levels); "dark", "cloudy" and "sunny" by default


class VariantCondition(BaseModel):
    """All set fields must match. An empty condition always matches (use as the default)."""

    sky: list[str] | None = None
    light: Literal["light", "dark"] | None = None  # light: any light level but the first (the darkest)
    motion: bool | None = None
    asleep: bool | None = None
    occupied: bool | None = None  # calendar/occupancy flag for the day
    conditions: list[RuleCondition] = Field(default_factory=list)  # named conditions (and any other kind) that must also hold

    def is_empty(self) -> bool:
        return not self.conditions and all(v is None for v in (self.sky, self.light, self.motion, self.asleep, self.occupied))


class Variant(BaseModel):
    key: str
    label: str
    when: VariantCondition = Field(default_factory=VariantCondition)
    scene_ids: list[str] = Field(default_factory=list)
    note: str = ""


StartKind = Literal["clock", "sun", "motion", "asleep", "sensor", "quiet"]  # "quiet" is an end's alone: the API refuses a start of it


class ChapterStart(BaseModel):
    kind: StartKind = "clock"
    time: str | None = None  # clock: HH:MM
    # sensor: start when `entity_id` reaches `to_state` (motion / asleep are presets that use the global entities)
    entity_id: str | None = None
    to_state: Literal["on", "off"] = "on"
    # sun: either an elevation crossing or a sunrise/sunset event, plus an offset
    sun_event: Literal["elevation", "sunrise", "sunset", "dawn", "dusk"] | None = None
    elevation: float | None = None
    direction: Literal["rising", "setting"] = "setting"
    offset_minutes: int = 0
    # motion / asleep / sensor / quiet: armed no earlier than `earliest`; if the condition never comes, the hard start is `latest`
    earliest: str | None = None
    latest: str | None = None
    # the start falls on the calendar day after the chapter's own day, and still belongs to that day's night. An end may carry
    # it too (the pages send `false` on ends): there it means nothing and is ignored
    after_midnight: bool = False
    # a start by the sun may come up to three hours sooner when the outside light sensor reads this dark (or light) enough
    # (`light_lux`), and no sooner than `light_not_before` (HH:MM). Not judged here: the API refuses what the rules do not allow
    # (`_check_light`), so a stored document always loads. On an end they mean nothing and are ignored
    light_lux: float | None = None
    light_not_before: str | None = None
    # quiet (an end only): it comes once `entity_id` has seen nobody for this long, from `earliest` on, and at `latest` whatever
    # the sensor says. What such an end needs is not judged here either (`_check_quiet`). Dumped only when set
    quiet_minutes: float | None = None

    _v_time = field_validator("time", "earliest", "latest")(classmethod(lambda cls, v: _check_hhmm(v)))

    @model_serializer(mode="wrap")
    def _without_unset_quiet_minutes(self, handler):
        out = handler(self)
        if out.get("quiet_minutes") is None:
            out.pop("quiet_minutes", None)
        return out


class ChapterHold(BaseModel):
    """Keep a chapter active — and the following chapters waiting — while a sensor is in a state."""

    entity_id: str
    while_state: Literal["on", "off"] = "on"
    latest: str | None = None  # hard end (HH:MM); earlier than the chapter's start means the next morning

    _v = field_validator("latest")(classmethod(lambda cls, v: _check_hhmm(v)))


class ChapterPace(BaseModel):
    """A chapter's own times for following the sky, in place of the building's (`SkyConfig.min_stay_minutes` and
    `quiet_end_minutes`). What a light level is stays the building's; this only says how soon the chapter acts on it."""

    stay_minutes: float = Field(default=30.0, ge=0)  # a light level is kept at least this long while the chapter runs
    quiet_end_minutes: float = Field(default=30.0, ge=0)  # no sky step this close to the chapter's end (or within its fade, if longer)


# What a change made by hand does while a chapter runs. "hold" lasts until the next chapter, "hold_for" the chapter's
# `hold_minutes` (or until the next chapter, if that comes first).
HandChangeMode = Literal["hold", "hold_for", "carry_on", "put_back"]


class ChapterDef(BaseModel):
    """A shared chapter: one entry in a storyline's list of chapters, stored once (kind `chapter`) and used by any
    number of templates and days. It holds what a chapter is wherever it runs; how it starts, its hold and whether it
    is switched on belong to each place that uses it (`Chapter`)."""

    id: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    name: str
    note: str = ""
    color: str | None = None
    fade_minutes: float = 0
    variants: list[Variant] = Field(default_factory=list)
    motion_entity: str | None = None
    motion_hold_minutes: float = 5
    reevaluate: bool = True
    music: ChapterMusic | None = None
    pace: ChapterPace | None = None
    on_hand_change: HandChangeMode = "hold"
    hold_minutes: float = Field(default=60, gt=0)
    leave_on: bool = False


class Chapter(BaseModel):
    """A chapter on a template's or a day's list. With a `ref` it is a use of a shared chapter (`ChapterDef`): the
    store holds only the place (`chapters.PLACE_FIELDS`) and the store view fills in the rest when the
    template is read. Without one it carries everything itself, as every chapter did before chapters were shared."""

    id: str
    ref: str | None = None  # the shared chapter this place uses; None: the chapter is written out here in full
    name: str = ""
    note: str = ""
    color: str | None = None
    enabled: bool = True
    start: ChapterStart = Field(default_factory=ChapterStart)
    hold: ChapterHold | None = None
    end: ChapterStart | None = None  # when the chapter ends, if before the next one starts; None: it runs until the next starts
    fade_minutes: float = 0  # how long the fade into the chapter takes, for Lutron scenes and lamps alike
    variants: list[Variant] = Field(default_factory=list)
    motion_entity: str | None = None  # override the global motion entity for this chapter
    motion_hold_minutes: float = 5  # how long "motion" stays true after the sensor clears
    reevaluate: bool = True  # switch variant mid-chapter when the sky/motion changes
    music: ChapterMusic | None = None  # runs once when the chapter comes on; its looks carry no music
    music_now: bool = False  # its music comes on with it; False: it waits for the song that plays to end (the place's own, as `start`)
    pace: ChapterPace | None = None  # its own times for following the sky; None: the building's
    on_hand_change: HandChangeMode = "hold"  # what a change made by hand does while the chapter runs
    hold_minutes: float = Field(default=60, gt=0)  # how long a "hold_for" hold lasts
    leave_on: bool = False  # with "put_back": a lamp the look has off that somebody switches on is left on until the next look


class TimeoutBand(BaseModel):
    start: str  # HH:MM; the band runs until the next band's start, the last one wraps past midnight
    minutes: float = Field(gt=0)

    @field_validator("start")
    @classmethod
    def _v_start(cls, v: str) -> str:
        if not _check_hhmm(v):
            raise ValueError("a timeout band needs a start time")
        return v


class PresenceConfig(BaseModel):
    """Run only when occupied: the lights are off while the building is empty, the current chapter's look
    comes up on activity, and everything fades off once it has been quiet for the timeout."""

    enabled: bool = False
    sensor: str | None = None  # entity_id or group:<id>
    timeouts: list[TimeoutBand] = Field(default_factory=list)
    off_scene_id: str | None = None  # a Cadence scene; its first link's LED tells Cadence the building is dark
    fade_off_minutes: float = Field(default=10, ge=0)
    # Optional second sensor (entity_id or group:<id>) for rooms that have their own lighting, such as a
    # kitchen. Activity there keeps a building that is in use from fading off, and brings the light back
    # during the fade-off, but never lights an empty building.
    keep_awake: str | None = None

    @field_validator("keep_awake")
    @classmethod
    def _v_keep_awake(cls, v: str | None) -> str | None:
        return v or None

    @model_validator(mode="after")
    def _complete_when_enabled(self) -> PresenceConfig:
        if self.enabled:
            if not self.sensor:
                raise ValueError("run only when occupied needs a sensor")
            if not self.off_scene_id:
                raise ValueError("run only when occupied needs an off scene")
            if not self.timeouts:
                raise ValueError("run only when occupied needs at least one timeout")
            starts = [b.start for b in self.timeouts]
            if len(starts) != len(set(starts)):
                raise ValueError("two timeouts start at the same time")
        return self


class PresenceRuntime(BaseModel):
    """Where the building is right now. Saved with the engine's runtime state."""

    state: Literal["empty", "in_use", "fading_off"]
    since: str
    last_activity: str
    by_hand: bool = False  # a manual hold was active when the fade-off began
    led_confirmed: bool = False  # the off scene's LED has been seen on since the building emptied
    sensor_down: bool = False
    lit: bool = False  # in use: the off scene's LED has been seen dark, so something really is on
    fade_ends: str | None = None
    snapshot: dict[str, int | str] = Field(default_factory=dict)  # light -> brightness 0-255, switch -> on/off
    lamp_snapshot: dict[str, dict] = Field(default_factory=dict)  # lamp -> its LampLevel (dumped) when the fade-off began
    touched: list[str] = Field(default_factory=list)  # lights (and lamps) changed by hand during the fade-off
    touched_at: str | None = None
    cause: str = ""
    # In use: a template change found lights on with nobody seen and waited under a hold (its outcome `quiet`). The
    # first time the sensor sees someone, that hold ends and the new template's look comes up, as for any arrival.
    awaits_arrival: bool = False


class Template(BaseModel):
    id: str
    name: str
    description: str = ""
    color: str | None = None  # tints planner columns that run this template
    chapters: list[Chapter] = Field(default_factory=list)
    presence: PresenceConfig | None = None
    # A shared chapter's id: runs whenever the template runs and no chapter does. None: the storyline's (`Settings.default_chapter`)
    default_chapter: str | None = None
    unnamed_lamps: Literal["leave", "default"] = "leave"  # the lamps a look does not name: left alone, or given the default's look


# ----------------------------------------------------------------------------- away mode


class AwayConfig(BaseModel):
    """Away mode: for the days of an away period the building runs the Away template while it is empty and
    the day's own template while someone is there. Set once; the periods are stored apart from the settings,
    so that a card adding one and the Settings page saving cannot overwrite each other."""

    template_id: str | None = None  # the template that runs while the building is empty
    sensor: str | None = None  # entity_id or group:<id>: any activity counts as someone being there
    timeouts: list[TimeoutBand] = Field(default_factory=list)  # quiet time before the away lights return
    fade_back_minutes: float = Field(default=10, ge=0)  # how long the change back to the away lights takes

    @model_validator(mode="after")
    def _unique_starts(self) -> AwayConfig:
        starts = [b.start for b in self.timeouts]
        if len(starts) != len(set(starts)):
            raise ValueError("two timeouts start at the same time")
        return self


class AwayPeriod(BaseModel):
    """Whole days: away from 00:00 on `start` to midnight at the end of `end`."""

    id: str
    start: str  # YYYY-MM-DD
    end: str  # YYYY-MM-DD
    note: str = ""
    created_at: str | None = None
    created_by: str | None = None  # Home Assistant user id, when it came from a command

    @field_validator("start", "end")
    @classmethod
    def _v_date(cls, v: str) -> str:
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", v):
            raise ValueError("expected YYYY-MM-DD")
        return v


class AwayRuntime(BaseModel):
    """Where an away period stands right now. Saved with the engine's runtime state."""

    state: Literal["away", "visit", "returning"]  # away lights / someone is there / fading back to the away lights
    since: str
    last_activity: str
    cause: str = ""  # what brought the visit on
    fade_ends: str | None = None
    exit_until: str | None = None  # "go to away lights now": the sensors are ignored until then
    sensor_down: bool = False


# ----------------------------------------------------------------------------- template rules

class TemplateRule(BaseModel):
    """Apply a template to any day that passes every condition. Rules are checked top to bottom; the first
    match wins. Days with a manual template choice or their own chapters are never touched."""

    id: str
    name: str
    enabled: bool = True
    template_id: str | None = None  # None = nothing runs on matching days
    conditions: list[RuleCondition] = Field(default_factory=list)
    valid_from: str | None = None  # YYYY-MM-DD or MM-DD (recurring)
    valid_until: str | None = None
    # Extras applied to the day when the rule decides it
    set_occupied: bool | None = None
    note: str = ""

    _v = field_validator("valid_from", "valid_until")(classmethod(lambda cls, v: _check_rule_date(v)))

    @property
    def live(self) -> bool:
        return any(c.live for c in self.conditions)


class TemplateDecision(BaseModel):
    """What a rule decided for a date, recorded on the day plan so the day stays put afterwards."""

    template_id: str | None
    rule_id: str
    rule_name: str
    why: str = ""  # human summary of what matched, e.g. "calendar: Arrow Camp Week"
    at: str  # ISO datetime the decision was made
    matched: list[str] = Field(default_factory=list)  # every rule that matched at the time (conflicts)
    # Made from calendars and dates alone: no sensor in the rule that won, in any enabled rule above it, nor in their named
    # conditions. Such a decision is judged again whenever the calendars are read, until the "decide by" time that day.
    # A decision stored before this was recorded reads False: settled.
    ahead: bool = False
    # What the rule set beside the template, as `apply_extras` wrote it ("occupied", "note"): what a
    # replaced decision takes back, where the field still holds it.
    set: dict = Field(default_factory=dict)
    # Made on what a calendar that could not be read last said of the day (`CalendarReader.day_read`). The next good read
    # while the day is open judges it, and clears this when the same rule wins. Dumped only when true.
    last_known: bool = False

    @property
    def may_change(self) -> bool:
        """Whether the decision is judged again while its day is open: made from calendars and dates alone, or as last known."""
        return self.ahead or self.last_known

    @model_serializer(mode="wrap")
    def _without_an_unset_last_known(self, handler):
        out = handler(self)
        if not out.get("last_known"):
            out.pop("last_known", None)
        return out


class TemplateRun(BaseModel):
    """One time a template ran: one of its own chapters became the current chapter while Cadence was driving."""

    date: str  # YYYY-MM-DD, the day whose chapters these were
    at: str  # ISO datetime Cadence first saw it running
    via: Literal["default", "rule", "chosen", "away"]  # what picked the template
    why: str = ""  # for a rule: its name and what matched
    rule_id: str | None = None


# ----------------------------------------------------------------------------- planning


class ChapterOverride(BaseModel):
    chapter_id: str
    start: ChapterStart | None = None
    variant_key: str | None = None  # force this variant for the day
    enabled: bool | None = None


class DayPlan(BaseModel):
    date: str  # YYYY-MM-DD
    template_id: str | None = None
    chapter_overrides: list[ChapterOverride] = Field(default_factory=list)
    extra_chapters: list[Chapter] = Field(default_factory=list)  # chapters added to a template day (legacy; new edits detach the day)
    # The day's own chapters. When set the day is "detached": it no longer follows a template, and these
    # chapters (plus chapter_overrides) are everything that runs. Never referenced elsewhere; copy/paste only.
    chapters: list[Chapter] | None = None
    occupied: bool | None = None  # True = forced occupied; None = from the rule that decided the day / whether anything runs
    notes: str = ""
    presence: PresenceConfig | None = None  # copied from the template when the day got its own chapters
    default_chapter: str | None = None  # likewise: meaningful only while the day has its own chapters
    unnamed_lamps: Literal["leave", "default"] | None = None  # likewise
    decision: TemplateDecision | None = None  # the rule that took this day; set once on the day itself, then left alone

    @property
    def detached(self) -> bool:
        return self.chapters is not None

    @field_validator("date")
    @classmethod
    def _v_date(cls, v: str) -> str:
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", v):
            raise ValueError("expected YYYY-MM-DD")
        return v


# ----------------------------------------------------------------------------- settings


class SkyLevel(BaseModel):
    """One light level. ``low`` to ``high`` is its band: it begins at ``low`` and is fully reached at ``high``.

    The first level (the darkest) has no band. ``slide`` marks a band the engine crosses as a slide rather than a
    step; this stage still steps, at the middle of the band, one way.
    """

    key: str = Field(pattern=r"^[a-z0-9_]{1,32}$")
    name: str
    low: float | None = None
    high: float | None = None
    slide: bool = False

    @property
    def mid(self) -> float:
        """Middle of the band, on the lux scale's log feel: the geometric mean of ``low`` and ``high``."""
        if self.low is None or self.high is None:
            raise ValueError(f"light level {self.key!r} has no band")
        return math.sqrt(self.low * self.high)


def _default_levels() -> list[SkyLevel]:
    return [
        SkyLevel(key="dark", name="Dark"),
        SkyLevel(key="cloudy", name="Cloudy", low=10, high=90, slide=True),
        SkyLevel(key="sunny", name="Sunny", low=300, high=500),
    ]


class SkyConfig(BaseModel):
    lux_entity: str | None = None
    weather_entity: str | None = None  # informational only, shown on the Now page
    dark_elevation: float = -3.0  # sun below this -> dark, regardless of lux
    light_elevation: float = 3.0  # sun above this -> the day has begun
    window_elevation: float = 10.0  # sun above this -> it can reach the windows
    levels: list[SkyLevel] = Field(default_factory=_default_levels)  # darkest first; the first has no band
    smooth_minutes: float = 15.0  # how long the lux is averaged over
    min_stay_minutes: float = 30.0  # a level is kept at least this long before the next change
    quiet_end_minutes: float = 30.0  # no sky step this close to the next chapter (or within the chapter's fade, if longer)
    no_sensor_level: str = "cloudy"  # the level to follow when the light sensor is offline
    stale_minutes: float = 30.0  # lux older than this is ignored (sun-only classification)

    @model_validator(mode="after")
    def _check_levels(self) -> SkyConfig:
        lv = self.levels
        if len(lv) < 2:
            raise ValueError("there must be at least two light levels")
        keys = [x.key for x in lv]
        for k in keys:
            if keys.count(k) > 1:
                raise ValueError(f"light level {k!r} is listed twice")
        if lv[0].low is not None or lv[0].high is not None:
            raise ValueError("the first level has no band")
        for x in lv[1:]:
            if x.low is None or x.high is None:
                raise ValueError(f"light level {x.name!r} needs a band")
            if x.low <= 0 or x.low >= x.high:
                raise ValueError(f"{x.name!r}: begins at must be below fully reached at (and above zero)")
        for a, b in zip(lv[1:], lv[2:], strict=False):
            if b.low < a.high:  # type: ignore[operator]
                raise ValueError(f"the bands of {a.name!r} and {b.name!r} overlap")
        if self.no_sensor_level not in keys[1:]:
            raise ValueError("the no-sensor level must be a daylight level (any level but the first)")
        return self

    def index(self, key: str) -> int | None:
        for i, x in enumerate(self.levels):
            if x.key == key:
                return i
        return None


class SensorGroup(BaseModel):
    """A named set of binary sensors, referenced by chapter starts and holds as ``group:<id>``."""

    id: str
    name: str
    entities: list[str] = Field(default_factory=list)
    mode: Literal["any", "all"] = "any"  # on when any member is on / when all members are on
    description: str = ""


STORYLINE_ID = r"^[a-z0-9_]{1,32}$"
# The Settings fields a storyline keeps for itself; every other field is the site's and is shared.
STORYLINE_FIELDS: tuple[str, ...] = (
    "default_template_id",
    "default_chapter",
    "rules",
    "rule_scan_until",
    "motion_entity",
    "asleep_entity",
    "away",
    "lutron_fade",
    "hold_mode",
    "hold_timeout_minutes",
    "override_grace_seconds",
    "resend_after_minutes",
    "resend_left_alone",
)


class Storyline(BaseModel):
    """One parallel day of lighting chapters. ``main`` is the first and is not stored as a document."""

    id: str = Field(pattern=STORYLINE_ID)
    name: str
    color: str | None = None
    order: int = 0
    # The storyline's own dry run, beside the site's and the add-on's. The first storyline has none: its switch is the site's.
    dry_run: bool = False
    settings: dict = Field(default_factory=dict)  # only STORYLINE_FIELDS keys are kept

    @field_validator("settings")
    @classmethod
    def _own_fields_only(cls, v: dict) -> dict:
        return {k: val for k, val in v.items() if k in STORYLINE_FIELDS}


class Settings(BaseModel):
    schema_version: int = 3  # bumped by cadence.migrate when stored settings change shape
    default_template_id: str | None = None  # runs on any day no rule or manual choice takes; None -> nothing runs
    # A shared chapter's id: the default beneath every template, and every day with its own chapters, that picks none, and all
    # day on a day with no chapters
    default_chapter: str | None = None
    rules: list[TemplateRule] = Field(default_factory=list)  # checked top to bottom, first match wins
    rule_scan_until: str = "12:00"  # today's provisional default can still be taken by a rule until this time
    # Building senses
    motion_entity: str | None = None
    asleep_entity: str | None = None
    sky: SkyConfig = Field(default_factory=SkyConfig)
    # Calendar overlay
    calendars: list[str] = Field(default_factory=list)
    # Named conditions, the site's: defined once, used by id in any storyline's rules and in looks and music choices
    named_conditions: list[NamedCondition] = Field(default_factory=list)
    # Sensor groups for chapter starts and holds (edited in Settings, referenced as group:<id>)
    sensor_groups: list[SensorGroup] = Field(default_factory=list)
    # Music
    spotify_entity: str | None = None  # SpotifyPlus media_player used for search and context playback
    music_player: str | None = None  # the speaker the music is heard on: its song is waited for and it is faded; None: music starts at once
    music_fade_seconds: float = Field(default=20, ge=0, le=60)  # down, and up again, when the playlist changes; 0: no fade
    site_name: str = "Cadence"
    # Behaviour
    dry_run: bool = False  # UI-side dry run; the add-on option is a second, stronger guard
    override_grace_seconds: int = 120  # LED changes this soon after our own apply are ours
    resend_after_minutes: float | None = None  # send the look again after Cadence was away for longer than this; None = off
    # ... and, when Cadence itself was stopped for that long (a power cut), to the lamps left alone too: every "left alone until
    # the night ends" mark from before is forgotten. Means nothing while `resend_after_minutes` is None.
    resend_left_alone: bool = False
    away: AwayConfig = Field(default_factory=AwayConfig)
    lutron_fade: bool = True  # hand Lutron keypad scenes to the Lutron Scene Fade integration for the chapter's fade
    # How long a hold lasted, before each chapter chose (`Chapter.hold_minutes`). Read only by `migrate.migrate_hold_length`;
    # kept so stored settings load.
    hold_mode: Literal["next_chapter", "timeout"] = "next_chapter"
    hold_timeout_minutes: float = 60
    tick_seconds: int = 15

    @field_validator("music_fade_seconds")
    @classmethod
    def _none_or_a_fade(cls, v: float) -> float:
        if 0 < v < 5:
            raise ValueError("a fade between playlists takes 5 seconds or more; 0 is none")
        return v

    _v_scan = field_validator("rule_scan_until")(classmethod(lambda cls, v: _check_hhmm(v) or "12:00"))


def hand_mode(chapter: Chapter | None) -> HandChangeMode:
    """What a change made by hand does now: the chapter's choice, or hold when there is no chapter."""
    return chapter.on_hand_change if chapter is not None else "hold"


def leaves_on(chapter: Chapter | None) -> bool:
    """Whether a lamp the look has off is left on when somebody switches it on, on a chapter that puts its lights back."""
    return chapter is not None and hand_mode(chapter) == "put_back" and chapter.leave_on


# ----------------------------------------------------------------------------- runtime views


# Why a day counts as occupied: forced in the planner, set by the rule that decided the day, or simply
# because a template runs ("template"); "none" when nothing runs.
OccupiedReason = Literal["forced", "forced_off", "rule", "template", "none"]

# How a day's template was chosen: its own chapters, a manual choice, a rule, the default, or nothing.
# "away" is only ever the template running right now: the Away template, while the building is empty.
TemplateKind = Literal["own", "custom", "rule", "default", "none", "away"]


class RuleMatch(BaseModel):
    rule_id: str
    rule_name: str
    template_id: str | None
    template_name: str | None = None
    why: str = ""


class ResolvedChapter(BaseModel):
    chapter_id: str
    ref: str | None = None  # the shared chapter this place uses, if it uses one
    name: str
    kind: StartKind
    start: str | None  # ISO datetime when known, None for un-triggered motion/asleep chapters
    nominal: str  # ISO datetime used for ordering (earliest/latest for conditional kinds)
    end: str | None = None  # ISO datetime the chapter ends at, when known (filled by the schedule)
    end_pending: bool = False  # the chapter has a waiting end that has not happened yet
    end_latest: str | None = None  # ISO datetime a waiting end happens at whatever its condition says
    end_kind: StartKind | None = None  # the kind of the chapter's end
    pending_condition: bool = False  # armed but waiting for motion/asleep
    latest: str | None = None  # ISO datetime a waiting chapter starts at whatever its condition says; None = no hard start
    fade_minutes: float = 0
    color: str | None = None
    variants: list[dict] = Field(default_factory=list)
    forced_variant: str | None = None
    enabled: bool = True
    note: str = ""
    source: Literal["template", "day", "own"] = "template"  # own = the day's detached chapters
    music: list[dict] = Field(default_factory=list)  # the chapter's music actions as they would run, for the timeline strip
    music_name: str | None = None  # the music choice those belong to; None for the chapter's own music
    hold: dict | None = None  # {entity_id, while_state, latest} when the chapter can hold the following ones
    held_by: str | None = None  # name of the chapter currently holding this one back (today only)
    start_entity: str | None = None  # sensor kind: the entity being watched
    day: str | None = None  # the row's own day (ISO): the date of the template it is on
    tail: bool = False  # the row's start is marked after midnight: it starts on the day after its own
    end_earliest: str | None = None  # ISO datetime a waiting end can first come, set only where `end_latest` is
    light_from: str | None = None  # a start by light: ISO datetime its window opens (it may start from then until `start`)
    by: Literal["light", "hand"] | None = None  # said only for a start before its time, by light or by a person: `start` is then when it started
    music_new: bool = False  # its music would change what plays now

    @model_serializer(mode="wrap")
    def _without_an_unset_new_key(self, handler):
        """A row that does not use them is dumped as it always was: these are keys only where they say something."""
        out = handler(self)
        for key in ("end_earliest", "light_from", "by", "music_new"):
            if not out.get(key):
                out.pop(key, None)
        return out


class CarryOver(BaseModel):
    """The previous day's last chapter, still running into this day's early hours."""

    chapter_id: str
    name: str
    color: str | None = None
    # ISO datetime it runs until: this day's first chapter, or its own end when that is sooner (the latest time of an end that
    # still waits). None = still unknown
    until: str | None = None
    # ISO datetime the carried row began, set only when that was after the day's midnight (a chapter after midnight, or the
    # default that filled a gap of the night): the cards in buildings do not read it, they draw the carry-over from 00:00
    since: str | None = None
    # The template the day before ran, while its chapter runs on (none: a day with chapters of its own)
    template: str | None = None  # its name
    template_id: str | None = None

    @model_serializer(mode="wrap")
    def _without_an_unset_new_key(self, handler):
        out = handler(self)
        for key in ("since", "template", "template_id"):
            if out.get(key) is None:
                out.pop(key, None)
        return out


class DayPick(BaseModel):
    """A calendar pick for a named condition on a day: an event whose title switches it (`Cadence: <word>`)."""

    on: bool
    title: str
    calendar: str
    used: bool  # the condition goes by it: it is not switched in the app for the date, and no other pick wins


class DayCondition(BaseModel):
    """One of the site's named conditions as judged for a day in the Planner (`DayView.conditions`), with what is known
    now: the calendars as last read for that day, the switches for the date, and the sensors only for today."""

    id: str
    name: str
    answer: Literal["holds", "does not hold", "cannot tell"]
    why: str = ""  # the judging's own reason ("calendar: Group visit", "switched on by hand", a calendar that could not be read)
    by_hand: bool | None = None  # switched on (True) or off (False) by hand, in the app, for the date; None: not switched there
    picks: list[DayPick] = Field(default_factory=list)  # the calendar picks for the date, overruled ones too; dumped only when there are any

    @model_serializer(mode="wrap")
    def _without_an_empty_picks(self, handler):
        out = handler(self)
        if not out.get("picks"):
            out.pop("picks", None)
        return out


class DayView(BaseModel):
    date: str
    template_id: str | None
    template_name: str | None
    plan: DayPlan | None
    chapters: list[ResolvedChapter]
    occupied: bool | None
    occupied_reason: OccupiedReason = "none"
    detached: bool = False  # the day runs its own chapters instead of a template
    template_kind: TemplateKind = "none"
    template_reason: str = ""  # "Camps rule · calendar: Arrow Camp Week", "chosen for this day", "default"
    rule_id: str | None = None
    rule_name: str | None = None
    decided: bool = False  # a rule took this day and it is now locked (today / past)
    predicted: bool = False  # future day: rule outcome from calendar and date conditions only
    conflicts: list[RuleMatch] = Field(default_factory=list)  # other rules that also matched (first wins)
    pending_rules: list[RuleMatch] = Field(default_factory=list)  # sensor rules that may still take the day
    events: list[dict] = Field(default_factory=list)
    sunrise: str | None = None
    sunset: str | None = None
    carry_over: CarryOver | None = None
    away: bool = False  # inside an away period: the Away template runs whenever the building is empty
    # The default the day's template (or the day itself, with its own chapters) picks, else the storyline's, when it can be
    # read: {id (the shared chapter's), name, color}. It runs whenever no chapter of the day does.
    beneath: dict | None = None
    # Each of the site's named conditions, in the site's order, as judged for the day (none on a site that has none).
    conditions: list[DayCondition] = Field(default_factory=list)
    # The storyline's "decide by" time ("HH:MM") while the day's decision (today's as stored, or the one predicted for a day
    # ahead) was made from calendars and dates alone and may still change; else None.
    open_until: str | None = None
    # Today only, once "decide by" has passed: what the calendar and the rules would now give it, when that is another
    # template than the one it has ("the calendar and the rules now give 'Vacant' (Weekdays); today stays as decided").
    # Dumped only when there is something to say.
    calendar_says: str = ""

    @model_serializer(mode="wrap")
    def _without_an_empty_calendar_says(self, handler):
        out = handler(self)
        if not out.get("calendar_says"):
            out.pop("calendar_says", None)
        return out


class ManualHold(BaseModel):
    active: bool = False
    since: str | None = None
    until: str | None = None  # the next chapter's start, or the end of a timed hold
    reason: str = ""
    timed: bool = False  # ends at `until` (a chapter that holds for a set time); otherwise it ends at the next chapter


class EngineStatus(BaseModel):
    ha_connected: bool
    dry_run: bool
    now: str
    timezone: str
    date: str
    template_id: str | None
    template_name: str | None
    template_kind: TemplateKind = "none"
    template_reason: str = ""
    chapter: dict | None
    variant: dict | None
    scenes: list[dict] = Field(default_factory=list)
    next_chapter: dict | None
    sky: dict
    motion: dict
    asleep: bool | None
    occupied: bool | None
    occupied_reason: OccupiedReason = "none"
    hold: ManualHold
    sun: dict
    fading: list[dict] = Field(default_factory=list)
    timeline: list[ResolvedChapter] = Field(default_factory=list)
    carried: bool = False  # the running chapter is yesterday's, whose id one of today's rows can have too. Dumped only when true
    carry_over: CarryOver | None = None
    chapter_hold: dict | None = None  # {chapter, entity_id, while_state, until} while a chapter hold is active
    last_apply: dict | None = None
    presence: dict | None = None  # run only when occupied: {state, since, last_activity, active, timeout_minutes, off_at, ...}
    away: dict | None = None  # away mode: {configured, active, state, periods, until, template, normal_template, back_at, ...}
    events: list[dict] = Field(default_factory=list)  # today's settled journal events, oldest first: {t, type, band, ...}
    events_dropped: int = 0  # how many older events the journal's cap removed today
    tomorrow: dict | None = None
    transition: dict | None = None
    # The latest change by hand Cadence judged: {at (ISO), text, outcome: "hold" | "carry_on" | "put_back" | "gave_up"}.
    hand_change: dict | None = None
    # Today's default, when it can be read, as in `DayView`: {id (the shared chapter's), name, color}.
    beneath: dict | None = None
    # Today's rows marked after midnight (they start tomorrow, still of today's night), kept out of `timeline`. Dumped only
    # when there are any: a day that marks nothing has the status it always had.
    after_midnight: list[ResolvedChapter] = Field(default_factory=list)
    # {since, until} (ISO) while the running chapter fades out to the default beneath, as the building is quiet. Dumped only then
    closing: dict | None = None
    # {since, until} (ISO) while Cadence is switched off; `until` None: until somebody switches it on. Dumped only then
    paused: dict | None = None
    # {state: "waiting" | "changing", chapter, until} while a change of music is under way (`Handover.status`). Dumped only then
    music_change: dict | None = None

    @model_serializer(mode="wrap")
    def _without_what_there_is_not(self, handler):
        out = handler(self)
        for key in ("carried", "after_midnight", "closing", "paused", "music_change"):
            if not out.get(key):
                out.pop(key, None)
        return out
