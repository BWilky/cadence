import { mdiChevronDown, mdiChevronRight, mdiContentSaveOutline } from "@mdi/js";
import { useEffect, useState } from "react";
import type { LampChange, LampColour, LampDiff, LampLevel } from "../types";
import { hsToHex } from "./LampRow";
import { Btn, Dialog, Icon } from "./ui";

/** A tone as the review shows it: "2700 K", a swatch for a colour, or "none". */
function ToneText({ c }: { c: LampColour | null | undefined }) {
  if (c?.kelvin != null) return <>{c.kelvin} K</>;
  if (c?.hs) return <span className="swatch align-middle" style={{ background: hsToHex(c.hs) }} title="colour" />;
  return <>none</>;
}

/** What the lamp will be set to: a lamp that follows the scene shows the scene's tone. "40% · 2700 K", "off",
 *  "40% · ●" for a colour; "not in scene" for no level. */
function LevelText({ l, tone }: { l: LampLevel | null; tone: LampColour | null }) {
  if (!l) return <>not in scene</>;
  if (l.brightness <= 0) return <>off</>;
  const c = l.colour ?? tone;
  if (c?.kelvin == null && !c?.hs) return <>{l.brightness}%</>;
  return (
    <>
      {l.brightness}% · <ToneText c={c} />
    </>
  );
}

/** Whether a level is on and follows the scene's tone. */
function follows(l: LampLevel | null): boolean {
  return !!l && l.brightness > 0 && !l.colour;
}

/** How a tone moves: "warmer 300 K", "cooler 300 K", or "" when it is not two kelvins. */
function toneMove(before: LampColour | null, after: LampColour | null): string {
  if (before?.kelvin == null || after?.kelvin == null || before.kelvin === after.kelvin) return "";
  return after.kelvin < before.kelvin ? `warmer ${before.kelvin - after.kelvin} K` : `cooler ${after.kelvin - before.kelvin} K`;
}

/** The review before a lamp scene is saved: one line per lamp that changes, each ticked; unticking one keeps its saved
 *  level. A changed tone is its own line at the top, with the lamps that change only because they follow it.
 *  `tone` is the draft's tone, which both sides show when the tone does not change. `onConfirm` gets the lamps whose
 *  change was unticked, and whether the saved tone is kept. */
