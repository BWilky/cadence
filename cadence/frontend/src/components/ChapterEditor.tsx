import { mdiArrowDown, mdiArrowUp, mdiClose, mdiLightbulbOnOutline, mdiMotionSensor, mdiMusicNote, mdiPlus, mdiPower, mdiSitemapOutline, mdiSpeakerMultiple, mdiPencil, mdiSwapHorizontal, mdiTimerSandComplete, mdiTune, mdiWeatherPartlyCloudy } from "@mdi/js";
import { useState } from "react";
import { describeStart, slug } from "../api";
import type { CadenceScene, Chapter, ChapterPace, SkyLevel, Variant, VariantCondition } from "../types";
import { MusicSection, playsLine, setupLine, whenLine } from "./ChapterMusic";
import { SensorRef, levelName, useSensorGroups, useSkyConfig, useSkyLevels } from "./SensorRef";
import { SkyLevelsDialog } from "./SkyLevels";
import { StartEditor } from "./StartEditor";
import { Btn, Chip, ColorPicker, Confirm, Dialog, DropMenu, EntityPicker, Field, Fold, Icon, IconBtn, NumberInput, Toggle } from "./ui";
import type { DropItem } from "./ui";

const isDefault = (v: Variant): boolean => Object.values(v.when ?? {}).every((x) => x == null);

/** The looks in the order they are checked: those with conditions as they are listed, then the default (the last
 * look with no condition, as the engine has it). */
function ordered(variants: Variant[]): Variant[] {
  const fallback = [...variants].reverse().find(isDefault);
  return [...variants.filter((v) => v !== fallback), ...(fallback ? [fallback] : [])];
}

export function ChapterEditor({ chapter: c, scenes, onChange }: { chapter: Chapter; scenes: CadenceScene[]; onChange: (p: Partial<Chapter>) => void }) {
  const [moreOpen, setMoreOpen] = useState(false);
  const [flow, setFlow] = useState(false);
  const [levelsOpen, setLevelsOpen] = useState(false);
  const looks = ordered(c.variants);
  const fallback = looks.length && isDefault(looks[looks.length - 1]) ? looks[looks.length - 1] : null;
  const single = looks.length === 1 && !!fallback; // one look and no conditions: shown as one thing
  const save = (list: Variant[]) => onChange({ variants: ordered(list) });
  const setVariant = (key: string, patch: Partial<Variant>) => save(looks.map((v) => (v.key === key ? { ...v, ...patch } : v)));
  const addLook = () => {
    const look: Variant = { key: "v" + Date.now().toString(36).slice(-4), label: "New look", when: { light: "dark" }, scene_ids: [], note: "" };
    save([...looks.filter((v) => v !== fallback), look, ...(fallback ? [fallback] : [])]);
  };
  const addDefault = () => save([...looks, { key: "default" + Date.now().toString(36).slice(-3), label: "Default", when: {}, scene_ids: [], note: "" }]);
  const moveV = (key: string, dir: -1 | 1) => {
    const arr = looks.filter((v) => v !== fallback);
    const i = arr.findIndex((v) => v.key === key);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= arr.length) return;
    [arr[i], arr[j]] = [arr[j], arr[i]];
    save([...arr, ...(fallback ? [fallback] : [])]);
  };
  const conditional = looks.filter((v) => v !== fallback);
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
        <Toggle icon={mdiSwapHorizontal} checked={c.reevaluate} onChange={(v) => onChange({ reevaluate: v })} label="Change look while the chapter runs" help="When the sky, motion or occupancy changes during this chapter, move to the look that matches. Off: the look is chosen once, when the chapter comes on. The music is never changed by this." />
        {c.reevaluate ? <Pace chapter={c} onChange={onChange} /> : null}
        <Toggle icon={mdiPower} tone={c.enabled ? "ok" : undefined} color="ok" checked={c.enabled} onChange={(v) => onChange({ enabled: v })} label="Chapter enabled" />
      </Fold>

      <MusicSection chapter={c} onChange={onChange} />

      <div className="sec-head">
        <Icon path={mdiLightbulbOnOutline} />
        <span className="t fit">Lights</span>
        <span className="count">{single ? "one look" : c.reevaluate ? "the look follows its conditions while the chapter runs" : "the look is chosen when the chapter comes on"}</span>
      </div>
      <div className="decide">
        {conditional.map((v, i) => (
          <div key={v.key} className="decide-row">
            <span className="decide-tag if">If</span>
            <div className="decide-main">
              <Conditions when={v.when} onChange={(when) => setVariant(v.key, { when })} />
              <SceneChips variant={v} scenes={scenes} onChange={(scene_ids) => setVariant(v.key, { scene_ids })} />
            </div>
            <div className="decide-acts">
              <input type="text" className="input sm w-28" value={v.label} title={`Key: ${v.key}`} aria-label="Name of this look" onChange={(e) => setVariant(v.key, { label: e.target.value, key: v.key || slug(e.target.value) })} />
              <IconBtn icon={mdiArrowUp} size="xs" label="Check earlier" onClick={() => moveV(v.key, -1)} disabled={i === 0} />
              <IconBtn icon={mdiArrowDown} size="xs" label="Check later" onClick={() => moveV(v.key, 1)} disabled={i >= conditional.length - 1} />
              <Confirm text="Remove?" icon={mdiClose} iconOnly sm onYes={() => save(looks.filter((x) => x.key !== v.key))}>
                Remove look
              </Confirm>
            </div>
          </div>
        ))}
        {fallback ? (
          <div className="decide-row">
            {single ? null : <span className="decide-tag">Default</span>}
            <div className="decide-main">
              {single ? null : <div className="decide-when">When no look above matches</div>}
              <SceneChips variant={fallback} scenes={scenes} onChange={(scene_ids) => setVariant(fallback.key, { scene_ids })} />
            </div>
            {single ? null : (
              <div className="decide-acts">
                <input type="text" className="input sm w-28" value={fallback.label} title={`Key: ${fallback.key}`} aria-label="Name of the default look" onChange={(e) => setVariant(fallback.key, { label: e.target.value })} />
              </div>
            )}
          </div>
        ) : (
          <div className="decide-row">
            <span className="decide-tag">Default</span>
            <div className="decide-main">
              <div className="decide-when warn-text">{looks.length ? "No default look: when no look matches, the first one is used." : "No look yet: this chapter changes no lights."}</div>
            </div>
            <div className="decide-acts">
              <Btn sm icon={mdiPlus} onClick={addDefault}>
                Add a default
              </Btn>
            </div>
          </div>
        )}
      </div>
      <div className="decide-add three">
        <button type="button" className="add-tile" onClick={addLook}>
          <Icon path={mdiPlus} />
          {single ? "Add a look with a condition" : "Add a look"}
        </button>
        <button type="button" className="add-tile" onClick={() => setLevelsOpen(true)}>
          <Icon path={mdiWeatherPartlyCloudy} />
          Light levels
        </button>
        <button type="button" className="add-tile" onClick={() => setFlow(true)}>
          <Icon path={mdiSitemapOutline} />
          Show as a flow
        </button>
      </div>
      <SkyLevelsDialog open={levelsOpen} onClose={() => setLevelsOpen(false)} />
      {single ? <p className="help">With one look the chapter is simply that look. Add a second and this one becomes the default, used when the others' conditions do not hold.</p> : null}
      <ChapterFlow open={flow} onClose={() => setFlow(false)} chapter={c} scenes={scenes} looks={looks} />
    </div>
  );
}

