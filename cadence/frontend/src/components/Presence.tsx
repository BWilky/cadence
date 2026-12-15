import { mdiMotionSensor } from "@mdi/js";
import { fmtTime } from "../api";
import type { CadenceScene, PresenceConfig, PresenceStatus } from "../types";
import { SensorRef } from "./SensorRef";
import { TimeoutBands, timeoutsProblem } from "./TimeoutBands";
import { Field, NumberInput, Section, Toggle } from "./ui";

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

export function PresenceEditor(props: { value: PresenceConfig | null | undefined; onChange: (p: PresenceConfig | null) => void; scenes: CadenceScene[] }) {
  const p = props.value;
  const set = (patch: Partial<PresenceConfig>) => props.onChange({ ...(p ?? EMPTY), ...patch });
  return (
    <Section icon={mdiMotionSensor} title="Run only when occupied">
      <Toggle
        checked={!!p?.enabled}
        onChange={(v) => (p ? set({ enabled: v }) : props.onChange(v ? EMPTY : null))}
        label="Lights off while the building is empty"
        help="On a day that runs this template the chapters only decide which look comes up. The look appears within seconds when someone is there, and everything fades off once it has been quiet for the timeout. Lights switched on by hand get the same timeout. Runs around the clock; the weekly auto schedule does not apply."
        icon={mdiMotionSensor}
      />
      {p?.enabled ? (
        <>
          <div className="form-grid">
            <Field label="Someone is there when" help="A sensor or a sensor group (Settings → Sensor groups). Any activity lights the whole building.">
              <SensorRef value={p.sensor} onChange={(v) => set({ sensor: v })} />
            </Field>
            <Field label="Off scene" help="Fired when the building empties. Its keypad LED tells Cadence that everything is off.">
              <select className="select sm w-full" value={p.off_scene_id ?? ""} onChange={(e) => set({ off_scene_id: e.target.value || null })}>
                <option value="">Choose a scene…</option>
                {props.scenes.map((sc) => (
                  <option key={sc.id} value={sc.id}>
                    {sc.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Fade off over (minutes)" help="Movement during the fade brings the light straight back.">
              <NumberInput value={p.fade_off_minutes} min={0} step={1} onChange={(v) => set({ fade_off_minutes: v ?? 0 })} />
            </Field>
          </div>
          <Field
            label="Keeps it awake (optional)"
            help="A second sensor or sensor group for rooms with their own lighting, such as a kitchen. Activity there keeps the lights on once they are on and brings them back during the fade-off. It never lights an empty building."
          >
            <SensorRef value={p.keep_awake} onChange={(v) => set({ keep_awake: v })} />
          </Field>
          <Field label="Quiet time before the lights fade off" help="Each row applies from its start time until the next row's; the last one runs past midnight.">
            <TimeoutBands value={p.timeouts} onChange={(timeouts) => set({ timeouts })} />
          </Field>
        </>
      ) : null}
    </Section>
  );
}
