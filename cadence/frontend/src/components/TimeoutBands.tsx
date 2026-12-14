import { mdiClose, mdiPlus } from "@mdi/js";
import type { TimeoutBand } from "../types";
import { IconBtn, NumberInput } from "./ui";

const TIME = "input sm w-[7.5rem]";

/** What is wrong with a list of quiet-time bands, or null. Whether an empty list is allowed is the caller's call. */
export function timeoutsProblem(bands: TimeoutBand[]): string | null {
  if (bands.some((b) => !b.start || !(b.minutes > 0))) return "Every timeout needs a start time and minutes above zero";
  if (new Set(bands.map((b) => b.start)).size !== bands.length) return "Two timeouts start at the same time";
  return null;
}

/** Rows of "from HH:MM after N min": each applies from its start until the next row's, the last one past midnight. */
export function TimeoutBands(props: { value: TimeoutBand[]; onChange: (bands: TimeoutBand[]) => void; minutes?: number }) {
  const bands = props.value;
  const setBand = (i: number, patch: Partial<TimeoutBand>) => props.onChange(bands.map((b, j) => (j === i ? { ...b, ...patch } : b)));
  return (
    <div className="flex flex-col gap-1.5">
      {bands.map((b, i) => (
        <div key={i} className="inline-text">
          <span>from</span>
          <input type="time" className={TIME} value={b.start} onChange={(e) => setBand(i, { start: e.target.value })} />
          <span>after</span>
          <NumberInput value={b.minutes} min={1} step={5} width={80} onChange={(v) => setBand(i, { minutes: v ?? 0 })} />
          <span>min</span>
          {bands.length > 1 ? <IconBtn icon={mdiClose} size="xs" soft label="Remove" onClick={() => props.onChange(bands.filter((_, j) => j !== i))} /> : null}
        </div>
      ))}
      <div>
        <IconBtn icon={mdiPlus} size="sm" soft label="Add a timeout" onClick={() => props.onChange([...bands, { start: bands.length ? "" : "00:00", minutes: props.minutes ?? 30 }])} />
      </div>
    </div>
  );
}
