import { mdiAlertCircleOutline, mdiInformationOutline, mdiLayersTripleOutline, mdiLightningBoltOutline, mdiPlus, mdiTrashCanOutline } from "@mdi/js";
import { useEffect, useRef, useState } from "react";
import { ApiError, SETTLE_MS, STORYLINE, api, href, isLoadingAfresh, loadStorylines, runningStorylines, useStorylines, useStorylinesSettled } from "../api";
import { isStorylineField } from "../settingsSave";
import type { Settings, Storyline, StorylineContents } from "../types";
import { Btn, Chip, COLORS, ColorPicker, Confirm, Dialog, Field, Icon, Loading, Row, Section, Switch, toast } from "./ui";

/** Whose a setting is, as a chip: "Whole site", or the name of the storyline shown when each has its own. `of` is the
 * setting, or "site" where there is no setting to name. Nothing on a site with one storyline. */
export function Whose({ of }: { of: keyof Settings | "site" }) {
  const list = runningStorylines(useStorylines());
  if (list.length < 2) return null;
  const own = of !== "site" && isStorylineField(of);
  return (
    <Chip sm className="whose">
      <span className="ell">{own ? list.find((s) => s.id === STORYLINE)?.name : "Whole site"}</span>
    </Chip>
  );
}

const at = (id: string) => `api/storylines/${encodeURIComponent(id)}`;

/** What to change of a storyline. A colour of "" is none. */
type Patch = { name?: string; color?: string; dry_run?: boolean };

/** Why a request about a storyline failed, in words for a person. For one that is gone the server's words hold its id. */
const words = (e: unknown) => (e instanceof ApiError && e.status === 404 ? "That storyline is no longer there" : (e as Error).message);

/** Makes a change, then has the app's list read again. Answers why it was refused, or null when it was done. When the
 * storyline shown is the one removed this never answers: reading the list sends the page to the first, which says so. */
async function act(change: () => Promise<unknown>): Promise<string | null> {
  let why: string | null = null;
  try {
    await change();
  } catch (e) {
    why = words(e);
  }
  await loadStorylines();
  return why;
}

/** The site's storylines: add, name, colour, put in dry run and remove. Unlike the settings above it, every change here is
 * saved and takes effect at once, and the settings' draft is never touched. `siteDry` is the whole site's dry run as saved:
 * the list's own word for it (the first row's) is not told again when Settings changes it. `unsaved`: that draft holds
 * changes, which would be lost if the storyline shown were removed. */
export function Storylines({ siteDry, unsaved }: { siteDry: boolean; unsaved: boolean }) {
  const rows = useStorylines();
  const settled = useStorylinesSettled();
  const [name, setName] = useState("");
  const [adding, setAdding] = useState(false);
  const [refused, setRefused] = useState<string | null>(null); // why the last one was not added
  const [added, setAdded] = useState<string | null>(null); // the id of the one just added

  const add = async () => {
    if (adding || !name.trim()) return;
    setAdding(true);
    let made: Storyline | undefined;
    const why = await act(async () => {
      made = await api.post<Storyline>("api/storylines", { name });
    });
    setAdding(false);
    setRefused(why);
    if (!made) return;
    setAdded(made.id);
    setName("");
  };

  const fresh = rows?.find((s) => s.id === added && s.dry_run && !s.problem); // what is said of it is true for as long
  return (
    <Section
      icon={mdiLayersTripleOutline}
      title="Storylines"
      count="saved at once"
      actions={<Whose of="site" />}
      intro="Each storyline is a set of lights with its own day: its own templates, scenes, rules and on/off switch, running beside the others."
    >
      {!rows ? (
        settled ? (
          <p className="help warn-text">Could not load the storylines. Trying again.</p>
        ) : (
          <Loading />
        )
      ) : (
        <div className="rows">
          {/* the server lists the first storyline first */}
          {rows.map((s) => (
            <StorylineRow key={s.id} s={s} isFirst={s === rows[0]} siteDry={siteDry} unsaved={unsaved} />
          ))}
        </div>
      )}
      <div className="fields">
        <Field label="New storyline" className="min-w-48 flex-1">
          <input
            type="text"
            className="input sm w-full"
            aria-label="Name of a new storyline"
            placeholder="Exterior"
            value={name}
            onChange={(e) => {
              setName(e.target.value);
              setRefused(null);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") void add();
            }}
          />
        </Field>
        <Btn icon={mdiPlus} disabled={adding || !name.trim()} onClick={() => void add()}>
          Add storyline
        </Btn>
      </div>
      {refused ? <Refusal text={refused} /> : null}
      {fresh ? (
        <div className="row" role="status">
          <Icon path={mdiInformationOutline} className="muted" />
          <span className="text-xs min-w-0 flex-1 wrap-anywhere">{`${fresh.name} is added. It starts in dry run: Cadence logs what it would do and sends nothing.`}</span>
          {fresh.id !== STORYLINE ? <Open id={fresh.id} /> : null}
        </div>
      ) : null}
    </Section>
  );
}

