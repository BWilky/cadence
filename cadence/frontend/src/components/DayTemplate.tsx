import { mdiCheck, mdiClockAlertOutline, mdiFlashOutline, mdiLoading, mdiMusicNoteOutline, mdiRadioboxBlank, mdiRadioboxMarked, mdiRestore, mdiSkipNextOutline, mdiTransition } from "@mdi/js";
import { useRef, useState } from "react";
import { capital, planApi, SETTLE_MS } from "../api";
import { withNoTemplate } from "../chapterUse";
import type { DayView, SetTemplateBody, Template, TemplateOutlook } from "../types";
import { Act, Btn, Chip, Confirm, Dialog, Icon, Segmented, toast, Toggle } from "./ui";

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

/**
 * For `onClickCapture`: a press within SETTLE_MS of the component mounting, and with `afterPress` of the press before
 * it, is swallowed before anything inside sees it.
 */
function useSettle(afterPress: boolean): { settle: (e: React.MouseEvent) => void; settling: () => boolean } {
  const opened = useRef(performance.now());
  const lastPress = useRef(-Infinity);
  const settling = () => {
    const t = performance.now();
    return t - opened.current < SETTLE_MS || (afterPress && t - lastPress.current < SETTLE_MS);
  };
  const settle = (e: React.MouseEvent) => {
    if (settling()) {
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    lastPress.current = performance.now();
  };
  return { settle, settling };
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
  const { settle } = useSettle(true);

  // The default first, then by name, as on the Templates page.
  const list = [...props.templates].sort((a, b) => (a.id === props.defaultId ? 0 : 1) - (b.id === props.defaultId ? 0 : 1) || a.name.localeCompare(b.name));
  const marked = view.detached ? undefined : list.find((t) => t.id === view.template_id);
  const locked = busy !== null;

  let note: string | null = null;
  if (view.detached) note = "This day runs its own chapters. Choosing a template replaces them.";
  else if (!marked && view.template_id) note = `${view.template_name ?? view.template_id}. ${howDecided(view)}`;
  else if (!marked) note = view.template_kind === "none" && !view.beneath ? howDecided(view) : `${capital(withNoTemplate(view.beneath))}. ${howDecided(view)}`;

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

/** The fades offered for a switch of today, as on the phone. */
const FADES = [2, 5, 10, 20];

/**
 * The pop-up a pick for today opens: a switch of today changes what the lights do, so it asks how. `template: null`
 * is Back to automatic. `outlook` is the template's entry of `planApi.outlook()`, fetched as the pop-up opens, or
 * null when it could not be fetched (or for Back to automatic): then the three choices show with no notice.
 * When the template would leave auto mode off, the switch changes nothing now, and the pop-up says so in place of
 * the choices. It sends the switch itself and hands the engine's answer to `onDone` as it came. `occupiedOnlyToday`
 * is whether today runs only when occupied right now (the live status has `presence`): switching out of it ends that.
 */
export function SwitchTodayDialog(props: { date: string; template: Template | null; outlook: TemplateOutlook | null; detached: boolean; occupiedOnlyToday: boolean; onClose: () => void; onDone: (message: string) => void }) {
  const { template, outlook } = props;
  const [fade, setFade] = useState(5);
  const [keepMusic, setKeepMusic] = useState(false);
  const [sending, setSending] = useState<string | null>(null);
  const inFlight = useRef(false);
  // The pop-up opens where the template row was pressed: the second press of a double-click on the row must neither
  // pick a choice nor, landing on the backdrop, close the pop-up. Presses after that are free (a fade, then a choice);
  // a second send, and a close during a send, are kept out by `inFlight`.
  const { settle, settling } = useSettle(false);
  const close = () => {
    if (!inFlight.current && !settling()) props.onClose();
  };

  const go = async (choice: string, body: Pick<SetTemplateBody, "when" | "fade_minutes" | "music">) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setSending(choice);
    try {
      const answer = await planApi.setTemplate(props.date, { template_id: template?.id ?? null, ...body, replace_own: props.detached || undefined });
      props.onDone(answer.message);
    } catch (e) {
      toast((e as Error).message, true);
      inFlight.current = false;
      props.onClose();
    }
  };
  const music = keepMusic ? ("keep" as const) : undefined;
  // Under this template Cadence would not be driving now, so a switch would change nothing until auto mode comes on.
  const autoOff = template && outlook && !outlook.auto_now ? { name: template.name, at: outlook.auto_at } : null;
  // Leaving a day that runs only when occupied ends that: lights that are on no longer fade off by themselves.
  const staysOn = props.occupiedOnlyToday && !outlook?.occupied_only ? " Lights that are on stay on: they no longer fade off when nobody is there." : "";
  // Into one, that mode starts at the switch, not at the next chapter: lit lights get the quiet time.
  const meanwhile = outlook?.occupied_only ? "Until then lights stay, or fade off after the quiet time if nobody is seen" : "Lights stay as they are until then";

  return (
    <Dialog open sm onClose={close} title={template ? `Switch today to ${template.name}?` : "Back to automatic today?"}>
      <div className="switch-today" onClickCapture={settle}>
        {template && outlook?.occupied_only ? <p className="help">Lights come on only when someone is there.</p> : null}
        {props.detached ? <p className="help">Today's own chapters are replaced.</p> : null}
        {autoOff ? (
          <>
            <div className="switch-note">
              <Icon path={mdiClockAlertOutline} />
              <span>
                {autoOff.at ? `With ${autoOff.name}, auto mode is off until ${autoOff.at}. Nothing changes until then.` : `With ${autoOff.name}, auto mode is off. Nothing changes until it comes on.`}
                {staysOn}
              </span>
            </div>
            <Btn variant="primary" icon={sending ? mdiLoading : undefined} className={sending ? "busy" : undefined} disabled={sending !== null} onClick={() => go("set", {})}>
              Set for today
            </Btn>
          </>
        ) : (
          <>
            <div className="act-grid one">
              <Act inline icon={mdiFlashOutline} title="Now" sub="Lights change at once" busy={sending === "now"} disabled={sending !== null} onClick={() => go("now", { fade_minutes: 0, music })} />
              <div className="switch-fade">
                <Act inline icon={mdiTransition} title={`Fade over ${fade} minutes`} sub="Lights change slowly" busy={sending === "fade"} disabled={sending !== null} onClick={() => go("fade", { fade_minutes: fade, music })} />
                <Segmented sm value={String(fade)} options={FADES.map((n) => ({ value: String(n), label: `${n} min` }))} disabled={sending !== null} onChange={(v) => setFade(Number(v))} />
              </div>
              <Act inline icon={mdiSkipNextOutline} title="From the next chapter" sub={meanwhile} busy={sending === "next"} disabled={sending !== null} onClick={() => go("next", { when: "next_chapter", music })} />
            </div>
            <Toggle icon={mdiMusicNoteOutline} label="Keep music as is" checked={keepMusic} disabled={sending !== null} onChange={setKeepMusic} />
          </>
        )}
      </div>
    </Dialog>
  );
}
