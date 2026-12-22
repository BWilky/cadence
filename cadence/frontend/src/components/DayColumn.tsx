import { useEffect, useRef, useState } from "react";
import { fmtTime, hhmm, minutesOfDay, SNAP_MINUTES, snapMinute } from "../api";
import type { DayView, ResolvedChapter } from "../types";
import { chapterVars, doubleTapHandlers } from "./ui";
import { firstGap, reachOf, stretchAround, waitingEndText, type TrackContext } from "./Track";

// How long a second click or tap may follow the first to count as a double; the same as in `doubleTapHandlers`.
const DOUBLE_TAP_MS = 350;

/** One day as a vertical column: 00:00 at the top, 24:00 at the bottom. */
export function DayColumn(props: {
  view: DayView;
  now?: string | null;
  currentId?: string | null;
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
  const pct = (m: number) => (Math.max(0, Math.min(1440, m)) / 1440) * 100;
  const hostRef = useRef<HTMLDivElement>(null);
  // The edge being dragged sits exactly under the pointer, snapped to the quarter hour. After the drop the
  // block stays where it was released (`dropped`) until the refreshed day arrives, so it never
  // snaps back to the old time while the save is in flight.
  // `end`: the bottom edge of a block with a clock end is being dragged (its end, kept between `lo` and `hi`, from `orig`).
  const [drag, setDrag] = useState<{ id: string; minute: number; dropped?: boolean; end?: boolean } | null>(null);
  const endDrag = useRef({ lo: 0, hi: 1440, orig: 0 });
  const baseStarts = chapters.map((c) => (c.start ? minutesOfDay(c.start) : minutesOfDay(c.nominal)));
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
      const m = snapMinute(((clientY - rect.top) / rect.height) * 1440, draggingEnd ? 1440 : undefined);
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
    const minute = snapMinute(((e.clientY - rect.top) / rect.height) * 1440);
    props.onContext({ minute, chapter, x: e.clientX, y: e.clientY });
  };

  // The next chapter drawn after the one at `i` (chapters arrive in order of start), or -1.
  const nextOn = (i: number) => {
    for (let j = i + 1; j < chapters.length; j++) if (chapters[j].enabled) return j;
    return -1;
  };

  // Where each block stops: at its end when that comes before the next start (`reachOf`); a dragged end where it is.
  const reach = chapters.map((c, i) => {
    if (!c.enabled) return null;
    const j = nextOn(i);
    const next = j >= 0 ? starts[j] : 1440;
    const r = reachOf(c, d.date, starts[i], next, props.endEarliest?.(c));
    return drag?.end && drag.id === c.chapter_id ? { ...r, bottom: Math.min(next, drag.minute), end: drag.minute, endsFirst: drag.minute < next } : r;
  });
  const hasEnd = (c: ResolvedChapter) => !!c.end || !!c.end_pending;

  const tone = d.occupied === false ? "vacant" : d.detached ? "own" : "following";
  const todayCls = isToday ? "today" : "";
  const enabledStarts = chapters.map((c, i) => (c.enabled && c.start ? starts[i] : null)).filter((m): m is number => m !== null);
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
    const e0 = k + 1 < order.length ? starts[order[k + 1]] : 1440;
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
      {Array.from({ length: 96 }, (_, q) => (
        <div key={q} className={"hline" + (q % 4 ? " q" : "")} style={{ top: pct(q * 15) + "%" }} />
      ))}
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
        const top = Math.max(0, coEnd);
        const covered = chapters.flatMap((c, i): [number, number][] => (c.enabled && reach[i] ? [[starts[i], Math.max(reach[i]!.bottom, starts[i] + MIN_PX / ppm)]] : []));
        const gap = firstGap(covered, 22 / ppm, top);
        const span = Math.max(1, 1440 - top);
        // While it runs, the stretch it runs in now is outlined, as a current block is.
        const now = props.currentId === "default:" + b.id && nowMin != null ? stretchAround(covered, nowMin, top) : null;
        return (
          <div className="beneath" style={{ top: pct(top) + "%", bottom: 0 }} title={`${b.name}: the default beneath the day, whenever no chapter runs`}>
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
        if (end <= 0) return null;
        return (
          <div className={"block ghost " + (co.chapter_id === props.currentId ? "current" : "")} style={{ top: 0, height: `calc(${pct(end)}% - 3px)`, ...chapterVars(co.color) }} title={co.chapter_id ? `${co.name} — carried over from the previous day` : co.name}>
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
        const past = nowMin != null && (r.tail?.to ?? e) < nowMin;
        const held = !!c.held_by;
        const lay = layout[i];
        const room = lay.h - lay.cover; // px left for text once the block above is cleared
        const size = room >= 48 ? "tall" : room >= 26 ? "mid" : "tiny";
        const cls = ["block", size, lay.over ? "over" : "", c.chapter_id === props.currentId ? "current" : "", c.pending_condition ? "cond" : "", held ? "held" : "", past ? "dim" : ""].join(" ");
        const startText = held ? `waiting — held by ${c.held_by}` : c.start ? hhmm(s) : c.start_entity ? `waiting for ${c.start_entity} (hard start ${hhmm(s)})` : "waiting (" + hhmm(s) + ")";
        const holdText = c.hold ? `\nHolds while ${c.hold.label ?? c.hold.entity_id} is ${c.hold.while_state}${c.hold.latest ? ` (until ${c.hold.latest})` : ""}` : "";
        const waitText = c.end_pending ? waitingEndText(c, c.end_latest ? fmtTime(c.end_latest) : null) : "";
        const endText = r.end !== null ? `\nEnds ${r.end < 1440 ? hhmm(r.end) : fmtTime(c.end) + " the next day"}` : waitText ? "\nE" + waitText.slice(1) : "";
        const hasMusic = (c.music ?? []).length > 0;
        // A clock end that comes before the next start (and on this day) is dragged by the bottom edge.
        const endGrip = !!props.onMoveEnd && ((drag?.end && drag.id === c.chapter_id) || (c.end_kind === "clock" && !c.end_pending && r.end !== null && r.endsFirst && r.end < 1440));
        const startText0 = drag?.id === c.chapter_id && !drag.end ? hhmm(drag.minute) : c.pending_condition ? "~" + hhmm(s) : hhmm(s);
        const timeText = r.end !== null && r.endsFirst && r.end < 1440 ? `${startText0}–${hhmm(r.end)}` : startText0;
        // A chapter that waits for its condition may start anywhere from its earliest time to its latest: a hatched band
        // across that stretch, inside the top of the block (to the foot of the day when the latest is the next morning).
        const spanEnd = c.pending_condition && c.latest ? (c.latest.slice(0, 10) === d.date ? minutesOfDay(c.latest) : 1440) : null;
        return (
          <div
            key={c.chapter_id + i}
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
            {spanEnd !== null && spanEnd > s ? <div className="span" style={{ height: (spanEnd - s) * ppm }} title={`Starts between ${hhmm(s)} and ${fmtTime(c.latest)}, when its condition comes`} /> : null}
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
        const end = Math.min(holdEnd(c.hold.latest, starts[i]), reach[i]!.stop);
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

/** Where a hold ends, in minutes of the day: its hard end ("HH:MM"), or the end of the day when that is the next
 * morning (not after the chapter's start, as the engine reads it) or when the hold has none. */
function holdEnd(latest: string | null | undefined, start: number): number {
  const m = latest ? /^(\d{1,2}):(\d{2})/.exec(latest) : null;
  if (!m) return 1440;
  const at = Number(m[1]) * 60 + Number(m[2]);
  return at <= start ? 1440 : at;
}