function Refusal({ text }: { text: string }) {
  return (
    <p className="help" role="alert" style={{ color: "var(--danger)" }}>
      {text}
    </p>
  );
}

function Open({ id }: { id: string }) {
  return (
    <a className="pill-btn sm" href={href("now", id)}>
      Open
    </a>
  );
}

function StorylineRow({ s, isFirst, siteDry, unsaved }: { s: Storyline; isFirst: boolean; siteDry: boolean; unsaved: boolean }) {
  const [refused, setRefused] = useState<string | null>(null); // why the last change of its name was refused
  const [goingLive, setGoingLive] = useState(false);
  const askedAt = useRef(0); // when "Go live?" opened
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState(false);
  const put = (patch: Patch) => act(() => api.put<Storyline>(at(s.id), patch));

  const setDry = async (on: boolean) => {
    setGoingLive(false);
    setBusy(true);
    const why = await put({ dry_run: on });
    setBusy(false);
    if (why) toast(why, true);
  };

  const askToGoLive = () => {
    askedAt.current = performance.now();
    setGoingLive(true);
  };

  const remove = (
    <Btn sm variant="danger" onClick={() => setRemoving(true)}>
      Remove
    </Btn>
  );
  const removal = removing ? <RemoveStoryline s={s} heldUp={unsaved && s.id === STORYLINE} onClose={() => setRemoving(false)} /> : null;

  if (s.problem)
    return (
      <>
        <Row compact icon={mdiAlertCircleOutline} tone="bad" className="wrap-anywhere" title={s.name} sub="Not running: its saved settings could not be read. Activity says more." right={remove} />
        {removal}
      </>
    );
  return (
    <div className="storyline-row">
      <div className="who">
        {isFirst ? null : <ColourField s={s} put={put} />}
        <NameField s={s} put={put} onRefused={setRefused} bad={!!refused} />
      </div>
      <div className="acts">
        {isFirst ? (
          <span className="help">Uses the whole site's dry run (General)</span>
        ) : (
          <span className="dry">
            Dry run
            <Switch sm checked={s.dry_run} disabled={busy} color="warn" label={`Dry run: ${s.name}`} onChange={(on) => (on ? void setDry(true) : askToGoLive())} />
          </span>
        )}
        {s.id === STORYLINE ? null : <Open id={s.id} />}
        {isFirst ? null : remove}
      </div>
      {refused ? <Refusal text={refused} /> : null}
      <Dialog
        sm
        open={goingLive}
        onClose={() => setGoingLive(false)}
        icon={mdiLightningBoltOutline}
        title="Go live?"
        foot={
          <>
            <span className="flex-1" />
            <Btn variant="ghost" onClick={() => setGoingLive(false)}>
              Keep the dry run
            </Btn>
            <Btn
              variant="primary"
              onClick={() => {
                // The second press of a double-click on the switch can land here: it is no answer to a question just asked.
                if (performance.now() - askedAt.current >= SETTLE_MS) void setDry(false);
              }}
            >
              Go live
            </Btn>
          </>
        }
      >
        <p className="help">Cadence will control this storyline's lights from its next chapter.</p>
        {siteDry ? <p className="help mt-2">The whole site is in dry run too: nothing is sent until that is off (General).</p> : null}
      </Dialog>
      {removal}
    </div>
  );
}

/** The name, edited in place: Enter or leaving the field stores it, Escape puts it back. One that is refused stays as typed,
 * with the server's reason under the row. */
function NameField({ s, put, onRefused, bad }: { s: Storyline; put: (patch: Patch) => Promise<string | null>; onRefused: (why: string | null) => void; bad: boolean }) {
  const [text, setText] = useState<string | null>(null); // as typed and not stored yet; null: as stored
  const dropped = useRef(false); // Escape: the field is being left without storing
  const store = async () => {
    if (dropped.current) {
      dropped.current = false;
      return;
    }
    if (text === null) return;
    const why = text.trim() === s.name ? null : await put({ name: text });
    onRefused(why);
    if (!why) setText((now) => (now === text ? null : now)); // not what was typed meanwhile
  };
  return (
    <input
      type="text"
      className={"input sm" + (bad ? " bad" : "")}
      aria-label={`Name of the storyline ${s.name}`}
      value={text ?? s.name}
      onChange={(e) => setText(e.target.value)}
      onBlur={() => void store()}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "Escape") {
          dropped.current = true;
          setText(null);
          onRefused(null);
          e.currentTarget.blur();
        }
      }}
    />
  );
}

const COLOUR_WAIT_MS = 400;

/** The colour. One of the palette's is stored at once; the browser's own picker gives a stream of them while it is dragged
 * through, so of the others only the one it rests on. */
