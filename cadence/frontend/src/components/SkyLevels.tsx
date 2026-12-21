import { mdiClose, mdiPlus, mdiWeatherPartlyCloudy } from "@mdi/js";
import { useEffect, useState } from "react";
import { api } from "../api";
import type { EngineStatus, Settings, SkyConfig, SkyLevel } from "../types";
import { invalidateSensorGroups, levelName } from "./SensorRef";
import { Btn, Dialog, Field, IconBtn, Loading, NumberInput, toast } from "./ui";

/** The key a new light level gets from its name: lower-case letters, digits and underscores, unique in the list. */
function levelKey(name: string, taken: string[]): string {
  const base = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 28) || "level";
  let key = base;
  for (let n = 2; taken.includes(key); n++) key = `${base}_${n}`;
  return key;
}

/** The levels after the first in order of "Begins at", then "Fully reached at", as the engine wants them; or what stops
 *  that, naming the level whose band is not filled in. The first level stays first: it has no band. */
export function levelsInOrder(sky: SkyConfig): SkyConfig | string {
  const [first, ...rest] = sky.levels;
  const blank = rest.find((lv) => typeof lv.low !== "number" || typeof lv.high !== "number" || Number.isNaN(lv.low) || Number.isNaN(lv.high));
  if (blank) return `fill in "Begins at" and "Fully reached at" for ${levelName(blank)}, so it can be put in order`;
  const sorted = [...rest].sort((a, b) => (a.low as number) - (b.low as number) || (a.high as number) - (b.high as number));
  return { ...sky, levels: [first, ...sorted] };
}

/** The light levels, dimmest first. The first has no band and cannot be removed; at least two stay. A new level is
 *  named first and its key is made from that name; a key never changes. Saving puts the levels in order of their bands. */
export function SkyLevelsEditor({ sky, onChange }: { sky: SkyConfig; onChange: (s: SkyConfig) => void }) {
  const levels = sky.levels;
  const [newName, setNewName] = useState("");
  const setLevel = (i: number, patch: Partial<SkyLevel>) => onChange({ ...sky, levels: levels.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
  const add = () => {
    const name = newName.trim();
    if (!name) return;
    const last = levels[levels.length - 1];
    const low = last.high != null ? Math.round(last.high * 2) : 10;
    const lv: SkyLevel = { key: levelKey(name, levels.map((x) => x.key)), name, low, high: low * 3, slide: false };
    onChange({ ...sky, levels: [...levels, lv] });
    setNewName("");
  };
  const remove = (i: number) => {
    const rest = levels.filter((_, j) => j !== i);
    // The no-sensor level must stay a daylight level that exists.
    const gone = levels[i].key === sky.no_sensor_level;
    onChange({ ...sky, levels: rest, no_sensor_level: gone ? rest[1].key : sky.no_sensor_level });
  };
  return (
    <div className="flex flex-col gap-2">
      <div className="label">Light levels, dimmest first</div>
      {levels.map((lv, i) => (
        <div key={lv.key} className="flex flex-col gap-1">
          <div className="fields top">
            <Field label="Name">
              <input type="text" className="input sm" value={lv.name} onChange={(e) => setLevel(i, { name: e.target.value })} />
            </Field>
            {i > 0 ? (
              <>
                <Field label="Begins at (lux)">
                  <NumberInput value={lv.low} min={0} onChange={(v) => setLevel(i, { low: v })} />
                </Field>
                <Field label="Fully reached at (lux)">
                  <NumberInput value={lv.high} min={0} onChange={(v) => setLevel(i, { high: v })} />
                </Field>
                <Field label="At dawn and dusk">
                  <select className="select sm" value={lv.slide ? "slide" : "step"} onChange={(e) => setLevel(i, { slide: e.target.value === "slide" })}>
                    <option value="slide">Change with the sky</option>
                    <option value="step">Change when it is reached</option>
                  </select>
                </Field>
              </>
            ) : null}
            {i > 0 ? <IconBtn icon={mdiClose} label={`Remove ${levelName(lv)}`} size="sm" disabled={levels.length <= 2} onClick={() => remove(i)} /> : null}
          </div>
          {i > 0 && lv.slide ? <p className="help">For now the look changes once, at the middle of the band{middle(lv)}. Sliding between the two looks comes with Lutron Scene Fade 0.2.</p> : null}
        </div>
      ))}
      <div className="fields">
        <input
          type="text"
          className="input sm"
          placeholder="Name of the new level"
          aria-label="Name of the new light level"
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") add();
          }}
        />
        <Btn sm icon={mdiPlus} onClick={add} disabled={!newName.trim()}>
          Add a light level
        </Btn>
      </div>
      <p className="help">A new level is added as the brightest. To put it between two others, give it a band between theirs: when you save, the levels are put in order of "Begins at".</p>
    </div>
  );
}

