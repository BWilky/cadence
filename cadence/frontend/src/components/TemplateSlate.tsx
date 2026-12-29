import { useEffect, useMemo, useRef, useState } from "react";
import { api, describeStart, fmtTime, minutesOfDay, todayISO } from "../api";
import { withPlaces } from "../chapterUse";
import type { Beneath, Chapter, DayView, ResolvedChapter, SensorGroup, Template } from "../types";
import { DayColumn, firstOwnStart, nightExtra, nightStopsAt, startMinute } from "./DayColumn";
import { orSooner, type TrackContext } from "./Track";
import { Chip, HourLabel, Loading, Section } from "./ui";

const HOUR_H = 40; // px per hour: the whole day is 960 px and scrolls with the page
const GUTTER = 48; // px, hour labels, as in the Planner
const WAIT_MS = 250; // after the last change to the draft, ask for a new drawing

/** What `POST api/templates/preview` answers: the draft laid out on a day, as the Planner would draw it. */
interface Preview {
  date: string;
  chapters: ResolvedChapter[];
  sunrise: string | null;
  sunset: string | null;
  beneath?: Beneath | null; // the draft's default (the storyline's when it names none), when there is one that exists
}

/**
 * A template's day as a slate: an hour gutter and a `DayColumn` drawn from the server's preview of the draft, the
 * chapters switched off in it listed underneath, and a quiet line while the drawing cannot be refreshed. It only draws
 * and reports: a press on a chapter (`onPick`, with the use's id), a dragged start (`onMove`, minutes of the day), a
 * dragged clock end (`onMoveEnd`) and a right-click (`onContext`). The template's default is drawn beneath the day.
 * Each drawing that arrives is reported (`onDrawn`) with the chapters it was drawn from, so the editor can tell which of
 * its rows still answer what is being edited.
 */
export function TemplateSlate(props: { template: Template; picked: string | null; groups: SensorGroup[]; onPick: (id: string) => void; onMove: (id: string, minute: number) => void; onMoveEnd: (id: string, minute: number) => void; onContext: (ctx: TrackContext) => void; onDrawn?: (rows: ResolvedChapter[], from: Chapter[]) => void }) {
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
          props.onDrawn?.(p.chapters, t.chapters);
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
  // The template runs every day, so the day after has the template's own first chapter too: where the night stops. The
  // slate is as tall as the night needs (a template with nothing after midnight: the day, as before).
  const nextFirst = view ? firstOwnStart(view.chapters) : null;
  const total = 1440 + (view ? nightExtra(view.chapters, view.date, nextFirst) : 0);

  const off = t.chapters.filter((c) => !c.enabled);
  // A use switched off is still laid out by the server: its time there; a clock start as typed, before that arrives.
  const when = (id: string) => {
    const c = t.chapters.find((x) => x.id === id)!;
    if (c.start.kind === "clock") return c.start.time ?? "";
    const r = preview?.chapters.find((x) => x.chapter_id === id);
    return r ? (r.pending_condition ? "~" : "") + orSooner(fmtTime(r.start ?? r.nominal), !!r.light_from) : describeStart(c.start, props.groups);
  };

  return (
    <Section>
      {!view ? (
        <Loading />
      ) : (
        <div className="slate" style={{ gridTemplateColumns: `${GUTTER}px minmax(0, 1fr)`, height: (HOUR_H * total) / 60 }}>
          <div className="gutter">
            {Array.from({ length: total / 60 + 1 }, (_, h) => (
              <HourLabel key={h} hour={h} top={h * HOUR_H} />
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
            nextFirst={nextFirst}
            nextNone={nextFirst == null}
            nightUntil={nightStopsAt(view.chapters, view.date, view.chapters)}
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
 * over from the day before (this template's last chapter, as if it ran yesterday too); the default beneath. A chapter
 * after midnight is never drawn as carried over: it is drawn below midnight, at the end of its own day. */
function dayOf(p: Preview): DayView {
  const own = p.chapters.filter((c) => c.enabled && !c.tail); // they arrive in order of start
  const on = own[0];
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

/** How long the day before carries over into the morning when its last chapter of its own has an end, from the server's
 * times: not at all when the end is on the same date (the chapter ended that evening); else until that end, or a waiting
 * end's latest, when it comes before `firstAt` (or before the template's first chapter after midnight, which takes the
 * night over from it). A last chapter with no end (or a waiting end with no latest) carries on to then. */
function carriedUntil(p: Preview, firstAt: string): string | null {
  const last = [...p.chapters].reverse().find((c) => c.enabled && !c.tail);
  const night = p.chapters.filter((c) => c.enabled && c.tail).sort((a, b) => startMinute(a) - startMinute(b))[0];
  const stopAt = night && minutesOfDay(night.start ?? night.nominal) < minutesOfDay(firstAt) ? (night.start ?? night.nominal) : firstAt;
  const end = last?.end ?? (last?.end_pending ? last.end_latest : null);
  if (!last || !end) return stopAt;
  if (end.slice(0, 10) <= p.date) return null;
  return minutesOfDay(end) < minutesOfDay(stopAt) ? end : stopAt;
}
