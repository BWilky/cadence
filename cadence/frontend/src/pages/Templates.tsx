import { mdiAlertCircleOutline, mdiArrowDown, mdiArrowUp, mdiBookOpenPageVariantOutline, mdiContentCopy, mdiFilterOutline, mdiInformationOutline, mdiPause, mdiPencilOutline, mdiPlay, mdiPlus, mdiStarOffOutline, mdiStarOutline, mdiTrashCanOutline } from "@mdi/js";
import { useEffect, useRef, useState } from "react";
import { api, decodeId, describeRunWhen, describeVia, href, navigate, newCopyId, newId, slug } from "../api";
import { withNoTemplate, withPlaces } from "../chapterUse";
import { RuleChecks } from "../components/RuleChecks";
import { RuleEditor, conditionsLine, emptyRule } from "../components/RuleEditor";
import { Table } from "../components/Table";
import { TemplateEditor } from "../components/TemplateEditor";
import { TemplateInspect } from "../components/TemplateInspect";
import { COLORS, Chip, Field, Icon, IconBtn, Loading, Page, Section, toast } from "../components/ui";
import type { DropItem } from "../components/ui";
import type { CadenceScene, ChapterDef, Settings, Template, TemplateRule, TemplateRun } from "../types";

const BACK = { href: href("templates"), label: "Templates" };

/** `rules` with the rule `id` moved one place up (-1) or down (1); unchanged when it is not there or already at the end. */
function moveRule(rules: TemplateRule[], id: string, dir: -1 | 1): TemplateRule[] {
  const i = rules.findIndex((x) => x.id === id);
  const j = i + dir;
  if (i < 0 || j < 0 || j >= rules.length) return rules;
  const arr = [...rules];
  [arr[i], arr[j]] = [arr[j], arr[i]];
  return arr;
}

