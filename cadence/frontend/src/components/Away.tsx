import { mdiHomeExportOutline } from "@mdi/js";
import { fmtDate, fmtTime } from "../api";
import type { AwayStatus } from "../types";

export const AWAY_ICON = mdiHomeExportOutline;

/** "Sun, Dec 27", or "Sun, Dec 20 to Sun, Jan 4". */
export function awayRange(p: { start: string; end: string }): string {
  return p.start === p.end ? fmtDate(p.start) : `${fmtDate(p.start)} to ${fmtDate(p.end)}`;
}

/**
 * Away mode for the tablet and the Now page: until when, and (while a period runs) where the building
 * stands. Null when there is nothing to say: Away is older than the backend, not running and not planned.
 */
export function awayText(a: AwayStatus | null | undefined): { title: string; sub: string | null } | null {
  if (!a) return null;
  if (!a.active) {
    const next = a.periods[0];
    return next ? { title: `Away from ${fmtDate(next.start)} to ${fmtDate(next.end)}`, sub: null } : null;
  }
  const title = a.period ? `Away until ${fmtDate(a.period.end)}` : "Away";
  if (a.state === "returning") {
    const left = a.fade_ends_at ? Math.max(1, Math.ceil((Date.parse(a.fade_ends_at) - Date.now()) / 60000)) : null;
    return { title, sub: left ? `Going back to away lights · ${left} min left` : "Going back to away lights" };
  }
  if (a.state === "visit") {
    if (a.sensor_active) return { title, sub: a.normal_template ? `Someone is here · ${a.normal_template}` : "Someone is here" };
    if (a.sensor_down) return { title, sub: "Sensors unavailable · staying as it is" };
    return { title, sub: a.back_at ? `Someone was here · away lights at ${fmtTime(a.back_at)}` : "Someone was here" };
  }
  return { title, sub: "Away lights on" };
}
