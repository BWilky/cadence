import type { Chapter, Template } from "./types";

/** One template that uses a shared chapter, with each of its chapters that does (a chapter may be used more than once). */
export interface ChapterUse {
  template: Template;
  places: Chapter[]; // the template's chapters that use the shared chapter, in the template's order
}

/** Each template that uses the shared chapter `chapterId`, in order of template name. */
export function chapterUses(chapterId: string, templates: Template[]): ChapterUse[] {
  const uses: ChapterUse[] = [];
  for (const template of templates) {
    const places = (template.chapters ?? []).filter((c) => c.ref === chapterId);
    if (places.length) uses.push({ template, places });
  }
  return uses.sort((a, b) => a.template.name.localeCompare(b.template.name));
}

/** The table's cell: "–", "Standard day", "Standard day ×2, Quiet day". */
export function describeChapterUse(uses: ChapterUse[]): string {
  if (!uses.length) return "–";
  return uses.map((u) => (u.places.length > 1 ? `${u.template.name} ×${u.places.length}` : u.template.name)).join(", ");
}

/** Why a chapter in use cannot be deleted: "Used by the template Standard day." / "Used by the templates Quiet day, Standard day." */
export function whyChapterKept(uses: ChapterUse[]): string {
  const names = uses.map((u) => u.template.name);
  return names.length === 1 ? `Used by the template ${names[0]}.` : `Used by the templates ${names.join(", ")}.`;
}

/**
 * What a template or a day stores of a chapter that uses a shared one: only its place (which chapter, when it starts,
 * its hold, whether it is on). The rest arrives filled in from the shared chapter and is changed on the Chapters page;
 * sent back, a stale copy of it would be refused. A chapter with no shared chapter is sent whole, as it is.
 */
export function placeOf(c: Chapter): Chapter {
  if (!c.ref) return c;
  return { id: c.id, ref: c.ref, enabled: c.enabled, start: c.start, hold: c.hold ?? null } as Chapter;
}

/** A template or a day plan as it is sent to be saved: each chapter that uses a shared one sent as its place only. */
export function withPlaces<T extends { chapters?: Chapter[] | null }>(doc: T): T {
  const out: T & { extra_chapters?: Chapter[] | null } = { ...doc };
  if (out.chapters) out.chapters = out.chapters.map(placeOf);
  if (out.extra_chapters) out.extra_chapters = out.extra_chapters.map(placeOf);
  return out;
}
