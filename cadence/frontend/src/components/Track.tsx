import { Fragment, useEffect, useRef, useState } from "react";
import { capital, fmtTime, hhmm, minutesOfDay, snapMinute, todayISO } from "../api";
import type { Beneath, CalendarEvent, CarryOver, EngineStatus, MusicAction, ResolvedChapter, TimeWindow } from "../types";
import { chapterVars } from "./ui";

export interface TrackContext {
  minute: number; // time under the pointer
  chapter: ResolvedChapter | null;
  x: number;
  y: number;
}

/** Today's row of the chapter running now; undefined when that is not one of today's. Its start is matched too: yesterday's
 * chapter, carried past midnight, has the id of one of today's when both days run the same template. */
export function todaysRow(st: EngineStatus): ResolvedChapter | undefined {
  return st.timeline.find((x) => x.chapter_id === st.chapter?.id && x.start === st.chapter?.start);
}

/** Whether the chapter running now is yesterday's, carried past midnight: the block drawn as carried over is the one that runs,
 * and none of today's is. */
export function runsFromYesterday(st: EngineStatus): boolean {
  return !!st.chapter && st.carry_over?.chapter_id === st.chapter.id && !todaysRow(st);
}

/** The id of the chapter running now, for the block to outline: today's (or its default) as `currentId`, yesterday's as
 * `carriedId`, never both. Neither with no status, or when nothing runs. */
export function runningIds(st: EngineStatus | null | undefined): { currentId: string | null; carriedId: string | null } {
  const id = st?.chapter?.id ?? null;
  return st && runsFromYesterday(st) ? { currentId: null, carriedId: id } : { currentId: id, carriedId: null };
}

/** `iso` as minutes from the start of the day `date`: the next calendar day counts on from 1440, but never past `total`
 * (a day with nothing after midnight has a `total` of 1440, so anything later is its foot); an earlier day is 0. */
export function minuteOn(iso: string, date: string, total = 1440): number {
  const d = iso.slice(0, 10);
  if (d === date) return minutesOfDay(iso);
  if (d < date) return 0;
  const apart = Math.round((Date.parse(d + "T00:00:00Z") - Date.parse(date + "T00:00:00Z")) / 86400000);
  return apart === 1 ? Math.min(total, 1440 + minutesOfDay(iso)) : total;
}

/**
 * When a start by light may begin, in minutes on the day `date` (as `minuteOn`), while it still may: the row carries
 * `light_from`, it has not started by light (`by`), and the sun time (`s`, where its block is drawn) has not come yet
 * (`nowMin`: the minute of the day now, null for a day that is not today), and `date` is not a day already past (its
 * start has come, by light or at the sun time) unless the row's own start has not come yet (a row after midnight in last
 * night's column). Else null, and `light_from` is not drawn.
 */
export function lightFrom(c: ResolvedChapter, date: string, s: number, nowMin: number | null, total = 1440): number | null {
  if (!c.light_from || c.by === "light") return null;
  // A day already past has had its starts, but for a row of its night whose start has not come yet (after midnight): that
  // one may still start by light until its sun time comes. Read against the clock, not the date, as the browser's zone
  // may not be the site's.
  const own = c.start ?? c.nominal;
  if (date < todayISO() && Date.parse(own) <= Date.now()) return null;
  if (nowMin !== null && nowMin >= s) return null;
  const from = minuteOn(c.light_from, date, total);
  return from < s ? from : null;
}

/** A start's time as the pages read it: the sun time and "or sooner" while it may still start by light. */
export const orSooner = (time: string, sooner: boolean): string => (sooner ? `${time} or sooner` : time);

