import { mdiContentCopy, mdiPlus, mdiStarOutline, mdiTrashCanOutline } from "@mdi/js";
import { useEffect, useRef, useState } from "react";
import { api, hhmm, hhmmAt } from "../api";
import { blankChapter, byName, chapterUses, freshId, newChapterId, useOf, withPlaces } from "../chapterUse";
import type { CadenceScene, Chapter, ChapterDef, ResolvedChapter, Settings, Template } from "../types";
import { ContextMenu, type MenuItem, type MenuState } from "./ContextMenu";
import { PlaceEditor } from "./PlaceEditor";
import { PresenceEditor, presenceProblem } from "./Presence";
import { defaultStart, movedStart } from "./StartEditor";
import { TemplateSlate } from "./TemplateSlate";
import type { TrackContext } from "./Track";
import { useUnsavedGuard } from "./unsaved";
import { Btn, Chip, COLORS, ColorPicker, Confirm, Dialog, DropMenu, Field, Icon, Loading, Section, Segmented, toast } from "./ui";
import type { DropItem } from "./ui";

const NARROW = "(max-width: 900px)"; // the panel sits below the slate, out of sight
const ADD_AT = 12 * 60; // the start (minutes of the day) a chapter added from the button gets

/**
 * A template's page: its name, description and colour, "Run only when occupied", then the day as a slate with the
 * picked chapter's panel beside it (below it on a narrow screen), and the save bar. `templates` is every stored
 * template, for "used in N templates".
 */
