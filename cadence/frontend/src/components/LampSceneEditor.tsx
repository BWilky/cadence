import { mdiClose, mdiContentSaveOutline, mdiEyedropper, mdiLampOutline, mdiPlay, mdiTrashCanOutline } from "@mdi/js";
import { Fragment, useEffect, useRef, useState } from "react";
import { ApiError, lampsApi } from "../api";
import type { CadenceScene, LampColour, LampDiff, LampGroup, LampLevel, LampLive, LampScene } from "../types";
import { whyLampSceneKept } from "../lampUse";
import { LampReview } from "./LampReview";
import { COLOUR_HELP, ColourInput, LampRow, dimmable, levelText } from "./LampRow";
import { useUnsavedGuard } from "./unsaved";
import { Btn, Chip, ColorPicker, Confirm, Field, IconBtn, NumberInput, Section, Segmented, Slider, Toggle, toast, toneTrack } from "./ui";

/** A colour without its empty keys: the server sends {"kelvin": 2700, "hs": null}, the editor writes {kelvin: 2700}. */
function sameColour(c: LampColour | null | undefined): LampColour | null {
  if (c?.kelvin != null) return { kelvin: c.kelvin };
  if (c?.hs) return { hs: [c.hs[0], c.hs[1]] };
  return null;
}

/** A lamp scene written so that two that hold the same things compare equal (null keys dropped, levels sorted). */
function sceneKey(s: LampScene): string {
  const levels = Object.keys(s.levels)
    .sort()
    .map((e) => [e, s.levels[e].brightness, sameColour(s.levels[e].colour)]);
  return JSON.stringify([s.id, s.name, s.description, s.color ?? null, sameColour(s.tone), levels]);
}

// ------------------------------------------------------------------ a lamp scene (a draft until it is reviewed and saved)

type ToneMode = "none" | "tone" | "colour";

const NO_CAN = { dim: false, tone: false, colour: false, min_kelvin: null, max_kelvin: null };

