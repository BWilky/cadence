import { mdiTrashCanOutline } from "@mdi/js";
import { useEffect, useRef, useState } from "react";
import { STORYLINE, href, isLoadingAfresh, loadAfresh, navigate, setLeaveBlocker } from "../api";
import { Btn, Dialog } from "./ui";

/**
 * While `unsaved`, a change of route asks first. `leave(to)` goes without asking (after a delete).
 * `ask(run)` is for a button that acts before it navigates (Duplicate): with unsaved edits `run` waits for "Discard",
 * so "Keep editing" really cancels. `run` should return its promise and is expected to navigate when it succeeds:
 * that one route change goes through unasked, and if `run` fails the guard is back on.
 * `within(to)` names routes that belong to the same page (Settings' tabs): a change of route to one of them goes through
 * without asking and leaves the guard on. `to` is the route as the router parses it, without `#/` and the storyline's
 * part. A change to another storyline is never within: it always asks, and "Discard" then loads the page afresh.
 */
export function useUnsavedGuard(unsaved: boolean, name: string, within?: (to: string) => boolean): { dialog: React.ReactNode; leave: (to: string) => void; ask: (run: () => void | Promise<unknown>) => void } {
  const [asking, setAsking] = useState<{ to: string; storyline: string } | { run: () => void | Promise<unknown> } | null>(null); // the route the press was going to and whose it is, or the action waiting
  const withinRef = useRef(within);
  withinRef.current = within;
  const allow = useRef(false); // set by a chosen "Discard" on an action: its own route change is let through once

  useEffect(() => {
    if (!unsaved) return;
    // A second change of route while the dialog is open just moves where "Discard" goes.
    const block = (to: string, storyline: string) => {
      if (storyline === STORYLINE && withinRef.current?.(to)) return false;
      if (allow.current) {
        allow.current = false;
        return false;
      }
      setAsking({ to, storyline });
      return true;
    };
    const unload = (e: BeforeUnloadEvent) => {
      if (isLoadingAfresh()) return; // "Discard" was the answer already, or the storyline is gone
      e.preventDefault();
      e.returnValue = "";
    };
    allow.current = false;
    setLeaveBlocker(block);
    window.addEventListener("beforeunload", unload);
    return () => {
      setAsking(null);
      window.removeEventListener("beforeunload", unload);
      setLeaveBlocker(null);
    };
  }, [unsaved]);

  const leave = (to: string) => {
    setLeaveBlocker(null);
    navigate(to);
  };

  const ask = (run: () => void | Promise<unknown>) => {
    if (unsaved) setAsking({ run });
    else void Promise.resolve(run()).catch(() => {}); // a failure has already been said by `run`'s caller
  };

  const dialog = (
    <Dialog
      sm
      open={asking != null}
      onClose={() => setAsking(null)}
      icon={mdiTrashCanOutline}
      title={`Discard the changes to ${name}?`}
      foot={
        <>
          <span className="flex-1" />
          <Btn variant="ghost" onClick={() => setAsking(null)}>
            Keep editing
          </Btn>
          <Btn
            variant="danger"
            onClick={() => {
              const a = asking;
              setAsking(null);
              if (!a) return;
              if ("run" in a) {
                allow.current = true;
                Promise.resolve(a.run()).catch(() => {
                  allow.current = false; // it failed and the editor is still here: leaving asks again
                });
              } else {
                // Replace the entry the blocked press made (or went back to), which the router had put back to this
                // page's address: the history then reads as if the press had gone straight through, and the
                // replace still raises the hashchange that moves the router. The address is spelled out because the
                // page has a base address that a bare fragment would resolve against, which could reload the page.
                setLeaveBlocker(null);
                if (a.storyline !== STORYLINE) loadAfresh(a.to, a.storyline);
                else location.replace(location.href.split("#")[0] + href(a.to));
              }
            }}
          >
            Discard
          </Btn>
        </>
      }
    >
      <p className="help">The changes are not saved.</p>
    </Dialog>
  );
  return { dialog, leave, ask };
}