/** The Cadence Scenes a look turns on, as chips, with a menu to add another. */
function SceneChips({ variant: v, scenes, onChange }: { variant: Variant; scenes: CadenceScene[]; onChange: (ids: string[]) => void }) {
  return (
    <div className="inline-text">
      <span>Activate</span>
      {v.scene_ids.map((id) => {
        const sc = scenes.find((x) => x.id === id);
        return (
          <Chip key={id} active={!sc} tone="warn" title={sc ? "Remove from this look" : "This scene no longer exists; press to remove it"} onClick={() => onChange(v.scene_ids.filter((x) => x !== id))}>
            {sc ? <span className="swatch" style={{ background: sc.color ?? "#556" }} /> : null}
            {sc ? sc.name : id}
            <Icon path={mdiClose} />
          </Chip>
        );
      })}
      {v.scene_ids.length === 0 && scenes.length > 0 ? <span>nothing yet</span> : null}
      {scenes.some((x) => !v.scene_ids.includes(x.id)) ? (
        <DropMenu items={scenes.filter((x) => !v.scene_ids.includes(x.id)).map((x) => ({ label: x.name, swatch: x.color ?? null, onClick: () => onChange([...v.scene_ids, x.id]) }))}>
          {({ toggle }) => (
            <Chip auto icon={mdiPlus} onClick={toggle}>
              Add scene
            </Chip>
          )}
        </DropMenu>
      ) : null}
      {scenes.length === 0 ? <span className="help">No Cadence scenes yet — create some under Scenes.</span> : null}
    </div>
  );
}

