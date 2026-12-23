import { mdiClose, mdiPlus } from "@mdi/js";
import { SNAP_MINUTES, snapHHMM } from "../api";
import type { ChapterStart, StartKind, TimeWindow } from "../types";
import { SensorRef } from "./SensorRef";
import { Btn, IconBtn, NumberInput } from "./ui";

export function defaultStart(kind: StartKind): ChapterStart {
  if (kind === "clock") return { kind, time: "08:00", direction: "setting", offset_minutes: 0, after_midnight: false };
  if (kind === "sun") return { kind, sun_event: "sunset", elevation: -5, direction: "setting", offset_minutes: 0, latest: "21:30", after_midnight: false };
  if (kind === "sensor") return { kind, entity_id: null, to_state: "on", direction: "setting", offset_minutes: 0, earliest: "06:00", latest: "06:45", after_midnight: false };
  return { kind, direction: "setting", offset_minutes: 0, earliest: "21:00", latest: "01:00", after_midnight: false };
}

/** A new end of the kind picked: as a new start, but a clock end comes at 22:00. */
export function defaultEnd(kind: StartKind): ChapterStart {
  return kind === "clock" ? { ...defaultStart(kind), time: "22:00" } : defaultStart(kind);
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

const WAITS = { motion: "motion", asleep: "asleep sensor", sensor: "sensor" } as const;

type StartProps = { value: ChapterStart; onChange: (s: ChapterStart) => void; end?: undefined };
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
          <option value="motion">Ends when motion is quiet</option>
          <option value="asleep">Ends when the building is asleep</option>
          <option value="sensor">Ends when a sensor changes</option>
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
  const set = (patch: Partial<ChapterStart>) => emit({ ...value, ...patch });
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
      {(value.kind === "motion" || value.kind === "asleep" || value.kind === "sensor") && isEnd ? (
        <div className="inline-text">
          <span>no sooner than</span>
          <input type="time" className={TIME} value={value.earliest ?? ""} onChange={(e) => set({ earliest: e.target.value || null })} title="It cannot end before this time; empty: from the chapter's start" />
          <span>· at the latest</span>
          <input type="time" className={TIME} value={value.latest ?? ""} onChange={(e) => set({ latest: e.target.value || null })} title="Ends at this time regardless; empty: it waits for the condition" />
        </div>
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
