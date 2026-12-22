import type { Chapter, ChapterDef, Template, Variant } from "./types";

/** One template that uses a scene, and how. */
export interface SceneUse {
  template: Template;
  chapters: { chapter: Chapter; looks: Variant[] }[]; // chapters with a look that names the scene, in the template's order; each with those looks
  offScene: boolean; // template.presence?.off_scene_id === the scene's id
}

/** Everything that uses a scene: the templates, and the shared chapters with a look naming it that no template uses. */
export interface SceneUses {
  templates: SceneUse[];
  chapters: ChapterDef[]; // in name order
}

/** Whether anything uses the scene, which the server would refuse a delete for. */
export const sceneKept = (uses: SceneUses): boolean => uses.templates.length > 0 || uses.chapters.length > 0;

const names = (looks: Variant[], sceneId: string) => looks.filter((v) => v.scene_ids.includes(sceneId));

/**
 * Each template that uses the scene, in order of template name, and the shared chapters that name it in a look and that
 * no template uses. The same test as DELETE /api/scenes/{id}: a look of any chapter counts whether or not the chapter is
 * enabled, a shared chapter whether or not anything uses it, and the off scene whether or not presence is enabled.
 */
export function sceneUses(sceneId: string, templates: Template[], chapters: ChapterDef[]): SceneUses {
  const uses: SceneUse[] = [];
  const used = new Set<string>(); // shared chapters some template uses
  for (const template of templates) {
    for (const c of template.chapters) if (c.ref) used.add(c.ref);
    const found = template.chapters.map((chapter) => ({ chapter, looks: names(chapter.variants, sceneId) })).filter((c) => c.looks.length > 0);
    const offScene = template.presence?.off_scene_id === sceneId;
    if (found.length || offScene) uses.push({ template, chapters: found, offScene });
  }
  return {
    templates: uses.sort((a, b) => a.template.name.localeCompare(b.template.name)),
    chapters: chapters.filter((d) => !used.has(d.id) && names(d.variants, sceneId).length > 0).sort((a, b) => a.name.localeCompare(b.name)),
  };
}

/** Why a scene in use cannot be deleted: "Used by the template Occupied." / "Used by the templates Occupied, Camp week." /
 * "Used by the chapter Morning." when only chapters that no template uses name it. */
export function whySceneKept(uses: SceneUses): string {
  if (uses.templates.length) {
    const t = uses.templates.map((u) => u.template.name);
    return t.length === 1 ? `Used by the template ${t[0]}.` : `Used by the templates ${t.join(", ")}.`;
  }
  const c = uses.chapters.map((d) => d.name);
  return c.length === 1 ? `Used by the chapter ${c[0]}.` : `Used by the chapters ${c.join(", ")}.`;
}

/** The table's cell: "–", "Occupied · 3 chapters", "2 templates · 5 chapters · off scene", "1 chapter, in no template". */
export function describeSceneUse(uses: SceneUses): string {
  const t = uses.templates;
  if (!t.length) {
    const n = uses.chapters.length;
    return n ? `${n === 1 ? "1 chapter" : `${n} chapters`}, in no template` : "–";
  }
  const chapters = t.reduce((n, u) => n + u.chapters.length, 0);
  return [
    t.length === 1 ? t[0].template.name : `${t.length} templates`,
    chapters ? (chapters === 1 ? "1 chapter" : `${chapters} chapters`) : null,
    t.some((u) => u.offScene) ? "off scene" : null,
  ]
    .filter((p): p is string => p != null)
    .join(" · ");
}
