import { Fragment, useEffect, useRef, useState } from "react";
import { COLUMN_MAX, fmtTime, hhmm, hhmmAt, minutesOfDay, SNAP_MINUTES, snapMinute } from "../api";
import type { DayView, ResolvedChapter } from "../types";
import { chapterVars, doubleTapHandlers } from "./ui";
import { firstGap, lightFrom, minuteOn, orSooner, reachOf, stretchAround, waitingEndText, waitingEndTitle, type TrackContext } from "./Track";

// How long a second click or tap may follow the first to count as a double; the same as in `doubleTapHandlers`.
const DOUBLE_TAP_MS = 350;

/** A chapter's start in minutes from its day's 00:00: one that starts after midnight counts on from 1440. */
export function startMinute(c: ResolvedChapter): number {
  return (c.tail ? 1440 : 0) + minutesOfDay(c.start ?? c.nominal);
}

/** Where a day's first chapter of its own (one that does not start after midnight) starts, in minutes, or null when it has none. */
export function firstOwnStart(chapters: ResolvedChapter[]): number | null {
  const m = chapters.filter((c) => c.enabled && !c.tail).map(startMinute);
  return m.length ? Math.min(...m) : null;
}

/** A day's first chapter of its own to start, as its name and "HH:MM", or null when it has none. */
export function firstOwnChapter(chapters: ResolvedChapter[]): { name: string; at: string } | null {
  const first = chapters.filter((c) => c.enabled && !c.tail).sort((a, b) => startMinute(a) - startMinute(b))[0];
  return first ? { name: first.name, at: hhmm(startMinute(first)) } : null;
}

/** Where a chapter after midnight stops, in minutes from its own day's 00:00: its end, else the day after's first own
 * start (`nextFirst`, minutes of that day), else not known (Infinity). */
function tailStop(t: ResolvedChapter, date: string, nextFirst: number | null): number {
  const end = t.end ? minuteOn(t.end, date, COLUMN_MAX) : t.end_pending && t.end_latest ? minuteOn(t.end_latest, date, COLUMN_MAX) : Infinity;
  return Math.min(end, nextFirst == null ? Infinity : 1440 + nextFirst);
}

/** How many minutes (whole hours) below 24:00 a day's column must reach to draw its chapters after midnight: to the latest
 * one's end or the next day's first chapter, never past 36 hours in all. 0 for a day with none. `nextFirst` is the
 * next day's first own start in minutes of that day (null: it has none, or is not known). */
export function nightExtra(chapters: ResolvedChapter[], date: string, nextFirst: number | null): number {
  const tails = chapters.filter((c) => c.enabled && c.tail);
  if (!tails.length) return 0;
  let to = 0;
  for (const t of tails) {
    const s = startMinute(t);
    const stop = tailStop(t, date, nextFirst);
    to = Math.max(to, Number.isFinite(stop) ? Math.max(stop, s + SNAP_MINUTES) : s + 60);
  }
  return Math.ceil((Math.min(COLUMN_MAX, to) - 1440) / 60) * 60;
}

/** The minute of a day until which the night of the day before still runs in it: the last of that night's chapters
 * after midnight (`prev`, the day before's rows) to stop, at its end or when this day's first chapter of its own starts.
 * 0 when the day before had none, or none that is carried into this day. */
export function nightStopsAt(prev: ResolvedChapter[] | undefined, prevDate: string, chapters: ResolvedChapter[]): number {
  if (!prev) return 0;
  const first = firstOwnStart(chapters);
  const tails = prev.filter((c) => c.enabled && c.tail).sort((a, b) => startMinute(a) - startMinute(b));
  let until = 0;
  tails.forEach((t, i) => {
    const next = i + 1 < tails.length ? startMinute(tails[i + 1]) : Infinity;
    const stop = Math.min(tailStop(t, prevDate, null), next, first == null ? Infinity : 1440 + first);
    if (Number.isFinite(stop)) until = Math.max(until, Math.min(1440, stop - 1440));
  });
  return until;
}

/** One day as a vertical column: 00:00 at the top, 24:00 below it, and under 24:00 (a rule marked "Midnight") the day's
 * chapters that start after midnight, as far as its night runs. */
