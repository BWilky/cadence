import { mdiHistory, mdiMagnify } from "@mdi/js";
import { useEffect, useState } from "react";
import { api, isOurs, runningStorylines, useStorylines, type useLive } from "../api";
import { Chip, Icon, Page, Section, Switch } from "../components/ui";
import type { LogEntry } from "../types";

const TONE: Record<string, "attn" | "warn" | undefined> = { warning: "attn", error: "warn" };

export function Log({ live }: { live: ReturnType<typeof useLive> }) {
  const [base, setBase] = useState<LogEntry[]>([]);
  const [filter, setFilter] = useState("");
  const [wholeSite, setWholeSite] = useState(false);
  const storylines = useStorylines();
  const several = runningStorylines(storylines).length > 1;
  const whole = several && wholeSite; // every storyline's lines, each saying whose it is; else those of the one shown
  useEffect(() => {
    let stale = false; // the switch was pressed again before the answer came
    api
      .get<LogEntry[]>(`api/log?limit=300${whole ? "" : "&only=1"}`)
      .then((lines) => {
        if (!stale) setBase(lines);
      })
      .catch(() => undefined);
    return () => {
      stale = true;
    };
  }, [whole]);
  const seen = new Set<number>();
  const all = [...(whole ? live.siteLogs : live.logs), ...base] // newest first
    .filter((e) => (whole || isOurs(e)) && (seen.has(e.seq) ? false : (seen.add(e.seq), true)))
    .sort((a, b) => b.seq - a.seq);
  const whose = (e: LogEntry) => (e.storyline ? (storylines?.find((s) => s.id === e.storyline)?.name ?? e.storyline) : "Site"); // (a removed one's name is gone)
  const q = filter.toLowerCase();
  const shown = q ? all.filter((e) => e.message.toLowerCase().includes(q) || e.kind.includes(q)) : all;
  return (
    <Page
      title="Activity"
      icon={mdiHistory}
      actions={
        <div className="search" style={{ width: 240 }}>
          <Icon path={mdiMagnify} />
          <input type="search" className="input sm" placeholder="Filter…" value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter activity" />
        </div>
      }
    >
      <Section
        actions={
          several ? (
            <label className="inline-text">
              Whole site
              <Switch sm checked={wholeSite} onChange={setWholeSite} label="Whole site" />
            </label>
          ) : undefined
        }
      >
        {shown.length === 0 ? (
          <div className="empty">Nothing yet.</div>
        ) : (
          <div className="log">
            {shown.map((e) => (
              <div key={e.seq} className="log-row">
                <span className="ts">{new Date(e.ts * 1000).toLocaleTimeString([], { hour12: false })}</span>
                <span className="kind">
                  <Chip sm tone={TONE[e.level]}>
                    {e.kind}
                  </Chip>
                </span>
                <div className={"msg" + (e.level === "error" ? " err" : e.level === "warning" ? " warn" : "")}>
                  {whole ? (
                    <>
                      <Chip sm>{whose(e)}</Chip>{" "}
                    </>
                  ) : null}
                  {e.message}
                  {e.detail ? (
                    <details>
                      <summary>detail</summary>
                      <pre>{JSON.stringify(e.detail, null, 1)}</pre>
                    </details>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        )}
      </Section>
    </Page>
  );
}
