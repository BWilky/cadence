import { mdiArrowDown, mdiArrowUp, mdiClose, mdiMusicNote, mdiPencilOutline, mdiPlus, mdiSpeakerMultiple } from "@mdi/js";
import { useEffect, useState } from "react";
import { api } from "../api";
import type { ChapterDef, ChapterMusic, MusicAction, MusicChoice, MusicKind, NamedCondition, RuleCondition, Settings } from "../types";
import { PLAY_KINDS } from "../types";
import { MUSIC_KINDS, MusicRow, musicSummary } from "./MusicRow";
import { AddCondition, conditionsLine, ConditionRow, describeCondition, emptyCondition, useNamedConditions } from "./RuleEditor";
import { Btn, Confirm, Dialog, Field, Icon, IconBtn, Toggle, loadEntities, toast } from "./ui";

const SETUP_KINDS: MusicKind[] = MUSIC_KINDS.map((k) => k.k).filter((k) => !PLAY_KINDS.includes(k));
const EMPTY: ChapterMusic = { plays: [], setup: [], choices: [] };

const isEmpty = (m: ChapterMusic): boolean => !m.plays.length && !m.setup.length && !m.choices.length;

/** What a list of "what plays" actions does, in a few words. */
export function playsLine(plays: MusicAction[]): string {
  if (!plays.length) return "Starts nothing: what is playing carries on";
  return plays
    .map((m) => {
      if (m.kind === "spotify_context") return m.label ?? m.media_content_id ?? "Spotify (nothing chosen)";
      if (m.kind === "play_playlist") return m.media_content_id || "media (nothing chosen)";
      return m.kind === "play" ? "Resume" : m.kind === "pause" ? "Pause" : "Stop";
    })
    .join(" · ");
}

/** What a list of zone actions does. The same action on several players is said once, with how many and the range
 * of levels: "4 zones: fade from zero to 0–50% over 20 min". */
export function setupLine(setup: MusicAction[]): string {
  if (!setup.length) return "No zones, fades or inputs set";
  const groups = new Map<string, { n: number; lo: number; hi: number; text: (level: string) => string }>();
  for (const m of setup) {
    const level = Math.round((m.volume ?? 0) * 100);
    let key = musicSummary(m);
    let text: (level: string) => string = () => musicSummary(m);
    if (m.kind === "volume_fade") {
      key = `fade|${!!m.from_zero}|${m.minutes ?? 0}`;
      text = (lv) => `fade ${m.from_zero ? "from zero " : ""}to ${lv} over ${m.minutes ?? 0} min`;
    } else if (m.kind === "volume_set") {
      key = "set";
      text = (lv) => `volume ${lv}`;
    }
    const g = groups.get(key) ?? { n: 0, lo: level, hi: level, text };
    groups.set(key, { ...g, n: g.n + 1, lo: Math.min(g.lo, level), hi: Math.max(g.hi, level) });
  }
  return [...groups.values()].map((g) => `${g.n} zone${g.n === 1 ? "" : "s"}: ${g.text(g.lo === g.hi ? `${g.lo}%` : `${g.lo}–${g.hi}%`)}`).join(" · ");
}

/** The conditions of a music choice in a few words; `named` is the site's list of named conditions, for their names. */
export function whenLine(when: RuleCondition[], named?: NamedCondition[] | null): string {
  return when.length ? when.map((c) => describeCondition(c, named)).join(" and ") : "always (no conditions yet)";
}

let calendarsCache: string[] | null = null;
/** The calendars named in Settings, for a calendar condition. Empty until they are known. */
function useCalendars(): string[] {
  const [list, setList] = useState<string[]>(calendarsCache ?? []);
  useEffect(() => {
    if (calendarsCache) return;
    api
      .get<Settings>("api/settings")
      .then((s) => {
        calendarsCache = s.calendars ?? [];
        setList(calendarsCache);
      })
      .catch(() => undefined);
  }, []);
  return list;
}

type Editing = { what: "own" } | { what: "choice"; id: string } | null;