/** A look's conditions in a few words. */
function describeWhen(when: VariantCondition, levels: SkyLevel[] | null): string {
  const parts: string[] = [];
  if (when.sky?.length) parts.push("sky is " + when.sky.map((k) => levels?.find((lv) => lv.key === k)?.name || k).join(" or "));
  if (when.light != null) parts.push(when.light === "dark" ? "dark outside" : "light outside");
  if (when.motion != null) parts.push(when.motion ? "motion" : "quiet");
  if (when.occupied != null) parts.push(when.occupied ? "occupied" : "vacant");
  if (when.asleep != null) parts.push(when.asleep ? "building asleep" : "building awake");
  return parts.join(" and ");
}

/** The chapter as a flow: what starts it, how its music is chosen, how its look is chosen. Read only. */
function ChapterFlow({ open, onClose, chapter: c, scenes, looks }: { open: boolean; onClose: () => void; chapter: Chapter; scenes: CadenceScene[]; looks: Variant[] }) {
  const levels = useSkyLevels();
  const groups = useSensorGroups();
  if (!open) return null;
  const names = (v: Variant) => v.scene_ids.map((id) => scenes.find((x) => x.id === id)?.name ?? id).join(" + ") || "nothing";
  const music = c.music ?? null;
  const fallback = looks.length && isDefault(looks[looks.length - 1]) ? looks[looks.length - 1] : null;
  const conditional = looks.filter((v) => v !== fallback);
  return (
    <Dialog open onClose={onClose} title={`How ${c.name} decides`} icon={mdiSitemapOutline}>
      <div className="flow">
        <div className="flow-start">
          <span className="swatch" style={{ background: c.color ?? "#556" }} />
          <b>{c.name}</b>
          <span>starts {describeStart(c.start, groups)}</span>
          {c.fade_minutes ? <span>· lights fade in over {c.fade_minutes} min</span> : null}
        </div>

        <div className="flow-group">
          <div className="flow-title">
            <Icon path={mdiMusicNote} size="sm" />
            <b>Music</b>
            <span>chosen once, when the chapter comes on</span>
          </div>
          {music ? (
            <>
              {music.choices.map((ch) => (
                <div key={ch.id} className="flow-step">
                  <div className="flow-q">{whenLine(ch.when)}?</div>
                  <div className="flow-a">
                    {ch.name.trim() ? <b>{ch.name}</b> : null}
                    <span>
                      <Icon path={mdiMusicNote} size="xs" /> {ch.inherit_plays ? playsLine(music.plays) : playsLine(ch.plays)}
                    </span>
                    <span>
                      <Icon path={mdiSpeakerMultiple} size="xs" /> {ch.inherit_setup ? `${setupLine(music.setup)} (the chapter's)` : setupLine(ch.setup)}
                    </span>
                  </div>
                </div>
              ))}
              <div className="flow-step last">
                <div className="flow-q">{music.choices.length ? "otherwise" : "always"}</div>
                <div className="flow-a">
                  <span>
                    <Icon path={mdiMusicNote} size="xs" /> {playsLine(music.plays)}
                  </span>
                  <span>
                    <Icon path={mdiSpeakerMultiple} size="xs" /> {setupLine(music.setup)}
                  </span>
                </div>
              </div>
            </>
          ) : (
            <div className="flow-step last">
              <div className="flow-q">always</div>
              <div className="flow-a">
                <span>No music of its own: whatever is playing carries on</span>
              </div>
            </div>
          )}
        </div>

        <div className="flow-group">
          <div className="flow-title">
            <Icon path={mdiLightbulbOnOutline} size="sm" />
            <b>Lights</b>
            <span>{conditional.length === 0 ? "one look for the whole chapter" : c.reevaluate ? "checked again whenever the sky, motion or occupancy changes" : "chosen once, when the chapter comes on"}</span>
            {conditional.length && c.reevaluate && c.pace ? <span>· its own sky timing: {paceLine(c.pace.stay_minutes, c.pace.quiet_end_minutes)}</span> : null}
          </div>
          {conditional.map((v) => (
            <div key={v.key} className="flow-step">
              <div className="flow-q">{describeWhen(v.when, levels)}?</div>
              <div className="flow-a">
                <b>{v.label}</b>
                <span>{names(v)}</span>
              </div>
            </div>
          ))}
          <div className="flow-step last">
            <div className="flow-q">{conditional.length ? "otherwise" : "always"}</div>
            <div className="flow-a">
              {fallback ? (
                <>
                  {conditional.length ? <b>{fallback.label}</b> : null}
                  <span>{names(fallback)}</span>
                </>
              ) : (
                <span>{looks.length ? `no default: the first look, ${looks[0].label}` : "no lights change"}</span>
              )}
            </div>
          </div>
        </div>
        <p className="help">Read each list from the top: the first line that holds is used. A change of look never touches the music.</p>
      </div>
    </Dialog>
  );
}

