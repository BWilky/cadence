import { mdiAccountGroupOutline, mdiCalendar, mdiCalendarMonthOutline, mdiChevronLeft, mdiChevronRight, mdiClose, mdiLoading, mdiPlus } from "@mdi/js";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { addDays, api, calendarName, capital, conditionsApi, describeStart, fmtTime, hhmm, hhmmAt, minutesOfDay, navigate, planApi, todayISO, type useLive } from "../api";
import { byName, fmtFade, freshId, useOf, withNoTemplate, withPlaces } from "../chapterUse";
import { ContextMenu, type MenuItem, type MenuState } from "../components/ContextMenu";
import { DayColumn, firstOwnChapter, firstOwnStart, nightExtra, nightStopsAt } from "../components/DayColumn";
import { AUTOMATIC, DayTemplateList, SwitchTodayDialog } from "../components/DayTemplate";
import { musicSummary } from "../components/MusicRow";
import { PlaceEditor, type NextDay } from "../components/PlaceEditor";
import { useSensorGroups } from "../components/SensorRef";
import { WindowsEditor, defaultStart, movedStart } from "../components/StartEditor";
import { lightFrom, orSooner, runsFromYesterday, waitingEndText, type TrackContext } from "../components/Track";
import { Btn, Chip, Confirm, Disclosure, doubleTapHandlers, DropMenu, Field, Fold, HourLabel, Icon, IconBtn, Loading, Page, Row, Section, Segmented, Toggle, Warnings, toast } from "../components/ui";
import { useUnsavedGuard } from "../components/unsaved";
import type { DropItem } from "../components/ui";
import type { Chapter, ChapterDef, DayCondition, DayPlan, DayView, ResolvedChapter, RuleMatch, Settings, Template, TemplateOutlook } from "../types";

const HOUR_H_DEFAULT = 96; // px per hour: a quarter hour is a 24px row, one readable line
const HOUR_H_MIN = 48;
const HOUR_H_MAX = 192;
const HOUR_H_KEY = "cadence.planner.hourH.v2"; // new key so the quarter-hour default applies to old installs
const GUTTER = 48; // px, hour labels

/** Monday of the week containing `iso`. */
function weekStart(iso: string): string {
  const d = new Date(iso + "T12:00:00");
  const dow = (d.getDay() + 6) % 7; // Mon = 0
  return addDays(iso, -dow);
}
function monthStart(iso: string): string {
  return iso.slice(0, 8) + "01";
}
const OCC_LABEL: Record<string, string> = { forced: "forced occupied", forced_off: "forced vacant", rule: "occupancy set by rule", template: "occupied", none: "vacant" };

// The server's reasons (engine/rules.py) for a part of a rule that cannot be told yet, other than a sensor read only on
// the day: a calendar not read, or a named condition that cannot be told for that reason, was removed or has nothing to
// judge. A rule's `why` is its conditions' reasons joined by "; ". These words must change together with rules.py's.
const CANNOT_TELL = [/^calendar not loaded$/, /^the calendar( ".*")? could not be read$/, /^the condition was removed$/, /^the condition has nothing to judge$/, /^a condition cannot use another$/];
const cannotTellParts = (r: RuleMatch): string[] => r.why.split("; ").filter((part) => CANNOT_TELL.some((re) => re.test(part)));

/** Why the day's pending rules cannot be told yet, each reason once, and whether some rule waits only on a sensor for the
 * day. No reason: every pending rule waits on a sensor, and the line keeps its words. (0.25.0 showed those words for a
 * calendar rule whose day's events were not cached, too; such a day now gets the reason.) */
function pendingReasons(pending: RuleMatch[]): { reasons: string[]; sensor: boolean } {
  const parts = pending.map(cannotTellParts);
  return { reasons: [...new Set(parts.flat())], sensor: parts.some((p) => !p.length) };
}

/** One line on how a day's template was chosen, for headers and tooltips. */
function templateLine(d: DayView): string {
  const none = d.beneath ? "No template" : "Nothing"; // (what a rule gives a day that is to have none)
  if (d.detached) return "Own chapters";
  if (d.template_kind === "none") return d.rule_name ? `${none} · ${d.rule_name}` : capital(withNoTemplate(d.beneath));
  if (d.template_kind === "rule") return `${d.template_name ?? none} · ${d.rule_name}`;
  if (d.template_kind === "custom") return `${d.template_name ?? "?"} · chosen`;
  return d.template_name ?? "";
}