/**
 * Where a chapter's block stops on the day `date`, in minutes from 00:00 (`total` for anything later: 1440, or more on a
 * day with a night after midnight), when it starts at `s` and the next chapter drawn starts at `next` (`total` when none
 * does). The times come from the server's row; nothing here works out a sun time or which day an end falls on.
 * - No end: the block runs to the next start, as always.
 * - A fixed end, or a waiting end that has come (`end`): the block stops at whichever comes first.
 * - A waiting end not come yet (`end_pending`): with `earliest` given (what the caller knows of the chapter's own earliest:
 *   "HH:MM", or null for none, so from its start; undefined: not known here) the block runs to the end's earliest, which
 *   the row carries as `end_earliest` (the server has already put one at or before the start on the next morning), and
 *   `tail` is the stretch it may still be going, to its latest or the next start. Where the row has no `end_earliest` (the
 *   end has no hard latest) the chapter's own earliest is used as a time on the chapter's own date. With `earliest`
 *   undefined there is no tail: the block runs to its latest or the next start and `waits` says it may stop sooner.
 * `endsFirst`: the block stops before the next start (the end comes first), so its bottom is not the next start's.
 */
export interface Reach {
  bottom: number;
  tail: { from: number; to: number } | null;
  end: number | null; // a fixed end (or one that has come), when there is one
  endsFirst: boolean;
  waits: boolean;
  stop: number; // by when the end has come at the latest, so no hold keeps the chapter past it (`total`: not this day)
}
export function reachOf(c: ResolvedChapter, date: string, s: number, next: number, earliest?: string | null, total = 1440): Reach {
  const on = (iso: string) => minuteOn(iso, date, total);
  if (c.end) {
    const end = on(c.end);
    return { bottom: Math.min(next, end), tail: null, end, endsFirst: end < next, waits: false, stop: end };
  }
  if (!c.end_pending) return { bottom: next, tail: null, end: null, endsFirst: false, waits: false, stop: total };
  const stop = c.end_latest ? on(c.end_latest) : total;
  const latest = Math.min(next, stop);
  if (earliest === undefined) return { bottom: latest, tail: null, end: null, endsFirst: latest < next, waits: true, stop };
  const m = earliest ? /^(\d{1,2}):(\d{2})/.exec(earliest) : null;
  // With the row's `end_earliest` that is the answer. Without it (the end has no hard latest) the chapter's own earliest is read
  // as it always was: a time at or before the start's nominal time is the next morning, so past this day.
  const at = (m ? Number(m[1]) * 60 + Number(m[2]) : 0) + (s >= 1440 ? 1440 : 0);
  const from = c.end_earliest ? Math.max(on(c.end_earliest), s) : !m ? s : at <= on(c.nominal) ? total : Math.max(at, s);
  if (from >= next) return { bottom: next, tail: null, end: null, endsFirst: false, waits: true, stop };
  return { bottom: from, tail: latest > from ? { from, to: latest } : null, end: null, endsFirst: true, waits: true, stop };
}

/** The first stretch from `from` to `to` (24:00 unless a night after midnight goes on below it) that none of `covered`
 * (minutes, [start, end]) covers and is at least `min` minutes long, or null: where the default beneath the day is named, once. */
export function firstGap(covered: [number, number][], min: number, from = 0, to = 1440): { from: number; to: number } | null {
  let at = from;
  for (const [a, b] of [...covered].sort((x, y) => x[0] - y[0])) {
    if (a - at >= min) return { from: at, to: a };
    at = Math.max(at, b);
  }
  return to - at >= min ? { from: at, to } : null;
}

/** The stretch around `at` that none of `covered` covers, from `from` at the earliest and to `to` at the latest: where
 * the default runs now. */
export function stretchAround(covered: [number, number][], at: number, from = 0, to = 1440): { from: number; to: number } {
  let a = from;
  let b = to;
  for (const [s, e] of covered) {
    if (e <= at) a = Math.max(a, e);
    if (s > at) b = Math.min(b, s);
  }
  return { from: a, to: Math.max(a, b) };
}

/** A waiting end in words, for a label: "ends when quiet, by 23:00". */
export function waitingEndText(c: ResolvedChapter, by: string | null): string {
  const when = c.end_kind === "quiet" ? "when the building is quiet" : c.end_kind === "motion" ? "when quiet" : c.end_kind === "asleep" ? "when the building is asleep" : "when its sensor says";
  return `ends ${when}${by ? `, by ${by}` : ""}`;
}

