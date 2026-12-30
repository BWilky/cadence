import { mdiCalendarToday, mdiPower } from "@mdi/js";
import { useEffect, useState } from "react";
import { api, fmtTime, useShownName } from "../api";
import type { EngineStatus, Paused } from "../types";
import { Act, Btn, Dialog, Row, toast, Toggle, useSettle } from "./ui";

/** How the storyline shown stands, in the order of the status entity's state (`publish.status_state`): off comes before a manual
 * hold, which neither keeps nor gives back anything while it is off. Whatever a page says of what Cadence does by itself asks this. */
export function stateOf(st: EngineStatus): "off" | "hold" | "running" {
  return st.paused ? "off" : st.hold.active ? "hold" : "running";
}

/** How it is switched, in the server's words for it (`Engine.use_switch`): "on", "off", or "off until 06:46". */
export const howSwitched = (paused: Paused | undefined) => (!paused ? "on" : paused.until ? `off until ${fmtTime(paused.until)}` : "off");

/** What the switch's words are about: "Cadence", or, on a site with more than one storyline, the one shown, by its name, since the
 * switch is that one's alone. */
export function useSubject(): string {
  return useShownName() ?? "Cadence";
}

/** What `subject` (`useSubject`) being off means, in the words every page has for it. */
export const offText = (subject: string, paused: Paused) => `${subject} is ${howSwitched(paused)}. Nothing changes by itself${paused.until ? " until then" : ""}.`;

/** What `POST api/engine/switch` takes: how Cadence is then to be. Off lasts until somebody switches it on, or for the rest of today. */
type SwitchMode = "on" | "off" | "off_today";
const modeOf = (paused: Paused | undefined): SwitchMode => (!paused ? "on" : paused.until ? "off_today" : "off");

/** Cadence's one switch, for the storyline shown. Switching it off asks until when; while it is off, what that means is said in
 * the switch's place, with the way back on. `act` sends the request: it locks the page's buttons meanwhile and says why one failed. */
export function CadenceSwitch(props: { paused: Paused | undefined; disabled: boolean; act: (request: () => Promise<unknown>) => void }) {
  const { paused } = props;
  const subject = useSubject();
  const [asking, setAsking] = useState(false);
  const [switched, setSwitched] = useState<SwitchMode | null>(null); // how it was switched here, until that has been said
  // The answer does not say until when it is off: that comes with the status, a moment later, and the toast is said from it.
  useEffect(() => {
    if (switched === null || switched !== modeOf(paused)) return;
    setSwitched(null);
    toast(`${subject} is ${howSwitched(paused)}`);
  }, [switched, paused, subject]);
  const use = (mode: SwitchMode) =>
    props.act(async () => {
      await api.post("api/engine/switch", { mode });
      setSwitched(mode);
    });
  // What a press here brings comes up where the press was: the question over the switch, Switch on under the question. The second
  // press of a double-click must neither choose nor undo the choice. (The pop-up's presses come by here too: React hands them on
  // from a portal as from any child.)
  const { settle } = useSettle(true);
  return (
    <div onClickCapture={settle}>
      {paused ? (
        <div className="sub">
          <Row compact icon={mdiPower} title={offText(subject, paused)} />
          <div>
            <Btn variant="primary" disabled={props.disabled} onClick={() => use("on")}>
              Switch on
            </Btn>
          </div>
        </div>
      ) : (
        <Toggle icon={mdiPower} label={subject} help="On" checked disabled={props.disabled} onChange={() => setAsking(true)} />
      )}
      {asking ? (
        <SwitchOffDialog
          subject={subject}
          onClose={() => setAsking(false)}
          onPick={(mode) => {
            setAsking(false);
            use(mode);
          }}
        />
      ) : null}
    </div>
  );
}

/** Until when. The second press of a double-click on the switch must not close it from the backdrop. */
function SwitchOffDialog(props: { subject: string; onClose: () => void; onPick: (mode: SwitchMode) => void }) {
  const { settling } = useSettle(false);
  return (
    <Dialog open sm title={`Switch ${props.subject} off?`} onClose={() => !settling() && props.onClose()}>
      <div className="act-grid one">
        <Act inline icon={mdiPower} title="Until I switch it back on" onClick={() => props.onPick("off")} />
        <Act inline icon={mdiCalendarToday} title="For the rest of today" onClick={() => props.onPick("off_today")} />
      </div>
    </Dialog>
  );
}