const paceLine = (stay: number, quiet: number): string => `a light level is kept at least ${stay} min · no change in the last ${quiet} min of the chapter`;

/** The chapter's own times for following the sky. Ticked, it runs at the building's (Settings → Light levels); unticking opens
 * a pop-up on a copy of them to change. What a light level is stays the building's either way. */
function Pace({ chapter: c, onChange }: { chapter: Chapter; onChange: (p: Partial<Chapter>) => void }) {
  const sky = useSkyConfig();
  const [open, setOpen] = useState(false);
  const own = c.pace ?? null;
  const set = (patch: Partial<ChapterPace>) => own && onChange({ pace: { ...own, ...patch } });
  const building = sky ? paceLine(sky.min_stay_minutes, sky.quiet_end_minutes) : "as set under Settings → Light levels";
  return (
    <>
      <Toggle
        icon={mdiTimerSandComplete}
        checked={!own}
        onChange={(same) => {
          if (same) return onChange({ pace: null });
          onChange({ pace: { stay_minutes: sky?.min_stay_minutes ?? 30, quiet_end_minutes: sky?.quiet_end_minutes ?? 30 } });
          setOpen(true);
        }}
        label="Sky timing: same as the building"
        help={own ? `This chapter's own: ${paceLine(own.stay_minutes, own.quiet_end_minutes)}.` : `The building's: ${building}. Turn off to give this chapter its own.`}
      />
      {own ? (
        <div className="inline-text">
          <Btn sm icon={mdiPencil} onClick={() => setOpen(true)}>
            Change this chapter's sky timing
          </Btn>
        </div>
      ) : null}
      <Dialog
        open={open && !!own}
        onClose={() => setOpen(false)}
        sm
        title={`Sky timing · ${c.name}`}
        icon={mdiTimerSandComplete}
        foot={
          <>
            <Btn variant="primary" onClick={() => setOpen(false)}>
              Done
            </Btn>
            <span className="help">Saved with the chapter.</span>
          </>
        }
      >
        {own ? (
          <div className="flex flex-col gap-3">
            <p className="help">While this chapter runs it follows the sky at its own pace. What counts as each light level is still the building's.</p>
            <Field label="Keep a light level at least (min)" help="In the middle of the day, the level is not changed again sooner than this. More: fewer changes of look. Less: the chapter follows the sky more closely.">
              <NumberInput value={own.stay_minutes} min={0} step={5} width={90} onChange={(v) => set({ stay_minutes: v ?? 0 })} />
            </Field>
            <Field label="No change in the last (min) of the chapter" help="A change of light level this close to the next chapter waits for it. This chapter's fade counts instead when it is longer.">
              <NumberInput value={own.quiet_end_minutes} min={0} step={5} width={90} onChange={(v) => set({ quiet_end_minutes: v ?? 0 })} />
            </Field>
            <p className="help">The building's: {building}.</p>
          </div>
        ) : null}
      </Dialog>
    </>
  );
}

const sel = (v: string | boolean | null | undefined) => (v == null ? "" : String(v));

/** A variant's conditions: only the ones that are set, and a menu to add another. Setting one back to "any" takes it away. */
function Conditions({ when, onChange }: { when: VariantCondition; onChange: (w: VariantCondition) => void }) {
  const levels = useSkyLevels();
  // The light levels pop-up, and whether a level made in it should become this look's condition.
  const [editLevels, setEditLevels] = useState<"use" | "edit" | null>(null);
  const set = (patch: Partial<VariantCondition>) => onChange({ ...when, ...patch });
  const flag = (v: string) => (v === "" ? null : v === "true");
  const more: DropItem[] = [];
  if (!when.sky?.length) {
    // A named level says more than "light" or "dark" does, so it takes that condition's place.
    more.push({ group: "Sky", chips: (levels ?? []).map((lv) => ({ label: levelName(lv), onClick: () => set({ sky: [lv.key], light: null }) })) });
    more.push({ label: "New light level…", icon: mdiPlus, onClick: () => setEditLevels("use") });
  }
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
  const none = Object.values(when).every((x) => x == null);
  return (
    <div className="inline-text">
      {none ? <span className="warn-text">No condition yet: this look is never chosen</span> : null}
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
          <IconBtn icon={mdiTune} label="Light levels: add one or change their numbers" size="xs" onClick={() => setEditLevels("edit")} />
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
      <SkyLevelsDialog
        open={editLevels != null}
        onClose={() => setEditLevels(null)}
        onSaved={(added) => {
          // Asked for from "New light level…": the level just made is what this look waits for.
          if (editLevels === "use" && added.length) set({ sky: added.map((lv) => lv.key), light: null });
        }}
      />
    </div>
  );
}
