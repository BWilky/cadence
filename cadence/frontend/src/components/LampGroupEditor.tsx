import { mdiClose, mdiLampOutline, mdiTrashCanOutline } from "@mdi/js";
import { useCallback, useEffect, useState } from "react";
import { lampsApi } from "../api";
import { describeGroupHeld } from "../lampUse";
import type { LampGroup, LampOverlap, LampScene } from "../types";
import { useUnsavedGuard } from "./unsaved";
import { Btn, Chip, Confirm, EntityPicker, Field, IconBtn, NumberInput, Section, Toggle, toast } from "./ui";

const LAMP_DOMAINS = ["light", "switch"];

// ------------------------------------------------------------------ a group (saved directly)

export function LampGroupEditor(props: { group: LampGroup; holding: LampScene[]; onSaved: () => Promise<void>; onDeleted: () => void }) {
  const [g, setG] = useState<Omit<LampGroup, "min_percent"> & { min_percent: number | null }>(props.group);
  const [saving, setSaving] = useState(false);
  const dirty = JSON.stringify(g) !== JSON.stringify(props.group);
  const guard = useUnsavedGuard(dirty, props.group.name);
  const [overlaps, setOverlaps] = useState<Record<string, LampOverlap[]>>({});
  const loadOverlaps = useCallback(() => {
    lampsApi.overlaps().then(setOverlaps, () => setOverlaps({})); // a failed fetch shows nothing and says nothing
  }, []);
  useEffect(loadOverlaps, [loadOverlaps]);
  const warned = g.entities.some((e) => overlaps[e]?.length);

  const save = async () => {
    if (g.min_percent == null) return;
    setSaving(true);
    try {
      await lampsApi.putGroup({ ...g, min_percent: g.min_percent });
      await props.onSaved();
      loadOverlaps();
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
      guard.leave("lamps");
      props.onDeleted();
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  const setLamp = (i: number, v: string) => setG({ ...g, entities: g.entities.map((e, j) => (j === i ? v : e)) });

  return (
    <div className="flex min-w-0 flex-col gap-3.5">
      {guard.dialog}
      <Section>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <input type="text" className="input title flex-1" value={g.name} onChange={(e) => setG({ ...g, name: e.target.value })} aria-label="Group name" />
          <Confirm text="Delete group?" onYes={remove} icon={mdiTrashCanOutline}>
            Delete
          </Confirm>
        </div>
        {props.holding.length ? <p className="help">{describeGroupHeld(props.holding.length)}</p> : null}
        <div className="flex flex-wrap items-center gap-3">
          <Chip sm className="mono">
            {g.id}
          </Chip>
        </div>
        <Field label="Lowest level these lamps can dim to (%)" help="WiZ bulbs need 10">
          <NumberInput value={g.min_percent} onChange={(v) => setG({ ...g, min_percent: v == null ? null : Math.max(1, Math.min(100, Math.round(v))) })} min={1} max={100} width={84} />
        </Field>
        <Toggle
          checked={g.leave_alone}
          onChange={(v) => setG({ ...g, leave_alone: v })}
          label="Once changed by hand, leave alone until the night ends"
          help="For lights people switch for themselves, like a light outside a guest room. Cadence will not touch one again that night."
        />
      </Section>

      <Section icon={mdiLampOutline} title="Lamps" count={`${g.entities.length}`} intro="A lamp is a light or a switch, and is in one group at most.">
        {warned ? <p className="help">A lamp that a keypad scene also sets will be pulled both ways. Take it out of one of them.</p> : null}
        {g.entities.map((e, i) => (
          <div key={e} className="flex flex-col gap-1">
            <div className="flex items-start gap-2">
              <div className="min-w-0 flex-1">
                <EntityPicker value={e} domains={LAMP_DOMAINS} allowClear={false} filter={(x) => x.entity_id === e || !g.entities.includes(x.entity_id)} onChange={(v) => v && setLamp(i, v)} />
              </div>
              <IconBtn icon={mdiClose} size="sm" danger label="Remove" onClick={() => setG({ ...g, entities: g.entities.filter((_, j) => j !== i) })} />
            </div>
            {(overlaps[e] ?? []).map((o) => (
              <div key={`${o.storyline}/${o.scene}`} className="warn-text">
                Also set by the keypad scene of {o.scene}
                {o.own ? "" : ` (${o.storyline})`}
              </div>
            ))}
          </div>
        ))}
        <EntityPicker value={null} domains={LAMP_DOMAINS} placeholder="Add a lamp…" filter={(x) => !g.entities.includes(x.entity_id)} onChange={(v) => v && setG({ ...g, entities: [...g.entities, v] })} />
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