export function LampSceneEditor(props: {
  scene: LampScene; // as stored; the editor keeps its own draft
  groups: LampGroup[];
  usedBy: CadenceScene[] | null; // the Cadence scenes that list it; null: they could not be loaded
  onSaved: () => Promise<void>; // reloads the page's data
  onDeleted: () => void; // called after the editor has left for the tables
}) {
  const [d, setDraft] = useState<LampScene>(props.scene);
  const unsaved = sceneKey(d) !== sceneKey(props.scene);
  const guard = useUnsavedGuard(unsaved, props.scene.name);
  const [live, setLive] = useState<LampLive[]>([]);
  const liveSeq = useRef({ asked: 0, shown: 0 });
  // The live levels, asked every 2 seconds while the editor is here. An answer older than one already shown is dropped,
  // so a slow request never puts back stale levels; one that arrives after the editor has gone is dropped too.
  useEffect(() => {
    let alive = true;
    let timer = 0;
    const poll = async () => {
      const n = ++liveSeq.current.asked;
      try {
        const l = await lampsApi.live();
        if (alive && n >= liveSeq.current.shown) {
          liveSeq.current.shown = n;
          setLive(l);
        }
      } catch {
        // the next one tries again
      }
      if (alive) timer = window.setTimeout(poll, 2000); // the next one is asked only once this one has answered
    };
    poll();
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, []);
  const [previewOn, setPreviewOn] = useState(false);
  const [dragK, setDragK] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [grabbing, setGrabbing] = useState(false);
  const grabbingNow = useRef(false); // read by the edit paths, which may run before a re-render
  // While a grab is running the editor is inert: an edit made then would be overwritten by the grab's answer.
  const setD = (next: LampScene) => {
    if (!grabbingNow.current) setDraft(next);
  };
  const [review, setReview] = useState<{ diff: LampDiff; draft: LampScene } | null>(null);
  const lastKelvin = useRef(d.tone?.kelvin ?? 2700);
  const lastHs = useRef<[number, number]>(d.tone?.hs ?? [30, 70]);
  const tone = d.tone ?? null;
  const kept = props.usedBy != null && props.usedBy.length > 0; // a lamp scene a Cadence scene lists cannot be deleted

  /** Runs one server step with the buttons held; a refusal is said in a toast. */
  const step = async (run: () => Promise<void>) => {
    setBusy(true);
    try {
      await run();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  // Grab: the lamps' live levels become the draft. Nothing is saved.
  const grab = () =>
    step(async () => {
      grabbingNow.current = true;
      setGrabbing(true);
      try {
        const r = await lampsApi.grab(d);
        setDraft(r.scene);
        const n = r.unreachable.length;
        toast(n ? `Grabbed. ${n} unreachable lamp${n === 1 ? " kept its" : "s kept their"} saved level` : "Current levels grabbed: Save to keep them");
      } finally {
        grabbingNow.current = false;
        setGrabbing(false);
      }
    });
  const tryIt = () =>
    step(async () => {
      const r = await lampsApi.tryScene(d);
      toast(r.dry_run ? "Dry run: actions logged under Activity" : "Sent to the lamps");
    });
  // Save: the review shows what would change; nothing is stored until Confirm.
  const save = () =>
    step(async () => {
      const diff = await lampsApi.diff(d);
      if (diff.changed > 0 || diff.tone) return setReview({ diff, draft: d });
      if (!unsaved) return toast("Nothing to save");
      await put(d); // only the name, description or colour changed: no lamp to review
    });
  const put = async (s: LampScene) => {
    // The draft becomes what was stored: the server fills in defaults, and the draft would otherwise still look unsaved.
    setDraft(await lampsApi.putScene(s));
    await props.onSaved();
    toast("Lamp scene saved");
  };
  // Confirm: an unticked change keeps its saved level (an added lamp is left out again, a removed one kept).
  const confirm = (keepSaved: string[], keepTone: boolean) => {
    if (!review) return;
    const { diff, draft } = review;
    setReview(null);
    const levels = { ...draft.levels };
    for (const c of diff.changes) {
      if (!keepSaved.includes(c.entity_id)) continue;
      if (c.before) levels[c.entity_id] = c.before;
      else delete levels[c.entity_id];
    }
    step(() => put({ ...draft, levels, tone: keepTone && diff.tone ? diff.tone.before : draft.tone }));
  };
  const remove = async () => {
    try {
      await lampsApi.delScene(props.scene.id);
      guard.leave("lamps");
      props.onDeleted();
    } catch (e) {
      toast((e as Error).message, true); // a lamp scene a Cadence scene uses is refused, naming the scene
      // The item may have come into use since the page loaded: reload so Delete greys out with the reason.
      try {
        await props.onSaved();
      } catch (err) {
        console.warn("Could not reload after a refused delete:", err);
      }
    }
  };
  const liveOf = new Map(live.map((l) => [l.entity_id, l]));
  const grouped = new Set(props.groups.flatMap((g) => g.entities));
  const strays = Object.keys(d.levels)
    .filter((e) => !grouped.has(e))
    .sort();
  const inScene = Object.keys(d.levels).filter((e) => grouped.has(e)).length;
  const lampOf = (entity: string, g: LampGroup): LampLive => {
    const row = liveOf.get(entity);
    if (row) return { ...row, min_percent: g.min_percent };
    return { entity_id: entity, name: entity, group_id: g.id, group_name: g.name, min_percent: g.min_percent, reachable: false, level: null, can: NO_CAN, target: null, by_hand: false, left_alone: false, leave_alone: g.leave_alone };
  };

  // Preview: each committed change sends just the lamps it changed, as they would be sent (a following lamp takes the tone).
  const preview = (levels: Record<string, LampLevel>) => {
    if (!previewOn || grabbingNow.current || Object.keys(levels).length === 0) return;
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
    <div className={"flex min-w-0 flex-col gap-3.5" + (grabbing ? " pointer-events-none opacity-60" : "")} aria-busy={grabbing}>
      {guard.dialog}
      <Section>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <input type="text" className="input title flex-1" value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} aria-label="Lamp scene name" />
          <div className="flex flex-wrap items-center gap-2">
            <Btn icon={mdiEyedropper} onClick={grab} disabled={busy} title="Put every lamp's live level into the editor (nothing is saved)">
              Grab current levels
            </Btn>
            <Btn variant="on" icon={mdiPlay} onClick={tryIt} disabled={busy} title="Send the lamp scene as it stands here to the lamps (respects dry run)">
              Try it
            </Btn>
            <Confirm text="Delete lamp scene?" onYes={remove} icon={mdiTrashCanOutline} disabled={kept}>
              Delete
            </Confirm>
          </div>
        </div>
        {kept ? <p className="help">{whyLampSceneKept(props.usedBy!)}</p> : null}
        <div className="flex flex-wrap items-center gap-3">
          <Chip sm className="mono">
            {d.id}
          </Chip>
          {unsaved ? (
            <Chip sm tone="warn">
              Not saved
            </Chip>
          ) : null}
          <ColorPicker value={d.color} onChange={(col) => setD({ ...d, color: col })} />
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
                track={toneTrack(2000, 6500)}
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
            <div className="flex items-center gap-2">
              <ColourInput hs={tone.hs} onChange={(hs) => setTone({ hs })} label="Colour for all lamps" />
              <span className="help">{COLOUR_HELP}</span>
            </div>
          ) : null}
        </div>
        <Toggle checked={previewOn} onChange={setPreviewOn} label="Preview on the lamps while I edit" help="Each change you make is sent to that lamp at once. Lamps touched this way count as changed by hand." />
        <div className="flex flex-wrap items-center gap-2">
          <span className="help">Used by</span>
          {props.usedBy == null ? (
            <span className="help">could not be loaded</span>
          ) : (
            props.usedBy.map((c) => (
              <Chip key={c.id} sm>
                <span className="swatch" style={{ background: c.color ?? "#556" }} />
                {c.name}
              </Chip>
            ))
          )}
          {props.usedBy?.length === 0 ? <span className="help">no Cadence scene yet</span> : null}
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
              <span className="val">{levelText(d.levels[e], e.startsWith("switch."))}</span>
              <IconBtn icon={mdiClose} size="sm" danger label="Remove" onClick={() => setLevel(e, undefined)} />
            </div>
          ))}
        </Section>
      ) : null}

      <div className="savebar">
        <Btn variant="primary" icon={mdiContentSaveOutline} disabled={busy} onClick={save}>
          Save
        </Btn>
        {unsaved ? (
          <Btn variant="ghost" onClick={() => setDraft(props.scene)}>
            Discard
          </Btn>
        ) : null}
      </div>
      <LampReview open={review != null} diff={review?.diff ?? null} name={review?.draft.name ?? d.name} tone={review?.draft.tone ?? null} onCancel={() => setReview(null)} onConfirm={confirm} />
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
