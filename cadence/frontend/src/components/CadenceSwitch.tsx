import { mdiCalendarToday, mdiPower } from "@mdi/js";
import { useState } from "react";
import { fmtTime, useShownName } from "../api";
import type { EngineStatus, Paused } from "../types";
import { Act, Btn, Chip, Dialog, Row, Toggle, useSettle } from "./ui";

/** How the storyline shown stands, in the order of the status entity's state (`publish.status_state`): off comes before a manual
 * hold, which neither keeps nor gives back anything while it is off. Whatever a page says of what Cadence does by itself asks this.
 * With "off" comes how it is off, for `howOff`. */
export function stateOf(st: EngineStatus): { state: "off"; paused: Paused } | { state: "hold" | "running" } {
  if (st.paused) return { state: "off", paused: st.paused };
  return { state: st.hold.active ? "hold" : "running" };
}

/** Until when Cadence is off, as it ends a sentence: " until 06:46". Nothing, when only somebody ends it. */
const till = (paused: Paused) => (paused.until ? ` until ${fmtTime(paused.until)}` : "");

/** How Cadence is off, in the server's words for it (`Paused.off`): "off", or "off until 06:46". */
export const howOff = (paused: Paused) => `off${till(paused)}`;

/** Whose switch the words are about: " for Exterior", the storyline shown, on a site with more than one (`useShownName` decides that),
 * since the switch is that one's alone; nothing on a site with one. It comes after "Cadence is off", never in place of "Cadence":
 * the storyline's lights stay as they are. It mirrors the server's rule for its answer to a press (`Engine._as_switched`), for what the
 * pages say before there is an answer. */
export function useWhose(): string {
  const name = useShownName();
  return name === null ? "" : ` for ${name}`;
}

/** What Cadence being off means, for the storyline that `whose` (`useWhose`) names, in the words every page has for it. */
export const offText = (whose: string, paused: Paused) =>
  `Cadence is off${whose}${till(paused)}. Nothing changes by itself${paused.until ? " until then" : ""}.`;

/** What `POST api/engine/switch` takes: how Cadence is then to be. Off lasts until somebody switches it on, or for the rest of today. */
type SwitchMode = "on" | "off" | "off_today";

/** Cadence's one switch, for the storyline shown. Switching it off asks until when; while it is off, what that means is said in
 * the switch's place, with the way back on. */
export function CadenceSwitch(props: { paused: Paused | undefined; disabled: boolean; onSwitch: (mode: SwitchMode) => void }) {
  const { paused } = props;
  const name = useShownName();
  const whose = useWhose();
  const [asking, setAsking] = useState(false);
  // What a press here brings can come up where the press was: a choice of the question over the switch, or the switch in the place of
  // Switch on. The second press of a double-click must neither choose nor ask. (The question's presses come by here too: React hands
  // them on from a portal as from any child. What a press falls on once the question has closed is the page's to swallow: `Dialog`.)
  const { settle } = useSettle(true);
  return (
    <div onClickCapture={settle}>
      {paused ? (
        <div className="sub">
          <Row compact icon={mdiPower} title={offText(whose, paused)} />
          <div>
            <Btn variant="primary" disabled={props.disabled} onClick={() => props.onSwitch("on")}>
              Switch on
            </Btn>
          </div>
        </div>
      ) : (
        <Toggle
          icon={mdiPower}
          label={
            <>
              Cadence
              {name === null ? null : (
                <Chip sm className="whose">
                  <span className="ell">{name}</span>
                </Chip>
              )}
            </>
          }
          name={`Cadence${whose}`}
          help="On"
          checked
          disabled={props.disabled}
          onChange={() => setAsking(true)}
        />
      )}
      {asking ? (
        <SwitchOffDialog
          whose={whose}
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
function SwitchOffDialog(props: { whose: string; onClose: () => void; onPick: (mode: SwitchMode) => void }) {
  const { settling } = useSettle(false);
  return (
    <Dialog open sm title={`Switch Cadence off${props.whose}?`} onClose={() => !settling() && props.onClose()}>
      <div className="act-grid one">
        <Act inline icon={mdiPower} title="Until I switch it back on" onClick={() => props.onPick("off")} />
        <Act inline icon={mdiCalendarToday} title="For the rest of today" onClick={() => props.onPick("off_today")} />
      </div>
    </Dialog>
  );
}
