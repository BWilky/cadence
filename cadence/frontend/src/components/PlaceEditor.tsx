import { mdiMusicNote, mdiPencilOutline, mdiPower } from "@mdi/js";
import { href } from "../api";
import { byName, fmtFade, useOf } from "../chapterUse";
import type { Chapter, ChapterDef, ResolvedChapter } from "../types";
import { SensorRef } from "./SensorRef";
import { StartEditor, endsNextMorning } from "./StartEditor";
import { Field, Icon, Toggle, Warnings } from "./ui";

/** A chapter's looks, fade and music in a few words: "2 looks · 20 min fade · ♫ music". */
export function chapterSummary(c: { variants: unknown[]; fade_minutes: number; music: unknown }): string {
  const n = c.variants.length;
  return [`${n} look${n === 1 ? "" : "s"}`, c.fade_minutes ? `${fmtFade(c.fade_minutes)} fade` : null, c.music ? "♫ music" : null].filter(Boolean).join(" · ");
}

/** The Ends field's help, and when a time chosen for the end is at or before the start, that it is the next morning. */
function endHelp(c: Chapter): string {
  const help = "When a chapter ends and no other has started, the default beneath takes over.";
  const late = c.end ? endsNextMorning(c.end, c.start) : [];
  if (!late.length) return help;
  return `${help} ${late.join(" and ")} ${late.length > 1 ? "are" : "is"} at or before the start: the next morning.`;
}

/** When a start is a time of day the page can read: a clock time, or a waiting start's earliest; a sun start's is not known here. */
function startTime(c: Chapter): string | null {
  const s = c.start;
  return (s.kind === "clock" ? s.time : s.kind === "sun" ? null : s.earliest) || null;
}

/** The day after a day in the Planner, as its own chapters are laid out by the server: the first of them to start (its name
 * and "HH:MM"), or null when it has none. */
export type NextDay = { first: { name: string; at: string } | null };

/**
 * What is wrong with a chapter marked "after midnight": it starts at or after the next day's first own start (one that is
 * on and not after midnight), so it would never run; or the next day has no own chapter at all, and a chapter with no end
 * would not be carried into the night. On a template the next day is the template itself, so its own places stand for it
 * (a start by the sun is not compared: the page cannot know the sun's time). In the Planner's day it is the day after as
 * the server lays it out (`next`); while that is not loaded (null) nothing is said rather than something wrong.
 */
function nightWarnings(c: Chapter, places: Chapter[], next?: NextDay | null): string[] {
  if (!c.start.after_midnight || !c.enabled || next === null) return [];
  let first: { name: string; at: string } | undefined;
  let none: boolean;
  if (next) {
    first = next.first ?? undefined;
    none = !next.first;
  } else {
    const own = places.filter((p) => p.enabled && !p.start.after_midnight && p.id !== c.id);
    first = own.flatMap((p) => (startTime(p) ? [{ name: p.name, at: startTime(p)! }] : [])).sort((a, b) => a.at.localeCompare(b.at))[0];
    none = !own.length;
  }
  const out: string[] = [];
  const mine = startTime(c);
  if (mine && first && mine >= first.at) out.push(`This starts after the next day's first chapter (${first.name}, ${first.at}), so it would never run.`);
  if (none && !c.end) out.push("This has no end, and the day has no chapter of its own to stop it, so it would not be carried into the night.");
  return out;
}

/** What keeps an end "when the building is quiet" from doing what it says: `hasDefault`, whether anything runs beneath the
 * template or the day (`where`), and `occupiedOnly`, whether it runs only when occupied (a save of the two together is
 * refused). */
function quietWarnings(c: Chapter, where: "template" | "day", hasDefault: boolean, occupiedOnly: boolean): string[] {
  if (c.end?.kind !== "quiet") return [];
  return [
    ...(hasDefault ? [] : ["With no default beneath, nothing changes when this chapter ends."]),
    ...(occupiedOnly ? [`A ${where} that runs only when occupied cannot use this end.`] : []),
  ];
}

