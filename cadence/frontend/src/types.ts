// Mirrors cadence/backend/cadence/models.py

// A light level's key (Settings -> Light levels): the levels are the user's own list, so this is any key in it.
export type SkyState = string;
export type StartKind = "clock" | "sun" | "motion" | "asleep" | "sensor" | "quiet"; // "quiet" (when the building is quiet) is an end's alone: a save refuses a start of it

export interface HAAction {
  domain: string;
  service: string;
  target?: Record<string, unknown> | null;
  data?: Record<string, unknown> | null;
  label?: string;
}

export interface SceneLink {
  entity_id: string;
  led_entity?: string | null;
  transition?: number | null;
}

export type MusicKind =
  | "spotify_context"
  | "volume_fade"
  | "volume_set"
  | "mute"
  | "unmute"
  | "source"
  | "play_playlist"
  | "play"
  | "pause"
  | "stop"
  | "service";

export interface MusicAction {
  kind: MusicKind;
  entity_id: string;
  volume?: number | null;
  from_volume?: number | null;
  from_zero?: boolean;
  minutes?: number | null;
  label?: string | null;
  image?: string | null;
  device?: string | null;
  source?: string | null;
  media_content_id?: string | null;
  media_content_type?: string | null;
  shuffle?: boolean | null;
  enqueue?: string | null;
  service?: string | null;
  data?: Record<string, unknown> | null;
  delay_seconds?: number;
}

export interface CadenceScene {
  id: string;
  name: string;
  description: string;
  color?: string | null;
  ha_scenes: SceneLink[];
  extra_actions: HAAction[];
  lamp_scene_ids: string[]; // lamp scenes this look also applies
}

// ----------------------------------------------------------------------------- lamps

/** A lamp's colour: a white temperature in kelvin, or a hue (0–360) and saturation (0–100). Exactly one. */
export interface LampColour {
  kelvin?: number | null;
  hs?: [number, number] | null;
}

export interface LampLevel {
  brightness: number; // percent, 0 = off
  colour?: LampColour | null; // null = follows the lamp scene's tone
}

export interface LampScene {
  id: string;
  name: string;
  description: string;
  color?: string | null;
  tone?: LampColour | null; // the tone or colour every lamp follows unless it has its own
  levels: Record<string, LampLevel>; // light entity id -> level
}

export interface LampOverlap {
  scene: string; // the Cadence Scene whose link presses a keypad scene that also sets the lamp
  storyline: string;
  own: boolean; // in this storyline
}

export interface LampGroup {
  id: string;
  name: string;
  entities: string[];
  min_percent: number; // the lowest level these lamps can really dim to
  leave_alone: boolean; // a lamp of it changed by hand is left as it was set until the night ends (the rest are not)
}

/** What a lamp can do, read from its supported colour modes. */
export interface LampCan {
  dim: boolean;
  tone: boolean;
  colour: boolean;
  min_kelvin: number | null;
  max_kelvin: number | null;
}

/** A row of GET /lamps/live: every lamp in every group, in group order. */
export interface LampLive {
  entity_id: string;
  name: string;
  group_id: string;
  group_name: string;
  min_percent: number;
  reachable: boolean;
  level: LampLevel | null; // what it is doing now; null when unreachable
  can: LampCan;
  target: LampLevel | null; // the running look's target for it
  by_hand: boolean;
  left_alone: boolean; // changed by hand and left alone until the night ends
  leave_alone: boolean; // its group's choice
}

/** A row of a lamp scene's diff, saved against draft. */
export interface LampChange {
  entity_id: string;
  name: string;
  group_name: string | null;
  before: LampLevel | null;
  after: LampLevel | null;
  kind: "same" | "changed" | "added" | "removed" | "tone"; // "tone": same level, but the scene's new tone changes the lamp
  summary: string;
}

export interface LampDiff {
  changes: LampChange[];
  changed: number;
  total: number;
  tone: { before: LampColour | null; after: LampColour | null } | null; // only when the tone changed
}

export interface VariantCondition {
  conditions?: RuleCondition[]; // named conditions (and any other kind) that must also hold; the page offers the named ones
  sky?: SkyState[] | null;
  light?: "light" | "dark" | null;
  motion?: boolean | null;
  asleep?: boolean | null;
  occupied?: boolean | null;
}