export function Planner({ live }: { live: ReturnType<typeof useLive> }) {
  const today = todayISO();
  const [start, setStart] = useState<string>(() => weekStart(today));
  const [cache, setCache] = useState<Record<string, DayView>>({});
  const [loading, setLoading] = useState(false);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [chapters, setChapters] = useState<ChapterDef[] | null>(null); // the shared chapters, for a day's own chapters; null until they load
  const [defaultId, setDefaultId] = useState<string | null>(null); // only for the "Default" tag in a day's pane
  const [open, setOpen] = useState<string | null>(null); // day pane
  const [focusChapter, setFocusChapter] = useState<string | null>(null);
  const [menu, setMenu] = useState<MenuState | null>(null);
  const [clipboard, setClipboard] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  // Template-following days whose sheet has been lifted (double-click on the label or the sheet).
  const [revealed, setRevealed] = useState<Set<string>>(new Set());
  const toggleReveal = (date: string) =>
    setRevealed((r) => {
      const n = new Set(r);
      if (n.has(date)) n.delete(date);
      else n.add(date);
      return n;
    });
  const [calOpen, setCalOpen] = useState(false);
  const [calMonth, setCalMonth] = useState<string>(() => monthStart(today));
  const gridRef = useRef<HTMLDivElement>(null);
  const st = live.status;
  // On the away lights the running chapter belongs to the Away template, not to today's column.
  const onAwayLights = st?.template_kind === "away";
  // What runs now, for today's column: yesterday's chapter, carried over, or one of today's (or its default).
  const carriedId = st && !onAwayLights && runsFromYesterday(st) ? st.chapter?.id : null;
  const currentId = onAwayLights || carriedId ? null : st?.chapter?.id;
  const [HOUR_H, setHourH] = useState<number>(() => {
    const v = parseFloat(localStorage.getItem(HOUR_H_KEY) ?? "");
    return Number.isFinite(v) ? Math.max(HOUR_H_MIN, Math.min(HOUR_H_MAX, v)) : HOUR_H_DEFAULT;
  });
  const hourHRef = useRef(HOUR_H);
  useEffect(() => {
    hourHRef.current = HOUR_H;
    localStorage.setItem(HOUR_H_KEY, String(HOUR_H));
  }, [HOUR_H]);
  // Pinch (ctrl+wheel on a trackpad) zooms the hour height around the cursor; a plain wheel still scrolls.
  useEffect(() => {
    const el = gridRef.current;
    if (!el) return;
    const wheel = (e: WheelEvent) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      const old = hourHRef.current;
      const next = Math.max(HOUR_H_MIN, Math.min(HOUR_H_MAX, old * Math.exp(-e.deltaY * 0.012)));
      if (next === old) return;
      const rect = el.getBoundingClientRect();
      const yInView = e.clientY - rect.top;
      const contentY = el.scrollTop + yInView;
      hourHRef.current = next;
      setHourH(next);
      requestAnimationFrame(() => {
        el.scrollTop = (contentY * next) / old - yInView;
      });
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, []);

  // The templates, which is the default, and the shared chapters (a day adds and swaps only these); loaded again after
  // every change made in a day's pane, so a template deleted or made the default elsewhere shows as such once a pick has
  // been refused, and a chapter a save has just added to the list (from a day kept from before chapters were shared)
  // can be picked.
  const loadTemplates = useCallback(
    () =>
      Promise.all([
        api.get<Template[]>("api/templates").then(setTemplates),
        api.get<Settings>("api/settings").then((s) => setDefaultId(s.default_template_id ?? null)),
        api.get<ChapterDef[]>("api/chapters").then(setChapters, (e) => toast(`Could not load the chapters: ${(e as Error).message}`, true)),
      ]).catch(() => undefined),
    [],
  );
  useEffect(() => {
    void loadTemplates();
  }, [loadTemplates]);

  const fetchRange = useCallback(async (s: string, e: string) => {
    const rows = await api.get<DayView[]>(`api/days?start=${s}&end=${e}`);
    setCache((cur) => {
      const next = { ...cur };
      for (const r of rows) next[r.date] = r;
      return next;
    });
    return rows;
  }, []);

  const weekDays = useMemo(() => Array.from({ length: 7 }, (_, i) => addDays(start, i)), [start]);

  useEffect(() => {
    setLoading(true);
    fetchRange(addDays(start, -1), addDays(start, 7))
      .catch((e) => toast((e as Error).message, true))
      .finally(() => setLoading(false));
  }, [start, fetchRange]);

  // Month grid data for the popover.
  useEffect(() => {
    if (!calOpen) return;
    const s = weekStart(calMonth);
    fetchRange(s, addDays(s, 41)).catch(() => undefined);
  }, [calOpen, calMonth, fetchRange]);

  // Scroll the grid to ~07:00 on first paint.
  const scrolled = useRef(false);
  useEffect(() => {
    if (scrolled.current || !gridRef.current) return;
    scrolled.current = true;
    gridRef.current.scrollTop = 6.5 * HOUR_H;
  }, [loading]);

  const refreshDay = useCallback(async (date: string) => fetchRange(date, date), [fetchRange]);
  const refreshDays = useCallback(
    async (dates: string[]) => {
      const sorted = [...dates].sort();
      await fetchRange(sorted[0], sorted[sorted.length - 1]);
    },
    [fetchRange],
  );

  /** Any chapter edit takes the day off its template first, then applies `fn` to the day's own chapters. */
  const editOwn = useCallback(
    async (d: DayView, fn: (p: DayPlan) => DayPlan, ok: string) => {
      try {
        const base = d.detached && d.plan ? d.plan : await api.post<DayPlan>(`api/plans/${d.date}/detach`);
        await api.put(`api/plans/${d.date}`, withPlaces(fn(base)));
        toast(ok);
      } catch (e) {
        toast((e as Error).message, true);
      } finally {
        // Also after a failure: a dragged chapter is drawn where it was dropped until the day refreshes. The chapters
        // too: a day kept from before chapters were shared has its chapters made shared ones by the save, and the
        // day's pane must find them in the list.
        await Promise.all([refreshDay(d.date), loadTemplates()]).catch(() => undefined);
      }
    },
    [refreshDay, loadTemplates],
  );
  const pasteOnto = useCallback(
    async (targets: string[]) => {
      if (!clipboard || targets.length === 0) return;
      try {
        await api.post("api/plans/copy", { source: clipboard, targets });
        await refreshDays(targets);
        toast(`Pasted ${fmtDay(clipboard)} onto ${targets.length} day${targets.length > 1 ? "s" : ""}`);
        setPicked(new Set());
      } catch (e) {
        toast((e as Error).message, true);
      }
    },
    [clipboard, refreshDays],
  );

  // A start moved to `minute` of the day's column (24:00 and later: after midnight). It keeps its mark and changes only the
  // time; taken to noon or later the mark is cleared in the same change, so the save is not refused for it.
  const setChapterStart = (d: DayView, c: ResolvedChapter, minute: number) =>
    editOwn(d, (p) => ({ ...p, chapters: (p.chapters ?? []).map((x) => (x.id === c.chapter_id ? { ...x, start: movedStart(x.start.kind === "clock" ? x.start : defaultStart("clock"), minute) } : x)) }), `${c.name} starts ${startAt(c.tail, minute)}`);
  // Only on a day with its own chapters (ends are not changed for one day of a template), and only a clock end it has.
  const setChapterEnd = (d: DayView, c: ResolvedChapter, at: string) =>
    editOwn(d, (p) => ({ ...p, chapters: (p.chapters ?? []).map((x) => (x.id === c.chapter_id && x.end?.kind === "clock" ? { ...x, end: { ...x.end, time: at } } : x)) }), `${c.name} ends ${at}`);
  // A waiting end's earliest, from the chapters the day runs: its own, or its template's and the day's extra ones.
  const endEarliest = (d: DayView) => {
    const places = d.detached ? (d.plan?.chapters ?? []) : [...(templates.find((t) => t.id === d.template_id)?.chapters ?? []), ...(d.plan?.extra_chapters ?? [])];
    return (c: ResolvedChapter) => {
      const place = places.find((x) => x.id === c.chapter_id);
      return place ? (place.end?.earliest ?? null) : undefined;
    };
  };

  const openMenu = (d: DayView, ctx: TrackContext) => {
    const at = hhmmAt(ctx.minute);
    const isToday = d.date === today;
    const c = ctx.chapter;
    const items: MenuItem[] = [];
    // "Add chapter here": a use of one of the shared chapters from `at`. Greyed out until the list has loaded; with an
    // empty list it says so and links to the Chapters page.
    const addHere: MenuItem = !chapters
      ? { label: "Add chapter here", hint: at, disabled: true }
      : {
          label: "Add chapter here",
          children: chapters.length
            ? byName(chapters).map((def) => ({ label: def.name, onClick: () => editOwn(d, (p) => ({ ...p, chapters: [...(p.chapters ?? []), useAt(def, p.chapters ?? [], ctx.minute)] }), `Added ${def.name} at ${at}`) }))
            : [
                { label: "No chapters yet", disabled: true },
                { label: "Chapters…", onClick: () => navigate("chapters") },
              ],
        };
    if (c) {
      const ov = d.plan?.chapter_overrides.find((o) => o.chapter_id === c.chapter_id);
      items.push({ label: c.name, title: true });
      items.push({
        label: "Edit chapter…",
        onClick: () => {
          setFocusChapter(c.chapter_id);
          setOpen(d.date);
        },
      });
      if (c.variants.length > 1)
        items.push({
          label: "Variant for this day",
          children: [
            { label: "Auto", disabled: !ov?.variant_key, onClick: () => editOwn(d, (p) => setVariant(p, c.chapter_id, null), "Variant back to auto") },
            ...c.variants.map((v) => ({ label: v.label, disabled: ov?.variant_key === v.key, onClick: () => editOwn(d, (p) => setVariant(p, c.chapter_id, v.key), `${c.name} → ${v.label}`) })),
          ],
        });
      if (c.kind === "clock") items.push({ label: `Move start to ${startAt(c.tail, ctx.minute)}`, hint: startAt(c.tail, ctx.minute), onClick: () => setChapterStart(d, c, ctx.minute) });
      // A chapter kept from before chapters were shared has none to use again: it gets one when the day is next saved.
      if (c.ref) items.push({ label: "Duplicate here", hint: at, onClick: () => editOwn(d, (p) => ({ ...p, chapters: [...(p.chapters ?? []), dupPlace(p, c, ctx.minute)] }), `Copied ${c.name} to ${startAt(c.tail, ctx.minute)}`) });
      items.push(addHere);
      if (isToday) items.push({ label: "Apply now", onClick: () => api.post("api/engine/apply", { chapter_id: c.chapter_id }).then(() => toast(`Applied ${c.name}`), (e) => toast(e.message, true)) });
      items.push({ divider: true, label: "" });
      items.push({ label: "Remove from this day", danger: true, onClick: () => editOwn(d, (p) => ({ ...p, chapters: (p.chapters ?? []).filter((x) => x.id !== c.chapter_id), chapter_overrides: p.chapter_overrides.filter((o) => o.chapter_id !== c.chapter_id) }), `Removed ${c.name}`) });
    } else {
      items.push({ label: `${fmtDay(d.date)} · ${at}`, title: true });
      items.push(addHere);
      items.push({ label: "Open day…", onClick: () => setOpen(d.date) });
      items.push({ divider: true, label: "" });
      items.push({
        label: "Copy day",
        onClick: () => {
          setClipboard(d.date);
          setPicked(new Set());
          toast(`Copied ${fmtDay(d.date)} — pick days, then paste`);
        },
      });
      if (clipboard && clipboard !== d.date) items.push({ label: `Paste ${fmtDay(clipboard)} here`, onClick: () => pasteOnto([d.date]) });
      if (clipboard && picked.size) items.push({ label: `Paste onto ${picked.size} selected day${picked.size > 1 ? "s" : ""}`, onClick: () => pasteOnto([...picked]) });
      if (d.detached || d.plan?.decision)
        items.push({
          label: d.detached ? "Reset to template" : "Let rules decide again",
          danger: true,
          onClick: () =>
            api
              .post(`api/plans/${d.date}/reset`)
              .then(() => refreshDay(d.date))
              .then(
                () => toast(`${fmtDay(d.date)} back to rules and default`),
                (e) => toast(e.message, true),
              ),
        });
      if (isToday) items.push({ label: "Recompute now", onClick: () => api.post("api/engine/recompute").then(() => toast("Recomputed")) });
    }
    setMenu({ x: ctx.x, y: ctx.y, items });
  };

  const togglePick = (date: string) =>
    setPicked((cur) => {
      const next = new Set(cur);
      if (next.has(date)) next.delete(date);
      else next.add(date);
      return next;
    });

  const weekLabel = (() => {
    const a = new Date(start + "T12:00:00");
    const b = new Date(addDays(start, 6) + "T12:00:00");
    const sameMonth = a.getMonth() === b.getMonth();
    return `${a.toLocaleDateString([], { month: "short", day: "numeric" })} – ${b.toLocaleDateString([], sameMonth ? { day: "numeric" } : { month: "short", day: "numeric" })}, ${b.getFullYear()}`;
  })();
  const openView = open ? cache[open] ?? null : null;
  const nowLine = st?.now ? (minutesOfDay(st.now) / 60) * HOUR_H : null;
  // Each day draws its chapters after midnight below 24:00, as far as its night runs (to the end of the last, or when the
  // next day's first chapter of its own starts); every column grows by the most any day needs, so the days stay aligned.
  const firstOf = (date: string) => firstOwnStart(cache[date]?.chapters ?? []);
  const extra = Math.max(0, ...weekDays.map((date) => nightExtra(cache[date]?.chapters ?? [], date, firstOf(addDays(date, 1)))));

  const actions = (
    <>
      {loading ? <Icon path={mdiLoading} className="spin muted" size="sm" /> : null}
      <div className="legend hidden md:flex">
        <span>
          <span className="occ-dot rule" /> rule
        </span>
        <span>
          <span className="occ-dot chosen" /> chosen
        </span>
        <span>
          <span className="occ-dot own" /> own chapters
        </span>
        <span>
          <span className="occ-dot clash" /> rules clash
        </span>
      </div>
      <div className="flex items-center gap-1">
        <IconBtn icon={mdiChevronLeft} size="sm" label="Previous week" onClick={() => setStart(addDays(start, -7))} />
        <Btn sm onClick={() => setStart(weekStart(today))}>
          Today
        </Btn>
        <IconBtn icon={mdiChevronRight} size="sm" label="Next week" onClick={() => setStart(addDays(start, 7))} />
      </div>
      <div className="relative">
        <IconBtn
          icon={mdiCalendar}
          size="sm"
          soft
          label="Calendar"
          className={calOpen ? "on" : ""}
          onClick={() => {
            setCalMonth(monthStart(start));
            setCalOpen((v) => !v);
          }}
        />
        {calOpen ? (
          <MonthPopover
            month={calMonth}
            today={today}
            cache={cache}
            onMonth={setCalMonth}
            onPick={(d) => {
              setStart(weekStart(d));
              setCalOpen(false);
            }}
            onClose={() => setCalOpen(false)}
          />
        ) : null}
      </div>
    </>
  );

  return (
    <Page flush title={weekLabel} icon={mdiCalendarMonthOutline} actions={actions} className="min-h-0">
      {/* day headers */}
      <div className="week-head" style={{ gridTemplateColumns: `${GUTTER}px repeat(7, minmax(0, 1fr))` }}>
        <div />
        {weekDays.map((date) => {
          const d = cache[date];
          const dt = new Date(date + "T12:00:00");
          const isToday = date === today;
          const quiet = !!d && !d.detached && d.chapters.length === 0;
          const inPick = picked.has(date);
          const tint = d ? templates.find((t) => t.id === d.template_id)?.color ?? null : null;
          return (
            <div key={date} className={"day-head" + (isToday ? " today" : "") + (inPick ? " picked" : "")} style={tint ? { boxShadow: `inset 0 3px 0 ${tint}` } : undefined}>
              <button type="button" className="flex w-full items-baseline gap-1.5 text-left" onClick={() => (clipboard ? togglePick(date) : setOpen(date))} title={clipboard ? "Select for paste" : "Open this day"}>
                <span className="dow">{dt.toLocaleDateString([], { weekday: "short" })}</span>
                <span className={"num" + (quiet && !isToday ? " opacity-40" : "")}>{dt.getDate()}</span>
                {d ? <OccDots d={d} /> : null}
                {d?.away ? (
                  <Chip sm tone="on" title="Away period: the Away template runs whenever the building is empty">
                    Away
                  </Chip>
                ) : null}
                {clipboard ? <input type="checkbox" className="ml-auto" checked={inPick} readOnly aria-label="Select for paste" /> : null}
              </button>
              <div
                className={"tl" + (quiet ? " opacity-60" : "") + (d?.predicted && d.template_kind === "rule" ? " italic" : "") + (d && !d.detached && d.chapters.length ? " sheeted" : "")}
                title={d ? `${d.template_reason}${d.predicted ? " (expected)" : d.decided ? " (settled)" : ""} · ${OCC_LABEL[d.occupied_reason] ?? ""}${d.pending_rules.length ? "\nMay still become: " + d.pending_rules.map((r) => r.rule_name).join(", ") : ""}${d && !d.detached && d.chapters.length ? (revealed.has(date) ? "\nDouble-click to hide the chapters again" : "\nDouble-click to show the chapters") : ""}` : ""}
                {...(d && !d.detached && d.chapters.length ? doubleTapHandlers("tl:" + date, () => toggleReveal(date)) : {})}
              >
                <span className="truncate">{d ? templateLine(d) : ""}</span>
                {d && warnings(d).length ? (
                  <span style={{ color: "var(--warn)" }} title={warnings(d).join("\n")}>
                    ⚠
                  </span>
                ) : null}
                {d && d.pending_rules.length && !d.detached && d.template_kind !== "rule" && d.template_kind !== "custom" ? (
                  <span className="opacity-70" title={"May still become: " + d.pending_rules.map((r) => r.rule_name).join(", ")}>
                    ?
                  </span>
                ) : null}
              </div>
              {d && d.events.length ? (
                <div className="ev" title={d.events.map((e) => e.summary ?? "").join("\n")}>
                  {d.events[0].summary}
                  {d.events.length > 1 ? ` +${d.events.length - 1}` : ""}
                </div>
              ) : null}
            </div>
          );
        })}
      </div>

      {/* week grid */}
      <div ref={gridRef} className="relative min-h-0 flex-1 overflow-auto">
        <div className="grid week-grid" style={{ gridTemplateColumns: `${GUTTER}px repeat(7, minmax(0, 1fr))`, height: (HOUR_H * (1440 + extra)) / 60 }}>
          <div className="relative">
            {Array.from({ length: 24 + extra / 60 }, (_, h) => (h === 0 ? null : <HourLabel key={h} hour={h} top={h * HOUR_H} />))}
            {/* The Midnight rule runs through every column; its word is said once, here, under 24:00 (a column is too narrow
                for it on a phone). */}
            {extra > 0 ? (
              <div className="midnight-word" style={{ top: 24 * HOUR_H }}>
                Midnight
              </div>
            ) : null}
          </div>
          {nowLine != null && weekDays.includes(today) ? (
            <div className="now-line" style={{ top: nowLine }}>
              <span className="flag">{hhmm(nowLine / HOUR_H * 60)}</span>
            </div>
          ) : null}
          {weekDays.map((date) => {
            const d = cache[date];
            if (!d) return <div key={date} className="daycol" />;
            const isToday = date === today;
            return (
              <DayColumn
                key={date}
                view={d}
                now={st?.now}
                currentId={isToday ? currentId : null}
                carriedId={isToday ? carriedId : null}
                variantOf={(c) => (isToday && c.chapter_id === currentId ? st?.variant?.label : c.forced_variant ? c.forced_variant : null)}
                onChapter={(c) => {
                  setFocusChapter(c.chapter_id);
                  setOpen(date);
                }}
                onContext={(ctx) => openMenu(d, ctx)}
                onMoveStart={(c, minute) => setChapterStart(d, c, minute)}
                onMoveEnd={d.detached ? (c, minute) => setChapterEnd(d, c, hhmm(minute)) : undefined}
                endEarliest={endEarliest(d)}
                emptyText={!d.beneath && (d.template_kind === "none" || (d.template_kind === "rule" && !d.template_id)) ? "nothing runs" : undefined}
                className={picked.has(date) ? "picked" : ""}
                playhead={false}
                hourH={HOUR_H}
                extra={extra}
                nextFirst={firstOf(addDays(date, 1))}
                nextNone={!!cache[addDays(date, 1)] && firstOf(addDays(date, 1)) == null}
                live
                midnightWord={false}
                nightUntil={nightStopsAt(cache[addDays(date, -1)]?.chapters, addDays(date, -1), d.chapters)}
                sheet={!d.detached && d.chapters.length > 0 && !revealed.has(date) ? { label: d.template_name ?? "Template", onToggle: () => toggleReveal(date), onOpen: () => setOpen(date) } : null}
              />
            );
          })}
        </div>
      </div>

      {/* paste bar */}
      {clipboard ? (
        <div className="pastebar">
          <span>
            Copied <b>{fmtDay(clipboard)}</b>. Click day headers to select.
          </span>
          <Btn variant="primary" sm disabled={picked.size === 0} onClick={() => pasteOnto([...picked])}>
            Paste onto {picked.size || ""} day{picked.size === 1 ? "" : "s"}
          </Btn>
          <Btn
            variant="ghost"
            sm
            onClick={() => {
              setClipboard(null);
              setPicked(new Set());
            }}
          >
            Done
          </Btn>
        </div>
      ) : null}

      {openView ? (
        <DayPane
          key={openView.date}
          view={openView}
          templates={templates}
          defaultId={defaultId}
          chapters={chapters}
          statusDate={st?.date}
          statusNow={st?.now}
          nextDay={cache[addDays(openView.date, 1)] ? { first: firstOwnChapter(cache[addDays(openView.date, 1)].chapters) } : null}
          occupiedOnlyToday={!!st?.presence}
          focusChapter={focusChapter}
          onClose={() => {
            setOpen(null);
            setFocusChapter(null);
          }}
          onSaved={() => Promise.all([refreshDay(openView.date), loadTemplates()])}
          onCopy={() => {
            setClipboard(openView.date);
            setPicked(new Set());
            setOpen(null);
            toast(`Copied ${fmtDay(openView.date)} — pick days, then paste`);
          }}
        />
      ) : null}
      <ContextMenu menu={menu} onClose={() => setMenu(null)} />
    </Page>
  );
}

function fmtDay(iso: string): string {
  return new Date(iso + "T12:00:00").toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
}

/** Small occupancy / customisation marks next to the day number. */
function kindDot(d: DayView): string | null {
  if (d.detached) return null;
  return d.template_kind === "rule" ? "rule" : d.template_kind === "custom" ? "chosen" : null;
}

/** The day's named conditions that are switched, by hand or by a calendar pick, in words ("Group in switched on by hand",
 * "Group in switched off by the calendar"); empty when none is. */
function switchedConditions(d: DayView): string[] {
  return (d.conditions ?? []).flatMap((c) => {
    if (c.by_hand != null) return [`${c.name} switched ${c.by_hand ? "on" : "off"} by hand`];
    const pick = c.picks?.find((p) => p.used);
    return pick ? [`${c.name} switched ${pick.on ? "on" : "off"} by the calendar`] : [];
  });
}

/** Where a condition's switch in the app and a calendar pick, or two calendar picks, say different things: which of them
 * wins, in words; null where nothing disagrees. */
function disagreement(c: DayCondition): string | null {
  const picks = c.picks ?? [];
  if (c.by_hand != null) {
    const other = picks.find((p) => p.on !== c.by_hand);
    return other ? `The calendar says otherwise: "${other.title}" (${calendarName(other.calendar)}). The switch here wins.` : null;
  }
  const on = picks.find((p) => p.on);
  const off = picks.find((p) => !p.on);
  return on && off ? `Two calendar entries disagree: "${on.title}" and "${off.title}". On wins.` : null;
}

/** What a condition goes by with no switch in the app: a calendar pick, where there is one for the day, else its own rules. */
const goesByPick = (c: DayCondition) => !!c.picks?.length;

/** What today's fixed decision leaves out (`calendar_says`), as a sentence; null when there is nothing to say. */
function calendarSays(d: DayView): string | null {
  const says = d.calendar_says;
  return says ? `${capital(says)}.` : null;
}

/** What the ⚠ in the week's head stands for, a line each; empty: no ⚠. */
function warnings(d: DayView): string[] {
  const says = calendarSays(d);
  return [...(says ? [says] : []), ...(d.conflicts.length ? [`Also matched: ${d.conflicts.map((c) => c.rule_name).join(", ")}. The first rule wins.`] : [])];
}

function OccDots({ d }: { d: DayView }) {
  const dot = kindDot(d);
  const switched = switchedConditions(d);
  return (
    <span className="flex items-center gap-0.5" title={`${d.template_reason}${d.detached ? " · own chapters" : ""}${switched.length ? " · " + switched.join(", ") : ""}`}>
      {dot ? <span className={"occ-dot " + dot + (d.predicted ? " opacity-50" : "")} /> : null}
      {d.detached ? <span className="occ-dot own" /> : null}
      {d.conflicts.length ? <span className="occ-dot clash" /> : null}
      {switched.length ? <span className="occ-dot hand" /> : null}
    </span>
  );
}

function MonthPopover(props: { month: string; today: string; cache: Record<string, DayView>; onMonth: (m: string) => void; onPick: (d: string) => void; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const down = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node) && !(e.target as HTMLElement).closest("button[aria-label=Calendar]")) props.onClose();
    };
    const key = (e: KeyboardEvent) => e.key === "Escape" && props.onClose();
    document.addEventListener("mousedown", down);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", down);
      document.removeEventListener("keydown", key);
    };
  }, [props]);
  const first = props.month;
  const gridStart = weekStart(first);
  const cells = Array.from({ length: 42 }, (_, i) => addDays(gridStart, i));
  const m = new Date(first + "T12:00:00");
  const prev = addDays(first, -1).slice(0, 8) + "01";
  const nextM = addDays(first, 32).slice(0, 8) + "01";
  return (
    <div ref={ref} className="month-pop">
      <div className="mb-2 flex items-center justify-between">
        <IconBtn icon={mdiChevronLeft} size="xs" label="Previous month" onClick={() => props.onMonth(prev)} />
        <span className="text-sm font-semibold">{m.toLocaleDateString([], { month: "long", year: "numeric" })}</span>
        <IconBtn icon={mdiChevronRight} size="xs" label="Next month" onClick={() => props.onMonth(nextM)} />
      </div>
      <div className="grid grid-cols-7 gap-y-0.5 text-center text-[10px] uppercase muted">
        {["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"].map((w) => (
          <span key={w}>{w}</span>
        ))}
      </div>
      <div className="grid grid-cols-7 gap-y-0.5">
        {cells.map((date) => {
          const d = props.cache[date];
          const inMonth = date.slice(0, 7) === first.slice(0, 7);
          const isToday = date === props.today;
          const occ = d ? kindDot(d) : null;
          return (
            <button key={date} type="button" className={"cell" + (inMonth ? "" : " out") + (isToday ? " today" : "")} onClick={() => props.onPick(date)} title={d ? templateLine(d) : undefined}>
              <span>{Number(date.slice(8, 10))}</span>
              <span className="flex h-1.5 items-center gap-0.5">
                {occ ? <span className={"occ-dot " + occ} /> : null}
                {d?.detached ? <span className="occ-dot own" /> : null}
                {d?.conflicts.length ? <span className="occ-dot clash" /> : null}
                {d && switchedConditions(d).length ? <span className="occ-dot hand" /> : null}
              </span>
            </button>
          );
        })}
      </div>
      <div className="mt-2 flex justify-between">
        <Btn variant="ghost" sm onClick={() => props.onMonth(monthStart(props.today))}>
          This month
        </Btn>
        <Btn variant="ghost" sm onClick={() => props.onPick(props.today)}>
          Today
        </Btn>
      </div>
    </div>
  );
}

