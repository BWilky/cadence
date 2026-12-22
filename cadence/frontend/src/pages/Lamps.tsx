import { mdiContentCopy, mdiInformationOutline, mdiLampOutline, mdiLightbulbGroupOutline, mdiPencilOutline, mdiPlay, mdiPlus, mdiTrashCanOutline } from "@mdi/js";
import { useEffect, useState } from "react";
import { api, decodeId, lampsApi, navigate, slug } from "../api";
import { LampGroupEditor } from "../components/LampGroupEditor";
import { LampSceneEditor } from "../components/LampSceneEditor";
import { LampSceneInspect } from "../components/LampSceneInspect";
import { Table } from "../components/Table";
import { COLORS, IconBtn, Loading, Page, Section, toast } from "../components/ui";
import type { DropItem } from "../components/ui";
import { describeGroupHeld, describeLampSceneUsers, lampSceneUsers, lampScenesHolding, whyLampSceneKept } from "../lampUse";
import type { CadenceScene, LampGroup, LampScene } from "../types";

const BACK = { href: "#/lamps", label: "Lamps" };

/** The Lamps page: `path` is "" for the two tables, "<id>" for a lamp scene's page, "group/<id>" for a group's. */
export function Lamps({ path }: { path: string }) {
  const [scenes, setScenes] = useState<LampScene[]>([]);
  const [groups, setGroups] = useState<LampGroup[]>([]);
  const [looks, setLooks] = useState<CadenceScene[] | null>(null); // null: the request failed, so "Used by" is unknown, not "nothing"
  const [inspecting, setInspecting] = useState<string | null>(null); // a lamp scene id
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null); // why the page could not load, while nothing has

  // The pop-up belongs to the table: a browser Back from a page and Forward again must not bring it back.
  useEffect(() => setInspecting(null), [path]);

  const reload = async () => {
    try {
      const [g, s, c] = await Promise.all([
        lampsApi.groups(),
        lampsApi.scenes(),
        // A secondary line: its failure must not block the page, and the console says why "Used by" cannot be shown.
        api.get<CadenceScene[]>("api/scenes").catch((e) => {
          console.warn("Could not load the Cadence scenes:", e);
          return null;
        }),
      ]);
      setGroups(g);
      setScenes(s);
      setLooks(c);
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
    reload().catch((err) => console.warn("Could not reload the lamps:", err));
  };
  const createScene = async () => {
    const name = window.prompt("Lamp scene name", "New lamp scene");
    if (!name) return;
    // The page's list may be stale and a PUT overwrites: choose the id against what is stored now.
    const current = await lampsApi.scenes();
    let id = slug(name);
    if (current.some((s) => s.id === id)) id += "_" + Date.now().toString(36);
    const s: LampScene = { id, name, description: "", color: COLORS[current.length % COLORS.length], tone: null, levels: {} };
    await lampsApi.putScene(s);
    await reload();
    navigate("lamps/" + encodeURIComponent(id));
  };
  const createGroup = async () => {
    const name = window.prompt("Group name", "Lounge lamps");
    if (!name) return;
    const current = await lampsApi.groups();
    let id = slug(name);
    if (current.some((g) => g.id === id)) id += "_" + Date.now().toString(36);
    await lampsApi.putGroup({ id, name, entities: [], min_percent: 1, leave_alone: false });
    await reload();
    navigate("lamps/group/" + encodeURIComponent(id));
  };
  // Try it and Duplicate act on the lamp scene as it is stored now, not the table's copy, which may be old. Null (after
  // a message and a reload) when it has gone.
  const storedScene = async (id: string): Promise<LampScene | null> => {
    const found = (await lampsApi.scenes()).find((x) => x.id === id);
    if (!found) {
      toast("This lamp scene no longer exists.", true);
      reload().catch((err) => console.warn("Could not reload the lamps:", err));
      return null;
    }
    return found;
  };
  const tryScene = async (shown: LampScene) => {
    const s = await storedScene(shown.id);
    if (!s) return;
    if (Object.keys(s.levels).length === 0) {
      toast("No lamps in it yet.", true);
      reload().catch((err) => console.warn("Could not reload the lamps:", err));
      return;
    }
    const r = await lampsApi.tryScene(s);
    toast(r.dry_run ? "Dry run: actions logged under Activity" : "Sent to the lamps");
  };
  const duplicate = async (shown: LampScene) => {
    const s = await storedScene(shown.id);
    if (!s) return;
    const id = slug(s.name + " copy") + "_" + Date.now().toString(36);
    await lampsApi.putScene({ ...s, id, name: s.name + " (copy)" });
    await reload();
    navigate("lamps/" + encodeURIComponent(id));
  };
  const removeScene = async (s: LampScene) => {
    await lampsApi.delScene(s.id);
    await reload();
  };
  const removeGroup = async (g: LampGroup) => {
    await lampsApi.delGroup(g.id);
    await reload();
  };
  const sceneMenu = (s: LampScene): DropItem[] => {
    const empty = Object.keys(s.levels).length === 0;
    const users = looks ? lampSceneUsers(s.id, looks) : [];
    return [
      { label: "Edit", icon: mdiPencilOutline, onClick: () => navigate("lamps/" + encodeURIComponent(s.id)) },
      { label: "Inspect", icon: mdiInformationOutline, onClick: () => setInspecting(s.id) },
      { label: "Try it", icon: mdiPlay, confirm: "Press again to send to the lamps", disabled: empty, onClick: () => tryScene(s).catch(fail) },
      ...(empty ? [{ note: "No lamps in it yet." }] : []),
      { label: "Duplicate", icon: mdiContentCopy, onClick: () => duplicate(s).catch(fail) },
      { divider: true },
      { label: "Delete", icon: mdiTrashCanOutline, danger: true, confirm: "Press again to delete", disabled: users.length > 0, onClick: () => removeScene(s).catch(failAndRefresh) },
      ...(users.length ? [{ note: whyLampSceneKept(users) }] : []),
    ];
  };
  const groupMenu = (g: LampGroup): DropItem[] => {
    const held = lampScenesHolding(g, scenes).length;
    return [
      { label: "Edit", icon: mdiPencilOutline, onClick: () => navigate("lamps/group/" + encodeURIComponent(g.id)) },
      { divider: true },
      { label: "Delete", icon: mdiTrashCanOutline, danger: true, confirm: "Press again to delete", onClick: () => removeGroup(g).catch(fail) },
      ...(held ? [{ note: describeGroupHeld(held) }] : []),
    ];
  };

  // In place of the spinner when the first load failed.
  const loading = loadError ? (
    <Section>
      <div className="empty">{`Could not load the lamps: ${loadError}`}</div>
    </Section>
  ) : (
    <Loading />
  );
  // Each view gets its own Page, so its scrolling body starts at the top rather than where the last view left it.
  const view = "v:" + path;
  const parts = path ? path.split("/") : [];

  // ---------------------------------------------------------------- a group's page
  if (parts.length === 2 && parts[0] === "group") {
    const id = decodeId(parts[1]);
    const current = groups.find((g) => g.id === id);
    return (
      <Page key={view} title={current?.name ?? ""} back={BACK}>
        <div className="drill">
          {!loaded ? (
            loading
          ) : !current ? (
            <Section>
              <div className="empty">This group no longer exists.</div>
            </Section>
          ) : (
            <LampGroupEditor key={current.id} group={current} holding={lampScenesHolding(current, scenes)} onSaved={reload} onDeleted={() => reload().catch(fail)} />
          )}
        </div>
      </Page>
    );
  }

  // ---------------------------------------------------------------- a lamp scene's page
  if (path) {
    const id = decodeId(path); // a path of any other shape matches no lamp scene
    const current = scenes.find((s) => s.id === id);
    return (
      <Page key={view} title={current?.name ?? ""} back={BACK}>
        <div className="drill">
          {!loaded ? (
            loading
          ) : !current ? (
            <Section>
              <div className="empty">This lamp scene no longer exists.</div>
            </Section>
          ) : (
            <LampSceneEditor
              key={current.id}
              scene={current}
              groups={groups}
              usedBy={looks ? lampSceneUsers(current.id, looks) : null}
              onSaved={reload}
              onDeleted={() => reload().catch(fail)}
            />
          )}
        </div>
      </Page>
    );
  }

  // ---------------------------------------------------------------- the two tables
  if (!loaded)
    return (
      <Page key={view} title="Lamps" icon={mdiLampOutline}>
        {loading}
      </Page>
    );
  const sceneRows = [...scenes].sort((a, b) => a.name.localeCompare(b.name));
  const groupRows = [...groups].sort((a, b) => a.name.localeCompare(b.name));
  const inspected = inspecting ? scenes.find((s) => s.id === inspecting) : undefined;
  return (
    <Page key={view} title="Lamps" icon={mdiLampOutline}>
      <Section
        icon={mdiLampOutline}
        title="Lamp scenes"
        count={`${scenes.length}`}
        tuck={scenes.length > 0}
        intro="A lamp scene holds a level for each of its lamps: brightness, and a tone or colour. A Cadence scene can include lamp scenes."
        actions={<IconBtn icon={mdiPlus} label="New lamp scene" size="sm" soft onClick={() => createScene().catch(fail)} />}
      >
        <Table
          rows={sceneRows}
          rowKey={(s) => s.id}
          rowHref={(s) => "#/lamps/" + encodeURIComponent(s.id)}
          onRowClick={(s) => navigate("lamps/" + encodeURIComponent(s.id))}
          menu={sceneMenu}
          menuLabel={(s) => `More for ${s.name}`}
          empty="No lamp scenes yet."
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
            { key: "lamps", head: "Lamps", narrowHide: true, cell: (s) => lampsLine(s) },
            { key: "used", head: "Used by", cell: (s) => (looks ? describeLampSceneUsers(lampSceneUsers(s.id, looks)) : <span title="Could not load the scenes.">Unknown</span>) },
          ]}
        />
      </Section>
      <Section
        icon={mdiLightbulbGroupOutline}
        title="Groups"
        count={`${groups.length}`}
        tuck={groups.length > 0}
        intro="A lamp is a light or a switch, and is in one group at most; a lamp scene lists its lamps under their group."
        actions={<IconBtn icon={mdiPlus} label="New group" size="sm" soft onClick={() => createGroup().catch(fail)} />}
      >
        <Table
          rows={groupRows}
          rowKey={(g) => g.id}
          rowHref={(g) => "#/lamps/group/" + encodeURIComponent(g.id)}
          onRowClick={(g) => navigate("lamps/group/" + encodeURIComponent(g.id))}
          menu={groupMenu}
          menuLabel={(g) => `More for ${g.name}`}
          empty="No groups yet."
          columns={[
            { key: "name", head: "Name", link: true, cell: (g) => g.name },
            { key: "lamps", head: "Lamps", className: "num", cell: (g) => g.entities.length },
            { key: "dims", head: "Dims from", narrowHide: true, cell: (g) => `${g.min_percent}%` },
            { key: "left", head: "Left alone", narrowHide: true, cell: (g) => (g.leave_alone ? "Yes" : "–") },
            { key: "held", head: "In lamp scenes", narrowHide: true, cell: (g) => lampScenesHolding(g, scenes).length || "–" },
          ]}
        />
      </Section>
      {inspected ? (
        <LampSceneInspect
          scene={inspected}
          groups={groups}
          users={looks ? lampSceneUsers(inspected.id, looks) : null}
          onClose={() => setInspecting(null)}
          onEdit={() => {
            setInspecting(null);
            navigate("lamps/" + encodeURIComponent(inspected.id));
          }}
        />
      ) : null}
    </Page>
  );
}

/** A lamp scene's line in the table: how many lamps it holds, and its tone. */
function lampsLine(s: LampScene): string {
  const n = Object.keys(s.levels).length;
  return `${n} lamp${n === 1 ? "" : "s"}${s.tone?.kelvin != null ? ` · ${s.tone.kelvin} K` : s.tone?.hs ? " · colour" : ""}`;
}