export function TemplateEditor(props: { template: Template; templates: Template[]; scenes: CadenceScene[]; settings: Settings; isDefault: boolean; onSaved: () => Promise<void>; onDuplicate: () => Promise<void>; onDeleted: () => void }) {
  const [t, setT] = useState<Template>(props.template);
  const [picked, setPicked] = useState<string | null>(null); // a use's id
  const [menu, setMenu] = useState<MenuState | null>(null); // the right-click menu
  const [naming, setNaming] = useState<number | null>(null); // "New chapter…" is asking for a name; the start (minutes) it gets
  const panelRef = useRef<HTMLDivElement>(null);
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

  // A use removed, or gone with a Discard, is no longer picked.
  // The latest drawing of the template, and the chapters it was drawn from: a row speaks for a use only while that use's
  // start is still what it was drawn from (the drawing follows a typed change a moment later).
  const [drawn, setDrawn] = useState<{ rows: ResolvedChapter[]; from: Chapter[] } | null>(null);
  const place = picked ? (t.chapters.find((c) => c.id === picked) ?? null) : null;
  useEffect(() => {
    if (picked && !place) setPicked(null);
  }, [picked, place]);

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
      // The default and the lamps choice are always sent, null included: the server keeps a stored value when a key is
      // missing (a page from before them), so leaving them out could not take a default away.
      const body = { ...t, presence: sorted, default_chapter: t.default_chapter ?? null, unnamed_lamps: t.unnamed_lamps ?? "leave" };
      setT(await api.put<Template>(`api/templates/${encodeURIComponent(t.id)}`, withPlaces(body)));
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

  // Every change to the chapters goes through the latest draft: "New chapter…" adds its use after a request.
  const setChapter = (id: string, patch: Partial<Chapter>) => setT((cur) => ({ ...cur, chapters: cur.chapters.map((c) => (c.id === id ? { ...c, ...patch } : c)) }));
  // Only a clock start is dragged; the drawing can be a moment behind the draft, so the draft's start is checked again.
  // A drag keeps a start's mark after midnight and changes only the time; taken to noon or later it clears the mark.
  const moveStart = (id: string, minute: number) =>
    setT((cur) => ({ ...cur, chapters: cur.chapters.map((c) => (c.id === id && c.start.kind === "clock" ? { ...c, start: movedStart(c.start, minute) } : c)) }));
  // Only a clock end is dragged, and only one there is: a drag never gives a chapter an end it does not have.
  const moveEnd = (id: string, minute: number) =>
    setT((cur) => ({ ...cur, chapters: cur.chapters.map((c) => (c.id === id && c.end?.kind === "clock" ? { ...c, end: { ...c.end, time: hhmm(minute) } } : c)) }));
  const removePlace = (id: string) => {
    setT((cur) => ({ ...cur, chapters: cur.chapters.filter((c) => c.id !== id) }));
    setPicked(null);
  };
  // Pick a use; on a narrow screen the panel is below the slate, so bring it into view.
  const rowOf = (p: Chapter) => (drawn?.from.find((c) => c.id === p.id) && JSON.stringify(drawn.from.find((c) => c.id === p.id)!.start) === JSON.stringify(p.start) ? (drawn.rows.find((r) => r.chapter_id === p.id) ?? null) : null);
  const show = (id: string) => {
    setPicked(id);
    if (window.matchMedia(NARROW).matches) requestAnimationFrame(() => panelRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
  };
  // A use of a shared chapter at a clock time, added at the end: its own place, with the chapter's fields alongside so
  // the slate's panel shows it before the save.
  // The id is chosen against the chapters as they are when the update applies ("New chapter…" adds after a request);
  // `from` makes it the same however often React runs the update. The effect below picks it once it is drawn.
  const added = useRef<string | null>(null);
  const addPlace = (def: ChapterDef, at: number) => {
    const from = Date.now();
    setT((cur) => {
      const id = freshId(cur.chapters, from);
      added.current = id;
      return { ...cur, chapters: [...cur.chapters, { ...useOf(def), id, enabled: true, start: movedStart(defaultStart("clock"), at) }] };
    });
  };
  useEffect(() => {
    const id = added.current;
    if (!id) return;
    added.current = null;
    show(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [t.chapters]);
  // "New chapter…": a shared chapter made and saved at once (as on the Chapters page), then used here.
  const createChapter = async (name: string, at: number) => {
    // The list here may be stale and a PUT overwrites: choose the id against what is stored now.
    const current = await api.get<ChapterDef[]>("api/chapters");
    const id = newChapterId(current);
    const def = await api.put<ChapterDef>(`api/chapters/${encodeURIComponent(id)}`, blankChapter(id, name, COLORS[current.length % COLORS.length]));
    setChapters([...current.filter((c) => c.id !== def.id), def]);
    addPlace(def, at);
  };

  const addItems: DropItem[] = [
    ...byName(chapters ?? []).map((d) => ({ label: d.name, swatch: d.color ?? null, onClick: () => addPlace(d, ADD_AT) })),
    ...(chapters?.length ? [{ divider: true } as const] : []),
    { label: "New chapter…", icon: mdiPlus, onClick: () => setNaming(ADD_AT) },
  ];
  const openMenu = (ctx: TrackContext) => {
    const at = ctx.minute; // minute 1440 and later is after midnight: the chapter added there is marked
    const items: MenuItem[] = [
      { label: `Add a chapter at ${hhmmAt(at)}`, title: true },
      ...byName(chapters ?? []).map((d) => ({ label: d.name, onClick: () => addPlace(d, at) })),
      ...(chapters?.length ? [{ divider: true, label: "" }] : []),
      { label: "New chapter…", onClick: () => setNaming(at) },
    ];
    setMenu({ x: ctx.x, y: ctx.y, items });
  };

  // How many templates use the picked chapter, this one as it is drafted counted in.
  const usedIn = (c: Chapter) => {
    if (!c.ref || !chapters?.some((d) => d.id === c.ref)) return null;
    const n = chapterUses(c.ref, [...props.templates.filter((x) => x.id !== t.id), t], null).length;
    return <span>· used in {n === 1 ? "1 template" : `${n} templates`}</span>;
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
      <BeneathEditor template={t} chapters={chapters} everyDay={props.settings.default_chapter} onChange={(patch) => setT((cur) => ({ ...cur, ...patch }))} />

      <div className="slate-cols">
        <div className="flex min-w-0 flex-col gap-2">
          <TemplateSlate template={t} picked={place?.id ?? null} groups={props.settings.sensor_groups} onPick={show} onMove={moveStart} onMoveEnd={moveEnd} onContext={openMenu} onDrawn={(rows, from) => setDrawn({ rows, from })} />
          <DropMenu items={addItems} width={260}>
            {({ toggle }) => (
              <button type="button" className="add-tile w-full" onClick={toggle} disabled={!chapters}>
                <Icon path={mdiPlus} />
                Add chapter
              </button>
            )}
          </DropMenu>
        </div>
        <div ref={panelRef} className="slate-panel">
          {place ? (
            <Section
              title={
                <span className="inline-flex min-w-0 items-center gap-2">
                  <span className="swatch" style={{ background: place.color ?? "#556" }} />
                  <span className="truncate">{place.name}</span>
                </span>
              }
            >
              {chapters ? <PlaceEditor key={place.id} row={rowOf(place)} chapter={place} chapters={chapters} places={t.chapters} onChange={(p) => setChapter(place.id, p)} aside={usedIn(place)} /> : <Loading />}
              <div className="flex justify-end">
                <Confirm text="Remove it from this template?" icon={mdiTrashCanOutline} sm onYes={() => removePlace(place.id)}>
                  Remove from template
                </Confirm>
              </div>
            </Section>
          ) : (
            <Section>
              <p className="help">Pick a chapter on the day, or add one.</p>
            </Section>
          )}
        </div>
      </div>
      <ContextMenu menu={menu} onClose={() => setMenu(null)} />
      {naming !== null ? <NewChapterDialog at={hhmmAt(naming)} onClose={() => setNaming(null)} onCreate={(name) => createChapter(name, naming)} /> : null}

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

/** The picker of a default: none, worded by `none`, then the storyline's chapters by name. One whose chapter is gone shows
 * "(missing chapter)". */
export function DefaultSelect(props: { value: string | null; none: string; chapters: ChapterDef[]; label?: string; onChange: (id: string | null) => void }) {
  const missing = props.value !== null && !props.chapters.some((d) => d.id === props.value);
  return (
    <select className="select sm w-full" aria-label={props.label} value={props.value ?? ""} onChange={(e) => props.onChange(e.target.value || null)}>
      <option value="">{props.none}</option>
      {missing ? <option value={props.value!}>(missing chapter)</option> : null}
      {byName(props.chapters).map((d) => (
        <option key={d.id} value={d.id}>
          {d.name}
        </option>
      ))}
    </select>
  );
}

/**
 * The template's default: a shared chapter that runs whenever the template runs and no chapter does, drawn beneath the
 * day on the slate. A chapter may be both used on the day and the default. With none picked it is the storyline's
 * (`everyDay`, the default beneath every day), named when there is one. With a default picked, what the lamps a look
 * does not name do; set back to "leave" when the default is set to None, so a default picked later starts from it.
 * `chapters` is null until the list loads.
 */
function BeneathEditor(props: { template: Template; chapters: ChapterDef[] | null; everyDay: string | null; onChange: (patch: Partial<Template>) => void }) {
  const picked = props.template.default_chapter ?? null;
  const inherited = props.chapters?.find((d) => d.id === props.everyDay);
  return (
    <Section>
      <Field label="Default beneath the day" help="Runs whenever this template runs and no chapter does. Its music is not used.">
        {props.chapters ? (
          <DefaultSelect
            value={picked}
            none={inherited ? `The storyline's (${inherited.name})` : "None"}
            chapters={props.chapters}
            onChange={(id) => props.onChange(id ? { default_chapter: id } : { default_chapter: null, unnamed_lamps: "leave" })}
          />
        ) : (
          <Loading />
        )}
      </Field>
      {picked !== null ? (
        <Field label="Lamps a look does not name">
          <Segmented
            sm
            className="wrap"
            value={props.template.unnamed_lamps ?? "leave"}
            onChange={(v) => props.onChange({ unnamed_lamps: v })}
            options={[
              { value: "leave", label: "Leave them as they are" },
              { value: "default", label: "Take the default's level" },
            ]}
          />
        </Field>
      ) : null}
    </Section>
  );
}

/** "New chapter…": asks for the name of a new shared chapter that this template then uses from `at`. */
function NewChapterDialog(props: { at: string; onClose: () => void; onCreate: (name: string) => Promise<void> }) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const go = async () => {
    if (busy || !name.trim()) return;
    setBusy(true);
    try {
      await props.onCreate(name.trim());
      props.onClose();
    } catch (e) {
      toast((e as Error).message, true);
      setBusy(false);
    }
  };
  const close = () => !busy && props.onClose();
  return (
    <Dialog
      open
      sm
      title="New chapter"
      onClose={close}
      foot={
        <>
          <span className="flex-1" />
          <Btn variant="ghost" onClick={close}>
            Cancel
          </Btn>
          <Btn variant="primary" disabled={busy || !name.trim()} onClick={go}>
            Add chapter
          </Btn>
        </>
      }
    >
      <Field label="Name">
        <input type="text" className="input w-full" autoFocus value={name} placeholder="Evening" onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void go()} />
      </Field>
      <p className="help">The chapter is kept on the Chapters page, where its looks, fade and music are set. This template uses it from {props.at}.</p>
    </Dialog>
  );
}