/** A chapter's music, as a short decision list. Everything is edited in a pop-up, so the chapter stays short. */
export function MusicSection({ chapter: c, onChange }: { chapter: ChapterDef; onChange: (p: Partial<ChapterDef>) => void }) {
  const [editing, setEditing] = useState<Editing>(null);
  const named = useNamedConditions();
  const music = c.music ?? null;
  const set = (m: ChapterMusic) => onChange({ music: isEmpty(m) ? null : m });
  const setChoice = (id: string, patch: Partial<MusicChoice>) => music && set({ ...music, choices: music.choices.map((x) => (x.id === id ? { ...x, ...patch } : x)) });
  const addChoice = () => {
    const base = music ?? EMPTY;
    const id = "m" + Date.now().toString(36).slice(-5);
    const choice: MusicChoice = { id, name: "", when: [emptyCondition("date_range")], plays: [], inherit_plays: false, setup: [], inherit_setup: true };
    onChange({ music: { ...base, choices: [...base.choices, choice] } });
    setEditing({ what: "choice", id });
  };
  const move = (i: number, dir: -1 | 1) => {
    if (!music) return;
    const arr = [...music.choices];
    const j = i + dir;
    if (j < 0 || j >= arr.length) return;
    [arr[i], arr[j]] = [arr[j], arr[i]];
    set({ ...music, choices: arr });
  };
  const open = editing?.what === "choice" ? music?.choices.find((x) => x.id === editing.id) ?? null : null;

  return (
    <>
      <div className="sec-head">
        <Icon path={mdiMusicNote} />
        <span className="t fit">Music</span>
        <span className="count">starts once, when the chapter comes on</span>
      </div>
      {music ? (
        <div className="decide">
          {music.choices.map((ch, i) => (
            <div key={ch.id} className="decide-row">
              <span className="decide-tag if">If</span>
              <div className="decide-main">
                <div className="decide-when">
                  {ch.name.trim() ? <b>{ch.name} </b> : null}
                  <span className={ch.when.length ? "" : "warn-text"}>{ch.when.length ? conditionsLine(ch.when, named, " and ") : whenLine(ch.when, named)}</span>
                </div>
                <div className="decide-what">
                  <Icon path={mdiMusicNote} size="xs" />
                  <span>{ch.inherit_plays ? "What the chapter plays" : playsLine(ch.plays)}</span>
                </div>
                <label className="decide-check" title="Untick to give this condition its own zones, fades and inputs">
                  <input
                    type="checkbox"
                    checked={ch.inherit_setup}
                    onChange={(e) => {
                      // Its own set-up starts as a copy of the chapter's, and the editor opens on it.
                      if (e.target.checked) return setChoice(ch.id, { inherit_setup: true });
                      setChoice(ch.id, { inherit_setup: false, setup: ch.setup.length ? ch.setup : music.setup.map((m) => ({ ...m })) });
                      setEditing({ what: "choice", id: ch.id });
                    }}
                  />
                  <span>{ch.inherit_setup ? "The chapter's zones, fades and inputs" : `Its own: ${setupLine(ch.setup)}`}</span>
                </label>
              </div>
              <div className="decide-acts">
                <IconBtn icon={mdiPencilOutline} size="xs" label="Edit this condition" onClick={() => setEditing({ what: "choice", id: ch.id })} />
                <IconBtn icon={mdiArrowUp} size="xs" label="Check earlier" onClick={() => move(i, -1)} disabled={i === 0} />
                <IconBtn icon={mdiArrowDown} size="xs" label="Check later" onClick={() => move(i, 1)} disabled={i >= music.choices.length - 1} />
                <Confirm text="Remove?" icon={mdiClose} iconOnly sm onYes={() => set({ ...music, choices: music.choices.filter((x) => x.id !== ch.id) })}>
                  Remove condition
                </Confirm>
              </div>
            </div>
          ))}
          <div className="decide-row">
            {music.choices.length ? <span className="decide-tag">Default</span> : null}
            <div className="decide-main">
              {music.choices.length ? <div className="decide-when">On every other day</div> : null}
              <div className="decide-what">
                <Icon path={mdiMusicNote} size="xs" />
                <span>{playsLine(music.plays)}</span>
              </div>
              <div className="decide-what">
                <Icon path={mdiSpeakerMultiple} size="xs" />
                <span>{setupLine(music.setup)}</span>
              </div>
            </div>
            <div className="decide-acts">
              <IconBtn icon={mdiPencilOutline} size="xs" label="Edit the chapter's music" onClick={() => setEditing({ what: "own" })} />
            </div>
          </div>
        </div>
      ) : null}
      <div className="decide-add">
        {music ? (
          <button type="button" className="add-tile" onClick={addChoice}>
            <Icon path={mdiPlus} />
            Add a condition
          </button>
        ) : (
          <button type="button" className="add-tile" onClick={() => setEditing({ what: "own" })}>
            <Icon path={mdiPlus} />
            Add music
          </button>
        )}
      </div>
      {music && !music.choices.length ? <p className="help">A condition plays something else on the days it matches: a Christmas playlist between two dates, a quieter Sunday.</p> : null}
      {!music ? <p className="help">No music: whatever is playing carries on through this chapter.</p> : null}

      <Dialog
        open={editing?.what === "own"}
        onClose={() => setEditing(null)}
        title={`Music · ${c.name}`}
        icon={mdiMusicNote}
        foot={
          <>
            <Btn variant="primary" onClick={() => setEditing(null)}>
              Done
            </Btn>
            {music ? (
              <Confirm
                text="Remove all of it?"
                onYes={() => {
                  onChange({ music: null });
                  setEditing(null);
                }}
              >
                Remove this chapter's music
              </Confirm>
            ) : null}
            <span className="help">Kept with the chapter when you save.</span>
          </>
        }
      >
        <MusicHalves value={music ?? EMPTY} onChange={(p) => set({ ...(music ?? EMPTY), ...p })} />
      </Dialog>

      <Dialog
        open={!!open}
        onClose={() => setEditing(null)}
        title={`Music condition · ${c.name}`}
        icon={mdiMusicNote}
        foot={
          <>
            <Btn variant="primary" onClick={() => setEditing(null)}>
              Done
            </Btn>
            <span className="help">Conditions are checked top to bottom when the chapter comes on. The first that holds is used; otherwise the chapter's own music.</span>
          </>
        }
      >
        {open && music ? <ChoiceForm choice={open} chapter={music} onChange={(p) => setChoice(open.id, p)} /> : null}
      </Dialog>
    </>
  );
}