function emptyPlan(date: string): DayPlan {
  return { date, template_id: null, chapter_overrides: [], extra_chapters: [], chapters: null, auto: "default", auto_windows: [], occupied: null, notes: "", decision: null, default_chapter: null, unnamed_lamps: null };
}

function setVariant(p: DayPlan, cid: string, key: string | null): DayPlan {
  // Only the look is changed: a stored override's start and on/off stay, and one left with nothing in it goes.
  const had = p.chapter_overrides.find((o) => o.chapter_id === cid);
  const rest = p.chapter_overrides.filter((o) => o.chapter_id !== cid);
  if (key) return { ...p, chapter_overrides: [...rest, { ...had, chapter_id: cid, variant_key: key }] };
  if (!had || (had.start == null && had.enabled == null)) return { ...p, chapter_overrides: rest };
  return { ...p, chapter_overrides: p.chapter_overrides.map((o) => (o.chapter_id === cid ? { ...o, variant_key: null } : o)) };
}

/** A look forced for the day's chapter `cid` taken off the plan; a moved start or on/off in the same entry stays. Used
 * when the chapter is swapped for another, whose looks have other keys. */
function withoutForcedLook(p: DayPlan, cid: string): DayPlan {
  return {
    ...p,
    chapter_overrides: p.chapter_overrides.flatMap((o) => (o.chapter_id !== cid || !o.variant_key ? [o] : o.start != null || o.enabled != null ? [{ ...o, variant_key: null }] : [])),
  };
}

