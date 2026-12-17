import {
  mdiAccountOutline,
  mdiAlertCircleOutline,
  mdiBookOpenPageVariantOutline,
  mdiCalendarMonthOutline,
  mdiCalendarRange,
  mdiClose,
  mdiCogOutline,
  mdiContentCopy,
  mdiContentSave,
  mdiGoogle,
  mdiGroup,
  mdiKeyOutline,
  mdiLightbulbOnOutline,
  mdiLightningBoltOutline,
  mdiMotionSensor,
  mdiPackageVariantClosed,
  mdiPlus,
  mdiRobotOutline,
  mdiShieldCheckOutline,
  mdiSpotify,
  mdiTabletDashboard,
  mdiWeatherSunny,
} from "@mdi/js";
import { useEffect, useState } from "react";
import { api, awayApi, boot, fmtDate, slug, todayISO, type useLive } from "../api";
import { AWAY_ICON, awayRange } from "../components/Away";
import { SensorRef, invalidateSensorGroups, levelName } from "../components/SensorRef";
import { WindowsEditor } from "../components/StartEditor";
import { TimeoutBands, timeoutsProblem } from "../components/TimeoutBands";
import { Btn, Chip, Confirm, EntityPicker, Field, Icon, IconBtn, Loading, NumberInput, Page, Row, Section, Toggle, toast, useEntities } from "../components/ui";
import type { AwayConfig, AwayResult, AwayStatus, EngineStatus, SensorGroup, Settings, SkyConfig, SkyLevel, Template, ZoneGlow } from "../types";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const NO_AWAY: AwayConfig = { template_id: null, sensor: null, timeouts: [], fade_back_minutes: 10 };

