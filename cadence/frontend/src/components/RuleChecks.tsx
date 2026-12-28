import { useEffect, useState } from "react";
import { calendarName, fmtDate, href, rulesApi, todayISO } from "../api";
import type { ComingEvent, ComingMatches, ComingPick, EventToTry, NamedCondition, PickSwitch, RuleCondition, Settings, TemplateRule, TriedEvent } from "../types";
import { readsSensor } from "./RuleEditor";
import { Btn, Chip, Disclosure, Field, Loading, Switch, toast } from "./ui";

/** Two closed folds under the rules, to check them against the calendar: try them on an event, and see what they matched on
 * the coming days. Both go by the rules as saved (`settings`, as the page last loaded or saved them) and only read. */
export function RuleChecks({ settings }: { settings: Settings }) {
  const none = (
    <p className="help">
      No calendar is set up yet. Add one under{" "}
      <a className="link" href={href("settings/system")}>
        Settings → System
      </a>
      .
    </p>
  );
  return (
    <>
      <Disclosure title="Try an event" note="See what the rules, as they are saved, make of it. Nothing is saved or sent.">
        {settings.calendars.length ? <TryEvent settings={settings} /> : none}
      </Disclosure>
      <Disclosure title="On the calendar, the coming 28 days" note="The events each rule matched, and the calendar picks.">
        {settings.calendars.length ? <Coming settings={settings} /> : none}
      </Disclosure>
    </>
  );
}

// ------------------------------------------------------------------------- try an event

