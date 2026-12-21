import type { Chapter, Template, Variant } from "./types";

/** One template that uses a scene, and how. */
export interface SceneUse {
  template: Template;
  chapters: { chapter: Chapter; looks: Variant[] }[]; // chapters with a look that names the scene, in the template's order; each with those looks
  offScene: boolean; // template.presence?.off_scene_id === the scene's id
}

/**
 * Each template that uses the scene, in order of template name. The same test as DELETE /api/scenes/{id}:
 * a look of any chapter counts whether or not the chapter is enabled, and the off scene whether or not presence is enabled.
 */
export function sceneUses(sceneId: string, templates: Template[]): SceneUse[] {
  const uses: SceneUse[] = [];
  for (const template of templates) {
    const chapters = template.chapters
      .map((chapter) => ({
        chapter,
        looks: chapter.variants.filter((v) => v.scene_ids.includes(sceneId)),
      }))
      .filter((c) => c.looks.length > 0);
    const offScene = template.presence?.off_scene_id === sceneId;
    if (chapters.length || offScene) uses.push({ template, chapters, offScene });
  }
  return uses.sort((a, b) => a.template.name.localeCompare(b.template.name));
}

/** Why a scene in use cannot be deleted: "Used by the template Occupied." / "Used by the templates Occupied, Camp week." */
export function whySceneKept(uses: SceneUse[]): string {
  const names = uses.map((u) => u.template.name);
  return names.length === 1 ? `Used by the template ${names[0]}.` : `Used by the templates ${names.join(", ")}.`;
}

/** The table's cell: "–", "Occupied · 3 chapters", "2 templates · 5 chapters · off scene". */
export function describeSceneUse(uses: SceneUse[]): string {
  if (!uses.length) return "–";
  const chapters = uses.reduce((n, u) => n + u.chapters.length, 0);
  return [
    uses.length === 1 ? uses[0].template.name : `${uses.length} templates`,
    chapters ? (chapters === 1 ? "1 chapter" : `${chapters} chapters`) : null,
    uses.some((u) => u.offScene) ? "off scene" : null,
  ]
    .filter((p): p is string => p != null)
    .join(" · ");
}
