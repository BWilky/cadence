import { newId } from "./api";
import type { Chapter, ChapterDef, Settings, Template } from "./types";

/** A sorted copy of `items`, by name. */
export function byName<T extends { name: string }>(items: T[]): T[] {
  return [...items].sort((a, b) => a.name.localeCompare(b.name));
}

/** An id (`prefix` and a time) that none of `current` has: for a new shared chapter (`newChapterId`), or a new use in a
 * template ("ch_"), or in a day's own arrangement (the Planner's "own_"). The same `from`, prefix and list give the same id. */
export function freshId(current: { id: string }[], from = Date.now(), prefix = "ch_"): string {
  let n = from;
  while (current.some((c) => c.id === prefix + n.toString(36))) n += 1;
  return prefix + n.toString(36);
}

/** An id for a new shared chapter: made of the time, not of its name, so a deleted chapter's id is never used again. In
 * another storyline than the first it starts with that one's, as every `newId` does ("exterior_ch_…"). */
export function newChapterId(current: { id: string }[]): string {
  return freshId(current, Date.now(), newId("ch", []) + "_");
}

/** A chapter's fade for reading: in seconds under a minute ("6 s" for 0.1), else in minutes ("20 min"). */
export function fmtFade(minutes: number): string {
  return minutes < 1 ? `${Math.max(1, Math.round(minutes * 60))} s` : `${minutes} min`;
}

/** A new shared chapter: one empty look, a 20 minute fade, no music. */
export function blankChapter(id: string, name: string, color: string): ChapterDef {
  return {
    id,
    name,
    note: "",
    color,
    fade_minutes: 20,
    variants: [{ key: "default", label: "Default", when: {}, scene_ids: [], note: "" }],
    motion_entity: null,
    motion_hold_minutes: 5,
    reevaluate: true,
    music: null,
    pace: null,
    on_hand_change: "hold",
    hold_minutes: 60,
    leave_on: false,
  };
}

/** What a use of the shared chapter `def` carries from it: its shared fields and `ref`. The server stores only the place,
 * but a draft holds these so it shows the chapter before it is saved. */
export function useOf(def: ChapterDef): Omit<Chapter, "id" | "enabled" | "start" | "hold" | "end"> {
  const { id: ref, ...shared } = def;
  return { ...shared, ref };
}

/** The storyline's default beneath every day: the shared chapter the settings name, when it exists and the chapters are known
 * (null: not yet). */
export function storylineDefault(chapters: ChapterDef[] | null, settings: Settings | null): ChapterDef | undefined {
  return chapters?.find((d) => d.id === settings?.default_chapter);
}

/** What runs on a day with no template, to end a sentence with: the storyline's default (`beneath`), when it has one that
 * exists, else nothing. Every page says it in these words. */
export function withNoTemplate(beneath: { name: string } | null | undefined): string {
  return beneath ? `no template: ${beneath.name} runs beneath all day` : "nothing runs";
}

/** One use of a shared chapter: a template that uses it, with each of its chapters that does (a chapter may be used more than
 * once), or the storyline, whose default beneath every day it is (`template` null, no places). */
export interface ChapterUse {
  template: Template | null;
  places: Chapter[]; // the template's chapters that use the shared chapter, in the template's order
  beneath: boolean; // the template, or the storyline, picks it as its default
}

/** Each template that uses the shared chapter `chapterId`, or names it as its default, in order of template name; and last the
 * storyline, when `everyDay`, the default beneath every day, is that chapter. */
export function chapterUses(chapterId: string, templates: Template[], everyDay: string | null): ChapterUse[] {
  const uses: ChapterUse[] = [];
  for (const template of templates) {
    const places = (template.chapters ?? []).filter((c) => c.ref === chapterId);
    const beneath = template.default_chapter === chapterId;
    if (places.length || beneath) uses.push({ template, places, beneath });
  }
  return [...uses.sort((a, b) => nameOf(a).localeCompare(nameOf(b))), ...(everyDay === chapterId ? [{ template: null, places: [], beneath: true }] : [])];
}

const nameOf = (u: ChapterUse) => u.template?.name ?? "";

/** The table's cell: "–", "Standard day", "Standard day ×2, Quiet day", "Quiet day, the default of Standard day", "the
 * storyline's default". */
export function describeChapterUse(uses: ChapterUse[]): string {
  if (!uses.length) return "–";
  const placed = uses.filter((u) => u.places.length).map((u) => (u.places.length > 1 ? `${nameOf(u)} ×${u.places.length}` : nameOf(u)));
  const beneath = uses.filter((u) => u.beneath).map((u) => (u.template ? `the default of ${u.template.name}` : "the storyline's default"));
  return [...placed, ...beneath].join(", ");
}

/** Why a chapter in use cannot be deleted: "Used by the template Standard day." / "Used by the templates Quiet day,
 * Standard day." / "The default of the template Quiet day." / "The storyline's default.", each sentence that is so. */
export function whyChapterKept(uses: ChapterUse[]): string {
  const said = (names: string[], one: string, many: string) => (names.length ? (names.length === 1 ? `${one} ${names[0]}.` : `${many} ${names.join(", ")}.`) : null);
  const placed = said(uses.filter((u) => u.places.length).map(nameOf), "Used by the template", "Used by the templates");
  const beneath = said(uses.filter((u) => u.beneath && u.template).map(nameOf), "The default of the template", "The default of the templates");
  return [placed, beneath, uses.some((u) => !u.template) ? "The storyline's default." : null].filter(Boolean).join(" ");
}

/**
 * What a template or a day stores of a chapter that uses a shared one: only its place (which chapter, when it starts,
 * its hold, when it ends, whether it is on, whether its music waits). The rest arrives filled in from the shared chapter and is changed on the Chapters page;
 * sent back, a stale copy of it would be refused. A chapter with no shared chapter is sent whole, as it is. `end` is
 * always sent, null included: the server keeps a stored end when the key is missing (a page from before ends). An end always
 * has its `quiet_minutes`, null for every kind but "quiet".
 */
export function placeOf(c: Chapter): Chapter {
  const end = c.end ? { ...c.end, quiet_minutes: c.end.quiet_minutes ?? null } : null;
  if (!c.ref) return { ...c, end };
  return { id: c.id, ref: c.ref, enabled: c.enabled, start: c.start, hold: c.hold ?? null, end, music_now: !!c.music_now } as Chapter;
}

/** A template or a day plan as it is sent to be saved: each chapter that uses a shared one sent as its place only. */
export function withPlaces<T extends { chapters?: Chapter[] | null }>(doc: T): T {
  const out: T & { extra_chapters?: Chapter[] | null } = { ...doc };
  if (out.chapters) out.chapters = out.chapters.map(placeOf);
  if (out.extra_chapters) out.extra_chapters = out.extra_chapters.map(placeOf);
  return out;
}
