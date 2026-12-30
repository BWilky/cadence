import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { AwayResult, AwayStatus, Boot, ComingMatches, EngineStatus, EventToTry, LampDiff, LampGroup, LampLevel, LampLive, LampOverlap, LampScene, LogEntry, SetTemplateAnswer, SetTemplateBody, StartKind, Storyline, TemplateOutlook, TemplateRun, TriedEvent } from "./types";

declare global {
  interface Window {
    __CADENCE__?: Boot;
  }
}

export const boot: Boot = window.__CADENCE__ ?? { basePath: "/", version: "dev", user: { name: "Developer", via: "dev" }, googleLogin: false };

function url(path: string): string {
  const base = boot.basePath.endsWith("/") ? boot.basePath : boot.basePath + "/";
  return base + path.replace(/^\//, "");
}

// ------------------------------------------------------------------------- the storyline shown
//
// A page shows one storyline for as long as it lives, and its address says which: "#/s/<id>/templates", or
// "#/templates" for the first. Going to another one loads the page afresh (`useHashRoute`), never changes it in place:
// several pages read the settings and then write them, and a switch between the two would write one storyline's rules
// into the other's. Routes ("templates/<id>") never hold the storyline's part: `href`, `navigate` and the guard add it.

const FIRST = "main"; // the first storyline's id on the server; its addresses and requests do not name it

/** An address taken apart: whose pages it shows, the route within them, and the query. */
function parseAddress(address = location.href): { storyline: string; route: string; query: URLSearchParams } {
  const [path, q] = new URL(address).hash.replace(/^#\/?/, "").split("?");
  const other = /^s\/([^/]+)\/?(.*)$/.exec(path);
  return { storyline: other ? decodeId(other[1]) : FIRST, route: (other ? other[2] : path) || "now", query: new URLSearchParams(q || "") };
}

/** The id of the storyline this page shows, read once from the address the page was loaded with. */
export const STORYLINE = parseAddress().storyline;
export const isFirstStoryline = STORYLINE === FIRST;

/** The address of a route, for a link: "#/templates/<id>", with this storyline's part (or `storyline`'s) when it is not
 * the first's. */
export function href(to: string, storyline = STORYLINE): string {
  return "#/" + (storyline === FIRST ? "" : `s/${encodeURIComponent(storyline)}/`) + to.replace(/^\//, "");
}

/** Why a page was loaded afresh: another storyline was chosen, or the one shown is not there any more. */
type Arrival = "chosen" | "removed" | "not_started";
const ARRIVAL_KEY = "cadence.loaded_afresh";

/** Why the page before this one sent the person here (`loadAfresh`), read once; null for any other load. */
export const ARRIVAL = (() => {
  try {
    const left = sessionStorage.getItem(ARRIVAL_KEY) as Arrival | null;
    sessionStorage.removeItem(ARRIVAL_KEY);
    return left;
  } catch {
    return null;
  }
})();

const RELOAD_AGAIN_MS = 5000;
let loadingAfresh = false;

/** Whether this page is on its way out to show another storyline. The person has been asked about unsaved edits by then,
 * so the browser must not ask again. */
export const isLoadingAfresh = () => loadingAfresh;

/** Show `to` of `storyline`, by loading the page afresh there; the address takes the place of the one there is. This page
 * lives on until the new one arrives, and until then it takes no press and changes no address (`useHashRoute`, `navigate`):
 * the second press of a double-click, or a Duplicate that has just finished, must not undo the choice. A browser that
 * drops the reload is asked again, each time after twice as long, so that a slow connection gets the time it needs. */
export function loadAfresh(to: string, storyline: string, why: Arrival = "chosen"): void {
  if (loadingAfresh) return;
  loadingAfresh = true;
  try {
    sessionStorage.setItem(ARRIVAL_KEY, why);
  } catch {
    /* private window: the page that loads does not know why */
  }
  history.replaceState(null, "", location.href.split("#")[0] + href(to, storyline));
  const reload = (wait: number) => {
    location.reload();
    window.setTimeout(() => reload(wait * 2), wait);
  };
  reload(RELOAD_AGAIN_MS);
}

const GONE_WAIT_MS = 10_000;
let goneSeen = false;

/** The server does not run the storyline shown: go to the first, at the same page's top, and let the page that loads there
 * say why (`ARRIVAL`). The list, asked for without naming a storyline, tells one that could not be started from one that
 * was removed; when it fails, or does not answer within `GONE_WAIT_MS`, the storyline counts as removed. Nothing asks about
 * unsaved edits, as there is nowhere left to save them. The address is replaced, so Back does not lead here again. */
async function storylineGone(): Promise<void> {
  if (isFirstStoryline || goneSeen) return;
  goneSeen = true;
  const list = await Promise.race([
    send<Storyline[]>("GET", "api/storylines").catch((): Storyline[] => []),
    new Promise<Storyline[]>((giveUp) => window.setTimeout(() => giveUp([]), GONE_WAIT_MS)),
  ]);
  loadAfresh(parseAddress().route.split("/")[0], FIRST, list.some((s) => s.id === STORYLINE && s.problem) ? "not_started" : "removed");
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function send<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(url(path), {
    method,
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    credentials: "same-origin",
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      // A 422 from validation carries a list of problems; show their messages as they come, not the raw JSON.
      detail =
        typeof j.detail === "string"
          ? j.detail
          : Array.isArray(j.detail) && j.detail.every((d: { msg?: unknown }) => typeof d?.msg === "string")
            ? j.detail.map((d: { msg: string }) => d.msg.replace(/^Value error, /, "")).join("; ")
            : JSON.stringify(j.detail ?? j);
    } catch {
      /* ignore */
    }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** A request about the storyline shown: it is named, unless it is the first. */
async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (isFirstStoryline) return send<T>(method, path, body);
  try {
    return await send<T>(method, `${path}${path.includes("?") ? "&" : "?"}storyline=${encodeURIComponent(STORYLINE)}`, body);
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 404 && e.message === `unknown storyline '${STORYLINE}'`)) throw e;
    void storylineGone();
    return new Promise<T>(() => undefined); // never answered: the page is going, and must not say the server's words first
  }
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  put: <T>(path: string, body: unknown) => request<T>("PUT", path, body),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body ?? {}),
  del: <T>(path: string) => request<T>("DELETE", path),
};

/** Away mode. Periods are saved by these calls at once, apart from the settings. A refusal throws with the reason. */
export const awayApi = {
  get: () => api.get<AwayStatus>("api/away"),
  addPeriod: (start: string, end: string, note = "") => api.post<AwayResult>("api/away/periods", { start, end, note }),
  removePeriod: (id: string) => api.del<AwayResult>(`api/away/periods/${encodeURIComponent(id)}`),
  end: () => api.post<AwayResult>("api/away/end"), // end the period that is running now
  now: () => api.post<AwayResult>("api/away/now"), // state visit: go to the away lights now
};

/** Lamp groups, lamp scenes and what the lamp editor needs. A refusal throws with the server's message. */
export const lampsApi = {
  groups: () => api.get<LampGroup[]>("api/lamp-groups"),
  putGroup: (g: LampGroup) => api.put<LampGroup>(`api/lamp-groups/${encodeURIComponent(g.id)}`, g), // refused if a lamp is in another group
  overlaps: () => api.get<Record<string, LampOverlap[]>>("api/lamp-groups/overlaps"), // lamps a keypad scene also sets, by lamp
  delGroup: (id: string) => api.del<{ deleted: boolean }>(`api/lamp-groups/${encodeURIComponent(id)}`),
  scenes: () => api.get<LampScene[]>("api/lamp-scenes"),
  putScene: (s: LampScene) => api.put<LampScene>(`api/lamp-scenes/${encodeURIComponent(s.id)}`, s),
  delScene: (id: string) => api.del<{ deleted: boolean }>(`api/lamp-scenes/${encodeURIComponent(id)}`), // 409 while a scene uses it
  live: () => api.get<LampLive[]>("api/lamps/live"),
  preview: (levels: Record<string, LampLevel>) => api.post<{ ok: boolean; dry_run: boolean }>("api/lamps/preview", { levels }), // 400 names a lamp in no group
  tryScene: (s: LampScene) => api.post<{ ok: boolean; dry_run: boolean }>("api/lamp-scenes/try", s), // saved or not
  grab: (s: LampScene) => api.post<{ scene: LampScene; unreachable: string[] }>("api/lamp-scenes/grab", s), // nothing is saved
  diff: (s: LampScene) => api.post<LampDiff>("api/lamp-scenes/diff", s), // the stored scene against this draft
};

/** A day's template, changed at once with nothing else about the day. A refusal throws with the server's reason. */
export const planApi = {
  setTemplate: (day: string, body: SetTemplateBody) => api.post<SetTemplateAnswer>(`api/plans/${encodeURIComponent(day)}/template`, body),
  outlook: () => api.get<Record<string, TemplateOutlook>>("api/template-outlook"),
};

/** A named condition switched by hand for a date, for the whole site: `true` on, `false` off, `null` back to its own rules.
 * Answers that date's switches; a refusal (an unknown condition, a date more than a week past) throws with the server's words. */
export const conditionsApi = {
  switch: (id: string, date: string, value: boolean | null) => api.put<{ date: string; by_hand: Record<string, boolean> }>(`api/conditions/${encodeURIComponent(id)}/by-hand`, { date, value }),
};

/** Two ways to check the saved rules against the calendar. Both only read: nothing is decided, saved or sent. */
export const rulesApi = {
  tryEvent: (event: EventToTry) => api.post<TriedEvent>("api/rules/try-event", event),
  coming: () => api.get<ComingMatches>("api/rules/coming"),
};

let storylines: Storyline[] | null = null; // null until they are known
let storylinesAsked = false;
let storylinesFailed = false; // the latest request was not answered with a list
let storylinesRequest = 0; // the latest request: an older one's answer that comes late is not taken
let storylinesRetry: number | undefined;
const STORYLINES_RETRY_MS = 10_000;
const storylineListeners = new Set<() => void>();

/** Reads the app's one list of storylines again: for a page that has just changed one, which need not wait for the server's
 * word of it (`useLive`). A failure is not thrown: the list stays as it was, and is asked for again a little later. */
export async function loadStorylines(): Promise<void> {
  storylinesAsked = true;
  window.clearTimeout(storylinesRetry);
  const mine = ++storylinesRequest;
  try {
    const list = await api.get<Storyline[]>("api/storylines");
    if (mine !== storylinesRequest) return;
    if (!isFirstStoryline && !runningStorylines(list).some((s) => s.id === STORYLINE)) return storylineGone();
    storylines = list;
    storylinesFailed = false;
  } catch (e) {
    console.warn("Could not load the storylines:", e);
    if (mine !== storylinesRequest) return;
    storylinesFailed = true;
    storylinesRetry = window.setTimeout(loadStorylines, STORYLINES_RETRY_MS);
  }
  storylineListeners.forEach((l) => l());
}

function onStorylines(listener: () => void): () => void {
  storylineListeners.add(listener);
  return () => void storylineListeners.delete(listener);
}

/** The site's storylines, the first one first; null until they are known. Asked for once, again when the server says that
 * they changed (`useLive`), and after a failure until there is an answer. One with a `problem` does not run:
 * `runningStorylines` leaves those out. */
export function useStorylines(): Storyline[] | null {
  useEffect(() => {
    if (!storylinesAsked) void loadStorylines();
  }, []);
  return useSyncExternalStore(onStorylines, () => storylines);
}

/** Whether it is known by now if there is more than one storyline: the list is there, or it could not be had. */
export function useStorylinesSettled(): boolean {
  return useSyncExternalStore(onStorylines, () => storylines !== null || storylinesFailed);
}

/** The storylines a page can show. With fewer than two the app says nothing about storylines. */
export function runningStorylines(list: Storyline[] | null): Storyline[] {
  return (list ?? []).filter((s) => !s.problem);
}

/** The name of the storyline shown, on a site with more than one; null on a site with one, and until the list is known. */
export function useShownName(): string | null {
  const list = runningStorylines(useStorylines());
  return list.length < 2 ? null : (list.find((s) => s.id === STORYLINE)?.name ?? null);
}

/** Whether a message or a log line, which names its storyline unless it is the first's or the site's, is this page's. */
export const isOurs = (x: { storyline?: string }) => (x.storyline ?? FIRST) === STORYLINE;

type WsMessage =
  | { type: "status"; status: EngineStatus; storyline?: string }
  | { type: "log"; entry: LogEntry; storyline?: string }
  | { type: "storylines" } // one was added, changed or removed
  | { type: "pong" };

/** Live engine status over the WebSocket, with REST fallback and auto-reconnect: the status of the storyline shown, its
 * log lines (`logs`) and every storyline's (`siteLogs`), newest first. */
export function useLive(): { status: EngineStatus | null; connected: boolean; logs: LogEntry[]; siteLogs: LogEntry[] } {
  const [status, setStatus] = useState<EngineStatus | null>(null);
  const [connected, setConnected] = useState(false);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [siteLogs, setSiteLogs] = useState<LogEntry[]>([]); // kept apart, so a busy storyline does not push this one's lines out
  const retry = useRef(1000);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let closed = false;
    let opened = false;
    let timer: number | undefined;

    api.get<EngineStatus>("api/status").then((s) => setStatus((cur) => cur ?? s)).catch(() => undefined);

    const connect = () => {
      const proto = location.protocol === "https:" ? "wss:" : "ws:";
      const target = proto + "//" + location.host + url("api/ws");
      ws = new WebSocket(target);
      ws.onopen = () => {
        setConnected(true);
        retry.current = 1000;
        if (opened || storylinesFailed) void loadStorylines(); // a change told while this page was cut off was missed
        opened = true;
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data) as WsMessage;
        if (msg.type === "status") {
          if (!isOurs(msg)) return;
          setSiteTimezone(msg.status.timezone);
          setStatus(msg.status);
        } else if (msg.type === "log") {
          const add = (l: LogEntry[]) => [msg.entry, ...l].slice(0, 300);
          setSiteLogs(add);
          if (isOurs(msg)) setLogs(add);
        } else if (msg.type === "storylines") {
          void loadStorylines();
        }
      };
      ws.onclose = () => {
        setConnected(false);
        if (closed) return;
        timer = window.setTimeout(connect, retry.current);
        retry.current = Math.min(retry.current * 2, 15000);
      };
      ws.onerror = () => ws?.close();
    };
    connect();
    const ping = window.setInterval(() => {
      if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "ping" }));
    }, 25000);
    return () => {
      closed = true;
      window.clearInterval(ping);
      if (timer) window.clearTimeout(timer);
      ws?.close();
    };
  }, []);

  return { status, connected, logs, siteLogs };
}