function TryEvent({ settings }: { settings: Settings }) {
  const [event, setEvent] = useState<EventToTry>({ title: "", location: "", description: "", calendar: null, all_day: true, date: todayISO() });
  const [tried, setTried] = useState<{ event: EventToTry; settings: Settings; answer: TriedEvent } | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<EventToTry>) => setEvent({ ...event, ...patch });
  // An answer is about the event as it was tried and the rules as they were: it goes when either has changed since.
  const answer = tried?.event === event && tried.settings === settings ? tried.answer : null;

  const go = async () => {
    setBusy(true);
    try {
      setTried({ event, settings, answer: await rulesApi.tryEvent(event) });
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          void go();
        }}
      >
        <div className="form-grid">
          <Field label="Title">
            <input type="text" className="input sm w-full" value={event.title} onChange={(e) => set({ title: e.target.value })} />
          </Field>
          <Field label="Location">
            <input type="text" className="input sm w-full" value={event.location} onChange={(e) => set({ location: e.target.value })} />
          </Field>
          <Field label="Description">
            <input type="text" className="input sm w-full" value={event.description} onChange={(e) => set({ description: e.target.value })} />
          </Field>
          <Field label="Calendar">
            <select className="select sm w-full" value={event.calendar ?? ""} onChange={(e) => set({ calendar: e.target.value || null })}>
              <option value="">Every calendar</option>
              {settings.calendars.map((id) => (
                <option key={id} value={id}>
                  {calendarName(id)}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <div className="fields">
          <Field label="Date">
            <input type="date" className="input sm w-40" value={event.date} onChange={(e) => set({ date: e.target.value })} />
          </Field>
          <Field label="All-day">
            <Switch label="All-day" checked={event.all_day} onChange={(all_day) => set({ all_day })} />
          </Field>
          <Btn type="submit" disabled={busy || !event.title.trim() || !event.date}>
            Try
          </Btn>
        </div>
      </form>
      {answer ? <Answer answer={answer} rules={settings.rules} named={settings.named_conditions} /> : null}
    </>
  );
}

function Answer({ answer, rules, named }: { answer: TriedEvent; rules: TemplateRule[]; named: NamedCondition[] }) {
  const { pick } = answer;
  const ruleOf = (id: string) => rules.find((r) => r.id === id);
  const alsoEvent = !!pick && answer.rules.some((r) => r.answer !== "does not hold" && countsEvent(ruleOf(r.id), named, pick.switches));
  // The rules above the one that would take the day (all of them, when none would) that may still take it on the day itself.
  const first = answer.rules.findIndex((r) => r.id === answer.winner);
  const may = answer.rules.filter((r, i) => (first < 0 || i < first) && r.enabled && r.answer === "cannot tell" && ruleOf(r.id)?.conditions.some((c) => readsSensor(c, named)));
  const winner = first < 0 ? null : answer.rules[first].name;
  const takes = winner
    ? `${winner} would take the day: ${answer.runs ?? "nothing runs"}`
    : `No rule would take the day: ${answer.runs ? `${answer.runs}, the default` : "nothing runs, as there is no default template"}`;
  return (
    <div className="sub" role="status">
      {pick ? (
        <p className="help">
          {pick.switches.length
            ? `Read as a calendar pick: "${pick.word}" switches ${pick.switches.map((s) => `${s.name} ${onOff(s)}`).join(" and ")}.`
            : `Read as a calendar pick, but no condition has the word "${pick.word}": it switches nothing.`}
        </p>
      ) : null}
      {alsoEvent ? <p className="help">It is also an event: a rule that takes any event on this calendar counts it as one.</p> : null}
      {answer.rules.map((r) => (
        <div key={r.id} className="flex flex-wrap items-center gap-2">
          <RuleName rule={r} />
          <Chip sm tone={r.answer === "holds" ? "on" : r.answer === "cannot tell" ? "attn" : undefined}>
            {r.answer}
          </Chip>
          <span className="help">{r.why}</span>
        </div>
      ))}
      <p className="text-sm font-semibold">
        {takes}
        {may.length ? `, unless ${may.map((r) => r.name).join(" or ")} does on the day` : ""}.
      </p>
    </div>
  );
}

const onOff = (s: PickSwitch) => (s.on ? "on" : "off");

/** Whether a rule that has not failed on a calendar pick counts it as an event: by a calendar condition of its own, or of a
 * named condition the pick does not switch (`switches`). None of a rule's conditions fails then, so each of those matched. */
function countsEvent(rule: TemplateRule | undefined, named: NamedCondition[], switches: PickSwitch[]): boolean {
  const asks = (c: RuleCondition) => c.kind === "calendar" && !c.negate;
  const inside = (c: RuleCondition) => c.kind === "named" && !c.negate && !switches.some((s) => s.id === c.condition_id) && !!named.find((n) => n.id === c.condition_id)?.conditions.some(asks);
  return !!rule?.conditions.some((c) => asks(c) || inside(c));
}

function RuleName({ rule }: { rule: { name: string; enabled: boolean } }) {
  return (
    <>
      <span className="text-sm font-semibold">{rule.name}</span>
      {rule.enabled ? null : <Chip sm>paused</Chip>}
    </>
  );
}

// ------------------------------------------------------------------------- on the calendar, the coming days

function Coming({ settings }: { settings: Settings }) {
  const [coming, setComing] = useState<ComingMatches | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  // Fetched when opened, and again when this page has saved the settings: a rule moved, paused or deleted.
  useEffect(() => {
    let left = false;
    rulesApi.coming().then(
      (c) => {
        if (left) return;
        setComing(c);
        setFailed(null);
      },
      (e: Error) => {
        if (!left) setFailed(e.message);
      },
    );
    return () => {
      left = true;
    };
  }, [settings]);

  if (failed) return <p className="help warn-text">Could not load what is on the calendar: {failed}</p>;
  if (!coming) return <Loading />;
  const { rules, picks, unread } = coming;
  const where = unread.length ? " on what could be read" : "";
  const notTaken = rules.some((r) => r.enabled && r.events.some((e) => !e.takes && !takenByAnother(e, coming)));
  return (
    <>
      {rules.map((r) => (
        <div key={r.id} className="sub">
          <div className="flex flex-wrap items-center gap-2">
            <RuleName rule={r} />
            {r.enabled ? null : <span className="help">What it would match if it were on.</span>}
          </div>
          {r.events.length ? <Lines of={r.events} note={(e) => dayNote(r, e, coming)} /> : <p className="help">No event matched{where}.</p>}
        </div>
      ))}
      {notTaken ? (
        <p className="help">Why a rule may not have a day: a template was chosen for the day, it has its own chapters, another rule or the default has it, or the rule can only be told on the day itself.</p>
      ) : null}
      <div className="sub">
        <span className="text-sm font-semibold">Calendar picks</span>
        {picks.length ? <Lines of={picks} note={(p) => pickNote(p, picks)} /> : <p className="help">No calendar pick{where}.</p>}
      </div>
      {unread.length ? <p className="help warn-text">Could not be read for all of these days: {unread.map(calendarName).join(", ")}. Events may be missing here.</p> : null}
    </>
  );
}

/** Events or picks, a line each: the date, the calendar, the title and what there is to say of it. */
function Lines<T extends ComingEvent | ComingPick>({ of, note }: { of: T[]; note: (x: T) => string | null }) {
  return (
    <div className="grid max-h-64 gap-1 overflow-auto text-xs">
      {of.map((x, i) => (
        <div key={i} className="flex flex-wrap items-baseline gap-x-2">
          <span className="tnum">{fmtDate(x.date)}</span>
          <span className="muted">{calendarName(x.calendar)}</span>
          <span>{x.title || "(no title)"}</span>
          <span className="muted">{[note(x), x.as_last_known ? "as last known" : null].filter(Boolean).join(" · ")}</span>
        </div>
      ))}
    </div>
  );
}

const takenByAnother = (e: ComingEvent, coming: ComingMatches) => coming.rules.some((r) => r.events.some((x) => x.takes && x.date === e.date));

/** Whether the rule has the event's day, where that needs saying. That another rule has it is known only when that rule
 * matched an event of the day too; a paused rule can still have today, taken before it was paused. */
function dayNote(rule: { enabled: boolean }, e: ComingEvent, coming: ComingMatches): string | null {
  if (!rule.enabled) return e.takes ? "it took this day before it was paused" : null;
  if (e.takes) return null;
  return takenByAnother(e, coming) ? "another rule has this day" : "this rule does not have this day";
}

/** What a pick switched, condition by condition. One a condition does not go by is overruled by the switch in the app, or by
 * the pick of the same day it does go by. */
function pickNote(pick: ComingPick, picks: ComingPick[]): string {
  if (!pick.switches.length) return "switches nothing: no condition has this word";
  return pick.switches
    .map((s) => {
      if (s.used) return `switches ${s.name} ${onOff(s)}`;
      const other = picks.filter((p) => p.date === pick.date).flatMap((p) => p.switches).find((x) => x.id === s.id && x.used);
      return `${s.name}: ${other ? `another calendar entry already switches it ${onOff(other)}` : "the switch in the Planner wins"}`;
    })
    .join("; ");
}