export interface Variant {
  key: string;
  label: string;
  when: VariantCondition;
  scene_ids: string[];
  note: string;
}

export interface ChapterStart {
  kind: StartKind;
  time?: string | null;
  entity_id?: string | null;
  to_state?: "on" | "off";
  sun_event?: "elevation" | "sunrise" | "sunset" | "dawn" | "dusk" | null;
  elevation?: number | null;
  direction: "rising" | "setting";
  offset_minutes: number;
  earliest?: string | null;
  latest?: string | null;
  after_midnight?: boolean; // the start falls on the calendar day after the chapter's own day (an end carries it too, as false: there it means nothing and is ignored)
  light_lux?: number | null; // a start by the sun may come up to three hours sooner when the outside light sensor reads this low (or high) a level; on an end it means nothing
  light_not_before?: string | null; // HH:MM: no sooner than this clock time; means nothing without light_lux
  quiet_minutes?: number | null; // a "quiet" end: how long `entity_id` has seen nobody before the chapter ends; stored only when set, always sent by a save of an end
}

export interface ChapterHold {
  entity_id: string; // entity id or "group:<id>"
  while_state: "on" | "off";
  latest?: string | null;
  label?: string | null; // filled by the backend on resolved chapters
}

export interface Chapter {
  id: string;
  ref?: string | null; // the shared chapter this place uses; its name, looks, fade and music arrive filled in from it
  name: string;
  note: string;
  color?: string | null;
  enabled: boolean;
  start: ChapterStart;
  hold?: ChapterHold | null;
  end?: ChapterStart | null; // when it ends, if before the next one starts; null: it runs until the next starts. Always sent by a save
  fade_minutes: number;
  variants: Variant[];
  motion_entity?: string | null;
  motion_hold_minutes: number;
  reevaluate: boolean;
  music: ChapterMusic | null; // always sent, null included: a save without it keeps the stored music
  on_hand_change: HandChangeMode; // what a change made by hand does while the chapter runs
  hold_minutes: number; // how long a "hold_for" hold lasts
  leave_on: boolean; // with "put_back": a lamp the look has off that somebody switches on is left on until the next look
  pace: ChapterPace | null; // its own times for following the sky; null: the building's. Always sent, as music is
}

export type HandChangeMode = "hold" | "hold_for" | "carry_on" | "put_back";

/** A shared chapter: one entry in the list of chapters (Chapters page). How it starts, its hold and whether it is on
 * belong to each template or day that uses it (`Chapter`). */
export type ChapterDef = Omit<Chapter, "enabled" | "start" | "hold" | "end" | "ref">;

/** A chapter's own times for following the sky, in place of the building's (Settings → Light levels). */
export interface ChapterPace {
  stay_minutes: number;
  quiet_end_minutes: number;
}

/** The kinds that start or stop what plays. Every other kind sets up where and how loud it is heard. */
export const PLAY_KINDS: MusicKind[] = ["spotify_context", "play_playlist", "play", "pause", "stop"];

/** Other music for a chapter on the days that pass every condition. */
export interface MusicChoice {
  id: string;
  name: string;
  when: RuleCondition[];
  plays: MusicAction[];
  inherit_plays: boolean; // play what the chapter plays
  setup: MusicAction[];
  inherit_setup: boolean; // use the chapter's zones, fades and inputs
}

/** A chapter's music: it runs once, when the chapter comes on. Choices are checked top to bottom. */
export interface ChapterMusic {
  plays: MusicAction[]; // what plays
  setup: MusicAction[]; // zones, fades, inputs
  choices: MusicChoice[];
}

export interface TimeoutBand {
  start: string; // HH:MM; runs until the next band's start, the last one wraps past midnight
  minutes: number;
}

/** Run only when occupied: lights off while the building is empty, the look on activity, a slow fade-off after. */
export interface PresenceConfig {
  enabled: boolean;
  sensor?: string | null; // entity_id or group:<id>
  timeouts: TimeoutBand[];
  off_scene_id?: string | null;
  fade_off_minutes: number;
  keep_awake?: string | null; // entity_id or group:<id>: holds the lights on once they are on, never lights an empty building
}

