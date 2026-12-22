import { mdiContentCopy, mdiInformationOutline, mdiPaletteOutline, mdiPencilOutline, mdiPlay, mdiPlus, mdiTrashCanOutline } from "@mdi/js";
import { useEffect, useState } from "react";
import { api, decodeId, lampsApi, navigate, slug } from "../api";
import { SceneEditor } from "../components/SceneEditor";
import { SceneInspect } from "../components/SceneInspect";
import { Table } from "../components/Table";
import { COLORS, IconBtn, Loading, Page, Section, toast } from "../components/ui";
import type { DropItem } from "../components/ui";
import { describeSceneUse, sceneKept, sceneUses, whySceneKept } from "../sceneUse";
import type { SceneUses } from "../sceneUse";
import type { CadenceScene, ChapterDef, LampScene, Settings, Template } from "../types";

const BACK = { href: "#/scenes", label: "Scenes" };

/** The Scenes page: `path` is "" for the table, "<id>" for a scene's page. */
export function Scenes({ path }: { path: string }) {
  const [list, setList] = useState<CadenceScene[]>([]);
  const [lampScenes, setLampScenes] = useState<LampScene[]>([]);
  const [templates, setTemplates] = useState<Template[] | null>(null); // null: the request failed, so "Used by" is unknown, not "nothing"
  const [chapters, setChapters] = useState<ChapterDef[] | null>(null); // the shared chapters; null as for the templates
  const [settings, setSettings] = useState<Settings | null>(null); // null: the request failed; Inspect then words a sensor start by its entity id
  const [inspecting, setInspecting] = useState<string | null>(null); // a scene id
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null); // why the page could not load, while nothing has

  // The pop-up belongs to the table: a browser Back from a scene's page and Forward again must not bring it back.
  useEffect(() => setInspecting(null), [path]);

  const reload = async () => {
    try {
      const [s, ls, t, ch, st] = await Promise.all([
        api.get<CadenceScene[]>("api/scenes"),
        lampsApi.scenes(),
        // A secondary column: its failure must not block the page, and the console says why it shows Unknown.
        api.get<Template[]>("api/templates").catch((e) => {
          console.warn("Could not load the templates:", e);
          return null;
        }),
        // Secondary in the same way: a chapter that no template uses still keeps its scenes.
        api.get<ChapterDef[]>("api/chapters").catch((e) => {
          console.warn("Could not load the chapters:", e);
          return null;
        }),
        // Also secondary: it only names the sensor groups in Inspect.
        api.get<Settings>("api/settings").catch((e) => {
          console.warn("Could not load the settings:", e);
          return null;
        }),
      ]);
      setList(s);
      setTemplates(t);
      setChapters(ch);
      setSettings(st);
      setLampScenes(ls);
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
    reload().catch((err) => console.warn("Could not reload the scenes:", err));
  };
  const create = async () => {
    const name = window.prompt("Scene name", "New scene");
    if (!name) return;
    // The page's list may be stale and a PUT overwrites: choose the id against what is stored now.
    const current = await api.get<CadenceScene[]>("api/scenes");
    let id = slug(name);
    if (current.some((s) => s.id === id)) id += "_" + Date.now().toString(36);
    const s: CadenceScene = { id, name, description: "", color: COLORS[current.length % COLORS.length], ha_scenes: [], extra_actions: [], lamp_scene_ids: [] };
    await api.put(`api/scenes/${encodeURIComponent(id)}`, s);
    await reload();
    navigate("scenes/" + encodeURIComponent(id));
  };
  const duplicate = async (s: CadenceScene) => {
    const id = slug(s.name + " copy") + "_" + Date.now().toString(36);
    await api.put(`api/scenes/${encodeURIComponent(id)}`, { ...s, id, name: s.name + " (copy)" });
    await reload();
    navigate("scenes/" + encodeURIComponent(id));
  };
  const test = async (s: CadenceScene) => {
    const r = await api.post<{ dry_run: boolean }>(`api/scenes/${encodeURIComponent(s.id)}/test`);
    toast(r.dry_run ? "Dry run: actions logged under Activity" : "Scene fired");
  };
  const remove = async (s: CadenceScene) => {
    await api.del(`api/scenes/${encodeURIComponent(s.id)}`);
    await reload();
  };
  // What keeps a scene in use, which is also why it cannot be deleted. With the templates or the chapters unknown: null,
  // and the server decides.
  const usesOf = (s: CadenceScene): SceneUses | null => (templates && chapters ? sceneUses(s.id, templates, chapters) : null);
  const sceneMenu = (s: CadenceScene): DropItem[] => {
    const uses = usesOf(s);
    const kept = !!uses && sceneKept(uses);
    return [
      { label: "Edit", icon: mdiPencilOutline, onClick: () => navigate("scenes/" + encodeURIComponent(s.id)) },
      { label: "Inspect", icon: mdiInformationOutline, onClick: () => setInspecting(s.id) },
      { label: "Test now", icon: mdiPlay, confirm: "Press again to send to the lights", onClick: () => test(s).catch(fail) },
      { label: "Duplicate", icon: mdiContentCopy, onClick: () => duplicate(s).catch(fail) },
      { divider: true },
      { label: "Delete", icon: mdiTrashCanOutline, danger: true, confirm: "Press again to delete", disabled: kept, onClick: () => remove(s).catch(failAndRefresh) },
      ...(uses && kept ? [{ note: whySceneKept(uses) }] : []),
    ];
  };

  // In place of the spinner when the first load failed.
  const loading = loadError ? (
    <Section>
      <div className="empty">{`Could not load the scenes: ${loadError}`}</div>
    </Section>
  ) : (
    <Loading />
  );
  // Each view gets its own Page, so its scrolling body starts at the top rather than where the last view left it.
  const view = "v:" + path;

  // ---------------------------------------------------------------- a scene's page
  if (path) {
    const id = decodeId(path);
    const current = list.find((s) => s.id === id);
    return (
      <Page key={view} title={current?.name ?? ""} back={BACK}>
        <div className="drill">
          {!loaded ? (
            loading
          ) : !current ? (
            <Section>
              <div className="empty">This scene no longer exists.</div>
            </Section>
          ) : (
            <SceneEditor key={current.id} scene={current} lampScenes={lampScenes} uses={usesOf(current)} onSaved={reload} onDeleted={() => reload().catch(fail)} />
          )}
        </div>
      </Page>
    );
  }

  // ---------------------------------------------------------------- the table
  if (!loaded)
    return (
      <Page key={view} title="Scenes" icon={mdiPaletteOutline}>
        {loading}
      </Page>
    );
  const inspected = inspecting ? list.find((s) => s.id === inspecting) : undefined;
  const rows = [...list].sort((a, b) => a.name.localeCompare(b.name));
  return (
    <Page key={view} title="Scenes" icon={mdiPaletteOutline}>
      <Section
        icon={mdiPaletteOutline}
        title="Scenes"
        count={`${list.length}`}
        tuck={list.length > 0}
        intro="A Cadence scene is a look for the building: one or more Home Assistant scenes (RA2 phantom buttons, WiZ scenes…) and lamp scenes. Music is set on each chapter, under Chapters."
        actions={<IconBtn icon={mdiPlus} label="New scene" size="sm" soft onClick={() => create().catch(fail)} />}
      >
        <Table
          rows={rows}
          rowKey={(s) => s.id}
          rowHref={(s) => "#/scenes/" + encodeURIComponent(s.id)}
          onRowClick={(s) => navigate("scenes/" + encodeURIComponent(s.id))}
          menu={sceneMenu}
          menuLabel={(s) => `More for ${s.name}`}
          empty="No scenes yet."
          columns={[
            {
              key: "name",
              head: "Name",
              link: true,
              cell: (s) => (
                <span className="cell">
                  <span className="swatch" style={{ background: s.color ?? "#556" }} />
                  <span className="nm">{s.name}</span>
                </span>
              ),
            },
            { key: "holds", head: "Holds", narrowHide: true, cell: (s) => holds(s) },
            {
              key: "used",
              head: "Used by",
              cell: (s) => {
                const uses = usesOf(s);
                return uses ? describeSceneUse(uses) : <span title={templates ? "Could not load the chapters." : "Could not load the templates."}>Unknown</span>;
              },
            },
          ]}
        />
      </Section>

      {inspected ? (
        <SceneInspect
          scene={inspected}
          lampScenes={lampScenes}
          uses={usesOf(inspected)}
          sensorGroups={settings?.sensor_groups}
          onClose={() => setInspecting(null)}
          onEdit={() => {
            setInspecting(null);
            navigate("scenes/" + encodeURIComponent(inspected.id));
          }}
        />
      ) : null}
    </Page>
  );
}

/** What a scene holds, for its line in the list: only the kinds it has. */
function holds(s: CadenceScene): string {
  const n = (count: number, one: string) => (count ? `${count} ${one}${count === 1 ? "" : "s"}` : null);
  const parts = [n(s.ha_scenes.length, "HA scene"), n(s.lamp_scene_ids.length, "lamp scene")].filter(Boolean);
  return parts.length ? parts.join(" · ") : "Nothing in it yet";
}