/** An id from the address. A malformed one is taken as written, so it shows as missing rather than breaking the page. */
export function decodeId(s: string): string {
  try {
    return decodeURIComponent(s);
  } catch {
    return s;
  }
}

/** Go to a route: "templates", "templates/<id>", in the storyline shown or in `storyline`, whose page is then loaded
 * afresh. Pages call this rather than the hook below, which only `App` uses. A page that is being left goes nowhere else. */
export function navigate(to: string, storyline = STORYLINE): void {
  if (!loadingAfresh) location.hash = href(to, storyline);
}

type LeaveBlocker = (to: string, storyline: string) => boolean;
let leaveBlocker: LeaveBlocker | null = null;

/**
 * While set, a change of route asks this first: it gets the route being gone to and whose it is, and returns true to
 * stop it. It lives in the router because that is the one place every way out passes through (links, the navigation,
 * `navigate()`, the browser's back button), and its listener is registered before any page mounts.
 */
export function setLeaveBlocker(fn: LeaveBlocker | null): void {
  leaveBlocker = fn;
}

/** How long after a page opens, or a pop-up closes, a press is ignored (see `swallowPresses`). */
export const SETTLE_MS = 500;

let changedAt = -Infinity;

/** A press has just put something else under the pointer (a page opened, a pop-up closed), where the second press of a double-click
 * or double-tap would land on what nobody chose. For SETTLE_MS from now no press reaches anything on the page: the router, whose
 * listeners hear a press before any button, link or row does, swallows it (`useHashRoute`). */
