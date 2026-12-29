import { mdiClose, mdiPlus } from "@mdi/js";
import { useEffect, useRef, useState } from "react";
import { SNAP_MINUTES, api, fmtTime, hhmm, snapHHMM } from "../api";
import type { ChapterStart, ResolvedChapter, StartKind, TimeWindow } from "../types";
import { SensorRef } from "./SensorRef";
import { Btn, IconBtn, NumberInput, Toggle, Warnings } from "./ui";

/** A start with no light level (sent as null so a save clears it; an end carries them too, where they mean nothing). */
const NO_LIGHT = { light_lux: null, light_not_before: null };

export function defaultStart(kind: StartKind): ChapterStart {
  if (kind === "clock") return { kind, time: "08:00", direction: "setting", offset_minutes: 0, after_midnight: false, ...NO_LIGHT };
  if (kind === "sun") return { kind, sun_event: "sunset", elevation: -5, direction: "setting", offset_minutes: 0, latest: "21:30", after_midnight: false, ...NO_LIGHT };
  if (kind === "sensor") return { kind, entity_id: null, to_state: "on", direction: "setting", offset_minutes: 0, earliest: "06:00", latest: "06:45", after_midnight: false, ...NO_LIGHT };
  return { kind, direction: "setting", offset_minutes: 0, earliest: "21:00", latest: "01:00", after_midnight: false, ...NO_LIGHT };
}

/** A new end of the kind picked: as a new start, but a clock end comes at 22:00, and there is one kind more (a building that
 * has been quiet for 15 minutes, from 21:00 to 04:00). */
export function defaultEnd(kind: StartKind): ChapterStart {
  if (kind === "quiet") return { kind, entity_id: null, quiet_minutes: 15, direction: "setting", offset_minutes: 0, earliest: "21:00", latest: "04:00", after_midnight: false, ...NO_LIGHT };
  return kind === "clock" ? { ...defaultStart(kind), time: "22:00" } : defaultStart(kind);
}

const before = (t: string | null | undefined, to: string) => !!t && t < to;

/** Whether a start may be marked "after midnight" (the server refuses a mark on any other): a clock time from 00:00 to
 * 11:59; a sun start that rises (a sunrise, a civil dawn, a sun angle while rising); a start that waits (motion, asleep, a
 * sensor) whose earliest and latest are both set, both before 12:00, the latest after the earliest. */
export function mayAfterMidnight(s: ChapterStart): boolean {
  if (s.kind === "clock") return before(s.time, "12:00");
  if (s.kind === "sun") return s.sun_event === "sunrise" || s.sun_event === "dawn" || (s.sun_event === "elevation" && s.direction === "rising");
  return before(s.earliest, "12:00") && before(s.latest, "12:00") && !!s.earliest && !!s.latest && s.latest > s.earliest;
}

/** A start with the mark cleared when it may not carry one (a kind or time was changed): what is saved never asks the
 * server for a mark it refuses. A start that is not marked is returned as it is. */
export function settled(s: ChapterStart): ChapterStart {
  // A clock time being typed in (empty for the moment) keeps its mark until there is a time to judge.
  // The same for a waiting start's earliest or latest while one of them is empty.
  if (s.kind === "clock" && !s.time) return s;
  if ((s.kind === "motion" || s.kind === "asleep" || s.kind === "sensor") && (!s.earliest || !s.latest)) return s;
  return s.after_midnight && !mayAfterMidnight(s) ? { ...s, after_midnight: false } : s;
}

/** A clock start moved to `minute` of its day's column (24:00 and later are the next calendar day, as a chapter after
 * midnight is drawn). A start dropped below midnight, or already marked and kept before noon, is after midnight; a marked
 * one taken to noon or later is not (the mark is cleared in the same change). Only the time and the mark change. */
export function movedStart(start: ChapterStart, minute: number): ChapterStart {
  const time = hhmm(minute);
  const night = minute >= 1440 || !!start.after_midnight;
  return { ...start, time, after_midnight: night && time < "12:00" };
}

/** The times of an end that are at or before its chapter's start and so fall the next morning, as the server reads
 * them: a clock end's time, a waiting end's earliest and latest. Only when the start is a time of day (a clock start,
 * or a waiting start's earliest); a sun time is not known here, so nothing is said of it. */
