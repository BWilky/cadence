import { mdiArrowDown, mdiArrowUp, mdiContentCopy, mdiDotsHorizontal, mdiPlus, mdiStarOutline, mdiTrashCanOutline } from "@mdi/js";
import { useEffect, useState } from "react";
import { api, describeStart, navigate } from "../api";
import { byName, useOf, withPlaces } from "../chapterUse";
import type { CadenceScene, Chapter, ChapterDef, Settings, Template } from "../types";
import { PlaceEditor } from "./PlaceEditor";
import { PresenceEditor, presenceProblem } from "./Presence";
import { defaultStart } from "./StartEditor";
import { useUnsavedGuard } from "./unsaved";
import { Btn, Chip, ColorPicker, Confirm, DropMenu, Fold, Icon, IconBtn, Loading, Section, toast } from "./ui";
import type { DropItem } from "./ui";

export function TemplateEditor(props: { template: Template; scenes: CadenceScene[]; settings: Settings; isDefault: boolean; onSaved: () => Promise<void>; onDuplicate: () => Promise<void>; onDeleted: () => void }) {
  const [t, setT] = useState<Template>(props.template);
  const [open, setOpen] = useState<string | null>(props.template.chapters[0]?.id ?? null);
  const dirty = JSON.stringify(t) !== JSON.stringify(props.template);
  const [saving, setSaving] = useState(false);
  const guard = useUnsavedGuard(dirty, props.template.name);
  const [chapters, setChapters] = useState<ChapterDef[] | null>(null); // the shared chapters; null until they load
  const loadChapters = () =>
    api
      .get<ChapterDef[]>("api/chapters")
      .then(setChapters)
      .catch((e) => toast(`Could not load the chapters: ${(e as Error).message}`, true));
  useEffect(() => {
    void loadChapters();
  }, []);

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
      setT(await api.put<Template>(`api/templates/${encodeURIComponent(t.id)}`, withPlaces({ ...t, presence: sorted })));
      await props.onSaved();
      void loadChapters(); // a chapter written out in full was made a shared one by the save: the list must have it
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
  // A use of a shared chapter: its own place, with the chapter's fields alongside so the fold shows it before the save.
  const addChapter = (def: ChapterDef) => {
    const id = "ch_" + Date.now().toString(36);
    const c: Chapter = { ...useOf(def), id, enabled: true, start: defaultStart("clock") };
    setT({ ...t, chapters: [...t.chapters, c] });
    setOpen(id);
  };
  const addItems: DropItem[] = [
    ...byName(chapters ?? []).map((d) => ({ label: d.name, swatch: d.color ?? null, onClick: () => addChapter(d) })),
    ...(chapters?.length ? [{ divider: true } as const] : []),
    { label: "New chapter…", icon: mdiPlus, onClick: () => navigate("chapters") },
  ];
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
            {open !== c.id ? null : chapters ? <PlaceEditor chapter={c} chapters={chapters} onChange={(p) => setChapter(c.id, p)} /> : <Loading />}
          </Fold>
        ))}
        <DropMenu items={addItems} width={260}>
          {({ toggle }) => (
            <button type="button" className="add-tile w-full" onClick={toggle} disabled={!chapters}>
              <Icon path={mdiPlus} />
              Add chapter
            </button>
          )}
        </DropMenu>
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