/** The two halves of a chapter's own music: what plays, and where and how loud. */
function MusicHalves({ value, onChange }: { value: { plays: MusicAction[]; setup: MusicAction[] }; onChange: (p: { plays?: MusicAction[]; setup?: MusicAction[] }) => void }) {
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-2">
        <div className="sec-head">
          <Icon path={mdiMusicNote} />
          <span className="t">What plays</span>
        </div>
        <ActionList half="plays" value={value.plays} onChange={(plays) => onChange({ plays })} />
      </div>
      <div className="flex flex-col gap-2">
        <div className="sec-head">
          <Icon path={mdiSpeakerMultiple} />
          <span className="t">Zones, fades and inputs</span>
        </div>
        <ActionList half="setup" value={value.setup} onChange={(setup) => onChange({ setup })} />
      </div>
    </div>
  );
}

function ChoiceForm({ choice: ch, chapter, onChange }: { choice: MusicChoice; chapter: ChapterMusic; onChange: (p: Partial<MusicChoice>) => void }) {
  const calendars = useCalendars();
  const named = useNamedConditions();
  const setCond = (i: number, patch: Partial<RuleCondition>) => onChange({ when: ch.when.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
  return (
    <div className="flex flex-col gap-4">
      <Field label="Name (shown on the timeline)">
        <input type="text" className="input sm w-full" value={ch.name} placeholder="Christmas" onChange={(e) => onChange({ name: e.target.value })} />
      </Field>

      <div className="flex flex-col gap-2">
        <div className="sec-head">
          <span className="t">When every one of these holds</span>
        </div>
        {ch.when.map((cond, i) => (
          <ConditionRow key={i} c={cond} calendars={calendars} named={named} onChange={(p) => setCond(i, p)} onRemove={() => onChange({ when: ch.when.filter((_, j) => j !== i) })} />
        ))}
        <AddCondition named={named} onAdd={(c) => onChange({ when: [...ch.when, c] })} />
        {ch.when.length === 0 ? (
          <p className="help" style={{ color: "var(--warn)" }}>
            No conditions: this is used every day, and nothing below it is reached.
          </p>
        ) : (
          <p className="help">A date range written as MM-DD repeats every year. A sensor is read once, when the chapter comes on.</p>
        )}
      </div>

      <div className="flex flex-col gap-2">
        <div className="sec-head">
          <Icon path={mdiMusicNote} />
          <span className="t">What plays</span>
        </div>
        <Toggle checked={ch.inherit_plays} onChange={(v) => onChange({ inherit_plays: v })} label="Same as the chapter" help={ch.inherit_plays ? playsLine(chapter.plays) : undefined} />
        {ch.inherit_plays ? null : <ActionList half="plays" value={ch.plays} onChange={(plays) => onChange({ plays })} />}
      </div>

      <div className="flex flex-col gap-2">
        <div className="sec-head">
          <Icon path={mdiSpeakerMultiple} />
          <span className="t">Zones, fades and inputs</span>
        </div>
        <Toggle
          checked={ch.inherit_setup}
          onChange={(v) => onChange(v ? { inherit_setup: true } : { inherit_setup: false, setup: ch.setup.length ? ch.setup : chapter.setup.map((m) => ({ ...m })) })}
          label="Same as the chapter"
          help={ch.inherit_setup ? setupLine(chapter.setup) : "Its own, below. They started as a copy of the chapter's."}
        />
        {ch.inherit_setup ? null : <ActionList half="setup" value={ch.setup} onChange={(setup) => onChange({ setup })} />}
      </div>
    </div>
  );
}

const fade = (e: string, from_zero: boolean): MusicAction => ({ kind: "volume_fade", entity_id: e, volume: 0.1, minutes: 10, from_zero, delay_seconds: 0 });
const ADD_PLAYS: [string, () => MusicAction][] = [
  ["Play on Spotify", () => ({ kind: "spotify_context", entity_id: "", media_content_id: null, media_content_type: "playlist", shuffle: true, delay_seconds: 0 })],
  ["Resume", () => ({ kind: "play", entity_id: "", delay_seconds: 0 })],
  ["Pause", () => ({ kind: "pause", entity_id: "", delay_seconds: 0 })],
  ["Stop", () => ({ kind: "stop", entity_id: "", delay_seconds: 0 })],
];
const ADD_SETUP: [string, () => MusicAction][] = [
  ["Fade volume", () => fade("", false)],
  ["Set volume", () => ({ kind: "volume_set", entity_id: "", volume: 0.1, delay_seconds: 0 })],
  ["Mute", () => ({ kind: "mute", entity_id: "", delay_seconds: 0 })],
  ["Unmute", () => ({ kind: "unmute", entity_id: "", delay_seconds: 0 })],
  ["Select source", () => ({ kind: "source", entity_id: "", source: "", delay_seconds: 0 })],
];
const EVERY_ZONE: [string, (e: string) => MusicAction][] = [
  ["Fade to a level", (e) => fade(e, false)],
  ["Fade up from zero", (e) => fade(e, true)],
  ["Mute", (e) => ({ kind: "mute", entity_id: e, delay_seconds: 0 })],
  ["Unmute", (e) => ({ kind: "unmute", entity_id: e, delay_seconds: 0 })],
  ["Set source", (e) => ({ kind: "source", entity_id: e, source: "Sonos", delay_seconds: 0 })],
];

/** One half of a chapter's music as a list of rows: one row shows its form at a time. */
function ActionList({ half, value, onChange }: { half: "plays" | "setup"; value: MusicAction[]; onChange: (v: MusicAction[]) => void }) {
  const [openRow, setOpenRow] = useState<number | null>(null);
  const add = (m: MusicAction) => {
    setOpenRow(value.length); // a new row opens, ready to fill in
    onChange([...value, m]);
  };
  const everyZone = async (make: (e: string) => MusicAction) => {
    const players = (await loadEntities("media_player")).filter((p) => p.entity_id.includes("bose_csp"));
    if (!players.length) return toast("No Bose CSP players found", true);
    onChange([...value, ...players.map((p) => make(p.entity_id))]);
  };
  return (
    <>
      {value.map((m, i) => (
        <MusicRow
          key={i}
          m={m}
          kinds={half === "plays" ? PLAY_KINDS : SETUP_KINDS}
          open={openRow === i}
          onToggle={() => setOpenRow(openRow === i ? null : i)}
          onChange={(p) => onChange(value.map((x, j) => (j === i ? { ...x, ...p } : x)))}
          onRemove={() => {
            setOpenRow((o) => (o == null || o === i ? null : o > i ? o - 1 : o));
            onChange(value.filter((_, j) => j !== i));
          }}
        />
      ))}
      {value.length === 0 ? <p className="help">{half === "plays" ? "Nothing is started or stopped: what is playing carries on." : "No zone is touched: volumes, mutes and inputs stay as they are."}</p> : null}
      <div className="chips">
        {(half === "plays" ? ADD_PLAYS : ADD_SETUP).map(([label, make]) => (
          <Btn key={label} sm icon={mdiPlus} onClick={() => add(make())}>
            {label}
          </Btn>
        ))}
      </div>
      {half === "setup" ? (
        <div className="inline-text">
          <span>For every Bose CSP zone:</span>
          {EVERY_ZONE.map(([label, make]) => (
            <Btn key={label} sm onClick={() => void everyZone(make)}>
              {label}
            </Btn>
          ))}
        </div>
      ) : null}
    </>
  );
}
