import { mdiCalendarToday, mdiPower } from "@mdi/js";
import { useState } from "react";
import { fmtTime, useShownName } from "../api";
import type { EngineStatus, Paused } from "../types";
import { Act, Btn, Dialog, Row, Toggle, useSettle } from "./ui";

/** How the storyline shown stands, in the order of the status entity's state (`publish.status_state`): off comes before a manual
 * hold, which neither keeps nor gives back anything while it is off. Whatever a page says of what Cadence does by itself asks this.
 * With "off" comes how it is off, for `howOff`. */
export function stateOf(st: EngineStatus): { state: "off"; paused: Paused } | { state: "hold" | "running" } {
  if (st.paused) return { state: "off", paused: st.paused };
  return { state: st.hold.active ? "hold" : "running" };
}

/** How Cadence is off, in the server's words for it (`Paused.off`): "off", or "off until 06:46". */
export const howOff = (paused: Paused) => (paused.until ? `off until ${fmtTime(paused.until)}` : "off");

/** What the switch's words are about: "Cadence", or, on a site with more than one storyline, the one shown, by its name, since the
 * switch is that one's alone. It mirrors the server's rule for its answer to a press, as `howOff` mirrors the server's words, for
 * what the pages say before there is an answer. */
export function useSubject(): string {
  return useShownName() ?? "Cadence";
}

/** What `subject` (`useSubject`) being off means, in the words every page has for it. */
export const offText = (subject: string, paused: Paused) => `${subject} is ${howOff(paused)}. Nothing changes by itself${paused.until ? " until then" : ""}.`;

/** What `POST api/engine/switch` takes: how Cadence is then to be. Off lasts until somebody switches it on, or for the rest of today. */
type SwitchMode = "on" | "off" | "off_today";

/** Cadence's one switch, for the storyline shown. Switching it off asks until when; while it is off, what that means is said in
 * the switch's place, with the way back on. */
export function CadenceSwitch(props: { paused: Paused | undefined; disabled: boolean; onSwitch: (mode: SwitchMode) => void }) {
  const { paused } = props;
  const subject = useSubject();
  const [asking, setAsking] = useState(false);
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
            <Btn variant="primary" disabled={props.disabled} onClick={() => props.onSwitch("on")}>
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
            props.onSwitch(mode);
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
