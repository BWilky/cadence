import { mdiClose, mdiLampOutline, mdiLightbulbGroupOutline, mdiPlus, mdiTrashCanOutline } from "@mdi/js";
import { Fragment, useEffect, useRef, useState } from "react";
import { ApiError, api, lampsApi, slug } from "../api";
import { ColourInput, LampRow, dimmable, levelText } from "../components/LampRow";
import { Btn, COLORS, Chip, ColorDots, Confirm, EntityPicker, Field, IconBtn, NumberInput, Page, Section, Segmented, Slider, Toggle, toast } from "../components/ui";
import type { CadenceScene, LampColour, LampGroup, LampLevel, LampLive, LampScene } from "../types";

type Selection = { kind: "scene" | "group"; id: string } | null;

export function Lamps() {
  const [groups, setGroups] = useState<LampGroup[]>([]);
  const [scenes, setScenes] = useState<LampScene[]>([]);
  const [looks, setLooks] = useState<CadenceScene[]>([]); // Cadence scenes, for "Used by"
  const [live, setLive] = useState<LampLive[]>([]);
  const [fresh, setFresh] = useState<LampScene | null>(null); // a new lamp scene, not saved yet
  const [sel, setSel] = useState<Selection>(null);

  const reload = async () => {
    const [g, s, c] = await Promise.all([lampsApi.groups(), lampsApi.scenes(), api.get<CadenceScene[]>("api/scenes")]);
    setGroups(g);
    setScenes(s);
    setLooks(c);
  };
  const refreshLive = () =>
    lampsApi
      .live()
      .then(setLive)
      .catch(() => undefined);
  useEffect(() => {
    reload().catch((e) => toast(e.message, true));
    refreshLive();
    const id = window.setInterval(refreshLive, 2000);
    return () => window.clearInterval(id);
  }, []);

  const createGroup = async () => {
    const name = window.prompt("Group name", "Lounge lamps");
    if (!name) return;
    let id = slug(name);
    if (groups.some((g) => g.id === id)) id += "_" + Date.now().toString(36);
    await lampsApi.putGroup({ id, name, entities: [], min_percent: 1 });
    await reload();
    setSel({ kind: "group", id });
  };
  const createScene = () => {
    const name = window.prompt("Lamp scene name", "New lamp scene");
    if (!name) return;
    let id = slug(name);
    if (scenes.some((s) => s.id === id)) id += "_" + Date.now().toString(36);
    setFresh({ id, name, description: "", color: COLORS[scenes.length % COLORS.length], tone: null, levels: {} });
    setSel({ kind: "scene", id });
  };
  const deleteScene = async (s: LampScene) => {
    if (fresh?.id === s.id) {
      setFresh(null);
      setSel(null);
      return;
    }
    try {
      await lampsApi.delScene(s.id);
      setSel(null);
      await reload();
    } catch (e) {
      toast((e as Error).message, true); // a lamp scene a Cadence scene uses is refused, naming the scene
    }
  };

  const sceneList = fresh && !scenes.some((s) => s.id === fresh.id) ? [...scenes, fresh] : scenes;
  const scene = sel?.kind === "scene" ? sceneList.find((s) => s.id === sel.id) ?? null : null;
  const group = sel?.kind === "group" ? groups.find((g) => g.id === sel.id) ?? null : null;

  return (
    <Page title="Lamps" icon={mdiLampOutline}>
      <div className="cols split">
        <div className="col">
          <Section icon={mdiLampOutline} title="Lamp scenes" count={`${scenes.length}`} actions={<IconBtn icon={mdiPlus} label="New lamp scene" size="sm" soft onClick={createScene} />}>
            <p className="help">A lamp scene holds a level for each of its lamps: brightness, and a tone or colour. A Cadence scene can include lamp scenes.</p>
            <div className="list">
              {sceneList.map((s) => {
                const n = Object.keys(s.levels).length;
                return (
                  <button key={s.id} type="button" className={"list-item" + (sel?.kind === "scene" && s.id === sel.id ? " on" : "")} onClick={() => setSel({ kind: "scene", id: s.id })}>
                    <span className="swatch" style={{ background: s.color ?? "#556" }} />
                    <span className="lt">
                      <span>{s.name}</span>
                      <small>
                        {s === fresh
                          ? "new · not saved"
                          : `${n} lamp${n === 1 ? "" : "s"}${s.tone?.kelvin != null ? ` · ${s.tone.kelvin} K` : s.tone?.hs ? " · colour" : ""}`}
                      </small>
                    </span>
                  </button>
                );
              })}
              {sceneList.length === 0 ? <div className="empty">No lamp scenes yet.</div> : null}
            </div>
          </Section>
          <Section icon={mdiLightbulbGroupOutline} title="Groups" count={`${groups.length}`} actions={<IconBtn icon={mdiPlus} label="New group" size="sm" soft onClick={() => createGroup().catch((e) => toast(e.message, true))} />}>
            <p className="help">Lamps are Home Assistant lights. Each is in one group at most; a lamp scene lists its lamps under their group.</p>
            <div className="list">
              {groups.map((g) => (
                <button key={g.id} type="button" className={"list-item" + (sel?.kind === "group" && g.id === sel.id ? " on" : "")} onClick={() => setSel({ kind: "group", id: g.id })}>
                  <span className="lt">
                    <span>{g.name}</span>
                    <small>
                      {g.entities.length} lamp{g.entities.length === 1 ? "" : "s"} · from {g.min_percent}%
                    </small>
                  </span>
                </button>
              ))}
              {groups.length === 0 ? <div className="empty">No groups yet.</div> : null}
            </div>
          </Section>
        </div>
        {scene ? (
          <LampSceneEditor key={scene.id} scene={scene} isNew={scene === fresh} groups={groups} live={live} usedBy={looks.filter((c) => c.lamp_scene_ids.includes(scene.id))} onDelete={() => deleteScene(scene)} />
        ) : group ? (
          <GroupEditor
            key={group.id}
            group={group}
            onSaved={async () => {
              await reload();
              await refreshLive();
            }}
            onDeleted={() => {
              setSel(null);
              reload().catch((e) => toast(e.message, true));
            }}
          />
        ) : (
          <Section>
            <div className="empty">Select or create a lamp scene or a group.</div>
          </Section>
        )}
      </div>
    </Page>
  );
}

