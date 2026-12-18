import { mdiTrashCanOutline } from "@mdi/js";
import { useEffect, useState } from "react";
import { setLeaveBlocker } from "../api";
import { Btn, Dialog } from "./ui";

/** While `unsaved`, a change of route asks first. `leave(to)` goes without asking (after a delete). */
export function useUnsavedGuard(unsaved: boolean, name: string): { dialog: React.ReactNode; leave: (to: string) => void } {
  const [asking, setAsking] = useState<string | null>(null); // the route the press was going to

  useEffect(() => {
    if (!unsaved) return;
    // A second change of route while the dialog is open just moves where "Discard" goes.
    const block = (to: string) => {
      setAsking(to);
      return true;
    };
    const unload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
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
    location.hash = "#/" + to;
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
              const to = asking;
              setAsking(null);
              if (to != null) leave(to);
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
  return { dialog, leave };
}