export function DayColumn(props: {
  view: DayView;
  now?: string | null;
  currentId?: string | null; // the chapter of this day that runs now (or its default), or the one picked: outlined
  carriedId?: string | null; // the chapter that runs now when it is yesterday's (the status's `carried`): the carried block is outlined, and `currentId` is left out
  variantOf?: (c: ResolvedChapter) => string | null | undefined;
  onChapter?: (c: ResolvedChapter) => void;
  onContext?: (ctx: TrackContext) => void;
  onMoveStart?: (c: ResolvedChapter, minute: number) => void; // drag the top edge
  // Drag the bottom edge of a block whose clock end comes before the next start. Without it such an edge has no grip
  // (the Planner leaves it out for a day that follows its template: ends are not changed for one day).
  onMoveEnd?: (c: ResolvedChapter, minute: number) => void;
  // A waiting end's earliest as the chapter has it ("HH:MM"; null: none, so from its start), to draw where it may come
  // from. Undefined (or no function): not known here, and the block is drawn to the end's latest instead.
  endEarliest?: (c: ResolvedChapter) => string | null | undefined;
  emptyText?: string;
  className?: string;
  playhead?: boolean; // false = the parent draws one line across every column
  hourH?: number; // px per hour the parent sizes the column with (default 44)
  // Minutes drawn below 24:00 for the chapters that start after midnight, when the parent sizes the column beyond what
  // this day needs (the Planner's columns all grow by the same amount); the parent sizes the column with the same.
  // Default: what this day needs (`nightExtra`).
  extra?: number;
  // The next day's first own start (minutes of that day): where this day's night stops. Null/undefined: none, or not known.
  nextFirst?: number | null;
  // The next day is known to have no chapter of its own: a chapter after midnight with no end is not carried into it, so
  // it never runs (drawn dimmed, as one starting after the next day's first chapter is).
  nextNone?: boolean;
  // `currentId` is the chapter running now (the Planner's today), not one picked: this day's chapters after midnight start
  // tomorrow, so none of them is the one running (last night's is, drawn as the carry-over), and none is outlined.
  live?: boolean;
  // The word "Midnight" on the rule (default true). The Planner draws it once, in its hour gutter, instead.
  midnightWord?: boolean;
  // The minute until which the day before's night still runs in this day: the default beneath starts after it.
  nightUntil?: number;
  // Each block drawn is a button for the keyboard too: a tab stop, its name and start read out, Enter or Space opens it
  // (`onChapter`). The template slate sets it; the Planner does not, so its week keeps the tab order it has.
  keyboard?: boolean;
  // A day that just follows its template sits behind a translucent sheet: its chapters are faint and
  // not clickable until the sheet (or the day's label) is double-clicked / double-tapped (`onToggle`).
  // A single click on the sheet opens the day (`onOpen`). Days with their own chapters never get one.
  sheet?: { label: string; onToggle: () => void; onOpen: () => void } | null;
}) {
  const d = props.view;
  const chapters = d.chapters;
  const own = nightExtra(chapters, d.date, props.nextFirst ?? null); // the night this day draws below 24:00
  const total = 1440 + Math.max(own, props.extra ?? 0); // the column's length in minutes
  const limit = 1440 + own; // where this day's own content stops
  const pct = (m: number) => (Math.max(0, Math.min(total, m)) / total) * 100;
  const hostRef = useRef<HTMLDivElement>(null);
  // The edge being dragged sits exactly under the pointer, snapped to the quarter hour. After the drop the
  // block stays where it was released (`dropped`) until the refreshed day arrives, so it never
  // snaps back to the old time while the save is in flight.
  // `end`: the bottom edge of a block with a clock end is being dragged (its end, kept between `lo` and `hi`, from `orig`).
  const [drag, setDrag] = useState<{ id: string; minute: number; dropped?: boolean; end?: boolean } | null>(null);
  const endDrag = useRef({ lo: 0, hi: 1440, orig: 0 });
  const baseStarts = chapters.map(startMinute);
  const starts = baseStarts.map((m, i) => (drag && !drag.end && chapters[i].chapter_id === drag.id ? drag.minute : m));

  // The drop minute is read from the pointer-up event itself (React state can lag one move
  // behind), and listeners are bound once per drag.
  const dragId = drag && !drag.dropped ? drag.id : null;
  const draggingEnd = !!drag?.end;
  useEffect(() => {
    if (!dragId) return;
    const minuteAt = (clientY: number) => {
      const rect = hostRef.current?.getBoundingClientRect();
      if (!rect) return null;
      // A start that falls after midnight can be dragged anywhere in the night below 24:00; the others stay within the day.
      const tail = !!chapters.find((x) => x.chapter_id === dragId)?.tail;
      const m = snapMinute(((clientY - rect.top) / rect.height) * total, draggingEnd ? 1440 : tail ? limit - SNAP_MINUTES : undefined);
      return draggingEnd ? Math.max(endDrag.current.lo, Math.min(endDrag.current.hi, m)) : m;
    };
    const move = (e: PointerEvent) => {
      const m = minuteAt(e.clientY);
      if (m != null) setDrag((x) => (x && x.minute !== m ? { ...x, minute: m } : x));
    };
    const up = (e: PointerEvent) => {
      const c = chapters.find((x) => x.chapter_id === dragId);
      const orig = c ? (draggingEnd ? endDrag.current.orig : baseStarts[chapters.indexOf(c)]) : null;
      const m = minuteAt(e.clientY);
      if (c && orig !== null && m != null && m !== orig) {
        if (draggingEnd) props.onMoveEnd?.(c, m);
        else props.onMoveStart?.(c, m);
        setDrag({ id: dragId, minute: m, dropped: true, end: draggingEnd });
      } else setDrag(null);
    };
    const cancel = () => setDrag(null);
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up, { once: true });
    window.addEventListener("pointercancel", cancel, { once: true });
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", cancel);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dragId, draggingEnd]);
  // The refreshed day carries the new start: let go of the dropped position.
  useEffect(() => setDrag((x) => (x?.dropped ? null : x)), [d]);

  // A single click on the sheet opens the day only once no second click or tap has followed within the double-tap
  // window, so a double-click or double-tap shows the chapters and opens nothing. On touch the double tap is seen on
  // the second tap's pointer-up, before its click, and lifts the sheet; that click can then land on a chapter that was
  // under it, so chapter clicks just after the sheet is lifted are ignored too.
  const openTimer = useRef<number | null>(null);
  const toggledAt = useRef(0);
  const justToggled = () => performance.now() - toggledAt.current < 600;
  const cancelOpen = () => {
    if (openTimer.current !== null) window.clearTimeout(openTimer.current);
    openTimer.current = null;
  };
  useEffect(() => cancelOpen, []);
  const sheetClick = (e: React.MouseEvent) => {
    if (openTimer.current !== null || e.detail > 1) return cancelOpen(); // the second press of a double
    if (justToggled()) return;
    const open = props.sheet?.onOpen;
    openTimer.current = window.setTimeout(() => {
      openTimer.current = null;
      open?.();
    }, DOUBLE_TAP_MS);
  };
  const sheetToggle = () => {
    cancelOpen();
    toggledAt.current = performance.now();
    props.sheet?.onToggle();
  };

  const isToday = props.now ? props.now.slice(0, 10) === d.date : false;
  const nowMin = isToday && props.now ? minutesOfDay(props.now) : null;
  const sr = d.sunrise ? minutesOfDay(d.sunrise) : null;
  const ss = d.sunset ? minutesOfDay(d.sunset) : null;

  const ctxFromEvent = (e: React.MouseEvent<HTMLElement>, chapter: ResolvedChapter | null) => {
    if (!props.onContext) return;
    e.preventDefault();
    e.stopPropagation();
    const rect = (hostRef.current ?? e.currentTarget).getBoundingClientRect();
    // Anywhere the column is drawn, including below a Midnight rule shown only to keep the week aligned.
    const minute = snapMinute(((e.clientY - rect.top) / rect.height) * total, total - SNAP_MINUTES);
    props.onContext({ minute, chapter, x: e.clientX, y: e.clientY });
  };

  // The next chapter drawn after the one at `i` (chapters arrive in order of start), or -1.
  const nextOn = (i: number) => {
    for (let j = i + 1; j < chapters.length; j++) if (chapters[j].enabled) return j;
    return -1;
  };

  // The last chapter runs to the foot of the day; when the day has a night after midnight, to where the next day's first
  // chapter starts (the foot of the night when that is not known).
  const nextCap = props.nextFirst == null ? limit : Math.min(limit, 1440 + props.nextFirst);
  // Where each block stops: at its end when that comes before the next start (`reachOf`); a dragged end where it is.
  const reach = chapters.map((c, i) => {
    if (!c.enabled) return null;
    const j = nextOn(i);
    const next = j >= 0 ? starts[j] : nextCap;
    const r = reachOf(c, d.date, starts[i], next, props.endEarliest?.(c), limit);
    return drag?.end && drag.id === c.chapter_id ? { ...r, bottom: Math.min(next, drag.minute), end: drag.minute, endsFirst: drag.minute < next } : r;
  });
  const hasEnd = (c: ResolvedChapter) => !!c.end || !!c.end_pending;

  const tone = d.occupied === false ? "vacant" : d.detached ? "own" : "following";
  const todayCls = isToday ? "today" : "";
  const enabledStarts = chapters.map((c, i) => (c.enabled && c.start && !c.tail ? starts[i] : null)).filter((m): m is number => m !== null);
  const firstStart = enabledStarts.length ? Math.min(...enabledStarts) : 1440;

  // A chapter shorter than one readable line is drawn MIN_PX tall anyway, over the start of the
  // following block, which pads its text down past the overlap so neither covers the other. Edges
  // stay at their true times, so dragging and the hour grid are unaffected.
  const ppm = (props.hourH ?? 44) / 60; // px per minute
  const MIN_PX = 20;
  const layout: Record<number, { h: number; cover: number; over: boolean }> = {};
  let prevBottom = -Infinity; // px below 00:00 where the block drawn above this one ends
  const order = chapters.map((_, i) => i).filter((i) => chapters[i].enabled).sort((a, b) => starts[a] - starts[b]);
  order.forEach((i, k) => {
    const e0 = k + 1 < order.length ? starts[order[k + 1]] : nextCap;
    const e = hasEnd(chapters[i]) ? Math.min(e0, reach[i]!.bottom) : e0;
    const top = starts[i] * ppm + 1;
    const real = (e - starts[i]) * ppm - 3;
    const h = Math.max(MIN_PX, real);
    // Never pad the text clean out of the block: a covered block keeps at least one line of room.
    const cover = Math.min(Math.max(0, prevBottom - top), Math.max(0, h - MIN_PX));
    layout[i] = { h, cover, over: h > real };
    prevBottom = Math.max(prevBottom, top + h);
  });

  return (
    <div ref={hostRef} className={["daycol", tone, todayCls, dragId ? "dragging" : "", props.className ?? ""].join(" ")} onContextMenu={(e) => ctxFromEvent(e, null)}>
      {Array.from({ length: total / 15 }, (_, q) => (
        <div key={q} className={"hline" + (q % 4 ? " q" : "")} style={{ top: pct(q * 15) + "%" }} />
      ))}
      {total > 1440 ? (
        <div className="midnight" style={{ top: pct(1440) + "%" }}>
          {own > 0 && props.midnightWord !== false ? <span>Midnight</span> : null}
        </div>
      ) : null}
      {sr != null && ss != null ? (
        <>
          <div className="night" style={{ top: 0, height: pct(sr) + "%" }} />
          <div className="night" style={{ top: pct(ss) + "%", bottom: 0 }} />
        </>
      ) : null}
      {d.auto_mode === "on" ? <div className="auto" style={{ top: 0, bottom: 0 }} /> : null}
      {d.auto_mode === "windows"
        ? d.auto_windows.map((w, i) => {
            const [sh, sm] = w.start.split(":").map(Number);
            const [eh, em] = w.end.split(":").map(Number);
            const s = sh * 60 + sm;
            const e = eh * 60 + em;
            if (e > s) return <div key={i} className="auto" style={{ top: pct(s) + "%", height: pct(e - s) + "%" }} />;
            return (
              <span key={i}>
                <div className="auto" style={{ top: pct(s) + "%", bottom: 0 }} />
                <div className="auto" style={{ top: 0, height: pct(e) + "%" }} />
              </span>
            );
          })
        : null}
      {d.events.map((ev, i) => {
        if (ev.all_day) return <div key={i} className="event" style={{ top: "0.5%", bottom: "0.5%" }} title={ev.summary ?? ""} />;
        const s = minutesOfDay(ev.start);
        const e = ev.end && ev.end.slice(0, 10) === d.date ? minutesOfDay(ev.end) : 1440;
        return <div key={i} className="event" style={{ top: pct(s) + "%", height: Math.max(0.4, pct(e - s)) + "%" }} title={ev.summary ?? ""} />;
      })}
      {(() => {
        // The default beneath the day: a greyed band under the blocks, named once, in the first stretch no block covers.
        // It starts where a carry-over from the day before stops: that chapter, not the default, runs until then.
        const b = d.beneath;
        if (!b) return null;
        const co = d.carry_over;
        const coEnd = co ? (co.until ? minutesOfDay(co.until) : firstStart) : 0;
        const top = Math.max(0, coEnd, props.nightUntil ?? 0);
        const covered = chapters.flatMap((c, i): [number, number][] => (c.enabled && reach[i] ? [[starts[i], Math.max(reach[i]!.bottom, starts[i] + MIN_PX / ppm)]] : []));
        const gap = firstGap(covered, 22 / ppm, top, limit);
        const span = Math.max(1, limit - top);
        // While it runs, the stretch it runs in now is outlined, as a current block is.
        const now = props.currentId === "default:" + b.id && nowMin != null ? stretchAround(covered, nowMin, top, limit) : null;
        return (
          <div className="beneath" style={{ top: pct(top) + "%", height: pct(limit) - pct(top) + "%" }} title={`${b.name}: the default beneath the day, whenever no chapter runs`}>
            {now ? <div className="now" style={{ top: ((now.from - top) / span) * 100 + "%", height: ((now.to - now.from) / span) * 100 + "%" }} /> : null}
            {gap ? (
              <div className="lbl" style={{ top: `calc(${((gap.from - top) / span) * 100}% + 4px)` }}>
                <span className="name">{b.name}</span>
                <span className="tag">default</span>
              </div>
            ) : null}
          </div>
        );
      })()}
      {chapters.length === 0 && props.emptyText ? <div className="empty">{props.emptyText}</div> : null}
      {(() => {
        const co = d.carry_over;
        if (!co) return null;
        const end = co.until ? minutesOfDay(co.until) : firstStart;
        const from = co.since && co.since.slice(0, 10) === d.date ? minutesOfDay(co.since) : 0; // began after 00:00
        if (end <= from) return null;
        return (
          <div className={"block ghost " + (co.chapter_id === props.carriedId ? "current" : "")} style={{ top: pct(from) + "%", height: `calc(${pct(end - from)}% - 3px)`, ...chapterVars(co.color) }} title={co.chapter_id ? `${co.name} — carried over from the previous day` : co.name}>
            <div className="n">↑ {co.name}</div>
          </div>
        );
      })()}
      {chapters.map((c, i) => {
        if (!c.enabled) return null;
        const s = starts[i];
        const nextIdx = nextOn(i);
        const r = reach[i]!;
        const e = r.bottom; // the next start, or the end when that comes first
        const next = nextIdx >= 0 ? chapters[nextIdx] : null;
        const v = props.variantOf?.(c);
        // Dim: over for today, or (after midnight) never running: it starts when the next day's first chapter has already
        // started, or it has no end and the next day has no chapter of its own to carry it into.
        const never = !!c.tail && ((props.nextFirst != null && s >= 1440 + props.nextFirst) || (!!props.nextNone && !hasEnd(c)));
        const past = (nowMin != null && (r.tail?.to ?? e) < nowMin) || never;
        const held = !!c.held_by;
        const lay = layout[i];
        const room = lay.h - lay.cover; // px left for text once the block above is cleared
        const size = room >= 48 ? "tall" : room >= 26 ? "mid" : "tiny";
        const current = c.chapter_id === props.currentId && !(props.live && c.tail);
        const cls = ["block", size, lay.over ? "over" : "", current ? "current" : "", c.pending_condition ? "cond" : "", held ? "held" : "", past ? "dim" : ""].join(" ");
        // A start by light: the sun time is where the block is drawn; the stretch before it is when it may begin sooner.
        const lf = lightFrom(c, d.date, s, nowMin, limit);
        // (A start by light's times are cut to the minute, as the Now track writes them; every other start's as before.)
        const sAt = lf !== null ? hhmmAt(Math.floor(s)) : hhmmAt(s);
        const lightText = lf !== null ? ` or sooner (may start from ${hhmmAt(Math.floor(lf))} by light)` : c.by === "light" ? ` (started by light; the sun time was ${fmtTime(c.nominal)})` : "";
        const startText = held ? `waiting — held by ${c.held_by}` : c.start ? sAt + lightText : c.start_entity ? `waiting for ${c.start_entity} (hard start ${hhmmAt(s)})` : "waiting (" + hhmmAt(s) + ")";
        const holdText = c.hold ? `\nHolds while ${c.hold.label ?? c.hold.entity_id} is ${c.hold.while_state}${c.hold.latest ? ` (until ${c.hold.latest})` : ""}` : "";
        const endText = r.end !== null ? `\nEnds ${r.end < 1440 ? hhmm(r.end) : c.tail ? fmtTime(c.end) + " +1" : fmtTime(c.end) + " the next day"}` : c.end_pending ? "\n" + waitingEndTitle(c) : "";
        const hasMusic = (c.music ?? []).length > 0;
        // A clock end that comes before the next start (and on this day) is dragged by the bottom edge.
        const endGrip = !!props.onMoveEnd && ((drag?.end && drag.id === c.chapter_id) || (c.end_kind === "clock" && !c.end_pending && r.end !== null && r.endsFirst && r.end < 1440));
        const startText0 = drag?.id === c.chapter_id && !drag.end ? hhmmAt(drag.minute) : c.pending_condition ? "~" + hhmmAt(s) : orSooner(sAt, lf !== null);
        const timeText = r.end !== null && r.endsFirst && (r.end < 1440 || c.tail) ? `${startText0}–${hhmm(r.end)}` : startText0;
        // A chapter that waits for its condition may start anywhere from its earliest time to its latest: a hatched band
        // across that stretch, inside the top of the block (to the foot of the day when the latest is the next morning).
        const spanEnd = c.pending_condition && c.latest ? minuteOn(c.latest, d.date, limit) : null;
        return (
          <Fragment key={c.chapter_id + i}>
          {lf !== null ? <div className="lightspan" style={{ top: `calc(${pct(lf)}% + 1px)`, height: (s - lf) * ppm, ...chapterVars(c.color) }} /> : null}
            <div
              className={cls}
              style={{ top: `calc(${pct(s)}% + 1px)`, height: lay.h, paddingTop: lay.cover ? `calc(var(--pad-y) + ${lay.cover}px)` : undefined, ...chapterVars(c.color) }}
              title={`${c.name} — ${startText}${endText}${holdText}${c.note ? "\n" + c.note : ""}`}
              onClick={() => !justToggled() && props.onChapter?.(c)}
              onContextMenu={(ev) => ctxFromEvent(ev, c)}
              {...(props.keyboard
                ? {
                    role: "button",
                    tabIndex: 0,
                    "aria-label": `${c.name}, ${timeText}`,
                    onKeyDown: (ev: React.KeyboardEvent) => {
                      if (ev.target !== ev.currentTarget || (ev.key !== "Enter" && ev.key !== " ")) return;
                      ev.preventDefault(); // Space would scroll the page
                      props.onChapter?.(c);
                    },
                  }
                : {})}
            >
              {spanEnd !== null && spanEnd > s ? <div className="span" style={{ height: (spanEnd - s) * ppm }} title={`Starts between ${hhmmAt(s)} and ${fmtTime(c.latest)}${c.tail ? " +1" : ""}, when its condition comes`} /> : null}
              {props.onMoveStart && c.kind === "clock" ? (
                <div
                  className={"grip" + (dragId === c.chapter_id && !drag?.end ? " active" : "")}
                  title="Drag to change the start time"
                  onPointerDown={(ev) => {
                    ev.preventDefault();
                    ev.stopPropagation();
                    setDrag({ id: c.chapter_id, minute: s });
                  }}
                  onClick={(ev) => ev.stopPropagation()}
                >
                  <span className="pill" />
                </div>
              ) : null}
              <div className="n">
                <span className="name">{c.name}</span>
                {held ? <span className="mk" title={`held by ${c.held_by}`}>⏸</span> : null}
                {hasMusic ? <span className="mk" title="Music on this chapter">♫</span> : null}
                {size !== "tall" ? <span className="t inline">{timeText}</span> : null}
              </div>
              {size === "tall" ? (
                <div className="t">
                  {timeText}
                  {v ? <span className="v"> · {v}</span> : null}
                </div>
              ) : null}
              {endGrip ? (
                <div
                  className={"grip bottom" + (dragId === c.chapter_id && drag?.end ? " active" : "")}
                  title={`Drag to change when ${c.name} ends`}
                  onPointerDown={(ev) => {
                    ev.preventDefault();
                    ev.stopPropagation();
                    const hi = nextIdx >= 0 ? starts[nextIdx] : 1440;
                    endDrag.current = { lo: Math.min(hi, s + SNAP_MINUTES), hi, orig: r.end ?? e };
                    setDrag({ id: c.chapter_id, minute: r.end ?? e, end: true });
                  }}
                  onClick={(ev) => ev.stopPropagation()}
                >
                  <span className="pill" />
                </div>
              ) : props.onMoveStart && next && next.kind === "clock" && !r.endsFirst ? (
                <div
                  className={"grip bottom" + (dragId === next.chapter_id && !drag?.end ? " active" : "")}
                  title={`Drag to change when ${next.name} starts`}
                  onPointerDown={(ev) => {
                    ev.preventDefault();
                    ev.stopPropagation();
                    setDrag({ id: next.chapter_id, minute: starts[nextIdx] });
                  }}
                  onClick={(ev) => ev.stopPropagation()}
                >
                  <span className="pill" />
                </div>
              ) : null}
            </div>
          </Fragment>
        );
      })}
      {chapters.map((c, i) => {
        // A hold can keep a chapter going past the start of the next one: a hatched tail in its colour, from where the
        // next chapter starts to the hold's hard end (the foot of the day when that is the next morning, or when there is
        // none). It lies over the following blocks, faint, and lets every press through to them.
        // An end ends the hold too: the tail stops by the end (a waiting end's latest), and is not drawn when that comes first.
        if (!c.enabled || !c.hold) return null;
        const j = nextOn(i);
        if (j < 0) return null;
        const from = starts[j];
        const end = Math.min(holdEnd(c.hold.latest, starts[i], limit), reach[i]!.stop);
        if (end <= from) return null;
        const h = (end - from) * ppm - 3;
        return (
          <div key={"hold:" + c.chapter_id + i} className="holdtail" style={{ top: `calc(${pct(from)}% + 1px)`, height: Math.max(0, h), ...chapterVars(c.color) }}>
            {h >= 18 ? <span className="lbl">{c.hold.latest ? `can hold until ${c.hold.latest}` : "can hold"}</span> : null}
          </div>
        );
      })}
      {chapters.map((c, i) => {
        // A waiting end: the stretch from its earliest to its latest (or the next start) in which the chapter may still
        // be going, drawn as a hold's tail is, over the default beneath; presses go through.
        const t = c.enabled ? reach[i]?.tail : null;
        if (!t) return null;
        const h = (t.to - t.from) * ppm - 3;
        const by = c.end_latest && t.to === reach[i]!.stop ? fmtTime(c.end_latest) : null;
        return (
          <div key={"end:" + c.chapter_id + i} className="holdtail" style={{ top: `calc(${pct(t.from)}% + 1px)`, height: Math.max(0, h), ...chapterVars(c.color) }}>
            {h >= 18 ? <span className="lbl">{waitingEndText(c, by)}</span> : null}
          </div>
        );
      })}
      {nowMin != null && props.playhead !== false ? <div className="playhead" style={{ top: pct(nowMin) + "%" }} /> : null}
      {props.sheet ? (
        <div className="sheet" title={`Follows ${props.sheet.label}: click to change · double-click to show`} onClick={sheetClick} {...doubleTapHandlers("sheet:" + d.date, sheetToggle)}>
          <span className="hint">
            {props.sheet.label}
            <small>click to change · double-click to show</small>
          </span>
        </div>
      ) : null}
    </div>
  );
}

/** Where a hold ends, in minutes of the day: its hard end ("HH:MM", on the chapter's own date), or the foot of the column
 * (`foot`) when that is the next morning (not after the chapter's start, as the engine reads it) or when the hold has none. */
function holdEnd(latest: string | null | undefined, start: number, foot: number): number {
  const m = latest ? /^(\d{1,2}):(\d{2})/.exec(latest) : null;
  if (!m) return foot;
  const at = Number(m[1]) * 60 + Number(m[2]) + (start >= 1440 ? 1440 : 0);
  return at <= start ? foot : Math.min(at, foot);
}