// ------------------------------------------------------------------ a group (saved directly)

function GroupEditor(props: { group: LampGroup; onSaved: () => Promise<void>; onDeleted: () => void }) {
  const [g, setG] = useState<Omit<LampGroup, "min_percent"> & { min_percent: number | null }>(props.group);
  const [saving, setSaving] = useState(false);
  const dirty = JSON.stringify(g) !== JSON.stringify(props.group);

  const save = async () => {
    if (g.min_percent == null) return;
    setSaving(true);
    try {
      await lampsApi.putGroup({ ...g, min_percent: g.min_percent });
      await props.onSaved();
      toast("Group saved");
    } catch (e) {
      toast((e as Error).message, true); // e.g. a lamp that is already in another group
    } finally {
      setSaving(false);
    }
  };
  const remove = async () => {
    try {
      await lampsApi.delGroup(g.id);
      props.onDeleted();
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  const setLamp = (i: number, v: string) => setG({ ...g, entities: g.entities.map((e, j) => (j === i ? v : e)) });

  return (
    <div className="flex min-w-0 flex-col gap-3.5">
      <Section>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <input type="text" className="input title flex-1" value={g.name} onChange={(e) => setG({ ...g, name: e.target.value })} aria-label="Group name" />
          <Confirm text="Delete group?" onYes={remove} icon={mdiTrashCanOutline}>
            Delete
          </Confirm>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Chip sm className="mono">
            {g.id}
          </Chip>
        </div>
        <Field label="Lowest level these lamps can dim to (%)" help="WiZ bulbs need 10">
          <NumberInput value={g.min_percent} onChange={(v) => setG({ ...g, min_percent: v == null ? null : Math.max(1, Math.min(100, Math.round(v))) })} min={1} max={100} width={84} />
        </Field>
      </Section>

      <Section icon={mdiLampOutline} title="Lamps" count={`${g.entities.length}`} intro="A lamp is in one group at most.">
        {g.entities.map((e, i) => (
          <div key={e} className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <EntityPicker value={e} domain="light" allowClear={false} filter={(x) => x.entity_id === e || !g.entities.includes(x.entity_id)} onChange={(v) => v && setLamp(i, v)} />
            </div>
            <IconBtn icon={mdiClose} size="sm" danger label="Remove" onClick={() => setG({ ...g, entities: g.entities.filter((_, j) => j !== i) })} />
          </div>
        ))}
        <EntityPicker value={null} domain="light" placeholder="Add a lamp…" filter={(x) => !g.entities.includes(x.entity_id)} onChange={(v) => v && setG({ ...g, entities: [...g.entities, v] })} />
      </Section>

      <div className="savebar">
        <Btn variant="primary" disabled={!dirty || saving || g.min_percent == null} onClick={save}>
          Save group
        </Btn>
        {dirty ? (
          <Btn variant="ghost" onClick={() => setG(props.group)}>
            Discard
          </Btn>
        ) : null}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ a lamp scene (a draft until it is reviewed and saved)

type ToneMode = "none" | "tone" | "colour";

const NO_CAN = { dim: false, tone: false, colour: false, min_kelvin: null, max_kelvin: null };

function LampSceneEditor(props: { scene: LampScene; isNew: boolean; groups: LampGroup[]; live: LampLive[]; usedBy: CadenceScene[]; onDelete: () => void }) {
  const [d, setD] = useState<LampScene>(props.scene);
  const [previewOn, setPreviewOn] = useState(false);
  const [dragK, setDragK] = useState<number | null>(null);
  const lastKelvin = useRef(props.scene.tone?.kelvin ?? 2700);
  const lastHs = useRef<[number, number]>(props.scene.tone?.hs ?? [30, 70]);
  const dirty = JSON.stringify(d) !== JSON.stringify(props.scene);
  const tone = d.tone ?? null;
  const liveOf = new Map(props.live.map((l) => [l.entity_id, l]));
  const grouped = new Set(props.groups.flatMap((g) => g.entities));
  const strays = Object.keys(d.levels)
    .filter((e) => !grouped.has(e))
    .sort();
  const inScene = Object.keys(d.levels).filter((e) => grouped.has(e)).length;
  const lampOf = (entity: string, g: LampGroup): LampLive => {
    const row = liveOf.get(entity);
    if (row) return { ...row, min_percent: g.min_percent };
    return { entity_id: entity, name: entity, group_id: g.id, group_name: g.name, min_percent: g.min_percent, reachable: false, level: null, can: NO_CAN, target: null, by_hand: false };
  };

  // Preview: each committed change sends just the lamps it changed, as they would be sent (a following lamp takes the tone).
  const preview = (levels: Record<string, LampLevel>) => {
    if (!previewOn || Object.keys(levels).length === 0) return;
    lampsApi.preview(levels).catch((e) => {
      if (e instanceof ApiError && e.status === 400) toast(e.message, true);
    });
  };
  const setLevel = (entity: string, l: LampLevel | undefined) => {
    const levels = { ...d.levels };
    if (l) levels[entity] = l;
    else delete levels[entity];
    setD({ ...d, levels });
    if (l && grouped.has(entity)) preview({ [entity]: { brightness: l.brightness, colour: l.colour ?? tone } });
  };
  const setAll = (g: LampGroup, pct: number) => {
    const levels = { ...d.levels };
    const sent: Record<string, LampLevel> = {};
    for (const e of g.entities) {
      const brightness = pct <= 0 ? 0 : dimmable(lampOf(e, g)) ? Math.max(g.min_percent, Math.min(100, Math.round(pct))) : 100;
      levels[e] = { brightness, colour: d.levels[e]?.colour ?? null };
      sent[e] = { brightness, colour: levels[e].colour ?? tone };
    }
    setD({ ...d, levels });
    preview(sent);
  };
  const setTone = (t: LampColour | null) => {
    if (t?.kelvin != null) lastKelvin.current = t.kelvin;
    if (t?.hs) lastHs.current = t.hs;
    setD({ ...d, tone: t });
    if (!t) return; // with no tone, the lamps keep what they show
    const following = Object.entries(d.levels).filter(([e, l]) => grouped.has(e) && !l.colour && l.brightness > 0);
    preview(Object.fromEntries(following.map(([e, l]) => [e, { brightness: l.brightness, colour: t }])));
  };
  const toneMode: ToneMode = !tone ? "none" : tone.kelvin != null ? "tone" : "colour";

  return (
    <div className="flex min-w-0 flex-col gap-3.5">
      <Section>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <input type="text" className="input title flex-1" value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} aria-label="Lamp scene name" />
          <div className="flex flex-wrap items-center gap-2">
            <Confirm text={props.isNew ? "Discard it?" : "Delete lamp scene?"} onYes={props.onDelete} icon={mdiTrashCanOutline}>
              {props.isNew ? "Discard" : "Delete"}
            </Confirm>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Chip sm className="mono">
            {d.id}
          </Chip>
          {props.isNew || dirty ? (
            <Chip sm tone="warn">
              Not saved
            </Chip>
          ) : null}
          <ColorDots value={d.color} onChange={(col) => setD({ ...d, color: col })} />
        </div>
        <textarea className="textarea w-full" value={d.description} onChange={(e) => setD({ ...d, description: e.target.value })} placeholder="What does this look like, when is it used?" />
        <div className="fields">
          <Field label="Tone for all lamps">
            <Segmented
              sm
              value={toneMode}
              options={[
                { value: "none", label: "None" },
                { value: "tone", label: "Tone" },
                { value: "colour", label: "Colour" },
              ]}
              onChange={(m) => setTone(m === "none" ? null : m === "tone" ? { kelvin: lastKelvin.current } : { hs: lastHs.current })}
            />
          </Field>
          {tone?.kelvin != null ? (
            <div className="slider-row min-w-56 flex-1">
              <Slider
                sm
                min={2000}
                max={6500}
                step={50}
                value={tone.kelvin}
                label="Tone for all lamps"
                onInput={setDragK}
                onChange={(k) => {
                  setDragK(null);
                  setTone({ kelvin: k });
                }}
              />
              <span className="val w-14 shrink-0 text-right">{dragK ?? tone.kelvin} K</span>
            </div>
          ) : tone?.hs ? (
            <ColourInput hs={tone.hs} onChange={(hs) => setTone({ hs })} label="Colour for all lamps" />
          ) : null}
        </div>
        <Toggle checked={previewOn} onChange={setPreviewOn} label="Preview on the lamps while I edit" help="Each change you make is sent to that lamp at once. Lamps touched this way count as changed by hand." />
        <div className="flex flex-wrap items-center gap-2">
          <span className="help">Used by</span>
          {props.usedBy.map((c) => (
            <Chip key={c.id} sm>
              <span className="swatch" style={{ background: c.color ?? "#556" }} />
              {c.name}
            </Chip>
          ))}
          {props.usedBy.length === 0 ? <span className="help">no Cadence scene yet</span> : null}
        </div>
      </Section>

      <Section icon={mdiLampOutline} title="Lamps" count={`${inScene} of ${grouped.size} in this scene`}>
        {props.groups.length === 0 ? <div className="empty">No groups yet. Make one under Groups: a lamp scene lists its lamps under their group.</div> : null}
        {props.groups.map((g) => (
          <div key={g.id} className="sub">
            <div className="flex flex-wrap items-center gap-2">
              <span className="min-w-32 flex-1 text-xs font-semibold tracking-wide uppercase muted">{g.name}</span>
              <span className="help">Set all</span>
              <Btn sm onClick={() => setAll(g, 0)} disabled={g.entities.length === 0}>
                Off
              </Btn>
              <SetAllPercent min={g.min_percent} disabled={g.entities.length === 0} onSet={(n) => setAll(g, n)} />
            </div>
            {g.entities.length === 0 ? <p className="help">No lamps in this group yet.</p> : null}
            {g.entities.map((e, i) => (
              <Fragment key={e}>
                {i ? <div className="divider" /> : null}
                <LampRow lamp={lampOf(e, g)} level={d.levels[e]} tone={tone} onChange={(l) => setLevel(e, l)} />
              </Fragment>
            ))}
          </div>
        ))}
      </Section>

      {strays.length ? (
        <Section icon={mdiLampOutline} title="Not in a group" count={`${strays.length}`} intro="These lamps have a level here but are in no group, so Cadence leaves them alone.">
          {strays.map((e) => (
            <div key={e} className="flex flex-wrap items-center gap-3">
              <span className="mono min-w-40 flex-1 truncate">{e}</span>
              <span className="val">{levelText(d.levels[e])}</span>
              <IconBtn icon={mdiClose} size="sm" danger label="Remove" onClick={() => setLevel(e, undefined)} />
            </div>
          ))}
        </Section>
      ) : null}
    </div>
  );
}

/** "Set all" to a percent: typed, then set with the button or Enter. */
function SetAllPercent(props: { min: number; disabled?: boolean; onSet: (pct: number) => void }) {
  const [v, setV] = useState<number | null>(null);
  return (
    <form
      className="flex items-center gap-1"
      onSubmit={(e) => {
        e.preventDefault();
        if (v != null) props.onSet(v);
      }}
    >
      <NumberInput value={v} onChange={setV} min={props.min} max={100} width={70} placeholder="%" />
      <Btn sm type="submit" disabled={props.disabled || v == null}>
        Set
      </Btn>
    </form>
  );
}
