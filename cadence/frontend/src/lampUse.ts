import type { CadenceScene, LampGroup, LampScene } from "./types";

/** The Cadence scenes that list the lamp scene, in order of name. The same test as DELETE /api/lamp-scenes/{id}. */
export function lampSceneUsers(lampSceneId: string, scenes: CadenceScene[]): CadenceScene[] {
  return scenes.filter((s) => s.lamp_scene_ids.includes(lampSceneId)).sort((a, b) => a.name.localeCompare(b.name));
}

/** The table's cell: "–", "Evening", "Evening · Evening dark", "3 scenes". */
export function describeLampSceneUsers(users: CadenceScene[]): string {
  if (!users.length) return "–";
  if (users.length === 1) return users[0].name;
  if (users.length === 2) return `${users[0].name} · ${users[1].name}`;
  return `${users.length} scenes`;
}

/** Why it cannot be deleted. */
export function whyLampSceneKept(users: CadenceScene[]): string {
  return `Used by the scene${users.length === 1 ? "" : "s"} ${users.map((u) => u.name).join(", ")}.`;
}

/** The lamp scenes that hold a level for at least one of the group's lamps, in order of name. */
export function lampScenesHolding(group: LampGroup, lampScenes: LampScene[]): LampScene[] {
  return lampScenes.filter((s) => group.entities.some((e) => e in s.levels)).sort((a, b) => a.name.localeCompare(b.name));
}

/** What deleting the group would do; "" when no lamp scene holds its lamps. */
export function describeGroupHeld(count: number): string {
  if (count <= 0) return "";
  return `${count} lamp scene${count === 1 ? " holds" : "s hold"} its lamps. Without the group, Cadence leaves those lamps alone.`;
}