/**
 * What a template's use of a chapter holds of its own: which chapter, how it starts and ends, its hold, whether it is on, and
 * whether its music waits for the song that plays.
 * The chapter's looks, fade and music are the shared chapter's and are changed on its own page ("Edit chapter").
 * A chapter written out in full (no shared chapter yet) shows no choice of chapter and no link; one whose shared
 * chapter is gone shows "(missing chapter)" in the choice, so another can be picked, and no link.
 * `chapters` must be the loaded list: before it loads every chapter would read as missing. `aside` follows the link
 * on its line (the template editor says there how many templates use the chapter). `where` says whose use it is, for
 * the on/off switch's words: a template's (the default) or a day's in the Planner. `places` is every chapter of the same
 * template (or day), this one included: a chapter marked "after midnight" that would not run is warned of under "Starts".
 * `nextDay` is for a day's use (the Planner): the day after, which such a chapter is judged against; null while it is not
 * loaded. A template's use leaves it out: the template is the day after too, and `places` stand for it. `row` is the
 * server's drawing of this chapter from what is in the editor now (null or left out while there is none that is current):
 * a start by light whose "not before" time leaves no window is warned of under "Starts". `hasDefault` and `occupiedOnly` are
 * the template's or the day's, for what is warned of under "Ends" (`quietWarnings`).
 */
export function PlaceEditor({ chapter: c, chapters, onChange, aside, where = "template", places, nextDay, row, hasDefault, occupiedOnly }: { hasDefault: boolean; occupiedOnly: boolean; row?: ResolvedChapter | null; chapter: Chapter; chapters: ChapterDef[]; onChange: (p: Partial<Chapter>) => void; aside?: React.ReactNode; where?: "template" | "day"; places?: Chapter[]; nextDay?: NextDay | null }) {
  const choices = byName(chapters);
  const found = c.ref && choices.some((d) => d.id === c.ref) ? c.ref : null; // the shared chapter used, while it exists
  const pick = (id: string) => {
    const def = chapters.find((d) => d.id === id);
    if (!def) return;
    // The chapter's own fields come along, so the draft shows the chosen chapter at once; only the place is saved.
    onChange(useOf(def));
  };
  return (
    <div className="flex flex-col gap-4 pt-1">
      {c.ref ? (
        <Field label="Chapter">
          <select className="select sm w-full" value={found ?? ""} onChange={(e) => pick(e.target.value)}>
            {found ? null : <option value="">(missing chapter)</option>}
            {choices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </select>
        </Field>
      ) : null}
      <Field label="Starts">
        <StartEditor value={c.start} row={row} onDay={where === "day"} onChange={(s) => onChange({ start: s })} />
        <Warnings of={nightWarnings(c, places ?? [c], nextDay)} />
      </Field>
      <Field label="Ends" help={endHelp(c)}>
        <StartEditor end value={c.end ?? null} onChange={(e) => onChange({ end: e })} />
        <Warnings of={quietWarnings(c, where, hasDefault, occupiedOnly)} />
      </Field>
      <Field label="Hold" tuck help="While the sensor is in this state the chapter stays active and the following chapters wait. The hard end is a time of day; one earlier than the chapter's start means the next morning.">
        <div className="flex flex-col gap-2">
          <Toggle checked={!!c.hold} onChange={(v) => onChange({ hold: v ? { entity_id: "", while_state: "on", latest: "01:00" } : null })} label="Keep this chapter going while a sensor says so" />
          {c.hold ? (
            <div className="inline-text">
              <SensorRef value={c.hold.entity_id} onChange={(v) => onChange({ hold: { ...c.hold!, entity_id: v ?? "" } })} />
              <span>is</span>
              <select className="select sm" value={c.hold.while_state} onChange={(e) => onChange({ hold: { ...c.hold!, while_state: e.target.value as "on" | "off" } })}>
                <option value="on">on</option>
                <option value="off">off</option>
              </select>
              <span>· hard end at</span>
              <input type="time" className="input sm w-[7.5rem]" value={c.hold.latest ?? ""} onChange={(e) => onChange({ hold: { ...c.hold!, latest: e.target.value || null } })} />
            </div>
          ) : null}
        </div>
      </Field>
      <Toggle icon={mdiPower} tone={c.enabled ? "ok" : undefined} color="ok" checked={c.enabled} onChange={(v) => onChange({ enabled: v })} label={where === "day" ? "On this day" : "On in this template"} help={where === "day" ? "Off: the chapter stays on this day's list but does not run." : "Off: the chapter stays in the template but does not run."} />
      {c.music ? <Toggle icon={mdiMusicNote} checked={!!c.music_now} onChange={(v) => onChange({ music_now: v })} label="Change the music at once" help="Off: it waits for the song that plays to end, 10 minutes at most." /> : null}
      <div className="inline-text">
        <span>{chapterSummary(c)}</span>
        {found ? (
          <a className="link inline-flex items-center gap-1" href={href("chapters/" + encodeURIComponent(found))}>
            <Icon path={mdiPencilOutline} size="xs" />
            Edit chapter
          </a>
        ) : null}
        {aside}
      </div>
    </div>
  );
}
