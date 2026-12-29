import type { Settings } from "./types";

/** The Settings page's tabs, in their order. Each has its own route: `#/settings` for General, else `#/settings/<path>`. */
export type SettingsTab = "general" | "auto" | "away" | "light" | "sensors" | "system";

export const SETTINGS_TABS: { id: SettingsTab; path: string; label: string }[] = [
  { id: "general", path: "", label: "General" },
  { id: "auto", path: "auto", label: "Auto mode" },
  { id: "away", path: "away", label: "Away" },
  { id: "light", path: "light", label: "Light levels" },
  { id: "sensors", path: "sensors", label: "Sensors" },
  { id: "system", path: "system", label: "System" },
];

/** The tab a route under `settings/` names; a route that names none shows General. */
export function tabFromPath(path: string): SettingsTab {
  return SETTINGS_TABS.find((t) => t.path !== "" && t.path === path)?.id ?? "general";
}

const differ = (a: unknown, b: unknown) => JSON.stringify(a) !== JSON.stringify(b);

// A new `Settings` key must be added here, or its tab shows no dot. Typed so that a key left out fails `npm run typecheck`:
// it must cover every `Settings` key but the ones the page does not show.
type NotShown = "rules" | "default_template_id" | "rule_scan_until" | "site_name" | "schema_version" | "hold_mode" | "hold_timeout_minutes";
const TAB_OF: Record<Exclude<keyof Settings, NotShown>, SettingsTab> = {
  dry_run: "general",
  default_chapter: "general",
  lutron_fade: "general",
  resend_after_minutes: "general",
  resend_left_alone: "general",
  override_grace_seconds: "general",
  tick_seconds: "general",
  auto_source: "auto",
  auto_entity: "auto",
  auto_schedule: "auto",
  away: "away",
  sky: "light",
  sensor_groups: "sensors",
  motion_entity: "sensors",
  asleep_entity: "sensors",
  spotify_entity: "system",
  calendars: "system",
  named_conditions: "system",
};

/** The settings each storyline keeps for itself; every other one is the whole site's. The server decides this: it is
 *  `STORYLINE_FIELDS` in `backend/cadence/models.py`, and this list must be the same. */
const STORYLINE_FIELDS: readonly (keyof Settings)[] = [
  "default_template_id",
  "default_chapter",
  "rules",
  "rule_scan_until",
  "auto_source",
  "auto_schedule",
  "auto_entity",
  "motion_entity",
  "asleep_entity",
  "away",
  "lutron_fade",
  "hold_mode",
  "hold_timeout_minutes",
  "override_grace_seconds",
  "resend_after_minutes",
  "resend_left_alone",
];

/** Whether a setting is each storyline's own rather than the whole site's. */
export const isStorylineField = (key: keyof Settings) => STORYLINE_FIELDS.includes(key);

/** The fields inside each page's Fine tuning fold. Settings' JSX shows exactly these in the fold; keep the two in step. */
export const FINE_FIELDS = {
  general: ["override_grace_seconds", "tick_seconds"] as const,
  light: ["dark_elevation", "light_elevation", "window_elevation", "smooth_minutes", "min_stay_minutes", "quiet_end_minutes", "stale_minutes"] as const,
};

/** Whether anything inside a tab's Fine tuning fold differs from what was loaded. */
export function foldChanged(tab: keyof typeof FINE_FIELDS, loaded: Settings, draft: Settings): boolean {
  if (tab === "general") return FINE_FIELDS.general.some((k) => differ(loaded[k], draft[k]));
  return FINE_FIELDS.light.some((k) => differ(loaded.sky?.[k], draft.sky?.[k]));
}

/** The tabs holding an edit that is not saved: each setting belongs to one tab (the weather entity, which sits inside
 *  `sky`, to System), and is compared as Settings' `dirty` compares the whole draft. */
export function changedTabs(loaded: Settings, draft: Settings): Set<SettingsTab> {
  const out = new Set<SettingsTab>();
  for (const [key, tab] of Object.entries(TAB_OF)) {
    if (key === "sky") {
      const { weather_entity: lw, ...lrest } = loaded.sky ?? ({} as Settings["sky"]);
      const { weather_entity: dw, ...drest } = draft.sky ?? ({} as Settings["sky"]);
      if (differ(lrest, drest)) out.add("light");
      if (differ(lw, dw)) out.add("system");
    } else if (differ((loaded as unknown as Record<string, unknown>)[key], (draft as unknown as Record<string, unknown>)[key])) out.add(tab);
  }
  return out;
}

type Rec = Record<string, unknown>;

/** What Save sends: the settings as stored now, with only what was changed on this page laid on top.
 *  Settings is one of several places that write the settings document (Templates writes the rules, the default and the
 *  cut-off; a chapter's light levels pop-up writes `sky.levels`), so a save must not send back what it did not change.
 *  "Changed" is the draft against what the page loaded: each top-level field, and inside `sky` and `away` each field.
 *  Settings never sends `rules`, `default_template_id` or `rule_scan_until`. */
export function settingsToSave(loaded: Settings, draft: Settings, stored: Settings): Settings {
  const out: Rec = { ...(stored as unknown as Rec) };
  const l = loaded as unknown as Rec;
  const d = draft as unknown as Rec;
  const st = stored as unknown as Rec;
  for (const key of Object.keys(d)) {
    if (["rules", "default_template_id", "rule_scan_until", "sky", "away"].includes(key)) continue;
    if (key in st && differ(l[key], d[key])) out[key] = d[key];
  }
  for (const key of ["sky", "away"] as const) {
    const dv = d[key] as Rec | undefined | null;
    const lv = l[key] as Rec | undefined | null;
    const sv = st[key] as Rec | undefined | null;
    if (!dv || !differ(lv, dv)) continue;
    if (!sv || !lv) {
      if (key === "away" || sv) out[key] = dv;
      continue;
    }
    const merged: Rec = { ...sv };
    for (const f of Object.keys(dv)) if (f in sv && differ(lv[f], dv[f])) merged[f] = dv[f];
    out[key] = merged;
  }
  return out as unknown as Settings;
}