const ADD_AT = 12 * 60; // the start (minutes of the day) a chapter added from the pane's button gets

/** A use of the shared chapter `def` on a day, on, from the clock time `at`, with an id none of `current` has. The
 * chapter's own fields come along so the pane shows it before the save; only the place is sent (`withPlaces`). */
function useAt(def: ChapterDef, current: Chapter[], minute: number): Chapter {
  return { ...useOf(def), id: freshId(current, Date.now(), "own_"), enabled: true, start: movedStart(defaultStart("clock"), minute) };
}

/** A start moved to `minute` of the day's column in words: "07:00", or "01:00 +1" when it falls after midnight (it was
 * after midnight and stays before noon, or it is dropped below 24:00). */
function startAt(marked: boolean | undefined, minute: number): string {
  const s = movedStart({ ...defaultStart("clock"), after_midnight: !!marked }, minute);
  return hhmm(minute) + (s.after_midnight ? " +1" : "");
}

/** "Duplicate here": another use of the chapter the day's `c` uses, from `at`, holding what that use holds (on/off and
 * hold) under a new id. Only for a chapter that uses a shared one (`c.ref`); the result is sent as its place only. */
function dupPlace(p: DayPlan, c: ResolvedChapter, minute: number): Chapter {
  const own = p.chapters ?? [];
  const src = own.find((x) => x.id === c.chapter_id);
  const start = movedStart(src?.start?.kind === "clock" ? src.start : defaultStart("clock"), minute);
  return { ...src, id: freshId(own, Date.now(), "own_"), ref: c.ref, enabled: src?.enabled ?? true, start, hold: src?.hold ?? null } as Chapter;
}

