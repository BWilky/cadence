import { useEffect, useMemo, useRef, useState } from "react";
import { api, describeStart, fmtTime, minutesOfDay, todayISO } from "../api";
import { withPlaces } from "../chapterUse";
import type { Beneath, DayView, ResolvedChapter, SensorGroup, Template } from "../types";
import { DayColumn } from "./DayColumn";
import type { TrackContext } from "./Track";
import { Chip, Loading, Section } from "./ui";

const HOUR_H = 40; // px per hour: the whole day is 960 px and scrolls with the page
const GUTTER = 48; // px, hour labels, as in the Planner
const WAIT_MS = 250; // after the last change to the draft, ask for a new drawing

/** What `POST api/templates/preview` answers: the draft laid out on a day, as the Planner would draw it. */
interface Preview {
  date: string;
  chapters: ResolvedChapter[];
  sunrise: string | null;
  sunset: string | null;
  beneath?: Beneath | null; // the draft's default, when it names one that exists
}

/**
 * A template's day as a slate: an hour gutter and a `DayColumn` drawn from the server's preview of the draft, the
 * chapters switched off in it listed underneath, and a quiet line while the drawing cannot be refreshed. It only draws
 * and reports: a press on a chapter (`onPick`, with the use's id), a dragged start (`onMove`, minutes of the day), a
 * dragged clock end (`onMoveEnd`) and a right-click (`onContext`). The template's default is drawn beneath the day.
 */
export function TemplateSlate(props: { template: Template; picked: string | null; groups: SensorGroup[]; onPick: (id: string) => void; onMove: (id: string, minute: number) => void; onMoveEnd: (id: string, minute: number) => void; onContext: (ctx: TrackContext) => void }) {
  const t = props.template;
  const [preview, setPreview] = useState<Preview | null>(null);
  const [failed, setFailed] = useState(false);
  const asked = useRef(0); // the number of the latest request; an answer to an older one is dropped
  const first = useRef(true);
  // Only the chapters and the default change the drawing: the name, colour or presence do not ask again.
  const key = JSON.stringify([withPlaces({ chapters: t.chapters }).chapters, t.default_chapter ?? null]);
  useEffect(() => {
    const n = ++asked.current;
    const ask = () =>
      api.post<Preview>("api/templates/preview", { template: withPlaces(t), day: null }).then(
        (p) => {
          if (n !== asked.current) return;
          setPreview(p);
          setFailed(false);
        },
        (e) => {
          if (n !== asked.current) return;
          console.warn("Could not draw the template:", e);
          setFailed(true); // the last drawing stays
        },
      );
    if (first.current) {
      first.current = false;
      void ask();
      return;
    }
    const timer = window.setTimeout(() => void ask(), WAIT_MS);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  // With no drawing yet and the first request failed, an empty day, so the slate can still be right-clicked.
  const [blank] = useState<Preview>(() => ({ date: todayISO(), chapters: [], sunrise: null, sunset: null }));
  const shown = preview ?? (failed ? blank : null);
  // One view per answer: DayColumn holds a dropped chapter where it was let go until a new view arrives.
  const view = useMemo<DayView | null>(() => (shown ? dayOf(shown) : null), [shown]);

  const off = t.chapters.filter((c) => !c.enabled);
  // A use switched off is still laid out by the server: its time there; a clock start as typed, before that arrives.
  const when = (id: string) => {
    const c = t.chapters.find((x) => x.id === id)!;
    if (c.start.kind === "clock") return c.start.time ?? "";
    const r = preview?.chapters.find((x) => x.chapter_id === id);
    return r ? (r.pending_condition ? "~" : "") + fmtTime(r.start ?? r.nominal) : describeStart(c.start, props.groups);
  };

  return (
    <Section>
      {!view ? (
        <Loading />
      ) : (
        <div className="slate" style={{ gridTemplateColumns: `${GUTTER}px minmax(0, 1fr)`, height: HOUR_H * 24 }}>
          <div className="gutter">
            {Array.from({ length: 25 }, (_, h) => (
              <div key={h} className="hour-label" style={{ top: h * HOUR_H }}>
                {String(h).padStart(2, "0")}:00
              </div>
            ))}
          </div>
          <DayColumn
            view={view}
            currentId={props.picked}
            onChapter={(c) => props.onPick(c.chapter_id)}
            onContext={props.onContext}
            onMoveStart={(c, minute) => props.onMove(c.chapter_id, minute)}
            onMoveEnd={(c, minute) => props.onMoveEnd(c.chapter_id, minute)}
            endEarliest={(c) => t.chapters.find((x) => x.id === c.chapter_id)?.end?.earliest ?? null}
            emptyText={preview ? "No chapters yet" : undefined}
            hourH={HOUR_H}
            keyboard
          />
        </div>
      )}
      {off.length ? (
        <div className="slate-off">
          <span className="help">Off in this template:</span>
          {off.map((c) => (
            <Chip key={c.id} sm active={props.picked === c.id} onClick={() => props.onPick(c.id)}>
              {c.name} ({when(c.id)})
            </Chip>
          ))}
        </div>
      ) : null}
      {failed ? <p className="help">The drawing could not be refreshed.</p> : null}
    </Section>
  );
}

/** The preview as a day the column draws: no auto mode, no events, no plan; before the first chapter, what carries
 * over from the day before (this template's last chapter, as if it ran yesterday too); the default beneath. */
function dayOf(p: Preview): DayView {
  const on = p.chapters.find((c) => c.enabled); // they arrive in order of start
  const firstAt = on ? (on.start ?? on.nominal) : null;
  const carried = firstAt && minutesOfDay(firstAt) > 0 ? carriedUntil(p, firstAt) : null;
  return {
    date: p.date,
    chapters: p.chapters,
    sunrise: p.sunrise,
    sunset: p.sunset,
    auto_mode: "off",
    auto_windows: [],
    events: [],
    plan: null,
    detached: false,
    carry_over: carried ? { chapter_id: "", name: "Carried over from the day before", color: null, until: carried } : null,
    beneath: p.beneath ?? null,
    // Not drawn by the column; set only because a day has them.
    template_id: null,
    template_name: null,
    occupied: null,
    occupied_reason: "template",
    template_kind: "default",
    template_reason: "",
    decided: false,
    predicted: false,
    conflicts: [],
    pending_rules: [],
  };
}

/** How long the day before carries over into the morning when its last chapter has an end, from the server's times: not at
 * all when the end is on the same date (the chapter ended that evening); else until that end, or a waiting end's latest,
 * when it comes before `firstAt`. A last chapter with no end (or a waiting end with no latest) carries on to `firstAt`. */
function carriedUntil(p: Preview, firstAt: string): string | null {
  const last = [...p.chapters].reverse().find((c) => c.enabled);
  const end = last?.end ?? (last?.end_pending ? last.end_latest : null);
  if (!last || !end) return firstAt;
  if (end.slice(0, 10) <= p.date) return null;
  return minutesOfDay(end) < minutesOfDay(firstAt) ? end : firstAt;
}