export interface PresenceStatus {
  state: "empty" | "in_use" | "fading_off";
  since: string;
  last_activity: string;
  active: boolean; // someone is on the sensors right now
  kept_awake_by?: string | null; // set while only the keep-awake sensor holds the lights on
  timeout_minutes: number;
  off_at: string | null;
  fade_ends_at: string | null;
  by_hand: boolean;
  sensor: string | null;
  sensor_down: boolean;
  cause: string;
}

export interface Template {
  id: string;
  name: string;
  description: string;
  color?: string | null;
  chapters: Chapter[];
  presence?: PresenceConfig | null;
  default_chapter?: string | null; // a shared chapter's id: runs whenever the template runs and no chapter does; null: the storyline's. Always sent by a save
  unnamed_lamps?: "leave" | "default"; // the lamps a look does not name: left alone, or given the default's look. Always sent
}

/** One time a template ran, from `api/template-runs`. `via` is a plain string so a value from a later version still renders. */
export interface TemplateRun {
  date: string; // the day, YYYY-MM-DD
  at: string; // when, ISO
  via: string; // "default", "rule", "chosen", "away"
  why: string;
  rule_id: string | null;
}

// ----------------------------------------------------------------------------- away mode

/** Away mode, set once in Settings. The periods are stored apart from it and go through the away routes. */
export interface AwayConfig {
  template_id?: string | null; // runs while the building is empty
  sensor?: string | null; // entity_id or group:<id>
  timeouts: TimeoutBand[]; // quiet time before the away lights return
  fade_back_minutes: number;
}

/** Whole days: away from 00:00 on `start` to midnight at the end of `end`. */
export interface AwayPeriod {
  id: string;
  start: string; // YYYY-MM-DD
  end: string; // YYYY-MM-DD
  note: string;
  current?: boolean; // today is inside it
}

/** GET api/away and EngineStatus.away: whether Away is set up, its queue, and where the running period stands. */
export interface AwayStatus {
  configured: boolean;
  active: boolean; // an away period is running right now
  state: "away" | "visit" | "returning" | null; // away lights / someone is there / fading back to the away lights
  periods: AwayPeriod[]; // soonest first
  problem: string | null; // why it is not configured
  // when configured
  template?: string;
  template_id?: string;
  sensor?: string;
  timeout_minutes?: number; // the quiet time that applies right now
  fade_back_minutes?: number;
  // when active
  since?: string;
  period?: AwayPeriod;
  until?: string; // midnight at the end of the period's last day
  normal_template?: string | null; // what someone walking in gets today
  normal_template_id?: string | null;
  normal_template_kind?: TemplateKind | null; // how it was chosen: custom, rule, default, own or none
  sensor_active?: boolean;
  sensor_down?: boolean;
  back_at?: string | null; // state visit and quiet: when the fade back starts
  fade_ends_at?: string | null; // state returning: when the away lights are fully back
  cause?: string;
}

/** What the away routes that change something answer: the outcome, then the view as it is now. */
export interface AwayResult extends AwayStatus {
  ok: boolean;
  message: string | null; // written to be shown as it is
}

// ----------------------------------------------------------------------------- template rules

export type RuleConditionKind = "calendar" | "weekday" | "date_range" | "entity" | "numeric";

/** A stored condition's kind: the five kinds, and "named" (a condition from `Settings.named_conditions`, by id), which the
 *  pickers offer first when the site has any. A named condition itself never holds another. */
export type StoredConditionKind = RuleConditionKind | "named";

export interface RuleCondition {
  kind: StoredConditionKind;
  condition_id?: string | null; // named: the id of one of the site's named conditions
  negate: boolean;
  calendars: string[];
  field: "summary" | "location" | "description";
  match: "contains" | "exact" | "regex";
  terms: string[];
  all_day?: boolean | null;
  weekdays: number[]; // Monday == 0
  start?: string | null; // YYYY-MM-DD or MM-DD
  end?: string | null;
  entity_id?: string | null; // entity or group:<id>
  state: string;
  above?: number | null;
  below?: number | null;
}