/** Music and fade details for one resolved chapter, shown only in the pane (the grid stays clean). */
function ChapterDetail({ res, fade }: { res: ResolvedChapter | undefined; fade: number }) {
  const music = res?.music ?? [];
  if (!music.length && !fade) return null;
  // Group identical actions across zones: "mute · diningroom, foyer, lounge".
  const groups = new Map<string, string[]>();
  for (const m of music) {
    const key = musicSummary(m);
    const zone = (m.entity_id ?? "").replace(/^media_player\./, "").replace(/^bose_csp_/, "");
    groups.set(key, [...(groups.get(key) ?? []), zone].filter(Boolean));
  }
  return (
    <div className="flex flex-col gap-0.5 pl-6 text-[11px] muted">
      {fade ? <div>fade {fmtFade(fade)}</div> : null}
      {res?.music_name ? <div>♫ music for: {res.music_name}</div> : null}
      {[...groups.entries()].map(([text, zones], i) => (
        <div key={i} className="truncate">
          <span className="opacity-70">♫</span> {text}
          {zones.length ? <span className="mono opacity-70"> · {zones.join(", ")}</span> : null}
        </div>
      ))}
    </div>
  );
}

/** Slide-over pane for one day. */
function DayPane(props: { view: DayView; templates: Template[]; defaultId: string | null; chapters: ChapterDef[] | null; statusDate: string | undefined; statusNow: string | undefined; nextDay: NextDay | null; occupiedOnlyToday: boolean; focusChapter: string | null; onClose: () => void; onSaved: () => Promise<unknown>; onCopy: () => void }) {
  const { view } = props;
  const groups = useSensorGroups();
  const [plan, setPlan] = useState<DayPlan>(view.plan ?? emptyPlan(view.date));
  const [openCh, setOpenCh] = useState<string | null>(props.focusChapter);
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState<string | null>(null); // the template being picked, AUTOMATIC for Back to automatic
  const picking = useRef(false);
  const [asking, setAsking] = useState<{ template: Template | null; outlook: TemplateOutlook | null } | null>(null); // today's pick, asking how
  const dirty = JSON.stringify(plan) !== JSON.stringify(view.plan ?? emptyPlan(view.date));
  // Leaving the Planner (a link such as "Edit chapter", "Chapters…", the navigation) asks while there are unsaved
  // edits. The pane is not a route: closing it (Escape, the close button, a press outside) does not ask.
  const guard = useUnsavedGuard(dirty, fmtDay(view.date));
  const focusRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    focusRef.current?.scrollIntoView({ block: "center" });
  }, [props.focusChapter]);
  useEffect(() => {
    // Escape closes the pane, unless a pop-up is open over it: then it closes that. In the capture phase, so this runs
    // before the pop-up's own listener: a pop-up that closes first is gone by the time a later listener looks.
    const key = (e: KeyboardEvent) => e.key === "Escape" && !document.querySelector(".dlg-layer") && props.onClose();
    document.addEventListener("keydown", key, true);
    return () => document.removeEventListener("keydown", key, true);
  }, [props]);
  // A new view (after a template pick, or anything else saved from here) replaces the draft with the stored plan,
  // but keeps auto mode, its hours and the notes where they were edited and not saved.
  const stored = useRef<DayPlan>(view.plan ?? emptyPlan(view.date));
  useEffect(() => {
    const before = stored.current;
    const next = view.plan ?? emptyPlan(view.date);
    stored.current = next;
    setPlan((draft) => ({
      ...next,
      auto: draft.auto !== before.auto ? draft.auto : next.auto,
      auto_windows: JSON.stringify(draft.auto_windows) !== JSON.stringify(before.auto_windows) ? draft.auto_windows : next.auto_windows,
      notes: draft.notes !== before.notes ? draft.notes : next.notes,
    }));
  }, [view]);

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setSaving(true);
    try {
      await fn();
      toast(ok);
      props.onSaved().catch(() => undefined); // the day and the list are loaded again; a failure leaves them as they were
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setSaving(false);
    }
  };
  // The template is changed only by a pick, which saves at once: Save day sends it as stored.
  const save = () => run(() => api.put(`api/plans/${view.date}`, withPlaces({ ...plan, template_id: view.plan?.template_id ?? null })), `Saved ${fmtDay(view.date)}`);
  // A pick for any other day saves the day's template at once, with nothing else about the day changed. A refusal (a
  // template deleted meanwhile) says why, and the day and the list are loaded again either way.
  // A pick for today changes what the lights do, so it opens SwitchTodayDialog, which asks how and sends it; the pick
  // stays in flight (Save day off, the rows locked) until the pop-up is done or closed. "Today" is the building's date
  // from the live status at the moment of the press, so a pane left open past midnight no longer asks for yesterday.
  const pick = async (templateId: string | null) => {
    if (picking.current || saving) return; // Save day sends the template as stored, so the two must not cross
    picking.current = true;
    setBusy(templateId ?? AUTOMATIC);
    if (view.date === (props.statusDate ?? todayISO())) {
      const template = templateId === null ? null : (props.templates.find((t) => t.id === templateId) ?? null);
      // Whether the switch would change anything now, fetched afresh each time; without it the pop-up asks with no notice.
      const outlook = template ? await planApi.outlook().then((all) => all[template.id] ?? null, () => null) : null;
      setAsking({ template, outlook });
      return;
    }
    try {
      const answer = await planApi.setTemplate(view.date, { template_id: templateId, replace_own: view.detached || undefined });
      toast(answer.message);
    } catch (e) {
      toast((e as Error).message, true);
    }
    await picked();
  };
  // The day and the list are loaded again either way, then another pick may start.
  const picked = async () => {
    setAsking(null);
    await props.onSaved().catch(() => undefined);
    picking.current = false;
    setBusy(null);
  };
  const detach = () => run(() => api.post(`api/plans/${view.date}/detach`), "This day now has its own chapters");
  const reset = () => run(() => api.post(`api/plans/${view.date}/reset`), "Back to rules and the default");
  // While a pick is on its way nothing else here may change the day, so the two cannot cross (Save day included).
  const locked = saving || busy !== null;
  const occ = (v: boolean | null) => run(() => api.post(`api/plans/${view.date}/occupied`, { occupied: v }), v === null ? "Automatic occupancy" : v ? "Marked occupied" : "Marked vacant");
  // The site's named conditions as judged for this day, one per condition (none at all on a site that has none). Each can be
  // switched on or off by hand for the date, for the whole site; the server judges the day again, and the day is fetched
  // again. Today's decision is made again on the engine's next tick, so today is fetched once more a moment later.
  const conds = view.conditions ?? [];
  const pending = pendingReasons(view.pending_rules);
  const says = calendarSays(view);
  // With the day's template chosen here, or its own chapters, no pick decides it: the day says which there are.
  const pickedTitles = view.detached || view.template_kind === "custom" ? [...new Set(conds.flatMap((c) => c.picks ?? []).map((p) => `"${p.title}"`))] : [];
  const today = props.statusDate ?? todayISO();
  const pastDay = view.date < today;
  const switchCondition = async (c: DayCondition, value: boolean | null) => {
    if (locked || value === c.by_hand) return; // the choice already made: nothing to send
    setSaving(true);
    try {
      await conditionsApi.switch(c.id, view.date, value);
      toast(`${c.name}: ${value === null ? (goesByPick(c) ? "not switched here" : "back to its own rules") : `switched ${value ? "on" : "off"} by hand`} for ${fmtDay(view.date)}`);
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      await props.onSaved().catch(() => undefined);
      setSaving(false);
      if (view.date === today) window.setTimeout(() => void props.onSaved().catch(() => undefined), 3000);
    }
  };

  const vk = (cid: string) => plan.chapter_overrides.find((o) => o.chapter_id === cid)?.variant_key ?? null;
  const resolved = (cid: string) => view.chapters.find((c) => c.chapter_id === cid);
  const own = plan.chapters;
  // "+ Chapter": a use of one of the shared chapters from 12:00, opened at once; as the template editor's "Add chapter".
  const addOwn = (def: ChapterDef) => {
    const ch = useAt(def, own ?? [], ADD_AT);
    setPlan({ ...plan, chapters: [...(own ?? []), ch] });
    setOpenCh(ch.id);
  };
  const addItems: DropItem[] = props.chapters?.length
    ? byName(props.chapters).map((def) => ({ label: def.name, swatch: def.color ?? null, onClick: () => addOwn(def) }))
    : [
        { label: "No chapters yet", onClick: () => undefined, disabled: true },
        { label: "Chapters…", onClick: () => navigate("chapters") },
      ];
  const tmpl = props.templates.find((t) => t.id === view.template_id);
  const vacant = view.occupied === false;
  const dt = new Date(view.date + "T12:00:00");

  const chapterHead = (c: Chapter, res: ResolvedChapter | undefined) => (
    <>
      <span className="swatch" style={{ background: c.color ?? "#556" }} />
      <span className={"ft" + (c.enabled ? "" : " opacity-50")}>{c.name}</span>
      <span className="fs">
        {res?.start ? orSooner(fmtTime(res.start), lightFrom(res, view.date, minutesOfDay(res.start), props.statusNow && view.date === props.statusDate ? minutesOfDay(props.statusNow) : null) !== null) : describeStart(c.start, groups)}
        {res?.end ? `–${fmtTime(res.end)}` : res?.end_pending ? ` · ${waitingEndText(res, res.end_latest ? fmtTime(res.end_latest) : null)}` : ""}
      </span>
    </>
  );

  return (
    <>
      {guard.dialog}
      <div className="backdrop" onMouseDown={props.onClose} />
      <div className="pane" role="dialog" aria-label={`Plan for ${fmtDay(view.date)}`}>
        <header className="content-head">
          <h2>
            {dt.toLocaleDateString([], { weekday: "long" })}, {dt.toLocaleDateString([], { month: "long", day: "numeric" })}
          </h2>
          <button type="button" className="close" onClick={props.onClose} aria-label="Close">
            <Icon path={mdiClose} />
          </button>
        </header>
        <div className="body">
          {/* what runs */}
          <Section tint={own ? "accent" : undefined} title="Template for this day" style={tmpl?.color && !own ? { boxShadow: `inset 4px 0 0 ${tmpl.color}` } : undefined}>
            <DayTemplateList view={view} templates={props.templates} defaultId={props.defaultId} busy={busy} onPick={pick} />
            {asking ? (
              <SwitchTodayDialog
                date={view.date}
                template={asking.template}
                outlook={asking.outlook}
                detached={view.detached}
                occupiedOnlyToday={props.occupiedOnlyToday}
                onClose={picked}
                onDone={(message) => {
                  toast(message);
                  picked();
                }}
              />
            ) : null}
            {view.away ? <p className="help">Away period: the Away template runs whenever the building is empty. Someone arriving gets this day's template.</p> : null}
            {says ? <p className="help warn-text">{says} To change today, choose a template here.</p> : null}
            {pickedTitles.length ? <p className="help">The calendar has {pickedTitles.join(" and ")} for this day; what is chosen here wins.</p> : null}
            <Warnings of={view.conflicts.length ? [`Also matched: ${view.conflicts.map((c) => c.rule_name).join(", ")}. The first rule in the list wins; reorder them under Templates → Rules.`] : []} />
            {view.pending_rules.length && !own && view.template_kind !== "custom" && view.template_kind !== "rule" ? (
              pending.reasons.length ? (
                <p className="help">
                  May still become: {view.pending_rules.map((r) => `${r.rule_name}${r.template_name ? ` (${r.template_name})` : ""}`).join(", ")} — some rules cannot be told yet ({pending.reasons.join("; ")}){pending.sensor ? "; sensor rules are checked on the day" : ""}.
                </p>
              ) : (
                <p className="help">May still become: {view.pending_rules.map((r) => `${r.rule_name}${r.template_name ? ` (${r.template_name})` : ""}`).join(", ")} — sensor rules are checked on the day.</p>
              )
            ) : null}
            {conds.length && view.open_until ? <p className="help">May still change until {view.open_until}.</p> : null}
            {!own && view.plan?.decision && !view.plan.template_id ? (
              <div className="flex items-center justify-between gap-2">
                <span className="help">
                  Decided {fmtTime(view.plan.decision.at)} by "{view.plan.decision.rule_name}".
                </span>
                <Confirm text="Let rules decide again?" onYes={reset} className="pill-btn ghost" sm disabled={locked}>
                  Undo
                </Confirm>
              </div>
            ) : null}
          </Section>

          {conds.length ? (
            <Section title="Conditions">
              {conds.map((c, i) => (
                <div key={c.id} className="flex flex-col gap-2">
                  {i ? <div className="divider" /> : null}
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold">{c.name}</span>
                    <Chip sm tone={c.answer === "holds" ? "on" : c.answer === "cannot tell" ? "attn" : undefined} title={c.why || undefined}>
                      {c.answer}
                    </Chip>
                    {c.why ? <span className="help">{c.why}</span> : null}
                  </div>
                  {disagreement(c) ? <p className="help warn-text">{disagreement(c)}</p> : null}
                  {pastDay ? null : (
                    <Segmented
                      sm
                      className="wrap"
                      disabled={locked}
                      value={c.by_hand === true ? "on" : c.by_hand === false ? "off" : "rules"}
                      onChange={(v) => void switchCondition(c, v === "on" ? true : v === "off" ? false : null)}
                      options={[
                        { value: "on", label: "On for this day" },
                        { value: "off", label: "Off for this day" },
                        { value: "rules", label: goesByPick(c) ? "Not switched here" : "From its own rules" },
                      ]}
                    />
                  )}
                </div>
              ))}
            </Section>
          ) : null}

          {/* occupancy & calendar */}
          <Section>
            <Row
              icon={mdiAccountGroupOutline}
              tone={vacant ? undefined : "on"}
              title={vacant ? "Vacant" : "Occupied"}
              sub={
                view.occupied_reason === "forced"
                  ? "Forced occupied. Variants that ask for an occupied day match."
                  : view.occupied_reason === "forced_off"
                    ? "Forced vacant. Variants that ask for an occupied day do not match."
                    : view.occupied_reason === "rule"
                      ? "Set by the rule that took this day."
                      : view.occupied_reason === "template"
                        ? "A template runs, so the day counts as occupied for variant conditions."
                        : view.beneath
                          ? `${capital(withNoTemplate(view.beneath))}. The day still counts as vacant.`
                          : "Nothing runs, so the day counts as vacant."
              }
              right={
                view.occupied_reason === "forced" || view.occupied_reason === "forced_off" ? (
                  <Btn sm disabled={locked} onClick={() => occ(null)}>
                    Automatic
                  </Btn>
                ) : (
                  <Btn sm disabled={locked} onClick={() => occ(!vacant ? false : true)}>
                    {vacant ? "Mark occupied" : "Mark vacant"}
                  </Btn>
                )
              }
            />
            {view.events.length ? (
              <>
                <div className="divider" />
                <div className="flex flex-col gap-0.5">
                  {view.events.map((e, i) => (
                    <p key={i} className="help truncate">
                      <span className="tnum">{e.all_day ? "all day" : fmtTime(e.start) + "–" + fmtTime(e.end)}</span> {e.summary}
                    </p>
                  ))}
                </div>
              </>
            ) : null}
          </Section>

          <Field label="Auto mode">
            <Segmented
              sm
              value={plan.auto}
              onChange={(m) => setPlan({ ...plan, auto: m })}
              options={[
                { value: "default", label: "Weekly schedule" },
                { value: "on", label: "On all day" },
                { value: "off", label: "Off all day" },
                { value: "windows", label: "Custom hours" },
              ]}
            />
            {plan.auto === "windows" ? (
              <div className="mt-2">
                <WindowsEditor value={plan.auto_windows} onChange={(w) => setPlan({ ...plan, auto_windows: w })} />
              </div>
            ) : null}
          </Field>
          <Field label="Notes for the team">
            <textarea className="textarea w-full" value={plan.notes} onChange={(e) => setPlan({ ...plan, notes: e.target.value })} placeholder="Retreat group arriving at 4, keep the lounge bright…" />
          </Field>

          {/* Refining comes second to the template: closed at first, open at once when the day has its own chapters or
              the pane was opened from a chapter. Closing it drops the chapter editors, not their edits: those are in
              `plan` as they are typed, and the open chapter in `openCh`. */}
          <Disclosure title="Refine this day's times and chapters" defaultOpen={view.detached || !!props.focusChapter}>
            <div className="sec-head">
              <span className="t">Chapters</span>
              <span className="count">{own ? `${own.length} own` : tmpl ? `${(tmpl.chapters ?? []).length} from ${tmpl.name}` : ""}</span>
              {own ? (
                <Confirm text="Back to template?" onYes={reset} className="pill-btn danger" sm disabled={locked}>
                  Reset
                </Confirm>
              ) : view.template_id ? (
                <Btn sm disabled={locked} onClick={detach}>
                  Customise
                </Btn>
              ) : null}
            </div>
            {own && plan.presence ? (
              <Toggle
                checked={plan.presence.enabled}
                onChange={(v) => setPlan({ ...plan, presence: { ...plan.presence!, enabled: v } })}
                label="Run only when occupied"
                help="Carried over from the template: lights stay off while the building is empty and fade off after it has been quiet. Switch it off to run this day on the clock. Save to apply."
              />
            ) : null}
            {own
              ? own.map((c) => {
                  const res = resolved(c.id);
                  const isOpen = openCh === c.id;
                  return (
                    <Fold
                      key={c.id}
                      innerRef={props.focusChapter === c.id ? focusRef : undefined}
                      open={isOpen}
                      onToggle={() => setOpenCh(isOpen ? null : c.id)}
                      dim={!c.enabled}
                      head={chapterHead(c, res)}
                      right={
                        <Confirm text="Remove?" icon={mdiClose} iconOnly sm onYes={() => setPlan({ ...plan, chapters: own.filter((x) => x.id !== c.id), chapter_overrides: plan.chapter_overrides.filter((o) => o.chapter_id !== c.id) })}>
                          Remove chapter
                        </Confirm>
                      }
                    >
                      {c.variants.length > 1 ? (
                        <div className="chips">
                          <span className="help">Force variant</span>
                          <Chip auto sm active={!vk(c.id)} onClick={() => setPlan(setVariant(plan, c.id, null))}>
                            Auto
                          </Chip>
                          {c.variants.map((v) => (
                            <Chip key={v.key} sm active={vk(c.id) === v.key} onClick={() => setPlan(setVariant(plan, c.id, v.key))}>
                              {v.label}
                            </Chip>
                          ))}
                        </div>
                      ) : null}
                      {props.chapters ? (
                        <PlaceEditor
                          where="day"
                          // The day as the server drew it speaks for this use only while its start is what was saved.
                          row={JSON.stringify(view.plan?.chapters?.find((x) => x.id === c.id)?.start) === JSON.stringify(c.start) ? (res ?? null) : null}
                          places={own}
                          nextDay={props.nextDay}
                          hasDefault={!!view.beneath}
                          occupiedOnly={!!plan.presence?.enabled}
                          chapter={c}
                          chapters={props.chapters}
                          // Another chapter picked: a look forced for this one has a key the new chapter's looks do not.
                          onChange={(patch) => setPlan({ ...(patch.ref && patch.ref !== c.ref ? withoutForcedLook(plan, c.id) : plan), chapters: own.map((x) => (x.id === c.id ? { ...x, ...patch } : x)) })}
                        />
                      ) : (
                        <Loading />
                      )}
                    </Fold>
                  );
                })
              : (tmpl?.chapters ?? []).map((c) => {
                  const res = resolved(c.id);
                  return (
                    <div key={c.id} ref={props.focusChapter === c.id ? focusRef : undefined} className={"sub" + (c.enabled ? "" : " opacity-50")}>
                      <div className="flex items-center gap-2 min-w-0">{chapterHead(c, res)}</div>
                      <ChapterDetail res={res} fade={c.fade_minutes} />
                    </div>
                  );
                })}
            {own ? (
              <DropMenu items={addItems} width={260}>
                {({ toggle }) => (
                  <button type="button" className="add-tile w-full" onClick={toggle} disabled={!props.chapters}>
                    <Icon path={mdiPlus} />
                    Chapter
                  </button>
                )}
              </DropMenu>
            ) : tmpl ? (
              <p className="help">Following the template. Press Customise to give this day its own chapters, or double-click the day on the grid to show its chapters, then drag or right-click one.</p>
            ) : !view.template_id ? (
              <p className="help">{view.beneath ? capital(withNoTemplate(view.beneath)) : "Nothing runs this day"}. Pick a template above, or right-click the day on the grid to add a chapter.</p>
            ) : null}
          </Disclosure>
        </div>
        <div className="pane-foot">
          <Btn variant="primary" disabled={locked || !dirty} onClick={save}>
            Save day
          </Btn>
          <Btn variant="ghost" onClick={props.onCopy} title="Copy this day's chapters to paste onto other days">
            Copy day
          </Btn>
        </div>
      </div>
    </>
  );
}
