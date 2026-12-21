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
