import { mdiBookmarkMultipleOutline, mdiBookOpenPageVariantOutline, mdiCalendarMonthOutline, mdiCogOutline, mdiHistory, mdiHomeAssistant, mdiLampOutline, mdiLightningBoltOutline, mdiPaletteOutline, mdiPlayCircleOutline, mdiThemeLightDark } from "@mdi/js";
import { useEffect, useState } from "react";
import { ARRIVAL, boot, capital, href, useHashRoute, useLive } from "./api";
import { howOff, stateOf } from "./components/CadenceSwitch";
import { StorylineSwitch } from "./components/StorylineSwitch";
import { Chip, Icon, Toaster, toast } from "./components/ui";
import { Chapters } from "./pages/Chapters";
import { Lamps } from "./pages/Lamps";
import { Log } from "./pages/Log";
import { Now } from "./pages/Now";
import { Planner } from "./pages/Planner";
import { Scenes } from "./pages/Scenes";
import { SettingsPage } from "./pages/Settings";
import { Templates } from "./pages/Templates";

const NAV: { route: string; label: string; icon: string }[] = [
  { route: "now", label: "Now", icon: mdiPlayCircleOutline },
  { route: "planner", label: "Planner", icon: mdiCalendarMonthOutline },
  { route: "templates", label: "Templates", icon: mdiBookOpenPageVariantOutline },
  { route: "chapters", label: "Chapters", icon: mdiBookmarkMultipleOutline },
  { route: "scenes", label: "Scenes", icon: mdiPaletteOutline },
  { route: "lamps", label: "Lamps", icon: mdiLampOutline },
  { route: "settings", label: "Settings", icon: mdiCogOutline },
  { route: "log", label: "Activity", icon: mdiHistory },
];

function useTheme(): [string, () => void] {
  const [theme, setTheme] = useState<string>(() => localStorage.getItem("cadence.theme") || "light");
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("cadence.theme", theme);
  }, [theme]);
  return [theme, () => setTheme(theme === "light" ? "dark" : "light")];
}

export default function App() {
  const { route } = useHashRoute();
  const live = useLive();
  const st = live.status;
  const [theme, toggleTheme] = useTheme();
  useEffect(() => {
    if (ARRIVAL === "removed") toast("That storyline was removed");
    if (ARRIVAL === "not_started") toast("That storyline could not be started: see Activity", true);
  }, []);

  // The first part of the route picks the page; the rest is the page's own ("templates/<id>").
  const [page, ...rest] = route.split("/");
  const isPlanner = page === "planner";
  const current = NAV.some((n) => n.route === page) ? page : "now";
  // On a phone the tab strip slides sideways: keep the chosen tab in view.
  useEffect(() => {
    const strip = document.querySelector<HTMLElement>(".tabbar");
    const on = strip?.querySelector<HTMLElement>("a.on");
    if (!strip || !on || strip.scrollWidth <= strip.clientWidth) return;
    const tab = on.getBoundingClientRect();
    const box = strip.getBoundingClientRect();
    if (tab.left < box.left || tab.right > box.right) strip.scrollLeft += tab.left - box.left - (box.width - tab.width) / 2;
  }, [current]);

  // One chip summarising the engine, like "1 offline" on the sheets.
  const stands = st && stateOf(st);
  const chip = !stands ? (
    <Chip tone={live.connected ? undefined : "warn"}>{live.connected ? "connecting…" : "offline"}</Chip>
  ) : stands.state === "off" ? (
    <Chip>{capital(howOff(stands.paused))}</Chip>
  ) : stands.state === "hold" ? (
    <Chip tone="warn">Holding</Chip>
  ) : (
    <Chip tone="on">{st.dry_run ? "Running · dry run" : "Running"}</Chip>
  );

  const link = (n: (typeof NAV)[number], cls: string) => (
    <a key={n.route} href={href(n.route)} className={cls + (current === n.route ? " on" : "")} aria-current={current === n.route ? "page" : undefined}>
      <Icon path={n.icon} />
      <span className="nav-name">{n.label}</span>
    </a>
  );

  return (
    <div className="app">
      <aside className="side">
        <div className="side-head">
          <span className="side-title">Cadence</span>
          {chip}
        </div>
        <StorylineSwitch page={current} />
        <nav>{NAV.map((n) => link(n, "nav-item"))}</nav>
        <div className="side-spacer" />
        <nav>
          <button type="button" className="nav-item" onClick={toggleTheme}>
            <Icon path={mdiThemeLightDark} />
            <span className="nav-name">{theme === "dark" ? "Dark" : "Light"} theme</span>
          </button>
        </nav>
        <div className="mini" title={st ? (st.ha_connected ? "Connected to Home Assistant" : "Home Assistant is not reachable") : "Waiting for the engine"}>
          <span className={"mini-ic " + (st ? (st.ha_connected ? (st.dry_run ? "warn" : "ok") : "bad") : "")}>
            <Icon path={st?.dry_run ? mdiLightningBoltOutline : mdiHomeAssistant} />
          </span>
          <span className="mini-text">
            <span>{st ? (st.ha_connected ? (st.dry_run ? "Dry run" : "Live control") : "HA offline") : "Connecting"}</span>
            <small>
              v{boot.version}
              {boot.user ? ` · ${boot.user.name}` : ""}
            </small>
          </span>
        </div>
      </aside>

      <main className="content">
        <div className="topbar">
          <span className="side-title">Cadence</span>
          <StorylineSwitch page={current} />
          {chip}
          <button type="button" className="icon-btn sm" onClick={toggleTheme} aria-label="Toggle light / dark">
            <Icon path={mdiThemeLightDark} />
          </button>
        </div>
        {current === "now" && <Now live={live} />}
        {isPlanner && <Planner live={live} />}
        {current === "templates" && <Templates path={rest.join("/")} />}
        {current === "chapters" && <Chapters path={rest.join("/")} />}
        {current === "scenes" && <Scenes path={rest.join("/")} />}
        {current === "lamps" && <Lamps path={rest.join("/")} />}
        {current === "settings" && <SettingsPage live={live} path={rest.join("/")} />}
        {current === "log" && <Log live={live} />}
        <nav className="tabbar">{NAV.map((n) => link(n, ""))}</nav>
      </main>
      <Toaster />
    </div>
  );
}
