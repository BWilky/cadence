import {
  mdiAccountOutline,
  mdiAlertCircleOutline,
  mdiCalendarRange,
  mdiClose,
  mdiCogOutline,
  mdiConnection,
  mdiContentCopy,
  mdiContentSave,
  mdiFilterOutline,
  mdiGoogle,
  mdiGroup,
  mdiHandBackRightOutline,
  mdiKeyOutline,
  mdiLayersOutline,
  mdiLightbulbOnOutline,
  mdiLightningBoltOutline,
  mdiMotionSensor,
  mdiPackageVariantClosed,
  mdiPlus,
  mdiPowerPlugOutline,
  mdiRestoreAlert,
  mdiRobotOutline,
  mdiShieldCheckOutline,
  mdiWeatherSunny,
} from "@mdi/js";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { STORYLINE, api, awayApi, boot, fmtDate, href, isFirstStoryline, navigate, runningStorylines, slug, todayISO, useStorylines, type useLive } from "../api";
import { AWAY_ICON, awayRange } from "../components/Away";
import { SensorRef, invalidateSensorGroups, levelName } from "../components/SensorRef";
import { SkyLevelsEditor, SkyNow, levelsInOrder } from "../components/SkyLevels";
import { WindowsEditor } from "../components/StartEditor";
import { Storylines, Whose } from "../components/Storylines";
import { TimeoutBands, timeoutsProblem } from "../components/TimeoutBands";
import { AddCondition, ConditionRow, emptyCondition, invalidateNamedConditions } from "../components/RuleEditor";
import { useUnsavedGuard } from "../components/unsaved";
import { Btn, Chip, Confirm, DefaultSelect, Disclosure, EntityPicker, Field, Icon, IconBtn, Loading, NumberInput, Page, Row, Section, Segmented, Toggle, UnsavedDot, toast, useEntities } from "../components/ui";
import { SETTINGS_TABS, changedTabs, foldChanged, settingsToSave, tabFromPath, type SettingsTab } from "../settingsSave";
import type { AwayConfig, AwayResult, AwayStatus, ChapterDef, NamedCondition, RuleCondition, SensorGroup, Settings, Template } from "../types";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const NO_AWAY: AwayConfig = { template_id: null, sensor: null, timeouts: [], fade_back_minutes: 10 };
const FINE_TUNING = { title: "Fine tuning", note: "Timings and thresholds that rarely need changing." };

/** Settings, as six tabs chosen by the route (`settings/<tab>`). One draft of the whole settings document lives here,
 *  above the tabs, so switching tab keeps the edits; Save and Discard act on all of them at once. */