export function swallowPresses(): void {
  changedAt = performance.now();
}

/** Simple hash router: "#/planner", "#/templates/<id>", "#/log?x=1", each with "s/<id>/" before it for another storyline.
 * A change of address to another storyline than the one shown loads the page afresh. */
export function useHashRoute(): { route: string; query: URLSearchParams; navigate: (to: string) => void } {
  const [{ route, query }, setState] = useState(parseAddress);
  useEffect(() => {
    // A row click opens a page whose one-press buttons (Test now, Make default) can sit exactly where the row was, so
    // presses are swallowed after an accepted change of route, as they are after a pop-up closes (`swallowPresses`).
    // The start of a press (`pointerdown`, `mousedown`) is stopped too, because a slider acts on that, not on the
    // click, and the lamp scene page shows sliders from first paint; only `stopPropagation` there, so focus and text
    // selection behave as usual. A change the leave blocker refuses does not count, and nothing is noted at first
    // load, unless the page before this one loaded it for another storyline: the second press may only land here. The
    // page being left takes no press at all.
    if (ARRIVAL) swallowPresses();
    const settling = () => loadingAfresh || performance.now() - changedAt < SETTLE_MS;
    const swallow = (e: MouseEvent) => {
      if (settling()) {
        e.preventDefault();
        e.stopPropagation();
      }
    };
    const swallowStart = (e: Event) => {
      if (settling()) e.stopPropagation();
    };
    const on = (e: HashChangeEvent) => {
      if (loadingAfresh) return;
      // Where this change went counts when that is another storyline, even if something on this page (a Duplicate that has
      // just finished) has changed the address again since.
      const told = parseAddress(e.newURL);
      const next = told.storyline !== STORYLINE ? told : parseAddress();
      if (leaveBlocker?.(next.route, next.storyline)) {
        // Put the old address back; replaceState does not raise another hashchange.
        history.replaceState(null, "", e.oldURL);
        return;
      }
      if (next.storyline !== STORYLINE) {
        loadAfresh(next.route, next.storyline);
        return;
      }
      swallowPresses();
      setState(next);
    };
    window.addEventListener("hashchange", on);
    document.addEventListener("click", swallow, true);
    document.addEventListener("pointerdown", swallowStart, true);
    document.addEventListener("mousedown", swallowStart, true);
    return () => {
      window.removeEventListener("hashchange", on);
      document.removeEventListener("click", swallow, true);
      document.removeEventListener("pointerdown", swallowStart, true);
      document.removeEventListener("mousedown", swallowStart, true);
    };
  }, []);
  return { route, query, navigate };
}

