import { mdiArrowDown, mdiArrowUp, mdiClose, mdiFormatListNumbered, mdiMotionSensor, mdiMusicNote, mdiPlus, mdiPower, mdiSwapHorizontal } from "@mdi/js";
import { useState } from "react";
import { slug } from "../api";
import type { CadenceScene, Chapter, Variant, VariantCondition } from "../types";
import { SensorRef, levelName, useSkyLevels } from "./SensorRef";
import { StartEditor } from "./StartEditor";
import { Chip, ColorPicker, Confirm, DropMenu, EntityPicker, Field, Fold, Icon, IconBtn, NumberInput, Toggle } from "./ui";
import type { DropItem } from "./ui";

export function ChapterEditor({ chapter: c, scenes, onChange }: { chapter: Chapter; scenes: CadenceScene[]; onChange: (p: Partial<Chapter>) => void }) {
  const [moreOpen, setMoreOpen] = useState(false);
  const setVariant = (i: number, patch: Partial<Variant>) => onChange({ variants: c.variants.map((v, j) => (j === i ? { ...v, ...patch } : v)) });
  const addVariant = () => onChange({ variants: [...c.variants, { key: "v" + Date.now().toString(36).slice(-4), label: "New variant", when: {}, scene_ids: [], note: "" }] });
  const moveV = (i: number, dir: -1 | 1) => {
    const arr = [...c.variants];
    const j = i + dir;
    if (j < 0 || j >= arr.length) return;
    [arr[i], arr[j]] = [arr[j], arr[i]];
    onChange({ variants: arr });
  };
  return (
    <div className="flex flex-col gap-4 pt-1">
      <div className="fields top">
        <Field label="Name" className="flex-1 basis-48">
          <input type="text" className="input sm w-full" value={c.name} onChange={(e) => onChange({ name: e.target.value })} />
        </Field>
        <Field label="Colour">
          <ColorPicker value={c.color} onChange={(col) => onChange({ color: col })} />
        </Field>
        <Field label="Fade (min)">
          <NumberInput value={c.fade_minutes} onChange={(v) => onChange({ fade_minutes: v ?? 0 })} step={1} min={0} width={80} />
        </Field>
      </div>
      <Field label="Starts">
        <StartEditor value={c.start} onChange={(s) => onChange({ start: s })} />
      </Field>
      <Field label="Hold" tuck help="While the sensor is in this state the chapter stays active and the following chapters wait. The hard end is a time of day; one earlier than the chapter's start means the next morning.">
        <div className="flex flex-col gap-2">
          <Toggle checked={!!c.hold} onChange={(v) => onChange({ hold: v ? { entity_id: "", while_state: "on", latest: "01:00" } : null })} label="Keep this chapter going while a sensor says so" />
          {c.hold ? (
            <div className="inline-text">
              <SensorRef value={c.hold.entity_id} onChange={(v) => onChange({ hold: { ...c.hold!, entity_id: v ?? "" } })} />
              <span>is</span>
              <select className="select sm" value={c.hold.while_state} onChange={(e) => onChange({ hold: { ...c.hold!, while_state: e.target.value as "on" | "off" } })}>
                <option value="on">on</option>
                <option value="off">off</option>
              </select>
              <span>· hard end at</span>
              <input type="time" className="input sm w-[7.5rem]" value={c.hold.latest ?? ""} onChange={(e) => onChange({ hold: { ...c.hold!, latest: e.target.value || null } })} />
            </div>
          ) : null}
        </div>
      </Field>
      <Field label="Note (shown on the Now page)">
        <textarea className="textarea w-full" value={c.note} onChange={(e) => onChange({ note: e.target.value })} />
      </Field>

      <Fold
        open={moreOpen}
        onToggle={() => setMoreOpen(!moreOpen)}
        head={
          <>
            <Icon path={mdiMotionSensor} size="sm" className="muted" />
            <span className="ft">Motion &amp; behaviour</span>
          </>
        }
      >
        <div className="grid gap-3 md:grid-cols-[1fr_auto]">
          <Field label="Motion sensor for this chapter (blank = global)">
            <EntityPicker value={c.motion_entity} onChange={(v) => onChange({ motion_entity: v })} domain="binary_sensor" />
          </Field>
          <Field label="Motion hold (min)">
            <NumberInput value={c.motion_hold_minutes} onChange={(v) => onChange({ motion_hold_minutes: v ?? 5 })} step={1} min={0} width={80} />
          </Field>
        </div>
        <Toggle icon={mdiSwapHorizontal} checked={c.reevaluate} onChange={(v) => onChange({ reevaluate: v })} label="Switch variant mid-chapter" help="When the sky or motion changes during this chapter, move to the matching variant. Off = only evaluate on entry." />
        <Toggle icon={mdiMusicNote} checked={c.music_only_on_entry} onChange={(v) => onChange({ music_only_on_entry: v })} label="Start/stop music only when entering the chapter" help="A look change inside the chapter still runs volume, mute and source changes, but won't start a playlist again or fade a zone up from zero again." />
        <Toggle icon={mdiPower} tone={c.enabled ? "ok" : undefined} color="ok" checked={c.enabled} onChange={(v) => onChange({ enabled: v })} label="Chapter enabled" />
      </Fold>

      <div className="sec-head">
        <Icon path={mdiFormatListNumbered} />
        <span className="t">Variants — first match wins, top to bottom</span>
      </div>
      {c.variants.map((v, i) => (
        <div key={i} className="sub">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <input type="text" className="input sm w-44" value={v.label} title={`Key: ${v.key}`} aria-label="Variant name" onChange={(e) => setVariant(i, { label: e.target.value, key: v.key || slug(e.target.value) })} />
            </div>
            <div className="flex items-center gap-1">
              <IconBtn icon={mdiArrowUp} size="xs" label="Move up" onClick={() => moveV(i, -1)} disabled={i === 0} />
              <IconBtn icon={mdiArrowDown} size="xs" label="Move down" onClick={() => moveV(i, 1)} disabled={i >= c.variants.length - 1} />
              <Confirm text="Remove?" icon={mdiClose} iconOnly sm onYes={() => onChange({ variants: c.variants.filter((_, j) => j !== i) })}>
                Remove variant
              </Confirm>
            </div>
          </div>
          <Conditions when={v.when} onChange={(when) => setVariant(i, { when })} />
          <div className="inline-text">
            <span>Activate</span>
            {v.scene_ids.map((id) => {
              const sc = scenes.find((x) => x.id === id);
              return (
                <Chip key={id} active={!sc} tone="warn" title={sc ? "Remove from this variant" : "This scene no longer exists; press to remove it"} onClick={() => setVariant(i, { scene_ids: v.scene_ids.filter((x) => x !== id) })}>
                  {sc ? <span className="swatch" style={{ background: sc.color ?? "#556" }} /> : null}
                  {sc ? sc.name : id}
                  <Icon path={mdiClose} />
                </Chip>
              );
            })}
            {v.scene_ids.length === 0 && scenes.length > 0 ? <span>nothing yet</span> : null}
            {scenes.some((x) => !v.scene_ids.includes(x.id)) ? (
              <DropMenu items={scenes.filter((x) => !v.scene_ids.includes(x.id)).map((x) => ({ label: x.name, swatch: x.color ?? null, onClick: () => setVariant(i, { scene_ids: [...v.scene_ids, x.id] }) }))}>
                {({ toggle }) => (
                  <Chip auto icon={mdiPlus} onClick={toggle}>
                    Add scene
                  </Chip>
                )}
              </DropMenu>
            ) : null}
            {scenes.length === 0 ? <span className="help">No Cadence scenes yet — create some under Scenes.</span> : null}
          </div>
        </div>
      ))}
      <button type="button" className="add-tile" onClick={addVariant}>
        <Icon path={mdiPlus} />
        Add variant
      </button>
    </div>
  );
}

