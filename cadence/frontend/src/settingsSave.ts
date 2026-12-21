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

const TAB_OF: Record<string, SettingsTab> = {
  dry_run: "general",
  hold_mode: "general",
  hold_timeout_minutes: "general",
  lutron_fade: "general",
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
};

/** The tabs holding an edit that is not saved: each setting belongs to one tab (the weather entity, which sits inside
 *  `sky`, to System), and is compared as Settings' `dirty` compares the whole draft. */
export function changedTabs(loaded: Settings, draft: Settings): Set<SettingsTab> {
  const out = new Set<SettingsTab>();
  const differ = (a: unknown, b: unknown) => JSON.stringify(a) !== JSON.stringify(b);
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