/** The same as a line of a block's title, where there is room for both times of an end "when the building is quiet": "Ends when
 * the building is quiet, between 21:00 and 04:00". */
export function waitingEndTitle(c: ResolvedChapter): string {
  const by = c.end_latest ? fmtTime(c.end_latest) : null;
  if (c.end_kind === "quiet" && c.end_earliest && by) return `Ends when the building is quiet, between ${fmtTime(c.end_earliest)} and ${by}`;
  return capital(waitingEndText(c, by));
}

interface MusicPoint {
  m: number;
  level: number; // 0..1
}

/** Walk the day's chapters and derive a single "what the music is doing" envelope. */
function musicEnvelope(chapters: ResolvedChapter[], starts: number[]): { segments: { s: number; e: number; playing: boolean; label?: string; image?: string | null }[]; points: MusicPoint[]; cues: number[] } {
  let playing = false;
  let level = 0;
  let label: string | undefined;
  let image: string | null | undefined;
  const points: MusicPoint[] = [{ m: 0, level: 0 }];
  const segments: { s: number; e: number; playing: boolean; label?: string; image?: string | null }[] = [];
  const cues: number[] = [];
  const active = chapters.map((c, i) => ({ c, s: starts[i] })).filter((x) => x.c.enabled);
  active.forEach((x, i) => {
    const e = i + 1 < active.length ? active[i + 1].s : 1440;
    const music: MusicAction[] = x.c.music ?? [];
    if (music.length) cues.push(x.s);
    let fadeMin = 0;
    const targets: number[] = [];
    let muted = false;
    for (const m of music) {
      if (m.kind === "spotify_context" || m.kind === "play_playlist" || m.kind === "play") {
        playing = true;
        label = m.label ?? label;
        image = m.image ?? image;
      } else if (m.kind === "pause" || m.kind === "stop") playing = false;
      else if (m.kind === "volume_fade" || m.kind === "volume_set") {
        targets.push(m.volume ?? 0);
        if (m.kind === "volume_fade") fadeMin = Math.max(fadeMin, m.minutes ?? 0);
        if (m.from_zero) points.push({ m: x.s, level: 0 });
      } else if (m.kind === "mute") muted = true;
      else if (m.kind === "unmute") muted = false;
    }
    if (targets.length) {
      const target = targets.reduce((a, b) => a + b, 0) / targets.length;
      points.push({ m: x.s, level });
      level = target;
      points.push({ m: Math.min(e, x.s + fadeMin), level });
    } else if (muted) {
      points.push({ m: x.s, level });
      level = 0;
      points.push({ m: x.s, level: 0 });
    }
    segments.push({ s: x.s, e, playing, label, image });
  });
  points.push({ m: 1440, level });
  return { segments, points, cues };
}

