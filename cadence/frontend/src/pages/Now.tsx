import {
  mdiAccountGroupOutline,
  mdiCalculatorVariantOutline,
  mdiCalendarClock,
  mdiCalendarToday,
  mdiClockOutline,
  mdiClose,
  mdiHandBackRightOutline,
  mdiHistory,
  mdiLoading,
  mdiMotionSensor,
  mdiPause,
  mdiPauseCircleOutline,
  mdiPlay,
  mdiPlayCircleOutline,
  mdiRefresh,
  mdiRobotOutline,
  mdiSkipNext,
  mdiSleep,
  mdiTuneVariant,
  mdiWeatherCloudy,
  mdiWeatherNight,
  mdiWeatherPartlyCloudy,
  mdiWeatherSunny,
  mdiWhiteBalanceSunny,
} from "@mdi/js";
import { useState } from "react";
import { api, awayApi, capital, fmtTime, hhmmAt, href, isFirstStoryline, minutesOfDay, type useLive } from "../api";
import { withNoTemplate } from "../chapterUse";
import { AWAY_ICON, awayText } from "../components/Away";
import { presenceText } from "../components/Presence";
import { Track, lightFrom, orSooner } from "../components/Track";
import { sensorLabel, useSensorGroups, useSkyLevels } from "../components/SensorRef";
import { Act, Btn, Chip, Confirm, Icon, IconBtn, Loading, Page, Row, Section, toast } from "../components/ui";
import type { AwayResult, EngineStatus, ResolvedChapter } from "../types";

const OCC_REASON: Record<string, string> = { forced: "forced on", forced_off: "forced off", rule: "set by rule", template: "a template runs" };

type Live = ReturnType<typeof useLive>;

/** By when the running chapter's waiting end comes whatever its condition says (ISO), or null when there is no such time.
 * Today's chapter has it on its row. Yesterday's, carried on, can have the same id as one of today's: only its start tells the
 * two apart, and its latest time is the carry-over's. */
function endsBy(st: EngineStatus): string | null {
  const row = st.timeline.find((x) => x.chapter_id === st.chapter?.id && x.start === st.chapter?.start);
  return (row ? row.end_latest : st.carry_over?.until) ?? null;
}

/** What Now says while the running chapter fades out, as the building is quiet. Someone seen brings the look back until the
 * end's latest time (`late`: it has passed); from then on the fade runs to its end whatever the sensor says. While nothing can
 * be sent (auto mode is off, or Home Assistant is away) neither is promised. */
function fadingOut(st: EngineStatus, until: string, late: boolean): string {
  const said = `Quiet: fading out until ${fmtTime(until)}.`;
  if (!st.auto_active || !st.ha_connected) return said;
  return late ? `${said} It is past its latest time, so it ends then.` : `${said} Someone seen brings it back.`;
}