export interface TemplateRule {
  id: string;
  name: string;
  enabled: boolean;
  template_id?: string | null; // null = nothing runs
  conditions: RuleCondition[];
  valid_from?: string | null;
  valid_until?: string | null;
  set_occupied?: boolean | null;
  auto: "default" | "on" | "off";
  note: string;
}

export interface TemplateDecision {
  template_id: string | null;
  rule_id: string;
  rule_name: string;
  why: string;
  at: string;
  matched: string[];
}

export interface RuleMatch {
  rule_id: string;
  rule_name: string;
  template_id: string | null;
  template_name?: string | null;
  why: string;
}

/** A calendar event as typed under Templates → Rules, to try the saved rules on. */
export interface EventToTry {
  title: string;
  location: string;
  description: string;
  calendar: string | null; // null: on every calendar set up
  all_day: boolean;
  date: string; // YYYY-MM-DD
}

/** What a calendar pick does to one of the site's named conditions. */
export interface PickSwitch {
  id: string;
  name: string;
  on: boolean;
}

/** What one rule makes of the event. `counts`: a calendar condition matches it, one of the rule's own or of a named condition
 * that no pick switches; the rule may fail all the same, on another condition. */
export interface TriedRule {
  id: string;
  name: string;
  enabled: boolean;
  template: string | null;
  answer: DayCondition["answer"];
  why: string;
  counts: boolean;
}

/** What the saved rules make of an event, on a day with that event alone. A paused rule is judged as if it were on, and never wins. */
export interface TriedEvent {
  date: string;
  pick: { word: string; switches: PickSwitch[] } | null; // null: the title is not a calendar pick. A pick is an event for the rules too
  rules: TriedRule[]; // in the rules' order
  winner: string | null; // the id of the rule that would take the day; null: none
  runs: string | null; // the name of the template the day would run, by that rule or as the default; null: nothing runs
}

/** An event on the calendar on one of the coming days: one that lasts several days is there once for each. */
interface OnCalendar {
  date: string;
  calendar: string;
  title: string | null;
  as_last_known?: boolean; // from what the calendar last said, not from a fresh read
}

export interface ComingEvent extends OnCalendar {
  all_day: boolean;
  takes: boolean; // the rule has this day. False says only that it does not: not that another rule does
}

export interface ComingPick extends OnCalendar {
  word: string;
  switches: (PickSwitch & { used: boolean })[]; // `used`: the condition goes by this pick on the day; none: no condition has the word
}

/** The events the rules matched and the calendar picks, from today to the last of the coming days. */
export interface ComingMatches {
  from: string;
  to: string;
  unread: string[]; // the calendars of which nothing is known for one of the days or more
  // In the rules' order, a paused one's as if it were on. `by_pick`: the dates a rule has through a calendar pick, with none of its events.
  rules: { id: string; name: string; enabled: boolean; events: ComingEvent[]; by_pick: string[] }[];
  picks: ComingPick[];
}

export interface TimeWindow {
  start: string;
  end: string;
}

export interface ChapterOverride {
  chapter_id: string;
  start?: ChapterStart | null;
  variant_key?: string | null;
  enabled?: boolean | null;
}

export interface DayPlan {
  date: string;
  template_id?: string | null;
  chapter_overrides: ChapterOverride[];
  extra_chapters: Chapter[];
  chapters?: Chapter[] | null; // set = the day runs its own chapters (detached from any template)
  auto: "default" | "on" | "off" | "windows";
  auto_windows: TimeWindow[];
  occupied?: boolean | null; // true = forced occupied; null = automatic
  notes: string;
  decision?: TemplateDecision | null; // the rule that took this day
  presence?: PresenceConfig | null; // copied from the template when the day got its own chapters
  default_chapter?: string | null; // likewise: matters only while the day has its own chapters. Always sent by a save
  unnamed_lamps?: "leave" | "default" | null; // likewise
}

/** POST api/plans/{day}/template: change a day's template at once. `template_id: null` hands the day back to the rules
 * and the default. `when`, `fade_minutes` and `music` matter only for today; `replace_own` drops a day's own chapters. */