export function SettingsPage({ live, path }: { live: ReturnType<typeof useLive>; path: string }) {
  const [s, setS] = useState<Settings | null>(null);
  const [orig, setOrig] = useState<Settings | null>(null);
  const [discards, setDiscards] = useState(0); // counts Discard presses: what the conditions editor keeps aside goes with them
  const [templates, setTemplates] = useState<Template[]>([]);
  const [chapters, setChapters] = useState<ChapterDef[] | null>(null); // for the default's picker; null: not known (the request failed)
  const [seeds, setSeeds] = useState<{ name: string; title: string; description: string }[]>([]);
  const [saving, setSaving] = useState(false);
  const ownDry = useStorylines()?.find((x) => x.id === STORYLINE)?.dry_run; // the first's is the site's switch
  const tab = tabFromPath(path);
  const strip = useRef<HTMLDivElement>(null);
  const pressedTab = useRef(false); // set by a press on the strip, read once by the effect below

  const load = async () => {
    const [st, t, c, sd] = await Promise.all([
      api.get<Settings>("api/settings"),
      api.get<Template[]>("api/templates"),
      // For one picker: its failure must not block the page, and the console says why the chapters are not there.
      api.get<ChapterDef[]>("api/chapters").catch((e) => {
        console.warn("Could not load the chapters:", e);
        return null;
      }),
      isFirstStoryline ? api.get<typeof seeds>("api/seeds") : [],
    ]);
    setS(st);
    setOrig(st);
    invalidateNamedConditions(st.named_conditions ?? []);
    setTemplates(t);
    setChapters(c);
    setSeeds(sd);
  };
  useEffect(() => {
    load().catch((e) => toast(e.message, true));
  }, []);

  const dirty = !!s && JSON.stringify(s) !== JSON.stringify(orig);
  const guard = useUnsavedGuard(dirty, "Settings", (to) => to === "settings" || to.startsWith("settings/"));
  const changed = s && orig ? changedTabs(orig, s) : new Set<SettingsTab>();
  // The strip is drawn afresh for each tab (the page is keyed by its route): bring the chosen tab into view in it,
  // which matters when the strip is wider than a phone and the tab is one of the last. A dot widens a tab, so this
  // also runs when the set of dotted tabs changes. After a press on the strip the new strip has no focus: put it
  // back on the chosen tab (never on first load, nor when the change did not come from the strip).
  const dotted = [...changed].join(",");
  useLayoutEffect(() => {
    const box = strip.current?.closest<HTMLElement>(".content-sub");
    const on = strip.current?.querySelector<HTMLElement>(".tab.on");
    if (!box || !on) return;
    const b = box.getBoundingClientRect();
    const r = on.getBoundingClientRect();
    const pad = 16;
    if (r.left < b.left + pad) box.scrollLeft -= b.left + pad - r.left;
    else if (r.right > b.right - pad) box.scrollLeft += r.right - (b.right - pad);
    if (pressedTab.current) {
      pressedTab.current = false;
      if (!document.activeElement || document.activeElement === document.body) on.focus({ preventScroll: true });
    }
  }, [path, dotted]);
  const save = async () => {
    if (!s || !orig) return;
    const problem = timeoutsProblem(s.away?.timeouts ?? []);
    if (problem) {
      toast(`Away: ${problem}`, true);
      if (tab !== "away") navigate("settings/away");
      return;
    }
    const sky = levelsInOrder(s.sky);
    if (typeof sky === "string") {
      toast(`Light levels: ${sky}`, true);
      if (tab !== "light") navigate("settings/light");
      return;
    }
    setSaving(true);
    try {
      const stored = await api.get<Settings>("api/settings");
      const out = settingsToSave(orig, withConditionIds(s, stored), stored);
      // Tidy only what was changed here; the rest is as stored.
      if (out.sky && JSON.stringify(orig.sky?.levels) !== JSON.stringify(s.sky.levels)) out.sky = { ...out.sky, levels: sky.levels };
      if (out.away && JSON.stringify(orig.away?.timeouts) !== JSON.stringify(s.away?.timeouts)) {
        out.away = { ...out.away, timeouts: [...out.away.timeouts].sort((a, b) => a.start.localeCompare(b.start)) };
      }
      const r = await api.put<Settings>("api/settings", out);
      setS(r);
      setOrig(r);
      invalidateSensorGroups(r.sensor_groups ?? [], r.sky);
      invalidateNamedConditions(r.named_conditions ?? []);
      toast("Settings saved");
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setSaving(false);
    }
  };
  // Says what went wrong and rethrows, so that `guard.ask` knows the import failed and puts the guard back on.
  const importSeed = async (name: string, replace: boolean) => {
    try {
      const r = await api.post<{ scenes: number; templates: number }>("api/seeds/import", { name, replace });
      toast(`Imported ${r.scenes} scenes, ${r.templates} templates`);
      await load();
    } catch (e) {
      toast((e as Error).message, true);
      throw e;
    }
  };

  const actions = (
    <>
      {dirty ? (
        <Btn
          variant="ghost"
          sm
          onClick={() => {
            setS(orig);
            setDiscards((n) => n + 1);
          }}
        >
          Discard
        </Btn>
      ) : null}
      <Btn variant="primary" disabled={!dirty || saving} icon={mdiContentSave} onClick={save}>
        Save settings
      </Btn>
    </>
  );

  const tabs = (
    <div ref={strip}>
      <Segmented<SettingsTab>
        value={tab}
        options={SETTINGS_TABS.map((t) => ({
          value: t.id,
          label: (
            <>
              {t.label}
              {changed.has(t.id) ? <UnsavedDot /> : null}
            </>
          ),
        }))}
        onChange={(id) => {
          const t = SETTINGS_TABS.find((x) => x.id === id)!;
          pressedTab.current = id !== tab;
          navigate("settings" + (t.path ? "/" + t.path : ""));
        }}
      />
    </div>
  );
  const view = "v:" + path;

  if (!s)
    return (
      <Page key={view} narrow title="Settings" icon={mdiCogOutline} actions={actions} sub={tabs}>
        <Loading />
      </Page>
    );

  // The status says dry run whichever switch it comes from. Another storyline may be in one of its own, and is not told apart
  // from the add-on's until that is known to be off.
  const addonDry = live.status?.dry_run && !s.dry_run && (isFirstStoryline || ownDry === false);
  const isBool = (e: { entity_id: string }) => e.entity_id.startsWith("binary_sensor.") || e.entity_id.startsWith("input_boolean.");
  const away = s.away ?? NO_AWAY;
  const setAway = (patch: Partial<AwayConfig>) => setS({ ...s, away: { ...away, ...patch } });
  const awayDirty = JSON.stringify(s.away) !== JSON.stringify(orig?.away);

  return (
    <Page key={view} narrow title="Settings" icon={mdiCogOutline} actions={actions} sub={tabs}>
      {guard.dialog}
      {tab === "general" ? (
        <>
          <Section icon={mdiShieldCheckOutline} title="Safety" actions={<Whose of="dry_run" />}>
            <Toggle
              checked={s.dry_run}
              onChange={(v) => setS({ ...s, dry_run: v })}
              label="Dry run (log actions, don't send them)"
              help="The add-on's own Dry run option is a second guard: while it is on in the add-on configuration, nothing is sent even if this is off."
              color="warn"
              icon={mdiLightningBoltOutline}
              tone={s.dry_run ? "warn" : undefined}
            />
            {addonDry ? (
              <div className="sub" style={{ background: "color-mix(in srgb, var(--warn) 18%, transparent)" }}>
                <div className="row">
                  <Icon path={mdiAlertCircleOutline} className="muted" />
                  <span className="text-xs">The add-on option is currently forcing dry run. Turn it off under Settings → Add-ons → Cadence → Configuration to go live.</span>
                </div>
              </div>
            ) : null}
            {!isFirstStoryline && ownDry ? (
              <p className="help">
                This storyline is also in a dry run of its own. Its switch is under{" "}
                <a className="link" href={href("settings/system")}>
                  System → Storylines
                </a>
                .
              </p>
            ) : null}
          </Section>

          <Section icon={mdiHandBackRightOutline} title="Behaviour" actions={<Whose of="lutron_fade" />}>
            <Toggle
              checked={s.lutron_fade ?? true}
              onChange={(v) => setS({ ...s, lutron_fade: v })}
              label="Fade Lutron scenes and lamps over each chapter's fade time"
              help="Without the Lutron Scene Fade integration, or with this off, a keypad scene fires with the fade programmed on its button, and lamps take their levels at once."
              icon={mdiLightbulbOnOutline}
            />
            <Row
              compact
              icon={mdiRestoreAlert}
              tone={s.resend_after_minutes != null ? "on" : undefined}
              title="Send the look again after an outage"
              sub="If Cadence was stopped or cut off from Home Assistant for longer than this, it sends the running chapter's look again when it is back. Lights left alone after a change by hand are not touched, unless the switch below is on."
              right={
                <span className="minutes">
                  <NumberInput value={s.resend_after_minutes} onChange={(v) => setS({ ...s, resend_after_minutes: v })} min={1} width={72} placeholder="off" label="Send the look again after an outage of more than this many minutes; empty is off" />
                  minutes
                </span>
              }
            />
            <Toggle
              checked={s.resend_left_alone ?? false}
              onChange={(v) => setS({ ...s, resend_left_alone: v })}
              disabled={s.resend_after_minutes == null}
              label="And set right the lights that are left alone"
              help={
                s.resend_after_minutes == null
                  ? "Give a number of minutes above first."
                  : "For a power cut: when Cadence itself was stopped for longer than that, the lamps of a group that is left alone get the look too, however they come back. What somebody had set by then is forgotten; what they change once Cadence has seen the light again is left alone."
              }
              icon={mdiPowerPlugOutline}
            />
          </Section>

          <Section
            icon={mdiLayersOutline}
            title="Default beneath every day"
            actions={<Whose of="default_chapter" />}
            intro="Runs whenever no chapter does: beneath every template that picks no default of its own, and all day on a day with no chapters. Its music is not used."
          >
            <DefaultSelect label="Default beneath every day" value={s.default_chapter} none="None" chapters={chapters} onChange={(id) => setS({ ...s, default_chapter: id })} />
          </Section>

          {/* The fields in this fold are listed in FINE_FIELDS (settingsSave.ts), which drives the dot: keep them in step. */}
          <Disclosure {...FINE_TUNING} dot={!!orig && foldChanged("general", orig, s)}>
            <div className="fields">
              <Field label={<>LED grace (s)<Whose of="override_grace_seconds" /></>}>
                <NumberInput value={s.override_grace_seconds} onChange={(v) => setS({ ...s, override_grace_seconds: v ?? 120 })} min={10} />
              </Field>
              <Field label={<>Tick (s)<Whose of="tick_seconds" /></>}>
                <NumberInput value={s.tick_seconds} onChange={(v) => setS({ ...s, tick_seconds: v ?? 15 })} min={5} max={120} />
              </Field>
            </div>
            <p className="help">LED grace: keypad LED changes this soon after Cadence fires a scene are treated as Cadence's own (extended automatically by each chapter's fade time).</p>
          </Disclosure>
        </>
      ) : null}

      {tab === "auto" ? (
        <Section icon={mdiRobotOutline} title="Auto mode" actions={<Whose of="auto_source" />} intro='Cadence only drives the building while auto mode is active. Combine the weekly schedule with an external Home Assistant entity (for example a template binary_sensor for "building occupied").'>
          <div className="form-grid">
            <Field label="Auto is active when">
              <select className="select sm w-full" value={s.auto_source} onChange={(e) => setS({ ...s, auto_source: e.target.value as Settings["auto_source"] })}>
                <option value="either">schedule OR entity says so</option>
                <option value="schedule">the weekly schedule says so</option>
                <option value="entity">the entity is on</option>
                <option value="always">always</option>
              </select>
            </Field>
            <Field label="External auto entity">
              <EntityPicker value={s.auto_entity} onChange={(v) => setS({ ...s, auto_entity: v })} filter={(e) => isBool(e) || e.entity_id.startsWith("switch.")} placeholder="binary_sensor / input_boolean…" />
            </Field>
          </div>
          <div className="form-grid">
            {DAYS.map((d, i) => (
              <Field key={d} label={d}>
                <WindowsEditor value={s.auto_schedule.windows[String(i)] ?? []} onChange={(w) => setS({ ...s, auto_schedule: { windows: { ...s.auto_schedule.windows, [String(i)]: w } } })} />
              </Field>
            ))}
          </div>
          <div>
            <Btn
              sm
              variant="ghost"
              icon={mdiContentCopy}
              onClick={() => {
                const mon = s.auto_schedule.windows["0"] ?? [];
                setS({ ...s, auto_schedule: { windows: Object.fromEntries(DAYS.map((_, i) => [String(i), mon])) } });
              }}
            >
              Copy Monday to every day
            </Btn>
          </div>
        </Section>
      ) : null}

      {tab === "away" ? (
        <Section
          icon={AWAY_ICON}
          title="Away mode"
          actions={<Whose of="away" />}
          intro={
            isFirstStoryline
              ? "For the days of an away period the building runs the Away template while it is empty. When the sensor sees someone the day's own template takes over, and the away lights fade back once it has been quiet."
              : "Away periods are the whole site's. For their days this storyline runs its Away template while its sensor sees nobody; when it sees someone the day's own template takes over, and the away lights fade back once it has been quiet. Without an Away template this storyline runs as usual."
          }
        >
          <div className="form-grid">
            <Field label="Away template" help="Runs while the building is empty. Keep it minimal.">
              <select className="select sm w-full" value={away.template_id ?? ""} onChange={(e) => setAway({ template_id: e.target.value || null })}>
                <option value="">Choose a template…</option>
                {templates.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Sensor" help="A sensor or a sensor group (Sensors tab). A new group can be chosen once it is saved. Any activity counts as someone being there.">
              <SensorRef value={away.sensor} onChange={(v) => setAway({ sensor: v })} />
            </Field>
            <Field label="Fade back over (minutes)" help="How long the change back to the away lights takes.">
              <NumberInput value={away.fade_back_minutes} min={0} step={1} onChange={(v) => setAway({ fade_back_minutes: v ?? 0 })} />
            </Field>
          </div>
          <Field label="Quiet time before the away lights return" help="Each row applies from its start time until the next row's; the last one runs past midnight.">
            <TimeoutBands value={away.timeouts} onChange={(timeouts) => setAway({ timeouts })} minutes={60} />
          </Field>
          <AwayPeriods live={live.status?.away} saved={orig} unsaved={awayDirty} />
        </Section>
      ) : null}

      {tab === "light" ? (
        <>
          <Section
            icon={mdiWeatherSunny}
            title="Light levels"
            actions={<Whose of="sky" />}
            intro="Cadence picks each chapter's look from how light it is outside. A level begins at one reading and is fully reached at another; between the two the look does not change in the daytime, so a passing cloud is ignored."
          >
            <div className="form-grid">
              <Field label="Lux sensor">
                <EntityPicker value={s.sky.lux_entity} onChange={(v) => setS({ ...s, sky: { ...s.sky, lux_entity: v } })} domain="sensor" filter={(e) => e.device_class === "illuminance" || /lux|illum/i.test(e.entity_id + e.name)} />
              </Field>
              <Field label="Without a sensor use">
                <select className="select sm" value={s.sky.no_sensor_level} onChange={(e) => setS({ ...s, sky: { ...s.sky, no_sensor_level: e.target.value } })}>
                  {s.sky.levels.slice(1).map((lv) => (
                    <option key={lv.key} value={lv.key}>
                      {levelName(lv)}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            <SkyLevelsEditor sky={s.sky} onChange={(sky) => setS({ ...s, sky })} />
            {live.status ? <SkyNow sky={live.status.sky} /> : null}
          </Section>

          {/* The fields in this fold are listed in FINE_FIELDS (settingsSave.ts), which drives the dot: keep them in step. */}
          <Disclosure {...FINE_TUNING} dot={!!orig && foldChanged("light", orig, s)} right={<Whose of="sky" />}>
            <div className="fields">
              <Field label="Dark below sun °">
                <NumberInput value={s.sky.dark_elevation} onChange={(v) => setS({ ...s, sky: { ...s.sky, dark_elevation: v ?? -3 } })} step={0.5} />
              </Field>
              <Field label="Light by sun ° (no sensor)">
                <NumberInput value={s.sky.light_elevation} onChange={(v) => setS({ ...s, sky: { ...s.sky, light_elevation: v ?? 3 } })} step={0.5} />
              </Field>
              <Field label="Dawn and dusk end at sun °">
                <NumberInput value={s.sky.window_elevation} onChange={(v) => setS({ ...s, sky: { ...s.sky, window_elevation: v ?? 10 } })} step={0.5} />
              </Field>
              <Field label="Judge the reading over (min)">
                <NumberInput value={s.sky.smooth_minutes} min={0} onChange={(v) => setS({ ...s, sky: { ...s.sky, smooth_minutes: v ?? 15 } })} />
              </Field>
              <Field label="Stay at least (min)">
                <NumberInput value={s.sky.min_stay_minutes} min={0} onChange={(v) => setS({ ...s, sky: { ...s.sky, min_stay_minutes: v ?? 30 } })} />
              </Field>
              <Field label="No change in the last (min) of a chapter">
                <NumberInput value={s.sky.quiet_end_minutes} min={0} onChange={(v) => setS({ ...s, sky: { ...s.sky, quiet_end_minutes: v ?? 30 } })} />
              </Field>
              <Field label="Stale after (min)">
                <NumberInput value={s.sky.stale_minutes} min={0} onChange={(v) => setS({ ...s, sky: { ...s.sky, stale_minutes: v ?? 30 } })} />
              </Field>
            </div>
          </Disclosure>
        </>
      ) : null}

      {tab === "sensors" ? (
        <>
          <Section icon={mdiGroup} title="Sensor groups" actions={<Whose of="sensor_groups" />} tuck intro="Named sets of binary sensors that chapter starts and holds can reference (e.g. 'Lounge & dining occupied'). Edit them here, not in the planner. A group is on when any member is on, or when all are, as you choose.">
            <SensorGroupsEditor groups={s.sensor_groups ?? []} onChange={(g) => setS({ ...s, sensor_groups: g })} />
          </Section>

          <Section icon={mdiMotionSensor} title="Building senses" actions={<Whose of="motion_entity" />}>
            <div className="form-grid">
              <Field label="Motion (default for motion variants)">
                <EntityPicker value={s.motion_entity} onChange={(v) => setS({ ...s, motion_entity: v })} domain="binary_sensor" />
              </Field>
              <Field label="Building asleep">
                <EntityPicker value={s.asleep_entity} onChange={(v) => setS({ ...s, asleep_entity: v })} filter={isBool} />
              </Field>
            </div>
            <p className="help">"Asleep" is usually a template binary_sensor you define in Home Assistant (e.g. no motion anywhere for 30 minutes after 21:00). See DOCS for a ready-made example.</p>
          </Section>
        </>
      ) : null}

      {tab === "system" ? (
        <>
          <Section icon={mdiConnection} title="Connections" actions={<Whose of="calendars" />}>
            <div className="form-grid">
              <Field label="Weather (shown on the Now page)">
                <EntityPicker value={s.sky.weather_entity} onChange={(v) => setS({ ...s, sky: { ...s.sky, weather_entity: v } })} domain="weather" />
              </Field>
              <div className="flex flex-col gap-2">
                <Field label="SpotifyPlus player">
                  <EntityPicker value={s.spotify_entity} onChange={(v) => setS({ ...s, spotify_entity: v })} domain="media_player" filter={(e) => e.entity_id.includes("spotify")} placeholder="media_player.spotifyplus_…" />
                </Field>
                <p className="help">Spotify search and playback go through the SpotifyPlus integration. Pick its media_player; Cadence auto-detects it when left empty.</p>
              </div>
            </div>
            <div className="form-grid">
              <Field label="Calendars">
                <div className="flex flex-col gap-2">
                  {s.calendars.length ? (
                    <div className="chips">
                      {s.calendars.map((c, i) => (
                        <span key={i} className="flex items-center gap-1">
                          <Chip className="mono">{c}</Chip>
                          <IconBtn icon={mdiClose} size="xs" label={`Remove ${c}`} onClick={() => setS({ ...s, calendars: s.calendars.filter((_, j) => j !== i) })} />
                        </span>
                      ))}
                    </div>
                  ) : null}
                  <EntityPicker value={null} domain="calendar" placeholder="Add a calendar…" onChange={(v) => v && !s.calendars.includes(v) && setS({ ...s, calendars: [...s.calendars, v] })} />
                  <p className="help">If a calendar cannot be reached, Cadence goes by what it last said for up to 48 hours. This is kept in memory only, so a restart forgets it.</p>
                </div>
              </Field>
              <p className="help self-end">Add the Google Calendar integration in Home Assistant first; its calendar.* entities appear here. Events appear in the planner. To make a template follow them, add a rule under Templates → Rules with a calendar condition.</p>
            </div>
          </Section>

          <Section icon={mdiFilterOutline} title="Conditions" actions={<Whose of="named_conditions" />} intro="A condition you name once and use wherever Cadence chooses: a kind of day such as Group in, Wedding or Christmas.">
            <NamedConditionsEditor list={s.named_conditions ?? []} calendars={s.calendars} saved={orig} discards={discards} onChange={(named_conditions) => setS({ ...s, named_conditions })} />
          </Section>

          {isFirstStoryline ? (
            <Section icon={mdiPackageVariantClosed} title="Starter configurations" actions={<Whose of="site" />} intro='Import a ready-made set of scenes and a template. "Add missing" only creates what is absent; "Replace" overwrites scenes/templates with the same ids and resets settings to the seed.'>
              <div className="rows">
                {seeds.map((sd) => (
                  <Row
                    key={sd.name}
                    icon={mdiPackageVariantClosed}
                    title={sd.title}
                    sub={sd.description}
                    right={
                      <span className="join">
                        <Btn sm onClick={() => guard.ask(() => importSeed(sd.name, false))}>
                          Add missing
                        </Btn>
                        <Confirm sm text="Replace existing?" onYes={() => guard.ask(() => importSeed(sd.name, true))}>
                          Replace
                        </Confirm>
                      </span>
                    }
                  />
                ))}
                {seeds.length === 0 ? <div className="empty">No starter configurations available.</div> : null}
              </div>
            </Section>
          ) : null}

          <Section icon={mdiKeyOutline} title="Access" actions={<Whose of="site" />}>
            <div className="rows">
              <Row compact icon={mdiAccountOutline} title="Signed in via" sub={boot.user?.via ?? "—"} />
              <Row compact icon={mdiGoogle} title="Google login" sub={boot.googleLogin ? "configured (external URL)" : "not configured — set External URL, client id/secret and allowed emails in the add-on configuration"} />
            </div>
          </Section>

          <Storylines siteDry={!!orig?.dry_run} unsaved={dirty} />
        </>
      ) : null}
    </Page>
  );
}

function SensorGroupsEditor({ groups, onChange }: { groups: SensorGroup[]; onChange: (g: SensorGroup[]) => void }) {
  const all = useEntities("binary_sensor");
  const nameOf = (eid: string) => all.find((e) => e.entity_id === eid)?.name ?? eid;
  const setG = (i: number, patch: Partial<SensorGroup>) => onChange(groups.map((g, j) => (j === i ? { ...g, ...patch } : g)));
  return (
    <div className="flex flex-col gap-3">
      {groups.map((g, i) => (
        <div key={g.id} className="sub">
          <div className="fields">
            <Field label="Name" className="min-w-48 flex-1">
              <input type="text" className="input sm w-full" value={g.name} onChange={(e) => setG(i, { name: e.target.value })} />
            </Field>
            <Field label="On when">
              <select className="select sm w-44" value={g.mode} onChange={(e) => setG(i, { mode: e.target.value as "any" | "all" })}>
                <option value="any">any member is on</option>
                <option value="all">all members are on</option>
              </select>
            </Field>
            <Field label="Description" className="min-w-56 flex-1">
              <input type="text" className="input sm w-full" value={g.description} onChange={(e) => setG(i, { description: e.target.value })} placeholder="What this group means" />
            </Field>
            <Chip sm className="mono">
              group:{g.id}
            </Chip>
            <Confirm iconOnly icon={mdiClose} sm text="Remove group?" onYes={() => onChange(groups.filter((_, j) => j !== i))}>
              Remove group
            </Confirm>
          </div>
          <div className="chips">
            {g.entities.map((eid) => (
              <Chip key={eid} title={eid}>
                {nameOf(eid)}
                <button type="button" className="ml-1 inline-flex opacity-60 hover:opacity-100" onClick={() => setG(i, { entities: g.entities.filter((x) => x !== eid) })} aria-label={`Remove ${eid}`}>
                  <Icon path={mdiClose} size="xs" />
                </button>
              </Chip>
            ))}
            <div className="min-w-64 flex-1">
              <EntityPicker value={null} placeholder="Add a binary sensor, group or input_boolean…" filter={(e) => /^(binary_sensor|input_boolean|group)\./.test(e.entity_id) && !g.entities.includes(e.entity_id)} onChange={(v) => v && setG(i, { entities: [...g.entities, v] })} />
            </div>
          </div>
        </div>
      ))}
      <button
        type="button"
        className="add-tile"
        onClick={() => {
          const name = window.prompt("Group name", "Lounge occupied");
          if (!name) return;
          let id = slug(name);
          if (groups.some((g) => g.id === id)) id += "_" + Date.now().toString(36);
          onChange([...groups, { id, name, entities: [], mode: "any", description: "" }]);
        }}
      >
        <Icon path={mdiPlus} /> Sensor group
      </button>
    </div>
  );
}

const NEW_CONDITION = "new:"; // the id of a condition added on this page until it is saved, when its name gives it one

/** The settings to save with an id for each condition added on this page, made from its name once (lower case, digits and
 * underscores, as the server asks), unlike any id stored or drafted. The id never changes after that, whatever the name. */
function withConditionIds(draft: Settings, stored: Settings): Settings {
  const list = draft.named_conditions ?? [];
  if (!list.some((n) => n.id.startsWith(NEW_CONDITION))) return draft;
  const taken = new Set([...(stored.named_conditions ?? []), ...list].map((n) => n.id));
  return {
    ...draft,
    named_conditions: list.map((n) => {
      if (!n.id.startsWith(NEW_CONDITION)) return n;
      const base = slug(n.name);
      let id = base;
      for (let k = 2; taken.has(id); k++) id = `${base}_${k}`;
      taken.add(id);
      return { ...n, id };
    }),
  };
}

/** Words, comma separated. The text stays as typed, so that a comma or a space can be; `onChange` gets the words in it. */
function WordsInput({ words, placeholder, onChange }: { words: string[]; placeholder: string; onChange: (words: string[]) => void }) {
  const [text, setText] = useState(words.join(", "));
  const read = (t: string) => t.split(",").map((w) => w.trim()).filter(Boolean);
  // Saved, discarded or loaded again, the words may be others than those in the text.
  useEffect(() => setText((t) => (read(t).join() === words.join() ? t : words.join(", "))), [words]);
  return (
    <input
      type="text"
      className="input sm w-full"
      value={text}
      placeholder={placeholder}
      onChange={(e) => {
        setText(e.target.value);
        onChange(read(e.target.value));
      }}
    />
  );
}

/** What the calendar words do, with the condition's own first word; before there is one, with an example. */
function wordsHelp(n: NamedCondition): string {
  const own = n.on_words[0] ?? n.off_words[0];
  const word = own ?? "Occupied";
  const event = own ? "An event" : `For example, with the word ${word}, an event`;
  return `${event} titled "Cadence: ${word}", on any calendar set up here, switches this condition ${n.on_words.length || !own ? "on" : "off"} for the event's dates. A switch in the Planner wins over it. Separate words with commas.`;
}

/** The site's named conditions: each a name, a description, the calendar words that switch it, and either conditions that
 * must all hold (any kind a rule has, never another named condition) or "by hand only". Removing one that is still used is
 * refused by the save. */
function NamedConditionsEditor({ list, calendars, saved, discards, onChange }: { list: NamedCondition[]; calendars: string[]; saved: Settings | null; discards: number; onChange: (l: NamedCondition[]) => void }) {
  const setN = (i: number, patch: Partial<NamedCondition>) => onChange(list.map((n, j) => (j === i ? { ...n, ...patch } : n)));
  // A condition's own conditions while "By hand only" is on, so that turning it off again brings them back; until the
  // settings are saved, loaded again or discarded.
  const kept = useRef(new Map<string, RuleCondition[]>());
  useEffect(() => kept.current.clear(), [saved, discards]);
  const byHand = (i: number, n: NamedCondition, on: boolean) => {
    if (on && n.conditions.length) kept.current.set(n.id, n.conditions);
    setN(i, on ? { by_hand: true, conditions: [] } : { by_hand: false, conditions: kept.current.get(n.id) ?? [emptyCondition()] });
  };
  const sameName = (n: NamedCondition) => !!n.name.trim() && list.some((m) => m !== n && m.name.trim().toLowerCase() === n.name.trim().toLowerCase());
  return (
    <div className="flex flex-col gap-3">
      {list.length === 0 ? <p className="help">No condition yet.</p> : null}
      {list.map((n, i) => (
        <div key={n.id} className="sub">
          <div className="fields">
            <Field label="Name" className="min-w-48 flex-1">
              <input type="text" className="input sm w-full" value={n.name} placeholder="Group in" autoFocus={n.id.startsWith(NEW_CONDITION) && !n.name} onChange={(e) => setN(i, { name: e.target.value })} />
            </Field>
            <Field label="Description" className="min-w-56 flex-1">
              <input type="text" className="input sm w-full" value={n.description} onChange={(e) => setN(i, { description: e.target.value })} placeholder="What this condition means" />
            </Field>
            <Confirm iconOnly icon={mdiClose} sm text="Remove condition?" onYes={() => onChange(list.filter((_, j) => j !== i))}>
              {n.name.trim() ? `Remove the condition ${n.name.trim()}` : "Remove this condition"}
            </Confirm>
          </div>
          {sameName(n) ? <p className="help warn-text">Another condition has this name. The pickers show conditions by name: give each its own.</p> : null}
          <div className="fields">
            <Field label="Calendar words that switch it on" className="min-w-48 flex-1">
              <WordsInput words={n.on_words} placeholder="Occupied" onChange={(on_words) => setN(i, { on_words })} />
            </Field>
            <Field label="… that switch it off" className="min-w-48 flex-1">
              <WordsInput words={n.off_words} placeholder="Vacant" onChange={(off_words) => setN(i, { off_words })} />
            </Field>
          </div>
          <p className="help">{wordsHelp(n)}</p>
          <Toggle
            icon={mdiHandBackRightOutline}
            checked={n.by_hand && !n.conditions.length}
            onChange={(v) => byHand(i, n, v)}
            label="By hand only"
            help={n.by_hand && !n.conditions.length ? `Holds only on the dates it is switched on in the Planner${n.on_words.length ? " or by the calendar" : ""}.` : "Holds when every condition below holds. In the Planner it can also be switched on or off for a date."}
          />
          {n.by_hand && !n.conditions.length ? null : (
            <>
              {n.conditions.map((c, k) => (
                <ConditionRow
                  key={k}
                  c={c}
                  calendars={calendars}
                  onChange={(patch) => setN(i, { conditions: n.conditions.map((x, j) => (j === k ? { ...x, ...patch } : x)) })}
                  onRemove={() => setN(i, { conditions: n.conditions.filter((_, j) => j !== k) })}
                />
              ))}
              <AddCondition onAdd={(c) => setN(i, { conditions: [...n.conditions, c] })} />
              {n.conditions.length === 0 ? <p className="help warn-text">No conditions yet: add one, or make it by hand only.</p> : null}
            </>
          )}
        </div>
      ))}
      <button type="button" className="add-tile" onClick={() => onChange([...list, { id: NEW_CONDITION + Date.now().toString(36), name: "", description: "", conditions: [emptyCondition()], by_hand: false, on_words: [], off_words: [] }])}>
        <Icon path={mdiPlus} /> Condition
      </button>
    </div>
  );
}

/** The queue of away periods, the whole site's. Unlike the fields above it, every change here is saved and takes effect at
 * once. With more than one storyline a period can be added from any one's page once one of them is set up for Away. Only the
 * server knows whether another is, so the fields are open here and it refuses, in words, when none is. */
function AwayPeriods({ live, saved, unsaved }: { live: AwayStatus | null | undefined; saved: Settings | null; unsaved: boolean }) {
  const today = todayISO();
  const several = runningStorylines(useStorylines()).length > 1;
  const [away, setAway] = useState<AwayStatus | null>(null);
  const [start, setStart] = useState(today);
  const [end, setEnd] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ text: string; err: boolean } | null>(null);

  // Whether Away is set up follows the saved settings: read it again after every save.
  useEffect(() => {
    awayApi
      .get()
      .then(setAway)
      .catch((e) => setNotice({ text: (e as Error).message, err: true }));
  }, [saved]);
  // The engine reports the same view with its status: follow it when something really changed there
  // (a period began or ended, someone added one from Home Assistant).
  const liveKey = live ? JSON.stringify(live) : "";
  useEffect(() => {
    if (live) setAway(live);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liveKey]);

  const run = async (fn: () => Promise<AwayResult>, done?: () => void) => {
    setBusy(true);
    try {
      const { ok, message, ...view } = await fn();
      setAway(view);
      const text = message ?? (ok ? "Done" : "Nothing changed");
      setNotice({ text, err: !ok });
      toast(text, !ok);
      if (ok) done?.();
    } catch (e) {
      const text = (e as Error).message;
      setNotice({ text, err: true });
      toast(text, true);
    } finally {
      setBusy(false);
    }
  };
  const add = () =>
    run(
      () => awayApi.addPeriod(start, end, note.trim()),
      () => {
        setStart(today);
        setEnd("");
        setNote("");
      },
    );

  const ready = !!away && (away.configured || several);
  const passing = several && !away?.configured; // this storyline takes no part in a period, which may be running for another
  const valid = !!start && !!end && end >= start && end >= today;
  const preview = !valid
    ? null
    : start <= today
      ? `Away from now until the end of ${fmtDate(end)}.${away?.timeout_minutes ? ` Lights change once the building has been quiet for ${away.timeout_minutes} min.` : ""}`
      : `Away from ${fmtDate(start)} until the end of ${fmtDate(end)}.`;

  return (
    <div className="sub">
      <div className="sec-head">
        <Icon path={mdiCalendarRange} />
        <span className="t">Away periods</span>
        <span className="count">saved at once</span>
        <Whose of="site" />
      </div>
      <p className="help">Whole days, from midnight to midnight. Adding, removing or ending a period takes effect at once; the Save settings button is only for the fields above.</p>
      {!away ? (
        notice ? null : (
          <Loading />
        )
      ) : (
        <>
          {!away.configured ? (
            <div className="row">
              <Icon path={mdiAlertCircleOutline} className="muted" />
              <span className="text-xs">
                {several
                  ? `This storyline is not set up for Away${away.problem ? `: ${away.problem}` : ""}. It runs as usual through a period. One can be added here once any storyline is set up.`
                  : `Away mode is not set up yet${away.problem ? `: ${away.problem}` : ""}. Choose the template, sensor and quiet times above and save the settings; then periods can be added.`}
              </span>
            </div>
          ) : null}
          {away.periods.length ? (
            <div className="rows">
              {away.periods.map((p) => {
                const running = !!p.current && (away.active || passing);
                return (
                  <Row
                    key={p.id}
                    compact
                    icon={mdiCalendarRange}
                    tone={running ? "on" : undefined}
                    title={
                      <span className="chips">
                        {awayRange(p)}
                        {running ? (
                          <Chip sm tone="on">
                            On now
                          </Chip>
                        ) : p.current ? (
                          <Chip sm title="It starts once Cadence is driving the building: auto mode on, Home Assistant connected and Away set up">
                            Waiting to start
                          </Chip>
                        ) : null}
                      </span>
                    }
                    sub={p.note || undefined}
                    right={
                      running ? (
                        <Confirm sm text="End away now?" disabled={busy} onYes={() => run(awayApi.end)}>
                          End away now
                        </Confirm>
                      ) : (
                        <Confirm sm text="Remove this period?" disabled={busy} onYes={() => run(() => awayApi.removePeriod(p.id))}>
                          Remove
                        </Confirm>
                      )
                    }
                  />
                );
              })}
            </div>
          ) : (
            <p className="help">No away period is planned.</p>
          )}
          <div className="fields">
            <Field label="First day">
              <input
                type="date"
                className="input sm w-40"
                value={start}
                min={today}
                disabled={!ready}
                onChange={(e) => {
                  setStart(e.target.value);
                  if (end && e.target.value > end) setEnd(e.target.value);
                }}
              />
            </Field>
            <Field label="Last day">
              <input type="date" className="input sm w-40" value={end} min={start > today ? start : today} disabled={!ready} onChange={(e) => setEnd(e.target.value)} />
            </Field>
            <Field label="Note (optional)" className="min-w-48 flex-1">
              <input type="text" className="input sm w-full" value={note} disabled={!ready} onChange={(e) => setNote(e.target.value)} placeholder="Why the building is empty" />
            </Field>
            <Btn icon={mdiPlus} disabled={!ready || !valid || busy} onClick={add}>
              Add period
            </Btn>
          </div>
          {preview && ready ? <p className="help">{preview}</p> : null}
          {unsaved ? <p className="help">The Away fields above have unsaved changes. Periods use the saved settings.</p> : null}
        </>
      )}
      {notice ? (
        <p className="help" role="status" style={notice.err ? { color: "var(--danger)" } : undefined}>
          {notice.text}
        </p>
      ) : null}
    </div>
  );
}