function ColourField({ s, put }: { s: Storyline; put: (patch: Patch) => Promise<string | null> }) {
  const [picked, setPicked] = useState<string | null>(null); // picked and not stored yet
  const waiting = useRef<{ color: string; timer: number } | null>(null);
  const store = async (color: string) => {
    waiting.current = null;
    const why = await put({ color });
    if (why) toast(why, true);
    setPicked((now) => (now === color ? null : now)); // not one picked meanwhile
  };
  const pick = (color: string) => {
    if (waiting.current) window.clearTimeout(waiting.current.timer);
    setPicked(color);
    if (color === "" || COLORS.includes(color)) void store(color);
    else waiting.current = { color, timer: window.setTimeout(() => void store(color), COLOUR_WAIT_MS) };
  };
  // Leaving the page while one waits stores it.
  useEffect(
    () => () => {
      if (!waiting.current) return;
      window.clearTimeout(waiting.current.timer);
      void store(waiting.current.color);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );
  return <ColorPicker value={picked ?? s.color} onChange={pick} onClear={() => pick("")} label={`Colour of ${s.name}`} />;
}

const HELD: [keyof StorylineContents, string, string][] = [
  ["templates", "template", "templates"],
  ["chapters", "chapter", "chapters"],
  ["scenes", "scene", "scenes"],
  ["lamp_groups", "lamp group", "lamp groups"],
  ["lamp_scenes", "lamp scene", "lamp scenes"],
  ["days", "planned day", "planned days"],
];

/** What removing a storyline takes with it, in words: only what it has. */
function whatGoes(name: string, held: StorylineContents): string {
  const parts = HELD.filter(([key]) => held[key]).map(([key, one, more]) => `${held[key]} ${held[key] === 1 ? one : more}`);
  const kept = "Its lights stay as they are.";
  if (!parts.length) return `${name} has no templates, chapters or scenes yet. It cannot be brought back. ${kept}`;
  const single = parts.length === 1 && parts[0].startsWith("1 ");
  return `${name} has ${parts.join(", ")}. ${single ? "That is" : "They are"} deleted with it and cannot be brought back. ${kept}`;
}

const NO_ANSWER_MS = 10_000;

/** Asks twice before a storyline goes, and says first what goes with it. That is read again at the first press of the two: if
 * it has changed it is shown, and the question starts again. `heldUp`: it is the storyline shown, and the page has unsaved
 * changes that would go with it. */
function RemoveStoryline({ s, heldUp, onClose }: { s: Storyline; heldUp: boolean; onClose: () => void }) {
  const [held, setHeld] = useState<StorylineContents | null>(null);
  const [changed, setChanged] = useState(false); // it holds something else than when the question was opened
  const [failed, setFailed] = useState<string | null>(null); // why it is not known what goes: then nothing can be removed
  const [busy, setBusy] = useState(false);
  const [late, setLate] = useState(false); // under way, and no answer for a while

  const read = async (): Promise<StorylineContents | null> => {
    try {
      const now = await api.get<StorylineContents>(at(s.id) + "/contents");
      setHeld(now);
      return now;
    } catch (e) {
      setHeld(null);
      setFailed(words(e));
      return null;
    }
  };
  useEffect(() => {
    void read();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (!busy) return;
    const id = window.setTimeout(() => setLate(true), NO_ANSWER_MS);
    return () => {
      window.clearTimeout(id);
      setLate(false);
    };
  }, [busy]);

  const check = async () => {
    const now = await read();
    const same = !!now && whatGoes(s.name, now) === whatGoes(s.name, held!);
    setChanged(!!now && !same);
    return same;
  };
  const remove = async () => {
    setBusy(true);
    const why = await act(() => api.del(at(s.id)));
    // The storyline shown was the one removed: the first's page, which is loading, says so.
    if (isLoadingAfresh() || (!why && s.id === STORYLINE)) return;
    setBusy(false);
    if (why) return toast(why, true);
    onClose();
    toast(`${s.name} was removed`);
  };
  const canClose = !busy || late;
  return (
    <Dialog
      sm
      open
      onClose={canClose ? onClose : () => undefined}
      icon={mdiTrashCanOutline}
      title={`Remove ${s.name}?`}
      foot={
        <>
          <span className="flex-1" />
          <Btn variant="ghost" disabled={!canClose} onClick={onClose}>
            {busy ? "Close" : "Cancel"}
          </Btn>
          <Confirm check={check} text="Press again to remove it" disabled={!held || heldUp || busy} onYes={() => void remove()}>
            {busy ? "Removing…" : "Remove"}
          </Confirm>
        </>
      }
    >
      {held ? <p className="help wrap-anywhere">{whatGoes(s.name, held)}</p> : failed ? <Refusal text={failed} /> : <Loading />}
      {changed ? <p className="help warn-text mt-2">This has changed since you opened the question.</p> : null}
      {heldUp ? <p className="help warn-text mt-2">Save or discard the changes on this page first.</p> : null}
      {late ? <p className="help warn-text mt-2">No answer yet. You can close this; it may still be removed.</p> : null}
    </Dialog>
  );
}