/** A 24-hour horizontal track of resolved chapters with a subtle music strip along the bottom. */
export function Track(props: {
  chapters: ResolvedChapter[];
  date: string;
  now?: string | null;
  sunrise?: string | null;
  sunset?: string | null;
  autoWindows?: TimeWindow[];
  autoMode?: string;
  events?: CalendarEvent[];
  currentId?: string | null; // the chapter of this day that runs now (or its default), outlined
  carriedId?: string | null; // the chapter that runs now when it is yesterday's (`runsFromYesterday`): the carried block is outlined, and `currentId` is left out
  variantOf?: (c: ResolvedChapter) => string | null | undefined;
  onChapter?: (c: ResolvedChapter) => void;
  onContext?: (ctx: TrackContext) => void;
  onMoveStart?: (c: ResolvedChapter, minute: number) => void; // drag the left edge
  carryOver?: CarryOver | null;
  beneath?: Beneath | null; // the default beneath the day: a greyed band under the blocks, named once
  hours?: boolean;
  hourLabels?: boolean;
  music?: boolean;
  zoomable?: boolean; // wheel / pinch zoom (default on)
  className?: string;
}) {
  const pct = (m: number) => (Math.max(0, Math.min(1440, m)) / 1440) * 100;
  const hostRef = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<{ id: string; minute: number } | null>(null);
  const baseStarts = props.chapters.map((c) => (c.start ? minutesOfDay(c.start) : minutesOfDay(c.nominal)));
  const starts = baseStarts.map((m, i) => (drag && props.chapters[i].chapter_id === drag.id ? drag.minute : m));

  // Drag the left edge of a block to move its start: the edge sits exactly under the pointer,
  // snapped to the quarter hour. The drop minute comes from the pointer-up event itself.
  const dragId = drag?.id ?? null;
  useEffect(() => {
    if (!dragId) return;
    const minuteAt = (clientX: number) => {
      const rect = hostRef.current?.getBoundingClientRect();
      if (!rect) return null;
      return snapMinute(((clientX - rect.left) / rect.width) * 1440);
    };
    const move = (e: PointerEvent) => {
      const m = minuteAt(e.clientX);
      if (m != null) setDrag((d) => (d && d.minute !== m ? { ...d, minute: m } : d));
    };
    const up = (e: PointerEvent) => {
      const c = props.chapters.find((x) => x.chapter_id === dragId);
      const orig = c ? baseStarts[props.chapters.indexOf(c)] : null;
      const m = minuteAt(e.clientX);
      if (c && orig !== null && m != null && m !== orig) props.onMoveStart?.(c, m);
      setDrag(null);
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
  }, [dragId]);

  // ----- zoom: wheel / trackpad scroll zooms around the cursor, pinch (ctrl+wheel or two fingers) too.
  const viewRef = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const zoomRef = useRef(1);
  const canZoom = props.zoomable !== false;
  const applyZoom = (next: number, anchorClientX: number) => {
    const view = viewRef.current;
    if (!view) return;
    const z = Math.max(1, Math.min(12, next));
    const old = zoomRef.current;
    if (z === old) return;
    const rect = view.getBoundingClientRect();
    const xInView = anchorClientX - rect.left;
    const contentX = view.scrollLeft + xInView; // px into the zoomed track under the cursor
    zoomRef.current = z;
    setZoom(z);
    // keep the minute under the cursor where it is
    requestAnimationFrame(() => {
      view.scrollLeft = (contentX * z) / old - xInView;
    });
  };
  useEffect(() => {
    const view = viewRef.current;
    if (!view || !canZoom) return;
    const wheel = (e: WheelEvent) => {
      // Horizontal two-finger scrolling pans the zoomed strip natively; vertical wheel / pinch zooms.
      if (!e.ctrlKey && Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
      e.preventDefault();
      const step = e.ctrlKey ? 0.01 : e.deltaMode === 1 ? 0.08 : 0.0025; // pinch, line wheel, pixel wheel
      applyZoom(zoomRef.current * Math.exp(-e.deltaY * step), e.clientX);
    };
    view.addEventListener("wheel", wheel, { passive: false });
    return () => view.removeEventListener("wheel", wheel);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canZoom]);
  // two-finger pinch on touch screens
  const touches = useRef<Map<number, number>>(new Map());
  const pinch = useRef<{ dist: number; zoom: number } | null>(null);
  const onPointerDownView = (e: React.PointerEvent) => {
    if (e.pointerType !== "touch" || !canZoom) return;
    touches.current.set(e.pointerId, e.clientX);
    if (touches.current.size === 2) {
      const [a, b] = [...touches.current.values()];
      pinch.current = { dist: Math.max(1, Math.abs(a - b)), zoom: zoomRef.current };
    }
  };
  const onPointerMoveView = (e: React.PointerEvent) => {
    if (e.pointerType !== "touch" || !touches.current.has(e.pointerId)) return;
    touches.current.set(e.pointerId, e.clientX);
    if (pinch.current && touches.current.size === 2) {
      const [a, b] = [...touches.current.values()];
      applyZoom(pinch.current.zoom * (Math.abs(a - b) / pinch.current.dist), (a + b) / 2);
    }
  };
  const onPointerEndView = (e: React.PointerEvent) => {
    touches.current.delete(e.pointerId);
    if (touches.current.size < 2) pinch.current = null;
  };
  const labelEvery = zoom >= 2.2 ? 1 : zoom >= 1.5 ? 2 : 3;

  const isToday = props.now ? props.now.slice(0, 10) === props.date : false;
  const nowMin = isToday && props.now ? minutesOfDay(props.now) : null;
  const sr = props.sunrise ? minutesOfDay(props.sunrise) : null;
  const ss = props.sunset ? minutesOfDay(props.sunset) : null;
  const showMusic = props.music !== false;
  const env = showMusic ? musicEnvelope(props.chapters, starts) : null;

  // Where each block stops: the next start, or its end when that comes first (`reachOf`). A waiting end's earliest is
  // not known here, so a block runs to the end's latest and is marked as one that may stop sooner.
  const reaches = props.chapters.map((c, i) => {
    if (!c.enabled) return null;
    let next = 1440;
    for (let j = i + 1; j < props.chapters.length; j++) {
      if (props.chapters[j].enabled) {
        next = starts[j];
        break;
      }
    }
    return reachOf(c, props.date, starts[i], next);
  });
  const ends = reaches.map((r) => r?.bottom ?? 1440);
  const carryEnd = (() => {
    const co = props.carryOver;
    if (!co) return null;
    const startedMins = props.chapters.map((c, i) => (c.enabled && c.start ? starts[i] : null)).filter((m): m is number => m !== null);
    const firstStart = startedMins.length ? Math.min(...startedMins) : 1440;
    return co.until ? minutesOfDay(co.until) : firstStart;
  })();

  const ctxFromEvent = (e: React.MouseEvent<HTMLElement>, chapter: ResolvedChapter | null) => {
    if (!props.onContext) return;
    e.preventDefault();
    e.stopPropagation();
    const host = e.currentTarget.closest(".track") as HTMLElement | null;
    const rect = (host ?? e.currentTarget).getBoundingClientRect();
    const minute = snapMinute(((e.clientX - rect.left) / rect.width) * 1440);
    props.onContext({ minute: Math.max(0, Math.min(1439, minute)), chapter, x: e.clientX, y: e.clientY });
  };

  return (
    <div
      ref={viewRef}
      className={"track-view" + (zoom > 1 ? " zoomed" : "")}
      title={canZoom && zoom === 1 ? "Scroll to zoom the day; double-click to reset" : undefined}
      onDoubleClick={(e) => {
        if ((e.target as HTMLElement).closest(".block")) return;
        applyZoom(1, e.clientX);
      }}
      onPointerDown={onPointerDownView}
      onPointerMove={onPointerMoveView}
      onPointerUp={onPointerEndView}
      onPointerCancel={onPointerEndView}
    >
    <div ref={hostRef} className={"track " + (props.className ?? "") + (showMusic ? " has-music" : "") + (drag ? " dragging" : "")} style={{ width: zoom * 100 + "%" }} onContextMenu={(e) => ctxFromEvent(e, null)}>
      {sr != null && ss != null ? (
        <>
          <div className="night" style={{ left: 0, width: pct(sr) + "%" }} />
          <div className="night" style={{ left: pct(ss) + "%", right: 0 }} />
        </>
      ) : null}
      {props.hours !== false
        ? Array.from({ length: 24 }, (_, h) => (
            <div key={h} className="hour" style={{ left: pct(h * 60) + "%" }}>
              {props.hourLabels !== false && h % labelEvery === 0 ? <span>{String(h).padStart(2, "0")}{labelEvery === 1 ? ":00" : ""}</span> : null}
            </div>
          ))
        : null}
      {props.autoMode === "on" ? <div className="auto" style={{ left: 0, right: 0 }} /> : null}
      {props.autoMode === "windows"
        ? (props.autoWindows ?? []).map((w, i) => {
            const [sh, sm] = w.start.split(":").map(Number);
            const [eh, em] = w.end.split(":").map(Number);
            const s = sh * 60 + sm;
            const e = eh * 60 + em;
            if (e > s) return <div key={i} className="auto" style={{ left: pct(s) + "%", width: pct(e - s) + "%" }} />;
            return (
              <span key={i}>
                <div className="auto" style={{ left: pct(s) + "%", right: 0 }} />
                <div className="auto" style={{ left: 0, width: pct(e) + "%" }} />
              </span>
            );
          })
        : null}
      {(props.events ?? []).map((ev, i) => {
        if (ev.all_day) return <div key={i} className="event" style={{ left: "0.5%", right: "0.5%" }} title={ev.summary ?? ""} />;
        const s = minutesOfDay(ev.start);
        const e = ev.end && ev.end.slice(0, 10) === props.date ? minutesOfDay(ev.end) : 1440;
        return <div key={i} className="event" style={{ left: pct(s) + "%", width: Math.max(0.4, pct(e - s)) + "%" }} title={ev.summary ?? ""} />;
      })}
      {(() => {
        // The default beneath the day: a greyed band under the blocks from where a carry-over stops, named once in the
        // first stretch long enough that no block covers. While it runs (the chapter's id is "default:<id>") it is outlined.
        const b = props.beneath;
        if (!b) return null;
        const from = Math.max(0, carryEnd ?? 0);
        const covered = props.chapters.flatMap((c, i): [number, number][] => (c.enabled ? [[starts[i], ends[i]]] : []));
        const gap = firstGap(covered, 45, from);
        const span = Math.max(1, 1440 - from);
        const now = props.currentId === "default:" + b.id && nowMin != null ? stretchAround(covered, nowMin, from) : null;
        return (
          <div className="beneath" style={{ left: pct(from) + "%", right: 0 }} title={`${b.name}: the default beneath the day, whenever no chapter runs`}>
            {now ? <div className="now" style={{ left: ((now.from - from) / span) * 100 + "%", width: ((now.to - now.from) / span) * 100 + "%" }} /> : null}
            {gap ? (
              <span className="lbl" style={{ left: ((gap.from - from) / span) * 100 + "%", width: ((gap.to - gap.from) / span) * 100 + "%" }}>
                {b.name} <span className="tag">default</span>
              </span>
            ) : null}
          </div>
        );
      })()}
      {(() => {
        // Yesterday's last chapter runs on until this day's first chapter starts: from 00:00, or from `since` when it began
        // after midnight (a chapter of last night that starts after midnight, or the default that took over then).
        const co = props.carryOver;
        if (!co || carryEnd === null) return null;
        const end = carryEnd;
        const from = co.since && co.since.slice(0, 10) === props.date ? minutesOfDay(co.since) : 0;
        if (end <= from) return null;
        return (
          <div className={"block ghost " + (co.chapter_id === props.carriedId ? "current" : "")} style={{ left: pct(from) + "%", width: pct(end - from) + "%", ...chapterVars(co.color) }} title={`${co.name} — carried over from the previous day`}>
            ← {co.name}
          </div>
        );
      })()}
      {props.chapters.map((c, i) => {
        if (!c.enabled) return null;
        const s = starts[i];
        const e = ends[i]; // the next start, or the end when that comes first
        const waits = reaches[i]?.waits && reaches[i]?.endsFirst;
        const v = props.variantOf?.(c);
        const past = nowMin != null && e < nowMin;
        const held = !!c.held_by;
        const cls = ["block", c.chapter_id === props.currentId ? "current" : "", c.pending_condition ? "cond" : "", held ? "held" : "", past ? "dim" : "", c.source === "day" ? "dayonly" : "", c.hold ? "holder" : ""].join(" ");
        const fadeW = c.fade_minutes > 0 ? Math.min(100, (c.fade_minutes / Math.max(1, e - s)) * 100) : 0;
        const lf = lightFrom(c, props.date, s, nowMin);
        // (A start by light's times are cut to the minute, as the Next row and Activity write them; every other start's as before.)
        const lightText = lf !== null ? ` or sooner (may start from ${hhmm(Math.floor(lf))} by light)` : c.by === "light" ? ` (started by light; the sun time was ${fmtTime(c.nominal)})` : "";
        const startText = held ? `waiting — held by ${c.held_by}` : c.start ? (lf !== null ? fmtTime(c.start) : hhmm(s)) + lightText : c.start_entity ? `waiting for ${c.start_entity} (hard start ${hhmm(s)})` : "waiting (" + hhmm(s) + ")";
        const holdText = c.hold ? `\nHolds while ${c.hold.label ?? c.hold.entity_id} is ${c.hold.while_state}${c.hold.latest ? ` (until ${c.hold.latest})` : ""}` : "";
        const endText = c.end ? `\nEnds ${fmtTime(c.end)}` : c.end_pending ? "\n" + waitingEndTitle(c) : "";
        return (
          <Fragment key={c.chapter_id + i}>
          {lf !== null ? <div className="lightspan" style={{ left: pct(lf) + "%", width: pct(s - lf) + "%", ...chapterVars(c.color) }} /> : null}
            <div
              className={cls}
              style={{ left: pct(s) + "%", width: Math.max(0.6, pct(e - s)) + "%", ...chapterVars(c.color) }}
              title={`${c.name} — ${startText}${endText}${holdText}${c.source === "day" ? "\n(this day only)" : ""}${c.note ? "\n" + c.note : ""}`}
              onClick={() => props.onChapter?.(c)}
              onContextMenu={(e) => ctxFromEvent(e, c)}
            >
              {props.onMoveStart && c.kind === "clock" ? (
                <div
                  className="grip"
                  title="Drag to change the start time"
                  onPointerDown={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    setDrag({ id: c.chapter_id, minute: s });
                  }}
                  onClick={(e) => e.stopPropagation()}
                />
              ) : null}
              {fadeW > 0 ? <div className="fade" style={{ width: fadeW + "%" }} /> : null}
              {c.hold ? <div className="holdmark" /> : null}
              {waits ? <div className="endmark" /> : null}
              {c.source === "day" ? <span className="mr-1 opacity-70">◆</span> : null}
              {held ? <span className="mr-1 opacity-70">⏸</span> : null}
              {c.name}
              {drag?.id === c.chapter_id ? <span className="v">{hhmm(drag.minute)}</span> : v ? <span className="v">{v}</span> : null}
            </div>
          </Fragment>
        );
      })}
      {env ? (
        <div className="music" aria-hidden="true">
          {env.segments
            .filter((sg) => sg.playing)
            .map((sg, i) => (
              <div key={i} className="seg" style={{ left: pct(sg.s) + "%", width: Math.max(0.3, pct(sg.e - sg.s)) + "%" }} title={sg.label ? `♫ ${sg.label}` : "♫ playing"} />
            ))}
          <svg className="env" viewBox="0 0 1440 100" preserveAspectRatio="none">
            {(() => {
              // Normalise to the day's loudest target so a 12% zone level still draws a visible shape.
              const peak = Math.max(0.05, ...env.points.map((p) => p.level));
              const pts = env.points.map((p) => `${p.m},${96 - (p.level / peak) * 88}`).join(" ");
              return <polyline points={pts} />;
            })()}
          </svg>
          {env.cues.map((m, i) => (
            <span key={i} className="cue" style={{ left: pct(m) + "%" }} />
          ))}
        </div>
      ) : null}
      {nowMin != null ? <div className="playhead" style={{ left: pct(nowMin) + "%" }} /> : null}
    </div>
    {zoom > 1 ? (
      <button type="button" className="zoom-chip" onClick={(e) => applyZoom(1, e.clientX)} title="Back to the whole day">
        {zoom.toFixed(1)}× · reset
      </button>
    ) : null}
    </div>
  );
}
