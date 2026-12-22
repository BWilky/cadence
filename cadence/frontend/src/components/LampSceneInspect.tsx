import { mdiInformationOutline } from "@mdi/js";
import { useEffect, useState } from "react";
import { lampsApi } from "../api";
import type { CadenceScene, LampGroup, LampScene } from "../types";
import { hsToHex, levelText } from "./LampRow";
import { Btn, Dialog } from "./ui";

/** A lamp scene at a glance, read only: its tone, the level of each lamp it holds, and which Cadence scenes use it. */
export function LampSceneInspect(props: { scene: LampScene; groups: LampGroup[]; users: CadenceScene[] | null; onClose: () => void; onEdit: () => void }) {
  const { scene: s, groups, users } = props;
  const [names, setNames] = useState<Map<string, string>>(new Map());
  // The lamps' names, asked once when the pop-up opens; until they arrive, or if the request fails, the entity id is shown.
  useEffect(() => {
    let alive = true;
    lampsApi
      .live()
      .then((rows) => {
        if (alive) setNames(new Map(rows.map((r) => [r.entity_id, r.name])));
      })
      .catch(() => {});
    return () => {
      alive = false; // an answer after the pop-up has closed is dropped
    };
  }, []);
  const nameOf = (e: string) => names.get(e) ?? e;
  const grouped = new Set(groups.flatMap((g) => g.entities));
  const sections = groups
    .map((g) => ({ group: g, lamps: g.entities.filter((e) => e in s.levels) }))
    .filter((x) => x.lamps.length > 0);
  const strays = Object.keys(s.levels)
    .filter((e) => !grouped.has(e))
    .sort();
  const tone = s.tone;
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
            Edit lamp scene
          </Btn>
        </>
      }
    >
      <div className="inspect">
        {s.description ? <p>{s.description}</p> : null}
        {tone?.kelvin != null || tone?.hs ? (
          <section>
            <div className="label">Tone for all lamps</div>
            {tone.kelvin != null ? (
              <div>{`${tone.kelvin} K`}</div>
            ) : (
              <div className="chap">
                <span className="swatch" style={{ background: hsToHex(tone.hs!) }} />
                <span className="nm">Colour</span>
              </div>
            )}
          </section>
        ) : null}
        {sections.map(({ group, lamps }) => (
          <section key={group.id}>
            <div className="label">{group.name}</div>
            {lamps.map((e) => (
              <div key={e} className="chap">
                <span className="nm">{nameOf(e)}</span>
                <span className="fs">{levelText(s.levels[e], e.startsWith("switch."))}</span>
              </div>
            ))}
          </section>
        ))}
        {strays.length ? (
          <section>
            <div className="label">Not in a group</div>
            {strays.map((e) => (
              <div key={e} className="chap">
                <span className="nm">{e}</span>
                <span className="fs">{levelText(s.levels[e], e.startsWith("switch."))}</span>
              </div>
            ))}
          </section>
        ) : null}
        {Object.keys(s.levels).length === 0 ? <div className="muted">No lamps in it yet.</div> : null}
        <section>
          <div className="label">Used by</div>
          {!users ? (
            <div>Could not be loaded.</div>
          ) : users.length ? (
            users.map((c) => (
              <div key={c.id} className="chap">
                <span className="swatch" style={{ background: c.color ?? "#556" }} />
                <span className="nm">{c.name}</span>
              </div>
            ))
          ) : (
            <div className="muted">No Cadence scene uses this lamp scene.</div>
          )}
        </section>
      </div>
    </Dialog>
  );
}
