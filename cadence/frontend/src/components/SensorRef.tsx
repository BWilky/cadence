import { useEffect, useState } from "react";
import { api } from "../api";
import type { SensorGroup, Settings, SkyLevel } from "../types";
import { EntityPicker } from "./ui";

let cache: { at: number; groups: SensorGroup[]; levels: SkyLevel[] | null } | null = null;
const listeners = new Set<(g: SensorGroup[], l: SkyLevel[] | null) => void>();

/** A level's name for display: its key when the name is blank. */
export const levelName = (lv: { name: string; key: string }): string => lv.name.trim() || lv.key;

export function invalidateSensorGroups(groups?: SensorGroup[], levels?: SkyLevel[]): void {
  cache = groups ? { at: Date.now(), groups, levels: levels ?? cache?.levels ?? null } : null;
  if (cache) listeners.forEach((l) => l(cache!.groups, cache!.levels));
}

/** Settings' light levels, dimmest first (cached with the sensor groups; Settings saves refresh it). null while they are not known (still loading, or the fetch failed): never an empty list for "not loaded". */
export function useSkyLevels(): SkyLevel[] | null {
  const [levels, setLevels] = useState<SkyLevel[] | null>(cache?.levels ?? null);
  useEffect(() => {
    const l = (_g: SensorGroup[], lv: SkyLevel[] | null) => setLevels(lv);
    listeners.add(l);
    if (!cache || Date.now() - cache.at > 60_000) {
      api
        .get<Settings>("api/settings")
        .then((s) => invalidateSensorGroups(s.sensor_groups ?? [], s.sky.levels))
        .catch(() => undefined);
    }
    return () => {
      listeners.delete(l);
    };
  }, []);
  return levels;
}

/** Cadence sensor groups from Settings (cached for a minute; Settings saves refresh it). */
export function useSensorGroups(): SensorGroup[] {
  const [groups, setGroups] = useState<SensorGroup[]>(cache?.groups ?? []);
  useEffect(() => {
    const l = (g: SensorGroup[]) => setGroups(g);
    listeners.add(l);
    if (!cache || Date.now() - cache.at > 60_000) {
      api
        .get<Settings>("api/settings")
        .then((s) => invalidateSensorGroups(s.sensor_groups ?? [], s.sky.levels))
        .catch(() => undefined);
    }
    return () => {
      listeners.delete(l);
    };
  }, []);
  return groups;
}

export function sensorLabel(ref: string | null | undefined, groups: SensorGroup[]): string {
  if (!ref) return "sensor";
  if (ref.startsWith("group:")) {
    const g = groups.find((x) => x.id === ref.slice(6));
    return g ? `${g.name} (group)` : ref;
  }
  return ref.replace(/^binary_sensor\./, "");
}

const isSensorish = (e: { entity_id: string }) => /^(binary_sensor|input_boolean|group|switch)\./.test(e.entity_id);

/** Pick a Cadence sensor group or a single Home Assistant entity. Value is an entity id or "group:<id>". */
export function SensorRef({ value, onChange, placeholder }: { value: string | null | undefined; onChange: (v: string | null) => void; placeholder?: string }) {
  const groups = useSensorGroups();
  const isGroup = !!value && value.startsWith("group:");
  const [mode, setMode] = useState<"group" | "entity">(isGroup || (!value && groups.length > 0) ? "group" : "entity");
  useEffect(() => {
    if (isGroup) setMode("group");
  }, [isGroup]);
  return (
    <div className="inline-text">
      <select
        className="select sm"
        value={mode === "group" ? (isGroup ? value : "") : "__entity"}
        onChange={(e) => {
          const v = e.target.value;
          if (v === "__entity") {
            setMode("entity");
            if (isGroup) onChange(null);
          } else {
            setMode("group");
            onChange(v || null);
          }
        }}
      >
        <option value="">{groups.length ? "Choose a sensor group…" : "No sensor groups yet"}</option>
        {groups.map((g) => (
          <option key={g.id} value={"group:" + g.id}>
            {g.name} ({g.mode} of {g.entities.length})
          </option>
        ))}
        <option value="__entity">Single Home Assistant entity…</option>
      </select>
      {mode === "entity" ? (
        <div className="min-w-64 flex-1">
          <EntityPicker value={isGroup ? null : value} onChange={onChange} filter={isSensorish} placeholder={placeholder ?? "binary_sensor, group, input_boolean…"} />
        </div>
      ) : null}
      {groups.length === 0 && mode === "group" ? <span className="help">Create groups under Settings → Sensor groups.</span> : null}
    </div>
  );
}
