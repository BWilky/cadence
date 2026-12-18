import { mdiArrowDown, mdiArrowUp, mdiContentCopy, mdiDotsHorizontal, mdiPlus, mdiStarOutline, mdiTrashCanOutline } from "@mdi/js";
import { useState } from "react";
import { api, describeStart } from "../api";
import type { CadenceScene, Chapter, Settings, Template } from "../types";
import { ChapterEditor } from "./ChapterEditor";
import { PresenceEditor, presenceProblem } from "./Presence";
import { defaultStart } from "./StartEditor";
import { useUnsavedGuard } from "./unsaved";
import { Btn, COLORS, Chip, ColorPicker, Confirm, DropMenu, Fold, Icon, IconBtn, Section, toast } from "./ui";

export function TemplateEditor(props: { template: Template; scenes: CadenceScene[]; settings: Settings; isDefault: boolean; onSaved: () => Promise<void>; onDuplicate: () => Promise<void>; onDeleted: () => void }) {
  const [t, setT] = useState<Template>(props.template);
  const [open, setOpen] = useState<string | null>(props.template.chapters[0]?.id ?? null);
  const dirty = JSON.stringify(t) !== JSON.stringify(props.template);
  const [saving, setSaving] = useState(false);
  const guard = useUnsavedGuard(dirty, props.template.name);

  const save = async () => {
    const problem = presenceProblem(t.presence);
    if (problem) {
      toast(problem, true);
      return;
    }
    setSaving(true);
    try {
      const sorted = t.presence ? { ...t.presence, timeouts: [...t.presence.timeouts].sort((a, b) => a.start.localeCompare(b.start)) } : t.presence;
      // The draft becomes what was stored: the server fills in defaults, and the draft would otherwise still look unsaved.
      setT(await api.put<Template>(`api/templates/${encodeURIComponent(t.id)}`, { ...t, presence: sorted }));
      await props.onSaved();
      toast("Template saved");
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setSaving(false);
    }
  };
  const makeDefault = async () => {
    try {
      await api.put("api/settings", { ...(await api.get<Settings>("api/settings")), default_template_id: t.id });
      await props.onSaved();
      toast(`${t.name} now runs on every day no rule takes`);
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  const remove = async () => {
    try {
      await api.del(`api/templates/${encodeURIComponent(t.id)}`);
      guard.leave("templates");
      props.onDeleted();
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  const setChapter = (id: string, patch: Partial<Chapter>) => setT({ ...t, chapters: t.chapters.map((c) => (c.id === id ? { ...c, ...patch } : c)) });
  const addChapter = () => {
    const id = "ch_" + Date.now().toString(36);
    const c: Chapter = {
      id,
      name: "New chapter",
      note: "",
      color: COLORS[t.chapters.length % COLORS.length],
      enabled: true,
      start: defaultStart("clock"),
      fade_minutes: 20,
      variants: [{ key: "default", label: "Default", when: {}, scene_ids: [], note: "" }],
      motion_entity: null,
      motion_hold_minutes: 5,
      reevaluate: true,
      music: null,
      pace: null,
    };
    setT({ ...t, chapters: [...t.chapters, c] });
    setOpen(id);
  };
  const move = (i: number, dir: -1 | 1) => {
    const arr = [...t.chapters];
    const j = i + dir;
    if (j < 0 || j >= arr.length) return;
    [arr[i], arr[j]] = [arr[j], arr[i]];
    setT({ ...t, chapters: arr });
  };

  return (
    <div className="flex flex-col gap-3.5">
      {guard.dialog}
      <Section>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0 flex-1">
            <input type="text" className="input title" value={t.name} onChange={(e) => setT({ ...t, name: e.target.value })} />
          </div>
          <div className="flex items-center gap-2">
            {!props.isDefault ? (
              <Btn sm icon={mdiStarOutline} onClick={makeDefault} title="Run this template on every day no rule or manual choice takes">
                Make default
              </Btn>
            ) : (
              <Chip tone="ok" title="Runs on every day no rule or manual choice takes">
                default
              </Chip>
            )}
            <Btn sm variant="ghost" icon={mdiContentCopy} onClick={() => guard.ask(props.onDuplicate)}>
              Duplicate
            </Btn>
            {!props.isDefault ? (
              <Confirm text="Delete this template?" icon={mdiTrashCanOutline} sm onYes={remove}>
                Delete
              </Confirm>
            ) : null}
          </div>
        </div>
        <textarea className="textarea w-full" value={t.description} onChange={(e) => setT({ ...t, description: e.target.value })} placeholder="What kind of day is this?" />
        <div className="inline-text">
          <span>Colour in the planner</span>
          <ColorPicker value={t.color} onChange={(c) => setT({ ...t, color: c })} />
        </div>
      </Section>

      <PresenceEditor value={t.presence} onChange={(p) => setT({ ...t, presence: p })} scenes={props.scenes} />

      <div className="flex flex-col gap-2">
        {t.chapters.map((c, i) => (
          <Fold
            key={c.id}
            open={open === c.id}
            onToggle={() => setOpen(open === c.id ? null : c.id)}
            dim={!c.enabled}
            head={
              <>
                <span className="swatch" style={{ background: c.color ?? "#556" }} />
                <span className="ft">{c.name}</span>
                <span className="fs">{describeStart(c.start, props.settings.sensor_groups)}</span>
                <span className="fs">
                  {c.variants.length} look{c.variants.length === 1 ? "" : "s"}
                  {c.music ? " · ♫ music" : ""}
                  {c.fade_minutes ? ` · ${c.fade_minutes} min fade` : ""}
                </span>
              </>
            }
            right={
              <DropMenu
                width={250}
                items={[
                  { label: "Move up", icon: mdiArrowUp, disabled: i === 0, onClick: () => move(i, -1) },
                  { label: "Move down", icon: mdiArrowDown, disabled: i >= t.chapters.length - 1, onClick: () => move(i, 1) },
                  { note: "Chapters run in order of their start times. This order only settles chapters that start at the same time." },
                  { divider: true },
                  { label: "Remove chapter", icon: mdiTrashCanOutline, danger: true, confirm: "Press again to remove", onClick: () => setT({ ...t, chapters: t.chapters.filter((x) => x.id !== c.id) }) },
                ]}
              >
                {({ toggle }) => <IconBtn icon={mdiDotsHorizontal} size="xs" label={`More for ${c.name}`} onClick={toggle} />}
              </DropMenu>
            }
          >
            {open === c.id ? <ChapterEditor chapter={c} scenes={props.scenes} onChange={(p) => setChapter(c.id, p)} /> : null}
          </Fold>
        ))}
        <button type="button" className="add-tile" onClick={addChapter}>
          <Icon path={mdiPlus} />
          Add chapter
        </button>
      </div>
      <div className="savebar">
        <Btn variant="primary" disabled={!dirty || saving} onClick={save}>
          Save template
        </Btn>
        {dirty ? (
          <Btn variant="ghost" onClick={() => setT(props.template)}>
            Discard
          </Btn>
        ) : null}
      </div>
    </div>
  );
}