export interface SetTemplateBody {
  template_id: string | null;
  when?: "now" | "next_chapter";
  fade_minutes?: number;
  music?: "keep";
  replace_own?: boolean;
}

/** Its answer; `message` says what the change did, written to be shown as it is. A refusal is an HTTP 400 instead. */
export interface SetTemplateAnswer {
  ok: boolean;
  message: string;
  plan: DayPlan | null;
}

/** GET api/template-outlook, per template id: whether Cadence would be driving under it now, and when it next would be. */
export interface TemplateOutlook {
  occupied_only: boolean; // runs only when someone is there
  auto_now: boolean; // auto mode would be on right now
  auto_at: string | null; // when not: HH:MM on the building's clock when it next comes on today, if it does
}

export type OccupiedReason = "forced" | "forced_off" | "rule" | "template" | "none";
// "away" is only ever the template running right now (EngineStatus): the Away template, while the building is empty.
export type TemplateKind = "own" | "custom" | "rule" | "default" | "none" | "away";

export interface SkyConfig {
  lux_entity?: string | null;
  weather_entity?: string | null;
  dark_elevation: number;
  light_elevation: number;
  window_elevation: number;
  levels: SkyLevel[]; // dimmest first; the first has no band
  smooth_minutes: number;
  min_stay_minutes: number;
  quiet_end_minutes: number;
  no_sensor_level: string;
  stale_minutes: number;
}

/** One light level: it begins at `low` lux and is fully reached at `high`. */
export interface SkyLevel {
  key: string;
  name: string;
  low: number | null;
  high: number | null;
  slide: boolean;
}

export interface SensorGroup {
  id: string;
  name: string;
  entities: string[];
  mode: "any" | "all";
  description: string;
}

/** A condition the site defines once and uses by name in rules, looks and music choices. Its id is made once and never changes. */
export interface NamedCondition {
  id: string;
  name: string;
  description: string;
  conditions: RuleCondition[]; // all must hold; none is itself a named one
  by_hand: boolean; // may have no conditions: it then holds only where it is switched on by hand
  on_words: string[]; // an event titled "Cadence: <word>" (a calendar pick) switches it on for its dates
  off_words: string[]; // ... and off; one word cannot be in both
}

export interface Settings {
  schema_version?: number;
  default_template_id?: string | null;
  default_chapter: string | null; // a shared chapter's id: the default beneath every day whose template picks none, and all day on a day with no chapters
  rules: TemplateRule[];
  rule_scan_until: string;
  auto_source: "either" | "schedule" | "entity" | "always";
  auto_schedule: { windows: Record<string, TimeWindow[]> };
  auto_entity?: string | null;
  motion_entity?: string | null;
  asleep_entity?: string | null;
  sky: SkyConfig;
  calendars: string[];
  named_conditions: NamedCondition[]; // the site's; kept by the server when a page does not send them
  sensor_groups: SensorGroup[];
  spotify_entity?: string | null;
  site_name: string;
  dry_run: boolean;
  override_grace_seconds: number;
  away: AwayConfig;
  lutron_fade: boolean;
  resend_after_minutes: number | null; // send the look again after Cadence was away for longer than this; null: never
  resend_left_alone: boolean; // ... and, after a power cut, to the lights left alone too; means nothing while the minutes are null
  hold_mode: "next_chapter" | "timeout"; // no longer used: each chapter says how long a hold lasts; kept as stored
  hold_timeout_minutes: number; // no longer used, as hold_mode
  tick_seconds: number;
}