/** The Templates page: `path` is "" for the two tables, "<id>" for a template's editor, "rule/<id>" for a rule's. */
export function Templates({ path }: { path: string }) {
  const [list, setList] = useState<Template[]>([]);
  const [scenes, setScenes] = useState<CadenceScene[]>([]);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [runs, setRuns] = useState<Record<string, TemplateRun[]> | null>(null); // null: the request failed, so "Last ran" is unknown, not "Not yet"
  const [chapters, setChapters] = useState<ChapterDef[]>([]); // only to name the storyline's default; empty when the request failed
  const [inspecting, setInspecting] = useState<string | null>(null); // a template id
  const [loadError, setLoadError] = useState<string | null>(null); // why the page could not load, while nothing has

  // The pop-up belongs to the tables: a browser Back to an editor and Forward again must not bring it back.
  useEffect(() => setInspecting(null), [path]);

  const reload = async () => {
    try {
      const [t, s, st, r, c] = await Promise.all([
        api.get<Template[]>("api/templates"),
        api.get<CadenceScene[]>("api/scenes"),
        api.get<Settings>("api/settings"),
        // A secondary column: its failure must not block the page, and the console says why it shows a dash.
        api.get<Record<string, TemplateRun[]>>("api/template-runs").catch((e) => {
          console.warn("Could not load when the templates ran:", e);
          return null;
        }),
        api.get<ChapterDef[]>("api/chapters").catch((e) => {
          console.warn("Could not load the chapters:", e);
          return [];
        }),
      ]);
      setList(t);
      setRuns(r);
      setChapters(c);
      setScenes(s);
      setSettings(st);
      setLoadError(null);
    } catch (e) {
      if (!settings) setLoadError((e as Error).message); // nothing has loaded: say why in place of the spinner
      throw e;
    }
  };
  useEffect(() => {
    reload().catch((e) => toast(e.message, true));
  }, []);

  const create = async () => {
    const name = window.prompt("Template name", "New day");
    if (!name) return;
    // The page's list may be stale and a PUT overwrites: choose the id against what is stored now.
    const current = await api.get<Template[]>("api/templates");
    const id = newId(name, current.map((t) => t.id));
    await api.put(`api/templates/${id}`, withPlaces({ id, name, description: "", color: COLORS[current.length % COLORS.length], chapters: [] }));
    await reload();
    navigate("templates/" + encodeURIComponent(id));
  };
  const duplicate = async (t: Template) => {
    const id = newCopyId(t.name);
    await api.put(`api/templates/${id}`, withPlaces({ ...t, id, name: t.name + " (copy)" }));
    await reload();
    navigate("templates/" + encodeURIComponent(id));
  };
  // Every action on the rule `id` is applied to the rules as they are stored now, not to this page's copy: a rule made,
  // changed or removed on another device since the page loaded is kept as it is, and so is every other setting.
  // When the rule itself has gone meanwhile: "add" lets `change` put it back (a save of its editor), "say" tells the
  // person and changes nothing, "quiet" changes nothing (a delete has nothing left to do).
  const changeRules = async (id: string, change: (stored: TemplateRule[]) => TemplateRule[], gone: "add" | "say" | "quiet" = "say") => {
    const now = await api.get<Settings>("api/settings");
    if (gone !== "add" && !now.rules.some((x) => x.id === id)) {
      setSettings(now);
      if (gone === "say") toast("This rule no longer exists.", true);
      return;
    }
    setSettings(await api.put<Settings>("api/settings", { ...now, rules: change(now.rules) }));
  };
  const createRule = async () => {
    const name = window.prompt("Rule name", "Camp week");
    if (!name || !settings) return;
    // Onto the rules as they are stored now, not as this page loaded them: a rule made on another device must not be
    // replaced by one of the same name, nor dropped from the list.
    const now = await api.get<Settings>("api/settings");
    let id = slug(name);
    if (now.rules.some((r) => r.id === id)) id += "_" + Date.now().toString(36);
    const r = await api.put<Settings>("api/settings", { ...now, rules: [...now.rules, emptyRule(id, name, now.default_template_id ?? list[0]?.id ?? null)] });
    setSettings(r);
    navigate("templates/rule/" + encodeURIComponent(id));
  };
  const makeDefault = async (t: Template) => {
    await api.put("api/settings", { ...(await api.get<Settings>("api/settings")), default_template_id: t.id });
    await reload();
    toast(`${t.name} now runs on every day no rule takes`);
  };
  const clearDefault = async () => {
    await api.put("api/settings", { ...(await api.get<Settings>("api/settings")), default_template_id: null });
    await reload();
    toast(beneath ? `Days no rule takes now have ${withNoTemplate(beneath)}` : "No default template: days no rule takes run nothing");
  };
  const saveCutoff = async (value: string) => {
    const r = await api.put<Settings>("api/settings", { ...(await api.get<Settings>("api/settings")), rule_scan_until: value });
    setSettings(r);
    toast("Saved");
  };
  const remove = async (t: Template) => {
    await api.del(`api/templates/${encodeURIComponent(t.id)}`);
    await reload();
  };
  const rules = settings?.rules ?? [];
  const beneath = chapters.find((c) => c.id === settings?.default_chapter); // the storyline's default: what a day with no template runs
  const fail = (e: Error) => toast(e.message, true);
  // In place of the spinner when the first load failed.
  const loading = loadError ? (
    <Section>
      <div className="empty">{`Could not load the templates: ${loadError}`}</div>
    </Section>
  ) : (
    <Loading />
  );
  // Each view gets its own Page, so its scrolling body starts at the top rather than where the last view left it.
  // The data lives here, above Page, and survives the change.
  const view = "v:" + path;

  // ---------------------------------------------------------------- a rule's page
  if (path.startsWith("rule/")) {
    const id = decodeId(path.slice("rule/".length));
    const rule = rules.find((r) => r.id === id);
    const index = rule ? rules.indexOf(rule) : -1;
    return (
      <Page key={view} title={rule?.name ?? ""} back={BACK}>
        <div className="drill">
          {!settings ? (
            loading
          ) : !rule ? (
            <Section>
              <div className="empty">This rule no longer exists.</div>
            </Section>
          ) : (
            <RuleEditor
              key={rule.id}
              rule={rule}
              templates={list}
              beneath={beneath}
              calendars={settings.calendars}
              index={index}
              total={settings.rules.length}
              // A rule deleted elsewhere while it was being edited is put back at the end, as a saved template or scene would be.
              onSave={(r) => changeRules(r.id, (rs) => (rs.some((x) => x.id === r.id) ? rs.map((x) => (x.id === r.id ? r : x)) : [...rs, r]), "add")}
              onDelete={() => changeRules(rule.id, (rs) => rs.filter((x) => x.id !== rule.id), "quiet")} // the editor has already left
              onMove={(dir) => changeRules(rule.id, (rs) => moveRule(rs, rule.id, dir))}
            />
          )}
        </div>
      </Page>
    );
  }

  // ---------------------------------------------------------------- a template's page
  if (path) {
    const id = decodeId(path);
    const current = list.find((t) => t.id === id);
    return (
      <Page key={view} title={current?.name ?? ""} back={BACK}>
        <div className="drill">
          {!settings ? (
            loading
          ) : !current ? (
            <Section>
              <div className="empty">This template no longer exists.</div>
            </Section>
          ) : (
            <TemplateEditor
              key={current.id}
              template={current}
              templates={list}
              scenes={scenes}
              settings={settings}
              isDefault={settings.default_template_id === current.id}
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

  // ---------------------------------------------------------------- the two tables
  if (!settings)
    return (
      <Page key={view} title="Templates" icon={mdiBookOpenPageVariantOutline}>
        {loading}
      </Page>
    );

  // What keeps a template in use, which is also why it cannot be deleted.
  const rulesUsing = (t: Template) => rules.filter((r) => r.template_id === t.id);
  const usedBy = (t: Template): string[] => {
    const n = rulesUsing(t).length;
    return [settings.default_template_id === t.id ? "Default" : null, settings.away.template_id === t.id ? "Away mode" : null, n ? (n === 1 ? "1 rule" : `${n} rules`) : null].filter((x): x is string => x != null);
  };
  const whyKept = (t: Template): string => {
    if (settings.default_template_id === t.id) return "The default template cannot be deleted.";
    if (settings.away.template_id === t.id) return "Used by Away mode.";
    const names = rulesUsing(t).map((r) => r.name);
    return names.length === 1 ? `Used by the rule ${names[0]}.` : `Used by the rules ${names.join(", ")}.`;
  };
  const templateMenu = (t: Template): DropItem[] => {
    const isDefault = settings.default_template_id === t.id;
    const kept = usedBy(t).length > 0;
    return [
      { label: "Edit", icon: mdiPencilOutline, onClick: () => navigate("templates/" + encodeURIComponent(t.id)) },
      { label: "Inspect", icon: mdiInformationOutline, onClick: () => setInspecting(t.id) },
      { label: "Duplicate", icon: mdiContentCopy, onClick: () => duplicate(t).catch(fail) },
      isDefault
        ? { label: "Stop using as default", icon: mdiStarOffOutline, confirm: "Press again to stop", onClick: () => clearDefault().catch(fail) }
        : { label: "Make default", icon: mdiStarOutline, onClick: () => makeDefault(t).catch(fail) },
      ...(isDefault ? [{ note: beneath ? `Days no rule takes will then have ${withNoTemplate(beneath)}.` : "Days no rule takes will then run nothing." }] : []),
      { divider: true },
      { label: "Delete", icon: mdiTrashCanOutline, danger: true, confirm: "Press again to delete", disabled: kept, onClick: () => remove(t).catch(fail) },
      ...(kept ? [{ note: whyKept(t) }] : []),
    ];
  };
  const templates = [...list].sort((a, b) => {
    const da = a.id === settings.default_template_id ? 0 : 1;
    const db = b.id === settings.default_template_id ? 0 : 1;
    return da - db || a.name.localeCompare(b.name);
  });

  const ruleMenu = (r: TemplateRule, i: number): DropItem[] => {
    const move = (dir: -1 | 1) => changeRules(r.id, (rs) => moveRule(rs, r.id, dir)).catch(fail);
    const setEnabled = (enabled: boolean) => changeRules(r.id, (rs) => rs.map((x) => (x.id === r.id ? { ...x, enabled } : x))).catch(fail);
    return [
      { label: "Edit", icon: mdiPencilOutline, onClick: () => navigate("templates/rule/" + encodeURIComponent(r.id)) },
      { label: "Move up", icon: mdiArrowUp, disabled: i === 0, onClick: () => move(-1) },
      { label: "Move down", icon: mdiArrowDown, disabled: i >= rules.length - 1, onClick: () => move(1) },
      r.enabled
        ? { label: "Pause", icon: mdiPause, onClick: () => setEnabled(false) }
        : { label: "Resume", icon: mdiPlay, onClick: () => setEnabled(true) },
      { divider: true },
      { label: "Delete", icon: mdiTrashCanOutline, danger: true, confirm: "Press again to delete", onClick: () => changeRules(r.id, (rs) => rs.filter((x) => x.id !== r.id), "quiet").catch(fail) },
    ];
  };

  const inspected = inspecting ? list.find((t) => t.id === inspecting) : undefined;

  return (
    <Page key={view} title="Templates" icon={mdiBookOpenPageVariantOutline}>
      <Section
        icon={mdiBookOpenPageVariantOutline}
        title="Templates"
        count={list.length}
        tuck={list.length > 0}
        intro="A template is one whole day: its chapters in order, and for each chapter the variants that react to sky, motion and occupancy."
        actions={<IconBtn icon={mdiPlus} size="sm" soft label="New template" onClick={() => create().catch(fail)} />}
      >
        <Table
          rows={templates}
          rowKey={(t) => t.id}
          rowHref={(t) => href("templates/" + encodeURIComponent(t.id))}
          onRowClick={(t) => navigate("templates/" + encodeURIComponent(t.id))}
          menu={templateMenu}
          menuLabel={(t) => `More for ${t.name}`}
          empty="No templates yet."
          columns={[
            {
              key: "name",
              head: "Name",
              link: true,
              cell: (t) => (
                <span className="cell">
                  <span className="swatch" style={{ background: t.color ?? "#556" }} />
                  <span className="nm">{t.name}</span>
                  {settings.default_template_id === t.id ? (
                    <Chip sm tone="ok">
                      default
                    </Chip>
                  ) : null}
                </span>
              ),
            },
            { key: "chapters", head: "Chapters", narrowHide: true, className: "num", cell: (t) => t.chapters.length },
            { key: "used", head: "Used by", narrowHide: true, cell: (t) => usedBy(t).join(" · ") || "–" },
            {
              key: "ran",
              head: "Last ran",
              cell: (t) => {
                if (!runs) return <span title="Could not load when the templates ran.">–</span>;
                const last = runs[t.id]?.[0];
                return <span title={last ? describeVia(last) : undefined}>{describeRunWhen(last, "recent")}</span>;
              },
            },
          ]}
        />
        {settings.default_template_id ? null : (
          <p className="help no-default">
            <Icon path={mdiAlertCircleOutline} size="sm" />
            <span>{beneath ? `Days no rule takes have ${withNoTemplate(beneath)}` : "No default template: days no rule takes run nothing"}. Choose Make default in a template's menu.</span>
          </p>
        )}
      </Section>

      <Section
        icon={mdiFilterOutline}
        title="Rules"
        count={rules.length}
        tuck={rules.length > 0}
        intro={`Rules apply a template to days automatically: from the calendar, the date, or a sensor on the day itself. Checked top to bottom, first match wins. Days nothing takes run the default template${settings.default_template_id ? "" : ` — none is set, so they ${beneath ? `have ${withNoTemplate(beneath)}` : "run nothing"}`}. A template chosen by hand in the planner wins over any rule.`}
        actions={<IconBtn icon={mdiPlus} size="sm" soft label="New rule" onClick={() => createRule().catch(fail)} />}
      >
        <Table
          rows={rules}
          rowKey={(r) => r.id}
          rowHref={(r) => href("templates/rule/" + encodeURIComponent(r.id))}
          onRowClick={(r) => navigate("templates/rule/" + encodeURIComponent(r.id))}
          menu={ruleMenu}
          menuLabel={(r) => `More for ${r.name}`}
          dim={(r) => !r.enabled}
          empty="No rules yet."
          columns={[
            { key: "n", head: "#", narrowHide: true, className: "idx", cell: (_, i) => i + 1 },
            {
              key: "name",
              head: "Name",
              link: true,
              cell: (r) => (
                <span className="cell">
                  <span className="nm">{r.name}</span>
                  {!r.enabled ? <Chip sm>paused</Chip> : null}
                </span>
              ),
            },
            {
              key: "template",
              head: "Template",
              cell: (r) => {
                if (!r.template_id) return beneath ? "no template" : "nothing";
                const t = list.find((x) => x.id === r.template_id);
                return (
                  <span className="cell">
                    <span className="swatch" style={{ background: t?.color ?? "#556" }} />
                    <span className="nm">{t?.name ?? r.template_id}</span>
                  </span>
                );
              },
            },
            { key: "when", head: "When", cell: (r) => (r.conditions.length ? conditionsLine(r.conditions, settings.named_conditions ?? [], " & ") : "every day") },
          ]}
        />
        <Field label="Rules may take today until" help="Until this time today follows the calendar and the rules. After it today is fixed, and only a person changes it, in the app. 00:00 leaves no time at all: no rule takes a day by itself, only when a condition is switched in the Planner.">
          <CutoffInput stored={settings.rule_scan_until} onSave={saveCutoff} onFail={fail} />
        </Field>
      </Section>
      <RuleChecks settings={settings} beneath={beneath} />

      {inspected ? (
        <TemplateInspect
          template={inspected}
          runs={runs ? (runs[inspected.id] ?? []) : null}
          settings={settings}
          onClose={() => setInspecting(null)}
          onEdit={() => {
            setInspecting(null);
            navigate("templates/" + encodeURIComponent(inspected.id));
          }}
        />
      ) : null}
    </Page>
  );
}

/** The rules cut-off: kept as typed, saved when the field loses focus or Enter is pressed, with a new value; emptied or failed, it goes back to what is stored. */
function CutoffInput({ stored, onSave, onFail }: { stored: string; onSave: (v: string) => Promise<void>; onFail: (e: Error) => void }) {
  const [value, setValue] = useState(stored);
  const sending = useRef<string | null>(null); // the value on its way to the server, so Enter then blur saves once
  useEffect(() => setValue(stored), [stored]);
  const commit = () => {
    if (!value || value === stored) {
      setValue(stored);
      return;
    }
    if (sending.current === value) return;
    sending.current = value;
    onSave(value)
      .catch((e) => {
        setValue(stored);
        onFail(e);
      })
      .finally(() => {
        sending.current = null;
      });
  };
  return <input type="time" className="input sm w-40" value={value} onChange={(e) => setValue(e.target.value)} onBlur={commit} onKeyDown={(e) => e.key === "Enter" && commit()} />;
}