// ------------------------------------------------------------------------- site time
//
// Every clock the planner shows is the building's, not the browser's: a chapter at 07:30 is 07:30
// in the engine's timezone whoever is looking. The timezone arrives with the engine status and is
// remembered so the first paint is right too; until it is known, the wall clock written in the
// backend's ISO strings (which carry the site offset) is used as is.

const TZ_KEY = "cadence.site_tz";
let siteTZ: string | null = (() => {
  try {
    return localStorage.getItem(TZ_KEY);
  } catch {
    return null;
  }
})();
const partsFmt = new Map<string, Intl.DateTimeFormat>();

export function setSiteTimezone(tz: string | null | undefined): void {
  if (!tz || tz === siteTZ) return;
  try {
    new Intl.DateTimeFormat("en-GB", { timeZone: tz }); // throws on an unknown zone
  } catch {
    return;
  }
  siteTZ = tz;
  try {
    localStorage.setItem(TZ_KEY, tz);
  } catch {
    /* private window */
  }
}

/** Date and wall-clock fields of an instant in the site timezone (browser-local when unknown). */
function siteParts(d: Date): { y: number; mo: number; d: number; h: number; m: number; s: number } {
  if (!siteTZ) return { y: d.getFullYear(), mo: d.getMonth() + 1, d: d.getDate(), h: d.getHours(), m: d.getMinutes(), s: d.getSeconds() };
  let f = partsFmt.get(siteTZ);
  if (!f) {
    f = new Intl.DateTimeFormat("en-GB", { timeZone: siteTZ, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
    partsFmt.set(siteTZ, f);
  }
  const v: Record<string, number> = {};
  for (const p of f.formatToParts(d)) if (p.type !== "literal") v[p.type] = Number(p.value);
  return { y: v.year, mo: v.month, d: v.day, h: v.hour % 24, m: v.minute, s: v.second };
}

/** Wall clock of an ISO datetime in site time: via the timezone when known, else as written. */
function wallClock(iso: string): { h: number; m: number; s: number } | null {
  if (siteTZ || /[zZ]$/.test(iso)) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return null;
    return siteParts(d);
  }
  const m = /T(\d{2}):(\d{2})(?::(\d{2}))?/.exec(iso);
  return m ? { h: Number(m[1]), m: Number(m[2]), s: Number(m[3] ?? 0) } : null;
}

// ------------------------------------------------------------------------- formatting helpers

export function fmtTime(iso: string | null | undefined, withSeconds = false): string {
  if (!iso) return "—";
  const w = wallClock(iso);
  if (!w) return iso;
  const hm = String(w.h).padStart(2, "0") + ":" + String(w.m).padStart(2, "0");
  return withSeconds ? hm + ":" + String(w.s).padStart(2, "0") : hm;
}

export function fmtDate(iso: string): string {
  const d = new Date(iso + (iso.length === 10 ? "T12:00:00" : ""));
  return d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
}

/** A calendar's id as the pages write it, without "calendar.". */
export const calendarName = (id: string): string => id.replace(/^calendar\./, "");

export function minutesOfDay(iso: string): number {
  const w = wallClock(iso);
  return w ? w.h * 60 + w.m + w.s / 60 : 0;
}

/** Chapter starts set in the planner land on quarter hours. */
export const SNAP_MINUTES = 15;
export function snapMinute(minutes: number, max = 1440 - SNAP_MINUTES): number {
  return Math.max(0, Math.min(max, Math.round(minutes / SNAP_MINUTES) * SNAP_MINUTES));
}

/** "HH:MM" rounded to the quarter hour; empty stays empty. */
export function snapHHMM(t: string): string {
  const m = /^(\d{1,2}):(\d{2})/.exec(t);
  return m ? hhmm(snapMinute(Number(m[1]) * 60 + Number(m[2]))) : t;
}

export function hhmm(minutes: number): string {
  const m = ((Math.round(minutes) % 1440) + 1440) % 1440;
  return String(Math.floor(m / 60)).padStart(2, "0") + ":" + String(m % 60).padStart(2, "0");
}

/** The longest a day's column is drawn: 36 hours, 24 and the small hours that belong to the day's night. */
export const COLUMN_MAX = 2160;

/** "HH:MM" for a minute counted from the day's own midnight; one on the next calendar day reads "01:00 +1". */
export function hhmmAt(minutes: number): string {
  return hhmm(minutes) + (minutes >= 1440 ? " +1" : "");
}

export function todayISO(): string {
  const w = siteParts(new Date());
  return w.y + "-" + String(w.mo).padStart(2, "0") + "-" + String(w.d).padStart(2, "0");
}

export function addDays(iso: string, n: number): string {
  const d = new Date(iso + "T12:00:00");
  d.setDate(d.getDate() + n);
  return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** When a template last ran, for the Templates table and Inspect. The day is the building's, from the run's own date; the time is `fmtTime`. */
export function describeRunWhen(run: TemplateRun | undefined, withTime: "recent" | "always"): string {
  if (!run) return "Not yet";
  const today = todayISO();
  const recent = run.date === today || run.date === addDays(today, -1);
  const day = run.date === today ? "Today" : run.date === addDays(today, -1) ? "Yesterday" : `${Number(run.date.slice(8, 10))} ${MONTHS[Number(run.date.slice(5, 7)) - 1] ?? ""}`.trim() + (run.date.slice(0, 4) === today.slice(0, 4) ? "" : " " + run.date.slice(0, 4));
  return withTime === "always" || recent ? `${day} ${fmtTime(run.at)}` : day;
}

/** What picked the template for that run. A word this version does not know is shown as it came. */
export function describeVia(run: TemplateRun): string {
  switch (run.via) {
    case "default":
      return "Default template";
    case "rule":
      return run.why ? `Rule: ${run.why}` : "A rule";
    case "chosen":
      return "Chosen for the day";
    case "away":
      return "Away mode";
    default:
      return run.via;
  }
}

/** `text` with a capital, to begin a sentence. */
export const capital = (text: string): string => text.charAt(0).toUpperCase() + text.slice(1);

export function slug(s: string): string {
  return s
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 40) || "item";
}

const ID_MAX = 64; // the longest id the server takes
/** What sets an id apart from others of the same name: "_" and the time. */
const timeSuffix = () => "_" + Date.now().toString(36);

/** An id for something new called `name`: its `slug`, with the time after it when the id is in `taken`. Ids are unique
 * across the site, so in another storyline than the first it starts with that one's. `newCopyId` always has the time. */
export function newId(name: string, taken: Iterable<string>): string {
  const id = idBase(name);
  return new Set(taken).has(id) ? id + timeSuffix() : id;
}

/** An id for a duplicate of something called `name`. */
export function newCopyId(name: string): string {
  return idBase(name + " copy") + timeSuffix();
}

/** The storyline's part and the name's, the name cut so that a time after it still fits. */
function idBase(name: string): string {
  const storyline = isFirstStoryline ? "" : STORYLINE + "_";
  return storyline + slug(name).slice(0, ID_MAX - storyline.length - timeSuffix().length);
}

export function describeStart(
  s: { kind: StartKind; time?: string | null; sun_event?: string | null; elevation?: number | null; direction?: string; offset_minutes?: number; earliest?: string | null; latest?: string | null; entity_id?: string | null; to_state?: string },
  groups?: { id: string; name: string }[],
): string {
  if (s.kind === "clock") return s.time ?? "--:--";
  if (s.kind === "sun") {
    const off = s.offset_minutes ? ` ${s.offset_minutes > 0 ? "+" : ""}${s.offset_minutes} min` : "";
    if (s.sun_event === "elevation" || (!s.sun_event && s.elevation != null)) return `sun ${s.elevation ?? 0}° ${s.direction ?? "setting"}${off}`;
    return `${s.sun_event ?? "sunset"}${off}`;
  }
  const hard = s.latest ? `${s.latest}` : "";
  const early = s.earliest ? ` or from ${s.earliest}` : "";
  const ref = s.entity_id ?? "sensor";
  const g = ref.startsWith("group:") ? groups?.find((x) => x.id === ref.slice(6)) : undefined;
  const who = g ? g.name : ref.replace(/^binary_sensor\./, "");
  const what = s.kind === "asleep" ? "when asleep" : s.kind === "motion" ? "on motion" : `when ${who} ${s.to_state ?? "on"}`;
  return hard ? `${hard}${early} ${what}` : `${what}${s.earliest ? ` (from ${s.earliest})` : ""}`;
}