export function SettingsPage({ live }: { live: ReturnType<typeof useLive> }) {
  const [s, setS] = useState<Settings | null>(null);
  const [orig, setOrig] = useState<Settings | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [seeds, setSeeds] = useState<{ name: string; title: string; description: string }[]>([]);
  const [saving, setSaving] = useState(false);

  const load = async () => {
    const [st, t, sd] = await Promise.all([api.get<Settings>("api/settings"), api.get<Template[]>("api/templates"), api.get<typeof seeds>("api/seeds")]);
    setS(st);
    setOrig(st);
    setTemplates(t);
    setSeeds(sd);
  };
  useEffect(() => {
    load().catch((e) => toast(e.message, true));
  }, []);

  const dirty = !!s && JSON.stringify(s) !== JSON.stringify(orig);
  const save = async () => {
    if (!s) return;
    const problem = timeoutsProblem(s.away?.timeouts ?? []);
    if (problem) {
      toast(`Away mode: ${problem}`, true);
      return;
    }
    const sky = levelsInOrder(s.sky);
    if (typeof sky === "string") {
      toast(`Light levels: ${sky}`, true);
      return;
    }
    setSaving(true);
    try {
      const sorted = { ...s, sky, ...(s.away ? { away: { ...s.away, timeouts: [...s.away.timeouts].sort((a, b) => a.start.localeCompare(b.start)) } } : {}) };
      const r = await api.put<Settings>("api/settings", sorted);
      setS(r);
      setOrig(r);
      invalidateSensorGroups(r.sensor_groups ?? [], r.sky.levels);
      toast("Settings saved");
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setSaving(false);
    }
  };
  const importSeed = async (name: string, replace: boolean) => {
    try {
      const r = await api.post<{ scenes: number; templates: number }>("api/seeds/import", { name, replace });
      toast(`Imported ${r.scenes} scenes, ${r.templates} templates`);
      await load();
    } catch (e) {
      toast((e as Error).message, true);
    }
  };

  const actions = (
    <>
      {dirty ? (
        <Btn variant="ghost" sm onClick={() => setS(orig)}>
          Discard
        </Btn>
      ) : null}
      <Btn variant="primary" disabled={!dirty || saving} icon={mdiContentSave} onClick={save}>
        Save settings
      </Btn>
    </>
  );

  if (!s)
    return (
      <Page narrow title="Settings" icon={mdiCogOutline} actions={actions}>
        <Loading />
      </Page>
    );

  const setZone = (i: number, patch: Partial<ZoneGlow>) => setS({ ...s, zones: s.zones.map((z, j) => (j === i ? { ...z, ...patch } : z)) });
  const addonDry = live.status?.dry_run && !s.dry_run;
  const isBool = (e: { entity_id: string }) => e.entity_id.startsWith("binary_sensor.") || e.entity_id.startsWith("input_boolean.");
  const away = s.away ?? NO_AWAY;
  const setAway = (patch: Partial<AwayConfig>) => setS({ ...s, away: { ...away, ...patch } });
  const awayDirty = JSON.stringify(s.away) !== JSON.stringify(orig?.away);

  return (
    <Page narrow title="Settings" icon={mdiCogOutline} actions={actions}>
      <Section icon={mdiShieldCheckOutline} title="Safety">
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
        <div className="fields">
          <Field label="Manual hold behaviour">
            <select className="select sm w-56" value={s.hold_mode} onChange={(e) => setS({ ...s, hold_mode: e.target.value as Settings["hold_mode"] })}>
              <option value="next_chapter">Hold until the next chapter</option>
              <option value="timeout">Hold for a fixed time</option>
            </select>
          </Field>
          {s.hold_mode === "timeout" ? (
            <Field label="Hold minutes">
              <NumberInput value={s.hold_timeout_minutes} onChange={(v) => setS({ ...s, hold_timeout_minutes: v ?? 60 })} min={1} />
            </Field>
          ) : null}
          <Field label="LED grace (s)">
            <NumberInput value={s.override_grace_seconds} onChange={(v) => setS({ ...s, override_grace_seconds: v ?? 120 })} min={10} />
          </Field>
          <Field label="Tick (s)">
            <NumberInput value={s.tick_seconds} onChange={(v) => setS({ ...s, tick_seconds: v ?? 15 })} min={5} max={120} />
          </Field>
        </div>
        <p className="help">LED grace: keypad LED changes this soon after Cadence fires a scene are treated as Cadence's own (extended automatically by each chapter's fade time).</p>
      </Section>

      <Section
        icon={mdiBookOpenPageVariantOutline}
        title="Story"
        intro="Every day runs one template. A template chosen by hand in the planner wins; otherwise the first matching rule (Templates → Rules) takes the day; otherwise the default below. Rules that read a sensor keep checking on the day itself until the cut-off, so a quiet morning can still become a camp day when the building fills up."
      >
        <div className="form-grid">
          <Field label="Default template" help="Runs on any day no rule or manual choice takes. Leave empty and Cadence does nothing on those days.">
            <select className="select sm w-full" value={s.default_template_id ?? ""} onChange={(e) => setS({ ...s, default_template_id: e.target.value || null })}>
              <option value="">Nothing</option>
              {templates.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Rules may take today until" help="After this time today's template is settled. Calendar and date rules are decided at the first check of the day; sensor rules can take over until this cut-off.">
            <input type="time" className="input sm w-40" value={s.rule_scan_until} onChange={(e) => setS({ ...s, rule_scan_until: e.target.value || "12:00" })} />
          </Field>
        </div>
        <p className="help">
          {s.rules.length} rule{s.rules.length === 1 ? "" : "s"} defined. Edit them under{" "}
          <a className="link" href="#/templates">
            Templates
          </a>
          . A day counts as occupied (for variant conditions) when a template runs on it, unless a rule or the planner says otherwise.
        </p>
      </Section>

      <Section icon={mdiRobotOutline} title="Auto mode" intro='Cadence only drives the building while auto mode is active. Combine the weekly schedule with an external Home Assistant entity (for example a template binary_sensor for "building occupied").'>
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

      <Section
        icon={AWAY_ICON}
        title="Away mode"
        intro="For the days of an away period the building runs the Away template while it is empty. When the sensor sees someone the day's own template takes over, and the away lights fade back once it has been quiet."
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
          <Field label="Sensor" help="A sensor or a sensor group (Sensor groups, below). Any activity counts as someone being there.">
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

      <Section
        icon={mdiWeatherSunny}
        title="Sky"
        intro="Cadence picks each chapter's look from how light it is outside. A level begins at one reading and is fully reached at another; between the two the look does not change in the daytime, so a passing cloud is ignored."
      >
        <div className="form-grid">
          <Field label="Lux sensor">
            <EntityPicker value={s.sky.lux_entity} onChange={(v) => setS({ ...s, sky: { ...s.sky, lux_entity: v } })} domain="sensor" filter={(e) => e.device_class === "illuminance" || /lux|illum/i.test(e.entity_id + e.name)} />
          </Field>
          <Field label="Weather (shown on tablet)">
            <EntityPicker value={s.sky.weather_entity} onChange={(v) => setS({ ...s, sky: { ...s.sky, weather_entity: v } })} domain="weather" />
          </Field>
        </div>
        <SkyLevelsEditor sky={s.sky} onChange={(sky) => setS({ ...s, sky })} />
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
          <Field label="Without a sensor use">
            <select className="select sm" value={s.sky.no_sensor_level} onChange={(e) => setS({ ...s, sky: { ...s.sky, no_sensor_level: e.target.value } })}>
              {s.sky.levels.slice(1).map((lv) => (
                <option key={lv.key} value={lv.key}>
                  {levelName(lv)}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Stale after (min)">
            <NumberInput value={s.sky.stale_minutes} min={0} onChange={(v) => setS({ ...s, sky: { ...s.sky, stale_minutes: v ?? 30 } })} />
          </Field>
        </div>
        {live.status ? <SkyNow sky={live.status.sky} /> : null}
      </Section>

      <Section icon={mdiLightbulbOnOutline} title="Slow fades">
        <Toggle
          checked={s.lutron_fade ?? true}
          onChange={(v) => setS({ ...s, lutron_fade: v })}
          label="Fade Lutron scenes and lamps over each chapter's fade time"
          help="Covers Lutron scenes and lamps. Lutron scenes need the Lutron Scene Fade integration in Home Assistant (github.com/BWilky/lutron_scene_fade); without it, or with this off, a keypad scene fires with the fade programmed on its button. Lamps fade in small steps when the fade is a minute or longer; with this off they take their levels at once. A look applied by hand always comes on at once."
          icon={mdiLightbulbOnOutline}
        />
      </Section>

      <Section icon={mdiMotionSensor} title="Building senses">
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

      <Section icon={mdiSpotify} title="Music" intro="Spotify search and playback go through the SpotifyPlus integration. Pick its media_player; Cadence auto-detects it when left empty.">
        <div className="form-grid">
          <Field label="SpotifyPlus player">
            <EntityPicker value={s.spotify_entity} onChange={(v) => setS({ ...s, spotify_entity: v })} domain="media_player" filter={(e) => e.entity_id.includes("spotify")} placeholder="media_player.spotifyplus_…" />
          </Field>
        </div>
      </Section>

      <Section icon={mdiGroup} title="Sensor groups" intro="Named sets of binary sensors that chapter starts and holds can reference (e.g. 'Lounge & dining occupied'). Edit them here, not in the planner. A group is on when any member is on, or when all are, as you choose.">
        <SensorGroupsEditor groups={s.sensor_groups ?? []} onChange={(g) => setS({ ...s, sensor_groups: g })} />
      </Section>

      <Section icon={mdiCalendarMonthOutline} title="Calendar" intro="Add the Google Calendar integration in Home Assistant first; its calendar.* entities appear here.">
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
            </div>
          </Field>
          <p className="help self-end">Events appear in the planner. To make a template follow them, add a rule under Templates → Rules with a calendar condition.</p>
        </div>
      </Section>

      <Section icon={mdiTabletDashboard} title="Tablet zones" intro="Each glow on the tablet's building photo follows a light or light group. Zone ids match the picture: cupola, clerestory, dormer, greatroom, porch, eastwing, lamps, path.">
        <div className="flex flex-col gap-2">
          {s.zones.map((z, i) => (
            <div key={i} className="fields">
              <input type="text" className="input sm mono w-28" value={z.id} onChange={(e) => setZone(i, { id: e.target.value })} aria-label="Zone id" />
              <input type="text" className="input sm w-40" value={z.name} onChange={(e) => setZone(i, { name: e.target.value })} aria-label="Zone name" />
              <div className="min-w-56 flex-1">
                <EntityPicker value={z.entity_id} onChange={(v) => setZone(i, { entity_id: v })} filter={(e) => e.entity_id.startsWith("light.") || e.entity_id.startsWith("group.") || e.entity_id.startsWith("switch.")} />
              </div>
              <span className="tnum muted w-12 text-right text-xs">{live.zones[z.id] != null ? Math.round(live.zones[z.id]) + "%" : "—"}</span>
              <IconBtn icon={mdiClose} size="xs" danger label={`Remove ${z.name}`} onClick={() => setS({ ...s, zones: s.zones.filter((_, j) => j !== i) })} />
            </div>
          ))}
          <button type="button" className="add-tile" onClick={() => setS({ ...s, zones: [...s.zones, { id: "zone" + (s.zones.length + 1), name: "New zone", entity_id: null }] })}>
            <Icon path={mdiPlus} /> Zone
          </button>
        </div>
      </Section>

      <Section icon={mdiPackageVariantClosed} title="Starter configurations" intro='Import a ready-made set of scenes and a template. "Add missing" only creates what is absent; "Replace" overwrites scenes/templates with the same ids and resets settings to the seed.'>
        <div className="rows">
          {seeds.map((sd) => (
            <Row
              key={sd.name}
              icon={mdiPackageVariantClosed}
              title={sd.title}
              sub={sd.description}
              right={
                <span className="join">
                  <Btn sm onClick={() => importSeed(sd.name, false)}>
                    Add missing
                  </Btn>
                  <Confirm sm text="Replace existing?" onYes={() => importSeed(sd.name, true)}>
                    Replace
                  </Confirm>
                </span>
              }
            />
          ))}
          {seeds.length === 0 ? <div className="empty">No starter configurations available.</div> : null}
        </div>
      </Section>

      <Section icon={mdiKeyOutline} title="Access">
        <div className="rows">
          <Row compact icon={mdiAccountOutline} title="Signed in via" sub={boot.user?.via ?? "—"} />
          <Row compact icon={mdiGoogle} title="Google login" sub={boot.googleLogin ? "configured (external URL)" : "not configured — set External URL, client id/secret and allowed emails in the add-on configuration"} />
          <Row compact icon={mdiTabletDashboard} title="Tablet URL" sub={<span className="mono break-all">{location.origin + location.pathname + "#/tablet"}</span>} />
        </div>
        <p className="help">For the wall tablets, add a Webpage card to their dashboard pointing at the Cadence ingress URL with #/tablet, or open the Tablet view in Fully Kiosk.</p>
      </Section>
    </Page>
  );
}

/** The key a new light level gets from its name: lower-case letters, digits and underscores, unique in the list. */
function levelKey(name: string, taken: string[]): string {
  const base = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 28) || "level";
  let key = base;
  for (let n = 2; taken.includes(key); n++) key = `${base}_${n}`;
  return key;
}

/** The levels after the first in order of "Begins at", then "Fully reached at", as the engine wants them; or what stops
 *  that, naming the level whose band is not filled in. The first level stays first: it has no band. */
function levelsInOrder(sky: SkyConfig): SkyConfig | string {
  const [first, ...rest] = sky.levels;
  const blank = rest.find((lv) => typeof lv.low !== "number" || typeof lv.high !== "number" || Number.isNaN(lv.low) || Number.isNaN(lv.high));
  if (blank) return `fill in "Begins at" and "Fully reached at" for ${levelName(blank)}, so it can be put in order`;
  const sorted = [...rest].sort((a, b) => (a.low as number) - (b.low as number) || (a.high as number) - (b.high as number));
  return { ...sky, levels: [first, ...sorted] };
}

/** The light levels, dimmest first. The first has no band and cannot be removed; at least two stay. A new level is
 *  named first and its key is made from that name; a key never changes. Saving puts the levels in order of their bands. */
function SkyLevelsEditor({ sky, onChange }: { sky: SkyConfig; onChange: (s: SkyConfig) => void }) {
  const levels = sky.levels;
  const [newName, setNewName] = useState("");
  const setLevel = (i: number, patch: Partial<SkyLevel>) => onChange({ ...sky, levels: levels.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
  const add = () => {
    const name = newName.trim();
    if (!name) return;
    const last = levels[levels.length - 1];
    const low = last.high != null ? Math.round(last.high * 2) : 10;
    const lv: SkyLevel = { key: levelKey(name, levels.map((x) => x.key)), name, low, high: low * 3, slide: false };
    onChange({ ...sky, levels: [...levels, lv] });
    setNewName("");
  };
  const remove = (i: number) => {
    const rest = levels.filter((_, j) => j !== i);
    // The no-sensor level must stay a daylight level that exists.
    const gone = levels[i].key === sky.no_sensor_level;
    onChange({ ...sky, levels: rest, no_sensor_level: gone ? rest[1].key : sky.no_sensor_level });
  };
  return (
    <div className="flex flex-col gap-2">
      <div className="label">Light levels, dimmest first</div>
      {levels.map((lv, i) => (
        <div key={lv.key} className="fields top">
          <Field label="Name">
            <input type="text" className="input sm" value={lv.name} onChange={(e) => setLevel(i, { name: e.target.value })} />
          </Field>
          {i > 0 ? (
            <>
              <Field label="Begins at (lux)">
                <NumberInput value={lv.low} min={0} onChange={(v) => setLevel(i, { low: v })} />
              </Field>
              <Field label="Fully reached at (lux)">
                <NumberInput value={lv.high} min={0} onChange={(v) => setLevel(i, { high: v })} />
              </Field>
              <Field
                label="At dawn and dusk"
                help={lv.slide ? `For now the look changes once, at the middle of the band${middle(lv)}. Sliding between the two looks comes with Lutron Scene Fade 0.2.` : undefined}
              >
                <select className="select sm" value={lv.slide ? "slide" : "step"} onChange={(e) => setLevel(i, { slide: e.target.value === "slide" })}>
                  <option value="slide">Change with the sky</option>
                  <option value="step">Change when it is reached</option>
                </select>
              </Field>
            </>
          ) : null}
          {i > 0 ? <IconBtn icon={mdiClose} label={`Remove ${levelName(lv)}`} size="sm" disabled={levels.length <= 2} onClick={() => remove(i)} /> : null}
        </div>
      ))}
      <div className="fields">
        <input
          type="text"
          className="input sm"
          placeholder="Name of the new level"
          aria-label="Name of the new light level"
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") add();
          }}
        />
        <Btn sm icon={mdiPlus} onClick={add} disabled={!newName.trim()}>
          Add a light level
        </Btn>
      </div>
      <p className="help">A new level is added as the brightest. To put it between two others, give it a band between theirs: when you save, the levels are put in order of "Begins at".</p>
    </div>
  );
}

/** " (about N lux)" for a band's middle, worked out as the engine does (the geometric mean); empty while the band is incomplete. */
function middle(lv: SkyLevel): string {
  if (typeof lv.low !== "number" || typeof lv.high !== "number" || !(lv.low > 0) || !(lv.high > 0)) return "";
  return ` (about ${Math.round(Math.sqrt(lv.low * lv.high))} lux)`;
}

/** The "Right now" line: the level, why, the mode, and a sensor that is offline. Every part can be missing while Home Assistant is not answering. */
function SkyNow({ sky }: { sky: EngineStatus["sky"] }) {
  const parts = [sky.reason, sky.mode, sky.sensor === "offline" ? "light sensor offline, following the sun" : null].filter(Boolean);
  return (
    <p className="help">
      Right now: <b>{sky.name?.trim() || sky.state || "—"}</b>
      {parts.length ? ` — ${parts.join(" · ")}` : ""}
    </p>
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

/** The queue of away periods. Unlike the fields above it, every change here is saved and takes effect at once. */
function AwayPeriods({ live, saved, unsaved }: { live: AwayStatus | null | undefined; saved: Settings | null; unsaved: boolean }) {
  const today = todayISO();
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

  const ready = !!away?.configured;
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
                Away mode is not set up yet{away.problem ? `: ${away.problem}` : ""}. Choose the template, sensor and quiet times above and save the settings; then periods can be added.
              </span>
            </div>
          ) : null}
          {away.periods.length ? (
            <div className="rows">
              {away.periods.map((p) => {
                const running = !!p.current && away.active;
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
