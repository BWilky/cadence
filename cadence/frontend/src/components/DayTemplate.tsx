import { mdiCheck, mdiLoading, mdiRadioboxBlank, mdiRadioboxMarked, mdiRestore } from "@mdi/js";
import { useRef } from "react";
import { SETTLE_MS } from "../api";
import type { DayView, Template } from "../types";
import { Chip, Confirm, Icon } from "./ui";

/** What `busy` holds while Back to automatic is on its way. No template has an empty id. */
export const AUTOMATIC = "";

/** How the day's template was decided, in a sentence. */
export function howDecided(view: DayView): string {
  switch (view.template_kind) {
    case "own":
      return "This day's chapters live on this date only. They are not a template; copy the day to reuse them.";
    case "custom":
      return "Template chosen for this day. Rules leave it alone.";
    case "rule":
      return `Rule "${view.rule_name}" (${view.template_reason.split(" · ").slice(1).join(" · ") || "matched"})${view.decided ? ", settled for the day." : view.predicted ? ", expected from the calendar." : "."}`;
    case "default":
      return `The default template${view.predicted ? ", unless a rule takes the day" : ""}.`;
    default:
      return "No rule took this day and there is no default template.";
  }
}

/** The few words beside the day's template. */
const TAG: Partial<Record<DayView["template_kind"], string>> = { custom: "chosen", rule: "set by a rule", default: "by default" };

/**
 * Every template, for the top of a day's pane: the one the day runs is marked and says how it was decided.
 * It only draws and reports the pick; the pane decides what a pick does. `busy` is the id of the pick on its
 * way (`AUTOMATIC` for Back to automatic): that row shows it is working and no row can be pressed.
 */
export function DayTemplateList(props: { view: DayView; templates: Template[]; defaultId?: string | null; busy: string | null; onPick: (templateId: string | null) => void }) {
  const { view, busy } = props;
  // A press within SETTLE_MS of the pane opening, or of the press before it, is swallowed before any row sees it.
  // The pane slides in over the week, so the second press of a double-click on a day's header can land on a row;
  // and the second press of a double-click on a row would save twice, or confirm a row that asks first.
  const opened = useRef(performance.now());
  const lastPress = useRef(-Infinity);
  const settle = (e: React.MouseEvent) => {
    const t = performance.now();
    if (t - opened.current < SETTLE_MS || t - lastPress.current < SETTLE_MS) {
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    lastPress.current = t;
  };

  // The default first, then by name, as on the Templates page.
  const list = [...props.templates].sort((a, b) => (a.id === props.defaultId ? 0 : 1) - (b.id === props.defaultId ? 0 : 1) || a.name.localeCompare(b.name));
  const marked = view.detached ? undefined : list.find((t) => t.id === view.template_id);
  const locked = busy !== null;

  let note: string | null = null;
  if (view.detached) note = "This day runs its own chapters. Choosing a template replaces them.";
  else if (!marked && view.template_id) note = `${view.template_name ?? view.template_id}. ${howDecided(view)}`;
  else if (!marked) note = view.template_kind === "none" ? howDecided(view) : `Nothing runs. ${howDecided(view)}`;

  return (
    <div className="tpl-list" onClickCapture={settle}>
      {note ? <p className="help">{note}</p> : null}
      {list.map((t) => {
        const on = t === marked;
        const working = busy === t.id;
        const inner = (
          <>
            <Icon path={working ? mdiLoading : on ? mdiRadioboxMarked : mdiRadioboxBlank} size="sm" className={working ? "spin" : undefined} />
            <span className="swatch" style={{ background: t.color ?? "#556" }} />
            <span className="tpl-text">
              <span className="tpl-name">
                <span className="truncate">{t.name}</span>
                {t.id === props.defaultId ? <Chip sm>Default</Chip> : null}
              </span>
              {t.description ? <span className="tpl-desc">{t.description}</span> : null}
              {on ? <span className="tpl-how">{howDecided(view)}</span> : null}
            </span>
            {on ? (
              <span className="tpl-tag">
                {TAG[view.template_kind] ?? ""}
                <Icon path={mdiCheck} size="sm" />
              </span>
            ) : null}
          </>
        );
        const cls = "tpl-row" + (on ? " on" : "") + (working ? " busy" : "");
        return view.detached ? (
          <Confirm key={t.id} text="Replace this day's chapters?" onYes={() => props.onPick(t.id)} className={cls} disabled={locked}>
            {inner}
          </Confirm>
        ) : (
          <button key={t.id} type="button" className={cls} aria-current={on || undefined} disabled={locked} onClick={() => props.onPick(t.id)}>
            {inner}
          </button>
        );
      })}
      {view.template_kind === "custom" ? (
        <button type="button" className={"tpl-row auto" + (busy === AUTOMATIC ? " busy" : "")} disabled={locked} onClick={() => props.onPick(null)}>
          <Icon path={busy === AUTOMATIC ? mdiLoading : mdiRestore} size="sm" className={busy === AUTOMATIC ? "spin" : undefined} />
          <span className="tpl-text">
            <span className="tpl-name">Back to automatic</span>
            <span className="tpl-desc">Let the rules, then the default template, decide this day.</span>
          </span>
        </button>
      ) : null}
    </div>
  );
}
