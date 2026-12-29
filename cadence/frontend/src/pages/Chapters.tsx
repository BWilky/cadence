import { mdiBookmarkMultipleOutline, mdiBookOpenPageVariantOutline, mdiContentCopy, mdiPencilOutline, mdiPlus, mdiTrashCanOutline } from "@mdi/js";
import { useEffect, useState } from "react";
import { api, decodeId, describeStart, href, navigate } from "../api";
import { blankChapter, byName, chapterUses, describeChapterUse, fmtFade, newChapterId, whyChapterKept } from "../chapterUse";
import type { ChapterUse } from "../chapterUse";
import { ChapterEditor } from "../components/ChapterEditor";
import { useSensorGroups } from "../components/SensorRef";
import { Table } from "../components/Table";
import { useUnsavedGuard } from "../components/unsaved";
import { Btn, COLORS, Confirm, IconBtn, Loading, Page, Section, toast } from "../components/ui";
import type { DropItem } from "../components/ui";
import type { CadenceScene, ChapterDef, Settings, Template } from "../types";

const BACK = { href: href("chapters"), label: "Chapters" };

/** The Chapters page: `path` is "" for the table, "<id>" for a chapter's page. */
export function Chapters({ path }: { path: string }) {
  const [list, setList] = useState<ChapterDef[]>([]);
  const [scenes, setScenes] = useState<CadenceScene[]>([]);
  // What can use a chapter: the templates, and the storyline's default beneath every day. null: a request for them failed, so
  // "Used in" is unknown, not "nothing".
  const [users, setUsers] = useState<{ templates: Template[]; everyDay: string | null } | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null); // why the page could not load, while nothing has

  const reload = async () => {
    try {
      const [c, s, u] = await Promise.all([
        api.get<ChapterDef[]>("api/chapters"),
        api.get<CadenceScene[]>("api/scenes"),
        // A secondary column: its failure must not block the page, and the console says why it shows Unknown.
        Promise.all([api.get<Template[]>("api/templates"), api.get<Settings>("api/settings")]).then(
          ([templates, settings]) => ({ templates, everyDay: settings.default_chapter }),
          (e) => {
            console.warn("Could not load what uses the chapters:", e);
            return null;
          },
        ),
      ]);
      setList(c);
      setScenes(s);
      setUsers(u);
      setLoaded(true);
      setLoadError(null);
    } catch (e) {
      if (!loaded) setLoadError((e as Error).message); // nothing has loaded: say why in place of the spinner
      throw e;
    }
  };
  useEffect(() => {
    reload().catch((e) => toast(e.message, true));
  }, []);

  const fail = (e: Error) => toast(e.message, true);
  // A refused delete usually means the table is stale: show the server's message, then reload so the row shows what uses it.
  const failAndRefresh = (e: Error) => {
    fail(e);
    reload().catch((err) => console.warn("Could not reload the chapters:", err));
  };
  const create = async () => {
    // The page's list may be stale and a PUT overwrites: choose the id against what is stored now.
    const current = await api.get<ChapterDef[]>("api/chapters");
    const id = newChapterId(current);
    const c = blankChapter(id, "New chapter", COLORS[current.length % COLORS.length]);
    await api.put(`api/chapters/${encodeURIComponent(id)}`, c);
    await reload();
    navigate("chapters/" + encodeURIComponent(id));
  };
  const duplicate = async (c: ChapterDef) => {
    const id = newChapterId(await api.get<ChapterDef[]>("api/chapters"));
    await api.put(`api/chapters/${encodeURIComponent(id)}`, { ...c, id, name: c.name + " (copy)" });
    await reload();
    navigate("chapters/" + encodeURIComponent(id));
  };
  const remove = async (c: ChapterDef) => {
    await api.del(`api/chapters/${encodeURIComponent(c.id)}`);
    await reload();
  };
  // The templates that use a chapter or pick it as their default, and the storyline when it does, which is also why it cannot
  // be deleted. With them unknown the server decides.
  const usesOf = (c: ChapterDef): ChapterUse[] | null => (users ? chapterUses(c.id, users.templates, users.everyDay) : null);
  const chapterMenu = (c: ChapterDef): DropItem[] => {
    const uses = usesOf(c) ?? [];
    const kept = uses.length > 0;
    return [
      { label: "Edit", icon: mdiPencilOutline, onClick: () => navigate("chapters/" + encodeURIComponent(c.id)) },
      { label: "Duplicate", icon: mdiContentCopy, onClick: () => duplicate(c).catch(fail) },
      { divider: true },
      { label: "Delete", icon: mdiTrashCanOutline, danger: true, confirm: "Press again to delete", disabled: kept, onClick: () => remove(c).catch(failAndRefresh) },
      ...(kept ? [{ note: whyChapterKept(uses) }] : []),
    ];
  };

  // In place of the spinner when the first load failed.
  const loading = loadError ? (
    <Section>
      <div className="empty">{`Could not load the chapters: ${loadError}`}</div>
    </Section>
  ) : (
    <Loading />
  );
  // Each view gets its own Page, so its scrolling body starts at the top rather than where the last view left it.
  const view = "v:" + path;

  // ---------------------------------------------------------------- a chapter's page
  if (path) {
    const id = decodeId(path);
    const current = list.find((c) => c.id === id);
    return (
      <Page key={view} title={current?.name ?? ""} back={BACK}>
        <div className="drill">
          {!loaded ? (
            loading
          ) : !current ? (
            <Section>
              <div className="empty">This chapter no longer exists.</div>
            </Section>
          ) : (
            <ChapterPage
              key={current.id}
              chapter={current}
              scenes={scenes}
              uses={usesOf(current)}
              onSaved={reload}
              onDuplicate={() =>
                duplicate(current).catch((e) => {
                  fail(e);
                  throw e; // the editor's guard needs to know it failed
                })
              }
              onDeleted={() => reload().catch(fail)}
            />
          )}
        </div>
      </Page>
    );
  }

  // ---------------------------------------------------------------- the table
  if (!loaded)
    return (
      <Page key={view} title="Chapters" icon={mdiBookmarkMultipleOutline}>
        {loading}
      </Page>
    );
  const rows = byName(list);
  return (
    <Page key={view} title="Chapters" icon={mdiBookmarkMultipleOutline}>
      <Section
        icon={mdiBookmarkMultipleOutline}
        title="Chapters"
        count={`${list.length}`}
        tuck={list.length > 0}
        intro="A chapter is a part of the day: its looks, its fade and its music. Templates use chapters and give each one a start. A change to a chapter reaches every template that uses it."
        actions={<IconBtn icon={mdiPlus} label="New chapter" size="sm" soft onClick={() => create().catch(fail)} />}
      >
        <Table
          rows={rows}
          rowKey={(c) => c.id}
          rowHref={(c) => href("chapters/" + encodeURIComponent(c.id))}
          onRowClick={(c) => navigate("chapters/" + encodeURIComponent(c.id))}
          menu={chapterMenu}
          menuLabel={(c) => `More for ${c.name}`}
          empty="No chapters yet."
          columns={[
            {
              key: "name",
              head: "Name",
              link: true,
              cell: (c) => (
                <span className="cell">
                  <span className="swatch" style={{ background: c.color ?? "#556" }} />
                  <span className="nm">{c.name}</span>
                </span>
              ),
            },
            { key: "looks", head: "Looks", cell: (c) => (c.variants.length === 1 ? "1 look" : `${c.variants.length} looks`) },
            { key: "fade", head: "Fade", narrowHide: true, cell: (c) => (c.fade_minutes ? fmtFade(c.fade_minutes) : "–") },
            { key: "music", head: "Music", narrowHide: true, cell: (c) => musicCell(c) },
            {
              key: "used",
              head: "Used in",
              cell: (c) => {
                const uses = usesOf(c);
                return uses ? describeChapterUse(uses) : <span title="Could not load what uses the chapters.">Unknown</span>;
              },
            },
          ]}
        />
      </Section>
    </Page>
  );
}