export function endsNextMorning(end: ChapterStart, start: ChapterStart): string[] {
  const from = start.kind === "clock" ? start.time : start.kind === "sun" ? null : start.earliest;
  if (!from) return [];
  const times = end.kind === "clock" ? [end.time] : end.kind === "sun" ? [] : [end.earliest, end.latest];
  return times.filter((t): t is string => !!t && t <= from);
}

const TIME = "input sm w-[7.5rem]";
const QUIET_MAX = 1440; // the most quiet minutes the server takes: a day

/** What `GET api/sky/reading` answers: whether a light sensor is set and what it reads now (smoothed; null: not reporting). */
interface SkyReading {
  configured: boolean;
  smoothed: number | null;
}

/** Whether a sun start rises (a sunrise, a civil dawn, a sun angle while rising) rather than sets: which way "the outside light" has to go. */
const rises = (s: ChapterStart) => s.sun_event === "sunrise" || s.sun_event === "dawn" || (s.sun_event === "elevation" && s.direction === "rising");

/**
 * "Or sooner by light", for a start by the sun: a switch, then the level the outside light has to pass (a setting start
 * waits for it to fall below, a rising one for it to rise above) and an optional "not before" time. Both keys are always
 * sent together: the level a number (null while the field is empty or the switch is off), the time null when empty. Turned
 * off, only the level is cleared: the time stays in the draft, as typed. The light sensor is read when this opens and
 * again when the switch is turned on, not on a timer; a request that fails shows nothing. `row` is the server's drawing of
 * this chapter from the draft, when it has one that is current: a "not before" time that leaves no window shows there as
 * a row with no `light_from`. That drawing is of one day (`onDay`: the day being planned; else today), so the warning says
 * which, with that day's sun time.
 */
function LightStart({ value, set, row, onDay }: { value: ChapterStart; set: (patch: Partial<ChapterStart>) => void; row?: ResolvedChapter | null; onDay?: boolean }) {
  const [on, setOn] = useState(value.light_lux != null);
  const [reading, setReading] = useState<SkyReading | null>(null);
  const asked = useRef(0);
  const read = () => {
    const n = ++asked.current;
    api.get<SkyReading>("api/sky/reading").then(
      (r) => n === asked.current && setReading(r),
      () => n === asked.current && setReading(null),
    );
  };
  useEffect(() => {
    read();
    return () => {
      asked.current++; // an answer after this is closed is dropped
    };
  }, []);
  // A level that arrives from outside (the draft was changed elsewhere) shows the switch on.
  useEffect(() => {
    if (value.light_lux != null) setOn(true);
  }, [value.light_lux]);
  const keys = { light_lux: value.light_lux ?? null, light_not_before: value.light_not_before ?? null };
  const sensor =
    reading === null ? null : !reading.configured ? (
      <p className="help">No light sensor is set (Settings, Light levels): this will start at the sun time.</p>
    ) : reading.smoothed === null ? (
      <p className="help">The light sensor is not reporting now.</p>
    ) : null;
  const now = reading?.configured && reading.smoothed !== null ? `Outside now: ${Math.round(reading.smoothed).toLocaleString("en-GB")} lx` : null;
  const closed = on && value.light_lux != null && !!value.light_not_before && row && !row.light_from;
  return (
    <>
      <Toggle
        checked={on}
        onChange={(v) => {
          setOn(v);
          if (v) read();
          else set({ ...keys, light_lux: null });
        }}
        label="Or sooner by light"
        help="The chapter still starts at the sun time at the latest. It can start up to three hours sooner when the light sensor says so. With no light sensor, or one that has been quiet for a while, it starts at the sun time."
      />
      {on ? (
        <>
          <div className="inline-text">
            <span>{rises(value) ? "when the outside light rises above" : "when the outside light falls below"}</span>
            <NumberInput value={value.light_lux} onChange={(v) => set({ ...keys, light_lux: v })} step={10} min={0} width={90} />
            <span>lux</span>
            {now ? <span className="help">{now}</span> : null}
            {value.light_lux == null ? <span className="help">Give a light level. Without one this is saved as off.</span> : null}
          </div>
          <div className="inline-text">
            <span>not before</span>
            <input type="time" className={TIME} value={value.light_not_before ?? ""} onChange={(e) => set({ ...keys, light_not_before: e.target.value || null })} title="It does not start by light before this time; empty: up to three hours before the sun time" />
          </div>
          {sensor}
          <Warnings of={closed ? [`With this "not before" time it would not start by light ${onDay ? "on this day" : "today"} (the sun time is ${fmtTime(row?.start ?? row?.nominal)}).`] : []} />
        </>
      ) : null}
    </>
  );
}

