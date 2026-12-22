import { mdiInformationOutline } from "@mdi/js";
import { describeStart } from "../api";
import type { SceneUses } from "../sceneUse";
import type { CadenceScene, LampScene } from "../types";
import { Btn, Chip, Dialog } from "./ui";

/** A scene at a glance, read only: what it holds and which templates and chapters use it. */
export function SceneInspect(props: { scene: CadenceScene; lampScenes: LampScene[]; uses: SceneUses | null; sensorGroups?: { id: string; name: string }[]; onClose: () => void; onEdit: () => void }) {
  const { scene: s, lampScenes, uses } = props;
  const calls = s.extra_actions.length;
  const empty = !s.ha_scenes.length && !s.lamp_scene_ids.length && !calls;
  return (
    <Dialog
      open
      onClose={props.onClose}
      icon={mdiInformationOutline}
      title={s.name}
      foot={
        <>
          <span className="flex-1" />
          <Btn variant="primary" onClick={props.onEdit}>
            Edit scene
          </Btn>
        </>
      }
    >
      <div className="inspect">
        {s.description ? <p>{s.description}</p> : null}
        {s.ha_scenes.length ? (
          <section>
            <div className="label">Home Assistant scenes</div>
            {s.ha_scenes.map((h, i) => (
              <div key={i}>{[h.entity_id || "No scene chosen", h.led_entity ? `LED ${h.led_entity}` : null, h.transition != null ? `${h.transition} s` : null].filter(Boolean).join(" · ")}</div>
            ))}
          </section>
        ) : null}
        {s.lamp_scene_ids.length ? (
          <section>
            <div className="label">Lamp scenes</div>
            {s.lamp_scene_ids.map((id, i) => {
              const l = lampScenes.find((x) => x.id === id);
              return l ? (
                <div key={i} className="chap">
                  <span className="swatch" style={{ background: l.color ?? "#556" }} />
                  <span className="nm">{l.name}</span>
                </div>
              ) : (
                <div key={i} className="chap">
                  <span className="nm">{id}</span>
                  <Chip sm tone="warn">
                    not found
                  </Chip>
                </div>
              );
            })}
          </section>
        ) : null}
        {calls ? (
          <section>
            <div className="label">Extra service calls</div>
            <div>{calls === 1 ? "1 call" : `${calls} calls`}</div>
          </section>
        ) : null}
        {empty ? <div className="muted">Nothing in it yet.</div> : null}
        <section>
          <div className="label">Used by</div>
          {!uses ? (
            <div>Could not be loaded.</div>
          ) : uses.templates.length || uses.chapters.length ? (
            [
              ...uses.templates.flatMap((u) => [
                ...u.chapters.flatMap((c) => c.looks.map((v) => <div key={`${u.template.id}/${c.chapter.id}/${v.key}`}>{`${u.template.name} › ${c.chapter.name} (${describeStart(c.chapter.start, props.sensorGroups)}) › ${v.label}`}</div>)),
                ...(u.offScene ? [<div key={`${u.template.id}/off`}>{`${u.template.name}: off scene`}</div>] : []),
              ]),
              ...uses.chapters.flatMap((d) =>
                d.variants.filter((v) => v.scene_ids.includes(s.id)).map((v) => <div key={`chapter/${d.id}/${v.key}`}>{`${d.name} › ${v.label} (a chapter in no template)`}</div>),
              ),
            ]
          ) : (
            <div className="muted">Nothing uses this scene.</div>
          )}
        </section>
      </div>
    </Dialog>
  );
}