/** The Music cell: "♫" and what the chapter first plays, when that has a name; "–" with no music. */
function musicCell(c: ChapterDef): string {
  if (!c.music) return "–";
  const label = c.music.plays[0]?.label;
  return label ? `♫ ${label}` : "♫";
}

/** A chapter's own page: the chapter editor on a draft, where it is used, and the save bar. */
function ChapterPage(props: { chapter: ChapterDef; scenes: CadenceScene[]; uses: ChapterUse[] | null; onSaved: () => Promise<void>; onDuplicate: () => Promise<void>; onDeleted: () => void }) {
  const [d, setD] = useState<ChapterDef>(props.chapter);
  const [saving, setSaving] = useState(false);
  const groups = useSensorGroups();
  const used = !!props.uses?.length; // a template uses it, or it is the storyline's default: the server would refuse the delete
  const dirty = JSON.stringify(d) !== JSON.stringify(props.chapter);
  const guard = useUnsavedGuard(dirty, props.chapter.name);

  const save = async () => {
    setSaving(true);
    try {
      // The draft becomes what was stored: the server fills in defaults, and the draft would otherwise still look unsaved.
      setD(await api.put<ChapterDef>(`api/chapters/${encodeURIComponent(d.id)}`, d));
      await props.onSaved();
      toast("Chapter saved");
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setSaving(false);
    }
  };
  const remove = async () => {
    try {
      await api.del(`api/chapters/${encodeURIComponent(d.id)}`);
      guard.leave("chapters");
      props.onDeleted();
    } catch (e) {
      toast((e as Error).message, true);
      // It may have come into use since the page loaded: reload so Delete greys out with the reason.
      try {
        await props.onSaved();
      } catch (err) {
        console.warn("Could not reload after a refused delete:", err);
      }
    }
  };

  return (
    <div className="flex min-w-0 flex-col gap-3.5">
      {guard.dialog}
      <Section>
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Btn sm variant="ghost" icon={mdiContentCopy} onClick={() => guard.ask(props.onDuplicate)}>
            Duplicate
          </Btn>
          <Confirm text="Delete this chapter?" icon={mdiTrashCanOutline} sm disabled={used} onYes={remove}>
            Delete
          </Confirm>
        </div>
        {used ? <p className="help">{whyChapterKept(props.uses!)}</p> : null}
        {props.uses?.some((u) => u.template) ? <p className="help">Changes here reach every template that uses this chapter.</p> : null}
        <ChapterEditor chapter={d} scenes={props.scenes} onChange={(p) => setD({ ...d, ...p })} />
      </Section>

      <Section icon={mdiBookOpenPageVariantOutline} title="Used in" count={props.uses ? `${props.uses.length}` : undefined}>
        {!props.uses ? (
          <p className="help">What uses this chapter could not be loaded.</p>
        ) : props.uses.length ? (
          <div className="flex flex-col gap-1.5">
            {props.uses.map((u) =>
              u.template ? (
                <div key={u.template.id} className="inline-text">
                  <span className="swatch" style={{ background: u.template.color ?? "#556" }} />
                  <a className="link" href={href("templates/" + encodeURIComponent(u.template.id))}>
                    {u.template.name}
                  </a>
                  <span>· {[...u.places.map((p) => describeStart(p.start, groups)), ...(u.beneath ? ["the default beneath the day"] : [])].join(", ")}</span>
                </div>
              ) : (
                <div key="every day" className="inline-text">
                  <a className="link" href={href("settings")}>
                    Settings
                  </a>
                  <span>· the default beneath every day</span>
                </div>
              ),
            )}
          </div>
        ) : (
          <p className="help">Not used by any template yet.</p>
        )}
      </Section>

      <div className="savebar">
        <Btn variant="primary" disabled={!dirty || saving} onClick={save}>
          Save chapter
        </Btn>
        {dirty ? (
          <Btn variant="ghost" onClick={() => setD(props.chapter)}>
            Discard
          </Btn>
        ) : null}
      </div>
    </div>
  );
}