const WAITS = { motion: "motion", asleep: "asleep sensor", sensor: "sensor" } as const;

type StartProps = { value: ChapterStart; onChange: (s: ChapterStart) => void; end?: undefined; row?: ResolvedChapter | null; onDay?: boolean };
/** An end: the same choices with an end's words, and a first choice of none ("When the next chapter starts"). */
type EndProps = { value: ChapterStart | null; onChange: (s: ChapterStart | null) => void; end: true };

/** How a chapter starts, or (`end`) how it ends: the same shape and the same fields, in other words. */
export function StartEditor(props: StartProps | EndProps) {
  const isEnd = !!props.end;
  const emit = props.onChange as (s: ChapterStart | null) => void;
  const value = props.value;
  const kinds = (
    <select
      className="select sm"
      value={value?.kind ?? ""}
      onChange={(e) => emit(e.target.value ? (isEnd ? defaultEnd : defaultStart)(e.target.value as StartKind) : null)}
    >
      {isEnd ? (
        <>
          <option value="">When the next chapter starts</option>
          <option value="clock">Ends at…</option>
          <option value="sun">Ends relative to the sun</option>
          <option value="motion">Ends when motion is quiet (the chapter's own motion sensor)</option>
          <option value="asleep">Ends when the building is asleep</option>
          <option value="sensor">Ends when a sensor changes</option>
          <option value="quiet">Ends when the building is quiet</option>
        </>
      ) : (
        <>
          <option value="clock">At a clock time</option>
          <option value="sun">Relative to the sun</option>
          <option value="motion">When motion is seen</option>
          <option value="asleep">When the building falls asleep</option>
          <option value="sensor">When a sensor changes</option>
        </>
      )}
    </select>
  );
  if (!value) return <div className="inline-text">{kinds}</div>;
  // A start that no longer allows the mark (its kind, time or sun event was changed) loses it in the same change.
  const set = (patch: Partial<ChapterStart>) => emit(isEnd ? { ...value, ...patch } : settled({ ...value, ...patch }));
  return (
    <div className="flex flex-col gap-2">
      <div className="inline-text">
        {kinds}
        {value.kind === "clock" ? <input type="time" className={TIME} step={SNAP_MINUTES * 60} value={value.time ?? ""} onChange={(e) => set({ time: snapHHMM(e.target.value) })} /> : null}
      </div>
      {value.kind === "sun" ? (
        <div className="inline-text">
          <select className="select sm" value={value.sun_event ?? "sunset"} onChange={(e) => set({ sun_event: e.target.value as ChapterStart["sun_event"] })}>
            <option value="sunrise">Sunrise</option>
            <option value="sunset">Sunset</option>
            <option value="dawn">Civil dawn</option>
            <option value="dusk">Civil dusk</option>
            <option value="elevation">Sun elevation…</option>
          </select>
          {value.sun_event === "elevation" ? (
            <>
              <NumberInput value={value.elevation} onChange={(v) => set({ elevation: v })} step={0.5} min={-90} max={90} width={72} />
              <span>°</span>
              <select className="select sm" value={value.direction} onChange={(e) => set({ direction: e.target.value as "rising" | "setting" })}>
                <option value="setting">while setting</option>
                <option value="rising">while rising</option>
              </select>
            </>
          ) : null}
          <span>offset</span>
          <NumberInput value={value.offset_minutes} onChange={(v) => set({ offset_minutes: v ?? 0 })} step={5} width={72} />
          <span>{isEnd ? "min · if the sun never gets there, at" : "min · fallback"}</span>
          <input type="time" className={TIME} value={value.latest ?? ""} onChange={(e) => set({ latest: e.target.value || null })} title={isEnd ? "If the sun never reaches that point that day, end at this time" : "If the sun never reaches that point today, start at this time"} />
        </div>
      ) : null}
      {value.kind === "sensor" ? (
        <div className="inline-text">
          <SensorRef value={value.entity_id} onChange={(v) => set({ entity_id: v })} />
          <span>{isEnd ? "is" : "turns"}</span>
          <select className="select sm" value={value.to_state ?? "on"} onChange={(e) => set({ to_state: e.target.value as "on" | "off" })}>
            <option value="on">on</option>
            <option value="off">off</option>
          </select>
        </div>
      ) : null}
      {value.kind === "quiet" ? (
        <>
          <SensorRef value={value.entity_id} onChange={(v) => set({ entity_id: v })} />
          <div className="inline-text">
            <span>Quiet for</span>
            <NumberInput value={value.quiet_minutes} onChange={(v) => set({ quiet_minutes: v })} min={1} max={QUIET_MAX} width={72} label="Quiet for this many minutes" />
            <span>minutes</span>
          </div>
          <Warnings of={value.quiet_minutes && value.quiet_minutes > 0 && value.quiet_minutes <= QUIET_MAX ? [] : [`Between 1 and ${QUIET_MAX} minutes.`]} />
        </>
      ) : null}
      {value.kind !== "clock" && value.kind !== "sun" && isEnd ? (
        <div className="inline-text">
          <span className="inline-text">
            {value.kind === "quiet" ? "No sooner than" : "no sooner than"}
            <input type="time" className={TIME} value={value.earliest ?? ""} onChange={(e) => set({ earliest: e.target.value || null })} title="It cannot end before this time; empty: from the chapter's start" />
          </span>
          <span className="inline-text">
            {value.kind === "quiet" ? "At the latest" : "· at the latest"}
            <input type="time" className={TIME} value={value.latest ?? ""} onChange={(e) => set({ latest: e.target.value || null })} title={value.kind === "quiet" ? "Ends at this time regardless; it cannot be left empty" : "Ends at this time regardless; empty: it waits for the condition"} />
          </span>
        </div>
      ) : null}
      {value.kind === "quiet" ? (
        <p className="help">
          While the sensor sees someone the chapter stays. Once it has been quiet this long the lights fade to the default beneath, over that chapter's fade. Someone seen during the fade brings the look straight back.
        </p>
      ) : null}
      {(value.kind === "motion" || value.kind === "asleep" || value.kind === "sensor") && !isEnd ? (
        <div className="inline-text">
          <span>Hard start at</span>
          <input type="time" className={TIME} value={value.latest ?? ""} onChange={(e) => set({ latest: e.target.value || null })} title="Starts at this time regardless" />
          <span>— or earlier, from</span>
          <input type="time" className={TIME} value={value.earliest ?? ""} onChange={(e) => set({ earliest: e.target.value || null })} title="The sensor can only start it after this time" />
          <span>if the {WAITS[value.kind]} triggers.</span>
        </div>
      ) : null}
      {!isEnd && value.kind === "sun" ? <LightStart value={value} set={set} row={(props as StartProps).row} onDay={(props as StartProps).onDay} /> : null}
      {!isEnd && (mayAfterMidnight(value) || (!!value.after_midnight && settled(value) === value)) ? ( // while a field is being typed in, the mark stays on show
        <Toggle
          checked={!!value.after_midnight}
          onChange={(v) => set({ after_midnight: v })}
          label="After midnight, as the end of this day's night"
          help="The chapter starts on the next calendar day and still belongs to this day: it runs until the next day's first chapter starts."
        />
      ) : null}
    </div>
  );
}

export function WindowsEditor({ value, onChange }: { value: TimeWindow[]; onChange: (w: TimeWindow[]) => void }) {
  return (
    <div className="flex flex-col gap-1.5">
      {value.map((w, i) => (
        <div className="join" key={i}>
          <input type="time" className={TIME} value={w.start} onChange={(e) => onChange(value.map((x, j) => (j === i ? { ...x, start: e.target.value } : x)))} />
          <span className="sep">to</span>
          <input type="time" className={TIME} value={w.end} onChange={(e) => onChange(value.map((x, j) => (j === i ? { ...x, end: e.target.value } : x)))} />
          <IconBtn icon={mdiClose} size="xs" label="Remove window" onClick={() => onChange(value.filter((_, j) => j !== i))} />
        </div>
      ))}
      <div className="inline-text">
        <Btn sm icon={mdiPlus} onClick={() => onChange([...value, { start: "06:30", end: "23:30" }])}>
          Window
        </Btn>
        <span className="help">An end before the start wraps past midnight.</span>
      </div>
    </div>
  );
}