export interface ResolvedChapter {
  chapter_id: string;
  ref?: string | null; // the shared chapter this place uses, if it uses one
  name: string;
  kind: StartKind;
  start: string | null;
  nominal: string;
  pending_condition: boolean;
  latest?: string | null; // ISO: a waiting chapter starts at whatever its condition says by then; null: no hard start
  end?: string | null; // ISO: when the chapter ends, if it ends before the next starts and that is known
  end_pending?: boolean; // its end is a waiting one that has not happened yet
  end_latest?: string | null; // ISO: a waiting end happens by then whatever its condition says
  end_kind?: StartKind | null;
  fade_minutes: number;
  color?: string | null;
  variants: Variant[];
  forced_variant?: string | null;
  enabled: boolean;
  note: string;
  source: "template" | "day" | "own";
  music: (MusicAction & { ref?: string })[];
  music_name?: string | null; // the music condition that applies on the day; null for the chapter's own music
  hold?: ChapterHold | null;
  held_by?: string | null;
  start_entity?: string | null;
  day?: string | null; // the row's own day (ISO date): the date of the template it is on
  tail?: boolean; // its start is marked after midnight: it starts on the day after `day` and still belongs to its night
  end_earliest?: string | null; // ISO: the earliest a waiting end can come, present only where `end_latest` is
  light_from?: string | null; // ISO: a start by light may begin from then until `start` (the sun time); present only on such a row
  by?: "light" | null; // the status's rows only: it started by light, so `start` is when it started and `nominal` the sun time
}

export interface CarryOver {
  chapter_id: string;
  name: string;
  color?: string | null;
  until: string | null;
  since?: string | null; // ISO: when the carried chapter began, present only when that was after 00:00
  // The template the day before ran, on the status only, while the running chapter is yesterday's (none: its own chapters).
  template?: string | null;
  template_id?: string | null;
}

export interface SpotifyItem {
  uri: string;
  name: string;
  type: "playlist" | "album" | "artist";
  subtitle: string;
  extra: string;
  image: string | null;
  image_large: string | null;
}

export interface CalendarEvent {
  calendar: string;
  summary: string | null;
  start: string;
  end: string;
  all_day: boolean;
  location?: string | null;
  description?: string | null;
}

export interface DayView {
  date: string;
  template_id: string | null;
  template_name: string | null;
  plan: DayPlan | null;
  chapters: ResolvedChapter[];
  auto_windows: TimeWindow[];
  auto_mode: string;
  occupied: boolean | null;
  occupied_reason: OccupiedReason;
  detached: boolean;
  template_kind: TemplateKind;
  template_reason: string;
  rule_id?: string | null;
  rule_name?: string | null;
  decided: boolean;
  predicted: boolean;
  conflicts: RuleMatch[];
  pending_rules: RuleMatch[];
  events: CalendarEvent[];
  sunrise: string | null;
  sunset: string | null;
  carry_over?: CarryOver | null;
  away?: boolean; // inside an away period: the Away template runs whenever the building is empty
  beneath?: Beneath | null; // the default the day's template (or the day itself, with its own chapters) picks, else the storyline's
  conditions?: DayCondition[]; // each of the site's named conditions as judged for the day, in the site's order (0.26.0)
  open_until?: string | null; // "HH:MM": the "decide by" time while the day's decision may still change; else null (0.26.0)
  calendar_says?: string; // today, once it is fixed: what the calendar and the rules would now give it instead; there only then (0.29.0)
}

/** One of the site's named conditions as judged for a day in the Planner: with the calendars as last read for that day,
 * the switches for the date, and the sensors only for today. */
export interface DayCondition {
  id: string;
  name: string;
  answer: "holds" | "does not hold" | "cannot tell";
  why: string;
  by_hand: boolean | null; // switched on (true) or off (false) by hand for the date; null: not switched in the app
  picks?: DayPick[]; // the calendar picks for the date, those that do not count too; there only when there are any (0.29.0)
}

/** A calendar pick for a named condition on a day: an event titled "Cadence: <word>" that switches it. */
export interface DayPick {
  on: boolean;
  title: string;
  calendar: string;
  used: boolean; // the condition goes by it: it is not switched in the app for the date, and no other pick wins
}

/** The default beneath a day: the shared chapter that runs whenever no chapter of the day does. `id` is
 * the shared chapter's; while it runs, the status's chapter id is "default:" + `id`. */
export interface Beneath {
  id: string;
  name: string;
  color?: string | null;
}

export interface ManualHold {
  active: boolean;
  since?: string | null;
  until?: string | null;
  reason: string;
  timed?: boolean; // ends at `until` (a chapter that holds for a set time); otherwise at the next chapter
}