const sel = (v: string | boolean | null | undefined) => (v == null ? "" : String(v));

/** A variant's conditions: only the ones that are set, and a menu to add another. Setting one back to "any" takes it away. */
function Conditions({ when, onChange }: { when: VariantCondition; onChange: (w: VariantCondition) => void }) {
  const levels = useSkyLevels();
  const set = (patch: Partial<VariantCondition>) => onChange({ ...when, ...patch });
  const flag = (v: string) => (v === "" ? null : v === "true");
  const more: DropItem[] = [];
  if (!when.sky?.length) more.push({ group: "Sky", chips: (levels ?? []).map((lv) => ({ label: levelName(lv), onClick: () => set({ sky: [lv.key] }) })) });
  if (when.light == null)
    more.push({
      group: "Daylight",
      chips: [
        { label: "light outside", onClick: () => set({ light: "light" }) },
        { label: "dark outside", onClick: () => set({ light: "dark" }) },
      ],
    });
  if (when.motion == null)
    more.push({
      group: "Motion",
      chips: [
        { label: "motion", onClick: () => set({ motion: true }) },
        { label: "quiet", onClick: () => set({ motion: false }) },
      ],
    });
  if (when.occupied == null)
    more.push({
      group: "Occupancy",
      chips: [
        { label: "occupied", onClick: () => set({ occupied: true }) },
        { label: "vacant", onClick: () => set({ occupied: false }) },
      ],
    });
  if (when.asleep == null)
    more.push({
      group: "Building asleep",
      chips: [
        { label: "asleep", onClick: () => set({ asleep: true }) },
        { label: "awake", onClick: () => set({ asleep: false }) },
      ],
    });
  const none = more.length === 5;
  return (
    <div className="inline-text">
      <span>{none ? "No conditions: this variant is the fallback." : "When"}</span>
      {when.sky?.length ? (
        <>
          <span>sky is</span>
          {(levels ?? when.sky.map((k) => ({ key: k, name: k }))).map((lv) => {
            const on = when.sky!.includes(lv.key);
            return (
              <Chip
                key={lv.key}
                active={on}
                onClick={() => {
                  const cur = new Set(when.sky);
                  if (on) cur.delete(lv.key);
                  else cur.add(lv.key);
                  set({ sky: cur.size ? [...cur] : null });
                }}
              >
                {levelName(lv)}
              </Chip>
            );
          })}
          {/* A key the level list no longer has: shown struck through, with a way to take it out. */}
          {when.sky
            .filter((k) => levels && !levels.some((lv) => lv.key === k))
            .map((k) => (
              <span key={k} className="inline-text" title="This light level no longer exists">
                <span style={{ textDecoration: "line-through" }}>{k}</span>
                <IconBtn
                  icon={mdiClose}
                  label={`Remove ${k}`}
                  size="xs"
                  onClick={() => {
                    const cur = when.sky!.filter((x) => x !== k);
                    set({ sky: cur.length ? cur : null });
                  }}
                />
              </span>
            ))}
        </>
      ) : null}
      {when.light != null ? (
        <select className="select sm" aria-label="Daylight" value={sel(when.light)} onChange={(e) => set({ light: (e.target.value || null) as "light" | "dark" | null })}>
          <option value="">any light</option>
          <option value="light">light outside</option>
          <option value="dark">dark outside</option>
        </select>
      ) : null}
      {when.motion != null ? (
        <select className="select sm" aria-label="Motion" value={sel(when.motion)} onChange={(e) => set({ motion: flag(e.target.value) })}>
          <option value="">any motion</option>
          <option value="true">motion</option>
          <option value="false">quiet</option>
        </select>
      ) : null}
      {when.occupied != null ? (
        <select className="select sm" aria-label="Occupancy" value={sel(when.occupied)} onChange={(e) => set({ occupied: flag(e.target.value) })}>
          <option value="">any occupancy</option>
          <option value="true">occupied</option>
          <option value="false">vacant</option>
        </select>
      ) : null}
      {when.asleep != null ? (
        <select className="select sm" aria-label="Building asleep" value={sel(when.asleep)} onChange={(e) => set({ asleep: flag(e.target.value) })}>
          <option value="">asleep or not</option>
          <option value="true">asleep</option>
          <option value="false">awake</option>
        </select>
      ) : null}
      {more.length ? (
        <DropMenu items={more} width={250}>
          {({ toggle }) => (
            <Chip auto icon={mdiPlus} onClick={toggle}>
              Condition
            </Chip>
          )}
        </DropMenu>
      ) : null}
    </div>
  );
}