export function Now({ live }: { live: Live }) {
  const st = live.status;
  const levels = useSkyLevels();
  const groups = useSensorGroups();
  // Night for the first level, sunny for the last, cloudy for any between. No level yet, or the level list not known (a level above 0 could be either): partly cloudy.
  const skyLevel = st?.sky.level ?? null;
  const skyLast = skyLevel != null && !!levels?.length && skyLevel === levels.length - 1;
  const skyIcon = skyLevel == null || (skyLevel > 0 && !levels) ? mdiWeatherPartlyCloudy : skyLevel === 0 ? mdiWeatherNight : skyLast ? mdiWeatherSunny : mdiWeatherCloudy;
  const [busy, setBusy] = useState(false);
  const [pick, setPick] = useState<ResolvedChapter | null>(null);

  if (!st)
    return (
      <Page title="Now" icon={mdiPlayCircleOutline}>
        <Loading text="Waiting for the engine…" />
      </Page>
    );

  // A chapter that may still start by light, before its sun time: its time reads "or sooner".
  const mayBeSooner = (id: string) => {
    const r = st.timeline.find((x) => x.chapter_id === id);
    return !!r && lightFrom(r, st.date, minutesOfDay(r.start ?? r.nominal), minutesOfDay(st.now)) !== null;
  };
  // The next chapter, read as above when it is today's row at that time; else among the rows after midnight and tomorrow's,
  // by its id and time: a start by light not yet started whose sun time is still to come. (Last night's rows, next while the
  // night runs, are on no list the status carries: their time reads as it is.)
  const nextSooner = (id: string, at: string) => {
    const when = Date.parse(at);
    const today = st.timeline.find((x) => x.chapter_id === id);
    if (today && Date.parse(today.start ?? today.nominal) === when) return mayBeSooner(id);
    const later = [
      ...(st.after_midnight ?? []).map((x) => ({ id: x.chapter_id, at: x.start ?? x.nominal, light_from: x.light_from, by: x.by })),
      ...(st.tomorrow?.chapters ?? []).map((x) => ({ id: x.id, at: x.nominal, light_from: x.light_from, by: null })),
    ].find((x) => x.id === id && Date.parse(x.at) === when);
    return !!later?.light_from && later.by !== "light" && Date.parse(later.light_from) < when && Date.parse(st.now) < when;
  };
  // The running chapter's row, when it started by light: its start reads "· by light".
  const byLight = !!st.chapter && st.timeline.some((x) => x.chapter_id === st.chapter?.id && x.start === st.chapter?.start && x.by === "light");
  // The motion sensor by name: a sensor group's is not known until the groups have loaded (a dash until then).
  const motionName = sensorLabel(st.motion.entity, groups);
  // By when the running chapter's end comes at the latest, and whether that has passed (a fade-out under way still runs on).
  const latest = endsBy(st);
  const late = !!latest && Date.parse(st.now) >= Date.parse(latest);
  // An evening carried from yesterday's template says so beside its start, while its end still waits.
  const lateUntil = st.carry_over?.template && st.chapter?.end_pending && !late ? latest : null;
  // The latest change by hand, from today, that did not start a hold. While a hold is in force only the hold card shows:
  // an earlier change's line (put back, say) would read as what is happening now.
  const hc = st.hand_change;
  const handDid: Record<string, string> = { put_back: "put back", carry_on: "carrying on", gave_up: "Cadence has stopped putting it back" };
  const handDone =
    hc && !st.hold.active && hc.outcome !== "hold" && handDid[hc.outcome] && hc.at.slice(0, 10) === st.date ? { ...hc, did: handDid[hc.outcome] } : null;

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    try {
      await fn();
      toast(ok);
    } catch (e) {
      toast(String((e as Error).message), true);
    } finally {
      setBusy(false);
    }
  };

  // The away routes answer with a message written to be shown as it is, also when nothing was done.
  const awayAct = async (fn: () => Promise<AwayResult>) => {
    setBusy(true);
    try {
      const r = await fn();
      toast(r.message ?? (r.ok ? "Done" : "Nothing changed"), !r.ok);
    } catch (e) {
      toast(String((e as Error).message), true);
    } finally {
      setBusy(false);
    }
  };
  const away = st.away;
  // Away periods are the whole site's: another storyline that is not set up for Away runs as usual through them and says nothing.
  const awayLine = isFirstStoryline || away?.configured ? awayText(away) : null;

  const variantOf = (c: ResolvedChapter) => (st.chapter && c.chapter_id === st.chapter.id ? st.variant?.label : c.forced_variant ? c.forced_variant + " (forced)" : null);

  // With no template the storyline's default, if it has one, runs all day: the chip says "No template", the Today card the rest.
  const noTemplate = !st.template_name && st.template_kind !== "own";
  const templateLabel = st.template_name ?? (!noTemplate ? "Own chapters" : st.beneath ? "No template" : "Nothing runs");
  const templateHint = st.template_kind === "rule" && st.template_reason ? st.template_reason.split(" · ")[0] : st.template_kind === "custom" ? "chosen" : null;

  return (
    <Page
      title="Now"
      icon={mdiPlayCircleOutline}
      actions={
        <div className="chips">
          {st.variant ? <Chip tone="on">{st.variant.label}</Chip> : null}
          <Chip title={st.template_reason ?? ""}>
            {templateLabel}
            {templateHint ? <span className="muted"> · {templateHint}</span> : null}
          </Chip>
          {st.hold.active ? <Chip tone="warn">Holding</Chip> : null}
          {st.dry_run ? <Chip tone="attn">Dry run</Chip> : null}
        </div>
      }
    >
      <div className="cols">
        {/* ------------------------------------------------------------ left */}
        <div className="col">
          <Section icon={mdiPlayCircleOutline} title="Now">
            <div className="big-title">
              {st.chapter?.name ?? "Nothing scheduled"}
              {st.chapter?.beneath ? (
                <>
                  {" "}
                  <Chip sm title="The default beneath the day: it runs whenever no chapter does">
                    default
                  </Chip>
                </>
              ) : null}
              {st.carry_over?.template ? (
                <>
                  {" "}
                  <Chip sm title="It runs on past midnight until it ends, or until today's first chapter starts">
                    From yesterday's {st.carry_over.template}
                  </Chip>
                </>
              ) : null}
            </div>
            {st.closing ? <p className="help">{fadingOut(st, st.closing.until, late)}</p> : null}
            {st.scenes.length ? (
              <div className="chips">
                {st.scenes.map((s) => (
                  <Chip key={s.id}>
                    <span className="swatch" style={{ background: s.color ?? "#556" }} /> {s.name}
                  </Chip>
                ))}
              </div>
            ) : null}
            {st.chapter?.note ? <p className="help">{st.chapter.note}</p> : null}
            <div className="rows">
              <Row compact icon={mdiClockOutline} title="Started" right={<span className="row-val">{fmtTime(st.chapter?.start)}{byLight ? " · by light" : ""}{lateUntil ? ` · until ${fmtTime(lateUntil)} at the latest` : ""}</span>} />
              <Row
                compact
                icon={mdiSkipNext}
                title="Next"
                sub={
                  st.next_chapter ? (
                    <>
                      {st.next_chapter.name}
                      {st.next_chapter.beneath ? <span className="muted"> · default</span> : null}
                    </>
                  ) : (
                    "Nothing more today"
                  )
                }
                right={
                  <span className="row-val">
                    {st.next_chapter
                      ? st.next_chapter.pending_condition
                        ? `waiting for ${st.next_chapter.kind}`
                        : st.next_chapter.at
                          ? orSooner(fmtTime(st.next_chapter.at), nextSooner(st.next_chapter.id, st.next_chapter.at))
                          : "when this one ends"
                      : "—"}
                  </span>
                }
              />
              <Row
                compact
                icon={mdiHistory}
                title="Last applied"
                sub={st.last_apply ? <span className="mono">{`${st.last_apply.chapter_id} / ${st.last_apply.variant_key ?? "-"}`}</span> : "never"}
                right={st.last_apply ? <span className="row-val">{fmtTime(st.last_apply.at)}</span> : null}
              />
              {handDone ? <Row compact icon={mdiHandBackRightOutline} title={`${handDone.text}: ${handDone.did}`} right={<span className="row-val">{fmtTime(handDone.at)}</span>} /> : null}
            </div>
            {st.chapter_hold ? (
              <div className="sub" style={{ background: "color-mix(in srgb, var(--accent) 12%, transparent)" }}>
                <Row
                  compact
                  icon={mdiPauseCircleOutline}
                  tone="on"
                  title={
                    <>
                      Holding <b>{st.chapter_hold.chapter}</b>
                    </>
                  }
                  sub={
                    <>
                      While <span className="mono">{st.chapter_hold.label ?? st.chapter_hold.entity_id}</span> is {st.chapter_hold.while_state}
                      {st.chapter_hold.until ? ` · hard end ${fmtTime(st.chapter_hold.until)}` : ""}. The next chapter starts when it clears.
                    </>
                  }
                />
              </div>
            ) : null}
            {st.fading.length ? (
              <div className="sub">
                <div className="row compact">
                  <Icon path={mdiLoading} className="spin muted" size="sm" />
                  <span className="row-text">
                    <span className="row-sub">Fading — waiting for {st.fading.map((f) => f.led).join(", ")} to light.</span>
                  </span>
                </div>
              </div>
            ) : null}
          </Section>

          <Section icon={mdiCalendarToday} title="Today" count={st.date} actions={<span className="count">Click a chapter to jump to it</span>}>
            <Track chapters={st.timeline} date={st.date} now={st.now} sunrise={st.sun.sunrise} sunset={st.sun.sunset} currentId={st.chapter?.id} variantOf={variantOf} onChapter={setPick} carryOver={st.carry_over} beneath={st.beneath} />
            {noTemplate && st.beneath ? <p className="help">{capital(withNoTemplate(st.beneath))}.</p> : null}
            {st.after_midnight?.length ? (
              // Today's own chapters that start after midnight are not on the track before midnight has come: one quiet line says so.
              <p className="help">After midnight: {st.after_midnight.map((c) => `${c.name} · ${hhmmAt(1440 + minutesOfDay(c.start ?? c.nominal))}`).join(", ")}</p>
            ) : null}
            {pick ? (
              <div className="sub">
                <div className="row">
                  <span className="row-text">
                    <span className="row-title">
                      {pick.name} <span className="muted tnum" style={{ fontWeight: 400, fontSize: 13 }}>{pick.start ? orSooner(fmtTime(pick.start), lightFrom(pick, st.date, minutesOfDay(pick.start), minutesOfDay(st.now)) !== null) + (pick.by === "light" ? " · by light" : "") : "waiting"}</span>
                    </span>
                    {pick.note ? <span className="row-sub">{pick.note}</span> : null}
                  </span>
                  <IconBtn icon={mdiClose} label="Close" size="sm" onClick={() => setPick(null)} />
                </div>
                <div className="chips">
                  <Btn variant="primary" disabled={busy} onClick={() => act(() => api.post("api/engine/apply", { chapter_id: pick.chapter_id }), `Applied ${pick.name}`)}>
                    Apply now (auto variant)
                  </Btn>
                  {pick.variants.map((v) => (
                    <Chip key={v.key} disabled={busy} onClick={() => act(() => api.post("api/engine/apply", { chapter_id: pick.chapter_id, variant_key: v.key }), `Applied ${pick.name} · ${v.label}`)}>
                      {v.label}
                    </Chip>
                  ))}
                </div>
                <p className="help">Applying a chapter by hand releases any hold and fires its scenes immediately. The schedule takes over again at the next chapter.</p>
              </div>
            ) : null}
          </Section>
        </div>

        {/* ----------------------------------------------------------- right */}
        <div className="col">
          <Section icon={mdiTuneVariant} title="Control">
            <div className="act-grid three">
              <Act icon={mdiPlay} title="Force on today" sub="Auto runs whatever the schedule says" on={st.auto_override === "on"} disabled={busy} onClick={() => act(() => api.post("api/engine/auto", { mode: "on" }), "Auto forced on for today")} />
              <Act icon={mdiPause} title="Off today" sub="Cadence leaves the building alone" on={st.auto_override === "off"} disabled={busy} onClick={() => act(() => api.post("api/engine/auto", { mode: "off" }), "Auto off for today")} />
              <Act icon={mdiCalendarClock} title="Schedule" sub="Follow the weekly windows" on={st.auto_override === "none"} disabled={busy} onClick={() => act(() => api.post("api/engine/auto", { mode: "none" }), "Back to the schedule")} />
            </div>
            <Row icon={mdiRobotOutline} tone={st.auto_active ? "on" : undefined} title={st.auto_active ? "Auto mode" : "Manual"} sub={st.auto_reason} />
            {st.presence ? (
              <Row icon={mdiMotionSensor} tone={st.presence.state === "in_use" ? "on" : undefined} title={presenceText(st.presence)} sub={st.presence.state === "in_use" && st.presence.cause ? st.presence.cause : st.presence.sensor} />
            ) : null}
            {away?.active && awayLine ? (
              <div className="sub">
                <Row compact icon={AWAY_ICON} tone={away.sensor_down ? "warn" : away.state === "visit" ? "on" : undefined} title={awayLine.title} sub={awayLine.sub} />
                <div className="join">
                  {away.state === "visit" ? (
                    <Btn disabled={busy} title="For someone on the way out: go to the away lights without waiting for the quiet time" onClick={() => awayAct(awayApi.now)}>
                      Away lights now
                    </Btn>
                  ) : null}
                  <Confirm text="End away now?" disabled={busy} onYes={() => awayAct(awayApi.end)}>
                    End away
                  </Confirm>
                </div>
              </div>
            ) : awayLine ? (
              <Row
                icon={AWAY_ICON}
                title={awayLine.title}
                sub={
                  <>
                    {away?.periods[0]?.note ? `${away.periods[0].note} · ` : ""}
                    <a className="link" href={href("settings/away")}>
                      Settings → Away
                    </a>
                  </>
                }
              />
            ) : null}
            <div className="divider" />
            {st.hold.active ? (
              <div className="sub" style={{ background: "color-mix(in srgb, var(--danger) 10%, transparent)" }}>
                <Row
                  compact
                  icon={mdiHandBackRightOutline}
                  tone="bad"
                  title={`Manual hold — ${st.hold.reason}`}
                  sub={
                    <>
                      Since {fmtTime(st.hold.since)} · resumes {st.hold.until ? fmtTime(st.hold.until) : st.chapter?.end_pending ? "when the chapter ends" : "at the next chapter"}
                    </>
                  }
                />
                <div>
                  <Btn variant="primary" disabled={busy} onClick={() => act(() => api.post("api/engine/hold/release"), "Hold released")}>
                    Resume automation now
                  </Btn>
                </div>
              </div>
            ) : (
              <p className="help">No manual hold. What happens when the lights are changed by hand depends on the chapter's choice.</p>
            )}
            <div className="act-grid">
              <Act icon={mdiRefresh} title="Re-apply current chapter" sub="Fires the chapter's scenes and starts its music again" disabled={busy} onClick={() => act(() => api.post("api/engine/apply", {}), "Re-applied the current chapter")} />
              <Act icon={mdiCalculatorVariantOutline} title="Recompute" sub="Re-reads sensors and the plan" disabled={busy} onClick={() => act(() => api.post("api/engine/recompute"), "Recomputed")} />
            </div>
            {st.dry_run ? (
              <p className="help" style={{ color: "color-mix(in srgb, var(--warn) 70%, var(--text))" }}>
                Dry run is on: every action is logged, none is sent to Home Assistant.
              </p>
            ) : null}
          </Section>

          <Section icon={mdiWeatherPartlyCloudy} title="Outside">
            <div className="rows">
              <Row
                icon={skyIcon}
                tone={skyLast ? "warn" : st.sky.level === 0 ? "on" : undefined}
                title={st.sky.name?.trim() || st.sky.state || "—"}
                sub={
                  <>
                    {st.sky.reason}
                    {st.sky.sensor === "offline" ? <div>light sensor offline, following the sun</div> : null}
                    {st.sky.held ? <div>{st.sky.held === "transition" ? "holding until this change has finished" : "holding until the next chapter"}</div> : null}
                  </>
                }
                right={
                  <span className="row-val">
                    {st.sky.lux != null
                      ? `${Math.round(st.sky.lux)} lx`
                      : st.sky.sensor === "unknown"
                        ? "—"
                        : st.sky.lux_entity
                          ? "stale / unavailable"
                          : "no sensor"}
                    {st.sky.smoothed != null ? ` · ${Math.round(st.sky.smoothed)} lx smoothed` : ""}
                  </span>
                }
              />
              <Row
                icon={mdiWhiteBalanceSunny}
                title={st.sky.elevation != null ? `Sun ${st.sky.elevation.toFixed(0)}°` : "Sun —"}
                sub={
                  <>
                    ↑ {fmtTime(st.sun.sunrise)} · ↓ {fmtTime(st.sun.sunset)}
                  </>
                }
              />
              <Row icon={mdiWeatherPartlyCloudy} title="Weather" sub={st.sky.weather ?? "—"} />
              <Row
                icon={mdiMotionSensor}
                tone={st.motion.active ? "on" : undefined}
                title={st.motion.active == null ? "No motion sensor" : st.motion.active ? "Movement" : "Quiet"}
                sub={!st.motion.entity ? "Motion" : st.motion.entity.startsWith("group:") ? (motionName === st.motion.entity ? "—" : motionName) : <span className="mono">{st.motion.entity}</span>}
              />
              <Row icon={mdiSleep} title={st.asleep == null ? "No sleep sensor" : st.asleep ? "Asleep" : "Awake"} sub="Building asleep" />
              <Row
                icon={mdiAccountGroupOutline}
                tone={st.occupied ? "ok" : undefined}
                title={st.occupied == null ? "Occupancy unknown" : st.occupied ? "Occupied" : "Vacant"}
                sub={st.occupied_reason && st.occupied_reason !== "none" ? OCC_REASON[st.occupied_reason] ?? st.occupied_reason : "Occupied"}
              />
            </div>
          </Section>
        </div>
      </div>
    </Page>
  );
}
