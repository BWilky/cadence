import { mdiInformationOutline } from "@mdi/js";
import { describeRunWhen, describeStart, describeVia } from "../api";
import type { Settings, Template, TemplateRun } from "../types";
import { Btn, Dialog } from "./ui";

/** A template at a glance, read only: when it last ran and what picked it, what uses it, and its chapters. */
export function TemplateInspect(props: { template: Template; runs: TemplateRun[] | null; settings: Settings; onClose: () => void; onEdit: () => void }) {
  const { template: t, runs, settings } = props;
  const last = runs?.[0];
  const users: string[] = [
    ...(settings.default_template_id === t.id ? ["Default template for days no rule takes"] : []),
    ...(settings.away.template_id === t.id ? ["Away mode"] : []),
    ...settings.rules.filter((r) => r.template_id === t.id).map((r) => `Rule "${r.name}"` + (r.enabled ? "" : " (paused)")),
  ];
  return (
    <Dialog
      open
      onClose={props.onClose}
      icon={mdiInformationOutline}
      title={t.name}
      foot={
        <>
          <span className="flex-1" />
          <Btn variant="primary" onClick={props.onEdit}>
            Edit template
          </Btn>
        </>
      }
    >
      <div className="inspect">
        <section>
          <div className="label">Last ran</div>
          <div>{!runs ? "Could not be loaded." : last ? `${describeRunWhen(last, "always")} · ${describeVia(last)}` : "Not yet, since Cadence 0.15.0 began keeping track."}</div>
        </section>
        {runs?.length ? (
          <section>
            <div className="label">Recent runs</div>
            {runs.slice(0, 10).map((r, i) => (
              <div key={i} className="run">
                <span className="when">{describeRunWhen(r, "always")}</span>
                <span>{describeVia(r)}</span>
              </div>
            ))}
          </section>
        ) : null}
        <section>
          <div className="label">Used by</div>
          {users.length ? users.map((u, i) => <div key={i}>{u}</div>) : <div className="muted">Nothing uses this template.</div>}
        </section>
        <section>
          <div className="label">Chapters</div>
          {t.chapters.length ? (
            t.chapters.map((c) => (
              <div key={c.id} className={"chap" + (c.enabled ? "" : " off")}>
                <span className="swatch" style={{ background: c.color ?? t.color ?? "#556" }} />
                <span className="nm">{c.name}</span>
                <span className="fs">{describeStart(c.start, settings.sensor_groups)}</span>
              </div>
            ))
          ) : (
            <div className="muted">No chapters yet.</div>
          )}
        </section>
      </div>
    </Dialog>
  );
}