/** " (about N lux)" for a band's middle, worked out as the engine does (the geometric mean); empty while the band is incomplete. */
function middle(lv: SkyLevel): string {
  if (typeof lv.low !== "number" || typeof lv.high !== "number" || !(lv.low > 0) || !(lv.high > 0)) return "";
  return ` (about ${Math.round(Math.sqrt(lv.low * lv.high))} lux)`;
}

/** The "Right now" line: the level, why, the mode, and a sensor that is offline. Every part can be missing while Home Assistant is not answering. */
export function SkyNow({ sky }: { sky: EngineStatus["sky"] }) {
  const parts = [sky.reason, sky.mode, sky.sensor === "offline" ? "light sensor offline, following the sun" : null].filter(Boolean);
  return (
    <p className="help">
      Right now: <b>{sky.name?.trim() || sky.state || "—"}</b>
      {parts.length ? ` — ${parts.join(" · ")}` : ""}
    </p>
  );
}

/** The building's light levels in a pop-up, for anywhere a level is picked (a look's conditions in the chapter editor).
 *  The levels belong to the whole building: every chapter sees the same list. It loads the settings when it opens and
 *  saves the levels and their two times onto the settings as they are at that moment, so nothing else in them is put
 *  back to an older value. `onSaved` is given the levels that are new. */
export function SkyLevelsDialog({ open, onClose, onSaved }: { open: boolean; onClose: () => void; onSaved?: (added: SkyLevel[]) => void }) {
  const [sky, setSky] = useState<SkyConfig | null>(null);
  const [had, setHad] = useState<string[]>([]);
  const [now, setNow] = useState<EngineStatus["sky"] | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!open) return;
    setSky(null);
    setNow(null);
    api
      .get<Settings>("api/settings")
      .then((s) => {
        setSky(s.sky);
        setHad(s.sky.levels.map((lv) => lv.key));
      })
      .catch((e) => toast((e as Error).message, true));
    api
      .get<EngineStatus>("api/status")
      .then((st) => setNow(st.sky))
      .catch(() => undefined);
  }, [open]);
  const save = async () => {
    if (!sky) return;
    const ordered = levelsInOrder(sky);
    if (typeof ordered === "string") {
      toast(`Light levels: ${ordered}`, true);
      return;
    }
    setSaving(true);
    try {
      const fresh = await api.get<Settings>("api/settings");
      const merged = { ...fresh.sky, levels: ordered.levels, no_sensor_level: ordered.no_sensor_level, smooth_minutes: ordered.smooth_minutes, min_stay_minutes: ordered.min_stay_minutes };
      const r = await api.put<Settings>("api/settings", { ...fresh, sky: merged });
      invalidateSensorGroups(r.sensor_groups ?? [], r.sky);
      toast("Light levels saved");
      onSaved?.(r.sky.levels.filter((lv) => !had.includes(lv.key)));
      onClose();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Light levels"
      icon={mdiWeatherPartlyCloudy}
      foot={
        <>
          <Btn variant="primary" disabled={!sky || saving} onClick={save}>
            Save light levels
          </Btn>
          <span className="help">Saved at once, for the whole building. The sensor and the sun's angles are under Settings → Light levels.</span>
        </>
      }
    >
      {sky ? (
        <div className="flex flex-col gap-3">
          <p className="help">Every chapter shares these levels. A new one changes nothing until a look asks for it: give it a band, save, then pick it in the look's conditions. A level a look still uses cannot be removed.</p>
          {now && (now.name?.trim() || now.state) ? <SkyNow sky={now} /> : null}
          <SkyLevelsEditor sky={sky} onChange={setSky} />
          <div className="grid grid-cols-2 gap-3">
            <Field label="Judge the reading over (min)" help="The light is taken as its middle value over this long, so a passing cloud changes nothing.">
              <NumberInput value={sky.smooth_minutes} min={0} onChange={(v) => setSky({ ...sky, smooth_minutes: v ?? 15 })} />
            </Field>
            <Field label="Stay at least (min)" help="A level is kept this long before the next change, in the middle of the day.">
              <NumberInput value={sky.min_stay_minutes} min={0} onChange={(v) => setSky({ ...sky, min_stay_minutes: v ?? 30 })} />
            </Field>
          </div>
        </div>
      ) : (
        <Loading />
      )}
    </Dialog>
  );
}