export interface EngineStatus {
  ha_connected: boolean;
  dry_run: boolean;
  now: string;
  timezone: string;
  auto_active: boolean;
  auto_reason: string;
  auto_override: "none" | "on" | "off";
  date: string;
  template_id: string | null;
  template_name: string | null;
  template_kind?: TemplateKind;
  template_reason?: string;
  // `beneath`: the default runs (its id is "default:<chapter id>"); `end`/`end_pending` only for a chapter with an end.
  chapter: { id: string; name: string; start: string | null; fade_minutes: number; color?: string | null; note: string; kind: StartKind; beneath?: boolean; end?: string | null; end_pending?: boolean } | null;
  variant: { key: string; label: string } | null;
  scenes: { id: string; name: string; color?: string | null }[];
  // The default when the running chapter's end comes first (`beneath`): `at` is null for a waiting end.
  next_chapter: { id: string; name: string; at: string | null; pending_condition?: boolean | null; kind: StartKind | null; beneath?: boolean } | null;
  // While Home Assistant is not answering the engine holds the level: `sensor` is "unknown", `mode`, `lux`, `smoothed`
  // and `elevation` are null, and before a first level is picked `state`, `level` and `name` are null too.
  sky: {
    state: SkyState | null;
    level: number | null;
    name: string | null;
    mode: "night" | "dawn" | "day" | "dusk" | null;
    sensor: "live" | "waiting" | "offline" | "none" | "unknown" | null;
    smoothed: number | null;
    lux: number | null;
    elevation: number | null;
    reason: string;
    weather: string | null;
    lux_entity: string | null;
    held: "transition" | "chapter_end" | null;
  };
  motion: { active: boolean | null; entity: string | null; last_on: string | null };
  asleep: boolean | null;
  occupied: boolean | null;
  occupied_reason?: OccupiedReason;
  hold: ManualHold;
  // The latest change by hand Cadence judged. `text` says which lights, what happened and who or what; `outcome` is what it did.
  hand_change?: { at: string; text: string; outcome: "hold" | "carry_on" | "put_back" | "gave_up" } | null;
  sun: { sunrise: string | null; sunset: string | null; elevation: number | null };
  fading: { led: string; want: string; until: string }[];
  timeline: ResolvedChapter[];
  after_midnight?: ResolvedChapter[]; // today's chapters that start after midnight, present only when there are any
  // Tomorrow as the planner predicts it (only what the Now page reads of it): `nominal` is a start by light's sun time,
  // and `light_from` is there only on such a chapter.
  tomorrow?: { date: string; chapters: { id: string; nominal: string; light_from?: string | null }[] } | null;
  carried?: boolean; // there, and true, only while the running chapter is yesterday's (or the default of yesterday's night)
  carry_over?: CarryOver | null;
  chapter_hold?: { chapter: string; chapter_id: string; entity_id: string; label?: string | null; while_state: string; until: string | null } | null;
  last_apply: { date: string; chapter_id: string; variant_key: string | null; at: string; scenes: string[] } | null;
  beneath?: Beneath | null; // today's default, as in DayView
  closing?: { since: string; until: string } | null; // ISO: there only while the running chapter fades out, as the building is quiet
  presence?: PresenceStatus | null;
  away?: AwayStatus | null;
}

export interface HAEntity {
  entity_id: string;
  name: string;
  state: string;
  device_class?: string | null;
  unit?: string | null;
  keypad?: string | null;
  scene?: string | null;
  source_list?: string[] | null;
}

export interface LogEntry {
  seq: number;
  ts: number;
  level: string;
  kind: string;
  message: string;
  detail: unknown;
  storyline?: string;
}

/** GET api/storylines, one row each. `problem` is only on one that could not be started: why. It can only be removed. */
export interface Storyline {
  id: string;
  name: string;
  color: string | null;
  order: number;
  dry_run: boolean; // the first's is the site's own switch
  problem?: string;
}

/** GET api/storylines/<id>/contents: how much a storyline holds, which is what goes when it is removed. */
export interface StorylineContents {
  templates: number;
  chapters: number;
  scenes: number;
  lamp_groups: number;
  lamp_scenes: number;
  days: number;
}

export interface Boot {
  basePath: string;
  version: string;
  user: { name: string; via: string } | null;
  googleLogin: boolean;
}
