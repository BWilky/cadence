import { mdiMotionSensor } from "@mdi/js";
import { fmtTime } from "../api";
import type { CadenceScene, PresenceConfig, PresenceStatus } from "../types";
import { useState } from "react";
import type { SensorGroup } from "../types";
import { SensorRef, sensorLabel, useSensorGroups } from "./SensorRef";
import { TimeoutBands, timeoutsProblem } from "./TimeoutBands";
import { Chip, Field, Fold, Icon, NumberInput, Switch } from "./ui";

/** One line for the tablet and the Now page: where the building is and what happens next. */
export function presenceText(p: PresenceStatus): string {
  if (p.state === "empty") return "Empty · lights off";
  if (p.state === "fading_off") {
    const left = p.fade_ends_at ? Math.max(1, Math.ceil((Date.parse(p.fade_ends_at) - Date.now()) / 60000)) : null;
    return left ? `Fading off · ${left} min left` : "Fading off";
  }
  if (p.sensor_down) return "In use · sensor unavailable, lights stay on";
  if (p.kept_awake_by) return `In use · kept awake by ${p.kept_awake_by}`;
  if (p.active || !p.off_at) return "In use";
  return `In use · off at ${fmtTime(p.off_at)}`;
}

/** What is still missing before an enabled block can be saved, or null. */
export function presenceProblem(p: PresenceConfig | null | undefined): string | null {
  if (!p?.enabled) return null;
  if (!p.sensor) return "Run only when occupied needs a sensor";
  if (!p.off_scene_id) return "Run only when occupied needs an off scene";
  if (!p.timeouts.length) return "Run only when occupied needs at least one timeout";
  return timeoutsProblem(p.timeouts);
}

const EMPTY: PresenceConfig = { enabled: true, sensor: null, timeouts: [{ start: "00:00", minutes: 30 }], off_scene_id: null, fade_off_minutes: 10 };

/** The block in one line, for its closed header. */
function presenceLine(p: PresenceConfig, scenes: CadenceScene[], groups: SensorGroup[]): string {
  const mins = p.timeouts.map((t) => t.minutes).filter((m) => m > 0);
  const lo = Math.min(...mins);
  const hi = Math.max(...mins);
  const quiet = mins.length ? `off after ${lo === hi ? lo : `${lo}–${hi}`} min of quiet` : null;
  const fade = p.fade_off_minutes ? `${p.fade_off_minutes} min fade` : "no fade";
  const off = scenes.find((sc) => sc.id === p.off_scene_id)?.name;
  return [p.sensor ? sensorLabel(p.sensor, groups) : null, quiet, fade, off ? `to ${off}` : null].filter(Boolean).join(" · ");
}

export function PresenceEditor(props: { value: PresenceConfig | null | undefined; onChange: (p: PresenceConfig | null) => void; scenes: CadenceScene[] }) {
  const p = props.value;
  const groups = useSensorGroups();
  const problem = presenceProblem(p);
  const [open, setOpen] = useState(!!problem); // closed while it is complete or off; the header says what it does
  const set = (patch: Partial<PresenceConfig>) => props.onChange({ ...(p ?? EMPTY), ...patch });
  const turn = (v: boolean) => {
    if (p) set({ enabled: v });
    else props.onChange(v ? EMPTY : null);
    if (v) setOpen(true);
  };
  return (
    <Fold
      open={open}
      onToggle={() => setOpen((v) => !v)}
      head={
        <>
          <Icon path={mdiMotionSensor} size="sm" className="muted" />
          <span className="ft">Run only when occupied</span>
          {problem ? (
            <Chip sm tone="attn">
              {problem.replace(/^Run only when occupied needs/, "needs")}
            </Chip>
          ) : (
            <span className="fs">{p?.enabled ? presenceLine(p, props.scenes, groups) : "Off: the day runs whether or not anyone is there"}</span>
          )}
        </>
      }
      right={<Switch sm checked={!!p?.enabled} onChange={turn} label="Lights off while the building is empty" />}
    >
      <p className="help">
        Lights off while the building is empty. On a day that runs this template the chapters only decide which look comes up. The look appears within seconds when someone is there, and everything fades off once it has been quiet for the timeout. Lights switched on by hand get the same timeout. Runs around the clock; the weekly auto schedule does not apply.
      </p>
      {p?.enabled ? (
        <>
          <div className="form-grid">
            <Field label="Someone is there when" tuck help="A sensor or a sensor group (Settings → Sensor groups). Any activity lights the whole building.">
              <SensorRef value={p.sensor} onChange={(v) => set({ sensor: v })} />
            </Field>
            <Field label="Off scene" tuck help="Fired when the building empties. Its keypad LED tells Cadence that everything is off.">
              <select className="select sm w-full" value={p.off_scene_id ?? ""} onChange={(e) => set({ off_scene_id: e.target.value || null })}>
                <option value="">Choose a scene…</option>
                {props.scenes.map((sc) => (
                  <option key={sc.id} value={sc.id}>
                    {sc.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Fade off over (minutes)" tuck help="Movement during the fade brings the light straight back.">
              <NumberInput value={p.fade_off_minutes} min={0} step={1} onChange={(v) => set({ fade_off_minutes: v ?? 0 })} />
            </Field>
          </div>
          <Field
            label="Keeps it awake (optional)"
            tuck
            help="A second sensor or sensor group for rooms with their own lighting, such as a kitchen. Activity there keeps the lights on once they are on and brings them back during the fade-off. It never lights an empty building."
          >
            <SensorRef value={p.keep_awake} onChange={(v) => set({ keep_awake: v })} />
          </Field>
          <Field label="Quiet time before the lights fade off" tuck help="Each row applies from its start time until the next row's; the last one runs past midnight.">
            <TimeoutBands value={p.timeouts} onChange={(timeouts) => set({ timeouts })} />
          </Field>
        </>
      ) : null}
    </Fold>
  );
}