export function LampReview(props: { open: boolean; diff: LampDiff | null; name: string; tone: LampColour | null; onCancel: () => void; onConfirm: (keepSaved: string[], keepTone: boolean) => void }) {
  const { diff } = props;
  const [unticked, setUnticked] = useState<Set<string>>(new Set());
  const [keepTone, setKeepTone] = useState(false);
  const [showSame, setShowSame] = useState(false);
  useEffect(() => {
    setUnticked(new Set());
    setKeepTone(false);
    setShowSame(false);
  }, [diff]);
  if (!diff) return null;

  // What Confirm stores, and so what is shown: with the tone line unticked the saved tone stays.
  const toneBefore = diff.tone ? diff.tone.before : props.tone;
  const toneAfter = diff.tone ? (keepTone ? diff.tone.before : diff.tone.after) : props.tone;
  const newTone = !!diff.tone && !keepTone; // the scene's tone changes on Confirm
  const own = diff.changes.filter((c) => c.kind === "changed" || c.kind === "added" || c.kind === "removed");
  const withTone = diff.changes.filter((c) => c.kind === "tone");
  const same = diff.changes.filter((c) => c.kind === "same");
  /** A row as Confirm will store it: the level after, what changes, and whether the lamp changes at all. */
  const outcome = (c: LampChange): { after: LampLevel | null; summary: string; changes: boolean; dim: boolean } => {
    if (c.kind === "tone") return keepTone ? { after: c.before, summary: "keeps the saved tone", changes: false, dim: true } : { after: c.after, summary: c.summary, changes: true, dim: false };
    if (unticked.has(c.entity_id)) {
      // Back to the saved level (an added lamp is left out); one that follows the scene still takes a new tone.
      const takesTone = newTone && follows(c.before);
      return { after: c.before, summary: takesTone ? "still takes the new tone" : c.kind === "added" ? "left out" : "keeps its saved level", changes: takesTone, dim: true };
    }
    if (diff.tone && keepTone && follows(c.after)) {
      // The server's summary is "brightness · tone"; the tone part was judged against the draft's tone, which is not stored.
      const parts = c.summary ? c.summary.split(" · ") : [];
      const brightness = parts.filter((p) => p.startsWith("▲") || p.startsWith("▼"));
      return { after: c.after, summary: [...brightness, ...(brightness.length < parts.length ? ["keeps the saved tone"] : [])].join(" · "), changes: true, dim: false };
    }
    return { after: c.after, summary: c.summary, changes: true, dim: false };
  };
  const changing = [...own, ...withTone].filter((c) => outcome(c).changes).length;
  const tick = (entity: string, on: boolean) => {
    const next = new Set(unticked);
    if (on) next.delete(entity);
    else next.add(entity);
    setUnticked(next);
  };

  // One line: a checkbox column, then the name, then the levels and summary; on a narrow screen the levels wrap
  // under the name, still clear of the checkbox column and kept to the right.
  const row = (key: string, box: React.ReactNode, name: React.ReactNode, levels: React.ReactNode, summary: string, dim = false, title?: string) => (
    <label key={key} className={"flex items-start gap-3" + (dim ? " opacity-60" : "")} title={title}>
      <span className="flex w-5 shrink-0 justify-center pt-0.5">{box}</span>
      <span className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-3 gap-y-0.5">
        <span className="lbl min-w-0 flex-auto truncate">{name}</span>
        <span className="ml-auto flex flex-wrap items-baseline justify-end gap-x-3">
          <span className="val whitespace-nowrap">{levels}</span>
          {summary ? <span className="help whitespace-nowrap">{summary}</span> : null}
        </span>
      </span>
    </label>
  );
  const line = (c: LampChange, box: React.ReactNode) => {
    const o = c.kind === "same" ? { after: c.before, summary: "", changes: false, dim: true } : outcome(c);
    return row(
      c.entity_id,
      box,
      c.name,
      <>
        <LevelText l={c.before} tone={toneBefore} />
        {o.changes ? (
          <>
            {" → "}
            <LevelText l={o.after} tone={toneAfter} />
          </>
        ) : null}
      </>,
      o.summary,
      o.dim,
      c.entity_id,
    );
  };
  const title = `Save "${props.name}"? ${changing} of ${diff.total} lamps change`;

  return (
    <Dialog
      sm
      open={props.open}
      onClose={props.onCancel}
      icon={mdiContentSaveOutline}
      label={title}
      title={
        <span className="block whitespace-normal">
          Save "{props.name}"? <span className="whitespace-nowrap">{`${changing} of ${diff.total} lamps change`}</span>
        </span>
      }
      foot={
        <>
          <span className="flex-1" />
          <Btn variant="ghost" onClick={props.onCancel}>
            Cancel
          </Btn>
          <Btn variant="primary" onClick={() => props.onConfirm([...unticked], keepTone)}>
            Confirm
          </Btn>
        </>
      }
    >
      <div className="flex flex-col gap-2.5">
        {diff.tone ? (
          <div className="sub">
            {row(
              "tone",
              <input type="checkbox" checked={!keepTone} onChange={(e) => setKeepTone(!e.target.checked)} aria-label="Change the tone for all lamps" />,
              <span className="font-semibold">Tone for all lamps</span>,
              <>
                <ToneText c={diff.tone.before} />
                {" → "}
                <ToneText c={diff.tone.after} />
              </>,
              toneMove(diff.tone.before, diff.tone.after),
            )}
            {withTone.length ? (
              <>
                <p className="pl-8 help">
                  {keepTone ? "Unticked: the saved tone is kept, and these lamps stay as they are." : "These lamps follow the scene's tone, so they change with it."}
                </p>
                {withTone.map((c) => line(c, null))}
              </>
            ) : null}
          </div>
        ) : null}
        {own.map((c) => line(c, <input type="checkbox" checked={!unticked.has(c.entity_id)} onChange={(e) => tick(c.entity_id, e.target.checked)} aria-label={`Save the change to ${c.name}`} />))}
        {same.length ? (
          <>
            <div className="pl-8">
              <button type="button" className="flex items-center gap-1 help" onClick={() => setShowSame((v) => !v)} aria-expanded={showSame}>
                {same.length} lamp{same.length === 1 ? "" : "s"} unchanged
                <Icon path={showSame ? mdiChevronDown : mdiChevronRight} size="sm" />
              </button>
            </div>
            {showSame ? same.map((c) => line(c, null)) : null}
          </>
        ) : null}
      </div>
    </Dialog>
  );
}
