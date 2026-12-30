import { mdiArrowLeft, mdiCheck, mdiChevronDown, mdiClose, mdiInformationOutline, mdiLoading, mdiMagnify } from "@mdi/js";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, SETTLE_MS, swallowPresses } from "../api";
import { byName } from "../chapterUse";
import type { ChapterDef, HAEntity } from "../types";

/* ----------------------------------------------------------------------------
   Sheet-style primitives. Class names mirror the sheet-style cards on the
   Home Assistant dashboards (section, act, row, chip, pill-btn, toggle, slider…)
   so the planner reads as the same family. Styles live in styles.css.
   -------------------------------------------------------------------------- */

// ------------------------------------------------------------------ icons
/** A Material Design Icon from @mdi/js, rendered like ha-icon. */
export function Icon({ path, size, className, title }: { path: string; size?: "xs" | "sm" | "md" | "lg"; className?: string; title?: string }) {
  return (
    <svg className={"icon " + (size && size !== "md" ? size + " " : "") + (className ?? "")} viewBox="0 0 24 24" aria-hidden={title ? undefined : true} role={title ? "img" : undefined}>
      {title ? <title>{title}</title> : null}
      <path d={path} />
    </svg>
  );
}

// ------------------------------------------------------------------ toast
let toastListener: ((t: { text: string; err?: boolean } | null) => void) | null = null;
export function toast(text: string, err = false): void {
  toastListener?.({ text, err });
}
/** How long a toast stays (ms): a second to notice it and a quarter of one for each word, but never less than a glance takes (a
 * refusal's is longer), nor so long that it is in the way. */
const toastTime = (text: string, err?: boolean) => Math.min(10_000, Math.max(err ? 6000 : 2800, 1000 + 250 * text.split(/\s+/).length));

export function Toaster() {
  const [t, setT] = useState<{ text: string; err?: boolean } | null>(null);
  useEffect(() => {
    toastListener = setT;
    return () => {
      toastListener = null;
    };
  }, []);
  useEffect(() => {
    if (!t) return;
    const id = window.setTimeout(() => setT(null), toastTime(t.text, t.err));
    return () => window.clearTimeout(id);
  }, [t]);
  if (!t) return null;
  return (
    <div className={"toast" + (t.err ? " err" : "")} role="status">
      {t.text}
    </div>
  );
}

// ------------------------------------------------------------------ layout
/** Page frame inside the app shell: title row + scrolling body. With `back`, a link back to the page above sits before the title.
 *  `sub` (a tab strip) sits between the title row and the body, so it stays put while the body scrolls. */
export function Page(props: { title: React.ReactNode; icon?: string; back?: { href: string; label: string }; actions?: React.ReactNode; sub?: React.ReactNode; children: React.ReactNode; flush?: boolean; narrow?: boolean; className?: string }) {
  return (
    <>
      <header className="content-head">
        {props.back ? (
          <a className="back" href={props.back.href}>
            <Icon path={mdiArrowLeft} size="sm" />
            <span>{props.back.label}</span>
          </a>
        ) : null}
        {props.icon ? <Icon path={props.icon} className="muted" /> : null}
        <h2>{props.title}</h2>
        {props.actions}
      </header>
      {props.sub ? <div className="content-sub">{props.sub}</div> : null}
      <div className={"body" + (props.flush ? " flush" : "") + (props.className ? " " + props.className : "")}>{props.narrow ? <div className="narrow">{props.children}</div> : props.children}</div>
    </>
  );
}

/** A small "i" that shows or hides a line of explanation next to it. */
export function InfoBtn({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  return (
    <button
      type="button"
      className={"icon-btn info" + (open ? " on" : "")}
      aria-expanded={open}
      aria-label={open ? "Hide the explanation" : "What is this?"}
      title={open ? "Hide the explanation" : "What is this?"}
      onClick={(e) => {
        e.stopPropagation();
        onToggle();
      }}
    >
      <Icon path={mdiInformationOutline} />
    </button>
  );
}

/** Tinted block with an optional icon + title head line, like the sheets' sections. With `tuck`, the intro waits behind an "i" next to the title. */
export function Section(props: { icon?: string; title?: React.ReactNode; count?: React.ReactNode; intro?: React.ReactNode; tuck?: boolean; actions?: React.ReactNode; tint?: "danger" | "accent" | "warn" | "ok"; className?: string; children?: React.ReactNode; style?: React.CSSProperties }) {
  const [show, setShow] = useState(false);
  const tucked = !!props.intro && !!props.tuck;
  return (
    <div className={"section" + (props.tint ? ` ${props.tint}-tint` : "") + (props.className ? " " + props.className : "")} style={props.style}>
      {props.title || props.icon || props.actions ? (
        <div className="sec-head">
          {props.icon ? <Icon path={props.icon} /> : null}
          <span className={"t" + (tucked ? " fit" : "")}>{props.title}</span>
          {tucked ? (
            <>
              <InfoBtn open={show} onToggle={() => setShow((v) => !v)} />
              <span className="flex-1" />
            </>
          ) : null}
          {props.count != null ? <span className="count">{props.count}</span> : null}
          {props.actions}
        </div>
      ) : null}
      {props.intro && (!tucked || show) ? <p className="help">{props.intro}</p> : null}
      {props.children}
    </div>
  );
}

/** Icon + title + subtitle action tile. */
export function Act(props: { icon: string; title: React.ReactNode; sub?: React.ReactNode; onClick?: () => void; disabled?: boolean; danger?: boolean; busy?: boolean; inline?: boolean; className?: string; title_attr?: string }) {
  return (
    <button
      type="button"
      className={"act" + (props.danger ? " danger" : "") + (props.busy ? " busy" : "") + (props.inline ? " inline" : "") + (props.className ? " " + props.className : "")}
      onClick={props.onClick}
      disabled={props.disabled}
      title={props.title_attr}
    >
      <Icon path={props.busy ? mdiLoading : props.icon} />
      {props.danger ? (
        <span>{props.title}</span>
      ) : props.inline ? (
        <span className="act-text">
          <span className="act-title">{props.title}</span>
          {props.sub ? <span className="act-sub">{props.sub}</span> : null}
        </span>
      ) : (
        <>
          <span className="act-title">{props.title}</span>
          {props.sub ? <span className="act-sub">{props.sub}</span> : null}
        </>
      )}
    </button>
  );
}

/** Icon tile + title/sub + optional right-hand content. */
export function Row(props: { icon?: string; tone?: "on" | "ok" | "warn" | "bad"; title: React.ReactNode; sub?: React.ReactNode; right?: React.ReactNode; onClick?: () => void; compact?: boolean; className?: string; title_attr?: string }) {
  const inner = (
    <>
      {props.icon ? (
        <span className={"row-icon" + (props.tone ? " " + props.tone : "") + (props.compact ? " sm" : "")}>
          <Icon path={props.icon} />
        </span>
      ) : null}
      <span className="row-text">
        <span className="row-title">{props.title}</span>
        {props.sub ? <span className="row-sub">{props.sub}</span> : null}
      </span>
      {props.right}
    </>
  );
  const cls = "row" + (props.compact ? " compact" : "") + (props.className ? " " + props.className : "");
  if (props.onClick)
    return (
      <button type="button" className={cls + " clickable"} onClick={props.onClick} title={props.title_attr}>
        {inner}
      </button>
    );
  return (
    <div className={cls} title={props.title_attr}>
      {inner}
    </div>
  );
}

// ------------------------------------------------------------------ buttons
export function Btn(props: { children: React.ReactNode; onClick?: () => void; variant?: "default" | "primary" | "danger" | "ghost" | "on"; sm?: boolean; icon?: string; disabled?: boolean; title?: string; className?: string; type?: "button" | "submit" }) {
  return (
    <button type={props.type ?? "button"} className={"pill-btn" + (props.variant && props.variant !== "default" ? " " + props.variant : "") + (props.sm ? " sm" : "") + (props.className ? " " + props.className : "")} onClick={props.onClick} disabled={props.disabled} title={props.title}>
      {props.icon ? <Icon path={props.icon} /> : null}
      {props.children}
    </button>
  );
}

export function IconBtn(props: { icon: string; label: string; onClick?: () => void; size?: "sm" | "xs"; soft?: boolean; danger?: boolean; disabled?: boolean; spin?: boolean; className?: string }) {
  return (
    <button type="button" className={"icon-btn" + (props.size ? " " + props.size : "") + (props.soft ? " soft" : "") + (props.danger ? " danger" : "") + (props.className ? " " + props.className : "")} onClick={props.onClick} disabled={props.disabled} aria-label={props.label} title={props.label}>
      <Icon path={props.icon} className={props.spin ? "spin" : undefined} />
    </button>
  );
}

/** Press once to arm, again (within 3.5 s) to run. With `check`, for what cannot be undone: the first press asks it and arms
 *  only when it answers true, and the second press of a double-click or double-tap does not run. */
export function Confirm(props: { text: string; onYes: () => void; children: React.ReactNode; className?: string; icon?: string; iconOnly?: boolean; sm?: boolean; disabled?: boolean; check?: () => Promise<boolean> }) {
  const [arm, setArm] = useState(false);
  const [checking, setChecking] = useState(false);
  const armedAt = useRef(0);
  useEffect(() => {
    if (!arm) return;
    const id = window.setTimeout(() => setArm(false), 3500);
    return () => window.clearTimeout(id);
  }, [arm]);
  const go = async () => {
    if (arm) {
      if (props.check && performance.now() - armedAt.current < SETTLE_MS) return;
      setArm(false);
      props.onYes();
      return;
    }
    if (props.check) {
      setChecking(true);
      const ok = await props.check();
      setChecking(false);
      if (!ok) return;
    }
    armedAt.current = performance.now();
    setArm(true);
  };
  if (props.iconOnly && props.icon)
    return (
      <button type="button" className={"icon-btn danger " + (props.sm ? "sm " : "") + (arm ? "armed " : "") + (props.className ?? "")} onClick={go} disabled={props.disabled || checking} aria-label={arm ? props.text : String(props.children)} title={arm ? props.text : undefined}>
        <Icon path={arm ? mdiCheck : props.icon} />
      </button>
    );
  return (
    <button type="button" className={(props.className ?? "pill-btn danger") + (props.sm ? " sm" : "") + (arm ? " armed" : "")} onClick={go} disabled={props.disabled || checking}>
      {props.icon && !arm ? <Icon path={props.icon} /> : null}
      {arm ? props.text : props.children}
    </button>
  );
}

/** Pill-style toggle used for variants, conditions and scene membership. */
export function Chip(props: { active?: boolean; auto?: boolean; onClick?: () => void; children: React.ReactNode; title?: string; disabled?: boolean; icon?: string; tone?: "on" | "ok" | "warn" | "attn"; sm?: boolean; className?: string }) {
  const cls = "chip" + (props.active ? " " + (props.tone ?? "on") : props.tone && !props.onClick ? " " + props.tone : "") + (props.auto ? " dashed" : "") + (props.sm ? " sm" : "") + (props.className ? " " + props.className : "");
  if (!props.onClick)
    return (
      <span className={cls} title={props.title}>
        {props.icon ? <Icon path={props.icon} /> : null}
        {props.children}
      </span>
    );
  return (
    <button type="button" className={cls} title={props.title} disabled={props.disabled} onClick={props.onClick} aria-pressed={props.active}>
      {props.icon ? <Icon path={props.icon} /> : null}
      {props.children}
    </button>
  );
}
export const Pill = Chip;

/** Segmented control. */
export function Segmented<T extends string>(props: { value: T; options: { value: T; label: React.ReactNode; icon?: string; disabled?: boolean; title?: string }[]; onChange: (v: T) => void; sm?: boolean; fit?: boolean; disabled?: boolean; className?: string }) {
  return (
    <div className={"tabs" + (props.sm ? " sm" : "") + (props.fit ? " fit" : "") + (props.className ? " " + props.className : "")} role="tablist">
      {props.options.map((o) => (
        <button key={o.value} type="button" role="tab" aria-selected={o.value === props.value} className={"tab" + (o.value === props.value ? " on" : "")} disabled={props.disabled || o.disabled} title={o.title} onClick={() => props.onChange(o.value)}>
          {o.icon ? <Icon path={o.icon} size="sm" /> : null}
          {o.label}
        </button>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ toggle + slider
export function Switch(props: { checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; color?: "warn" | "ok"; sm?: boolean; label?: string }) {
  return (
    <button type="button" role="switch" aria-checked={props.checked} aria-label={props.label} className={"toggle" + (props.checked ? " on" : "") + (props.color ? " " + props.color : "") + (props.sm ? " sm" : "")} disabled={props.disabled} onClick={() => props.onChange(!props.checked)}>
      <span className="knob" />
    </button>
  );
}

/** One hour's label in a gutter of day columns: "07:00", "24:00", and below midnight "01:00 +1" (the next calendar day). */
export function HourLabel({ hour, top }: { hour: number; top: number }) {
  const h = hour % 24;
  return (
    <div className="hour-label" style={{ top }}>
      {String(hour === 24 ? 24 : h).padStart(2, "0")}:00
      {hour > 24 ? <span className="plus1">+1</span> : null}
    </div>
  );
}

/** Labelled switch row: title + help on the left, switch on the right. `name` names it for assistive technology when the label is not
 * plain text. */
export function Toggle(props: { checked: boolean; onChange: (v: boolean) => void; label: React.ReactNode; name?: string; help?: React.ReactNode; tuck?: boolean; color?: "warn" | "ok"; disabled?: boolean; icon?: string; tone?: "on" | "ok" | "warn" | "bad" }) {
  const [show, setShow] = useState(false);
  const tucked = !!props.help && !!props.tuck;
  return (
    <div className="row toggle-row">
      {props.icon ? (
        <span className={"row-icon sm" + (props.tone ? " " + props.tone : props.checked ? " on" : "")}>
          <Icon path={props.icon} />
        </span>
      ) : null}
      <span className="row-text">
        <span className="row-title">
          {props.label}
          {tucked ? <InfoBtn open={show} onToggle={() => setShow((v) => !v)} /> : null}
        </span>
        {props.help && (!tucked || show) ? <span className="row-sub">{props.help}</span> : null}
      </span>
      <Switch checked={props.checked} onChange={props.onChange} disabled={props.disabled} color={props.color} label={props.name ?? (typeof props.label === "string" ? props.label : undefined)} />
    </div>
  );
}

/** The colour of white light at a colour temperature, as CSS (Tanner Helland's fit to the black-body curve). */
export function kelvinCss(kelvin: number): string {
  const t = Math.min(40000, Math.max(1000, kelvin)) / 100;
  const cap = (n: number) => Math.round(Math.min(255, Math.max(0, n)));
  const r = t <= 66 ? 255 : 329.698727446 * Math.pow(t - 60, -0.1332047592);
  const g = t <= 66 ? 99.4708025861 * Math.log(t) - 161.1195681661 : 288.1221695283 * Math.pow(t - 60, -0.0755148492);
  const b = t >= 66 ? 255 : t <= 19 ? 0 : 138.5177312231 * Math.log(t - 10) - 305.0447927307;
  return `rgb(${cap(r)}, ${cap(g)}, ${cap(b)})`;
}

/** A slider track that shows the tones it selects: warm at `min` kelvin through to white at `max`. */
export function toneTrack(min: number, max: number): string {
  const n = 8;
  const stops = Array.from({ length: n + 1 }, (_, i) => kelvinCss(min + ((max - min) * i) / n));
  return `linear-gradient(to right, ${stops.join(", ")})`;
}

/** Tile-card style slider (drag anywhere; commits on release). With `track`, the bar is painted with that background
 *  and only the handle moves over it (a tone slider), where otherwise the bar fills up to the value. */
export function Slider(props: { value: number; min?: number; max?: number; step?: number; onChange: (v: number) => void; onInput?: (v: number) => void; disabled?: boolean; label: string; sm?: boolean; color?: string; track?: string; className?: string }) {
  const min = props.min ?? 0;
  const max = props.max ?? 100;
  const step = props.step ?? 1;
  const [drag, setDrag] = useState<number | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const shown = drag ?? props.value;
  const pct = max > min ? Math.max(0, Math.min(1, (shown - min) / (max - min))) : 0;
  const valAt = (clientX: number) => {
    const r = ref.current!.getBoundingClientRect();
    const f = Math.min(1, Math.max(0, (clientX - r.left) / r.width));
    const v = Math.round((min + f * (max - min)) / step) * step;
    return Math.min(max, Math.max(min, Number(v.toFixed(6))));
  };
  return (
    <div
      ref={ref}
      className={"slider" + (props.sm ? " sm" : "") + (props.track ? " track" : "") + (props.disabled ? " disabled" : "") + (drag != null ? " dragging" : "") + (props.className ? " " + props.className : "")}
      style={props.color || props.track ? ({ ...(props.color ? { "--c": props.color } : {}), ...(props.track ? { "--track": props.track } : {}) } as React.CSSProperties) : undefined}
      role="slider"
      aria-label={props.label}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuenow={shown}
      tabIndex={props.disabled ? -1 : 0}
      onKeyDown={(e) => {
        if (props.disabled) return;
        const d = e.key === "ArrowRight" || e.key === "ArrowUp" ? step : e.key === "ArrowLeft" || e.key === "ArrowDown" ? -step : 0;
        if (d) {
          e.preventDefault();
          props.onChange(Math.min(max, Math.max(min, Number((props.value + d).toFixed(6)))));
        }
      }}
      onPointerDown={(e) => {
        if (props.disabled) return;
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        const v = valAt(e.clientX);
        setDrag(v);
        props.onInput?.(v);
      }}
      onPointerMove={(e) => {
        if (drag == null) return;
        const v = valAt(e.clientX);
        if (v !== drag) {
          setDrag(v);
          props.onInput?.(v);
        }
      }}
      onPointerUp={(e) => {
        if (drag == null) return;
        const v = valAt(e.clientX);
        setDrag(null);
        props.onChange(v);
      }}
      onPointerCancel={() => setDrag(null)}
    >
      <div className={"fill" + (pct <= 0 ? " empty" : "")} style={{ "--v": pct } as React.CSSProperties} />
    </div>
  );
}

// ------------------------------------------------------------------ entity cache + picker
const entityCache = new Map<string, Promise<HAEntity[]>>();
export function loadEntities(domain?: string): Promise<HAEntity[]> {
  const key = domain ?? "*";
  if (!entityCache.has(key)) {
    const p = api.get<HAEntity[]>("api/ha/entities" + (domain ? `?domain=${encodeURIComponent(domain)}` : "")).catch(() => [] as HAEntity[]);
    entityCache.set(key, p);
    window.setTimeout(() => entityCache.delete(key), 60_000);
  }
  return entityCache.get(key)!;
}

export function useEntities(domain?: string): HAEntity[] {
  const [list, setList] = useState<HAEntity[]>([]);
  useEffect(() => {
    let alive = true;
    loadEntities(domain).then((l) => alive && setList(l));
    return () => {
      alive = false;
    };
  }, [domain]);
  return list;
}

/** Entities of one or several domains in one list (`undefined`: every domain). Several domains are ordered by name
 * across them, so a cut list (the picker shows 60) holds some of each. */
function useEntitiesOf(domains: (string | undefined)[]): HAEntity[] {
  const [list, setList] = useState<HAEntity[]>([]);
  const key = domains.map((d) => d ?? "*").join(",");
  useEffect(() => {
    let alive = true;
    Promise.all(key.split(",").map((d) => loadEntities(d === "*" ? undefined : d))).then((lists) => {
      const all = lists.flat();
      if (lists.length > 1) all.sort((x, y) => x.name.localeCompare(y.name) || x.entity_id.localeCompare(y.entity_id));
      if (alive) setList(all);
    });
    return () => {
      alive = false;
    };
  }, [key]);
  return list;
}

export function EntityPicker(props: {
  value: string | null | undefined;
  onChange: (v: string | null) => void;
  domain?: string;
  domains?: string[]; // several at once; `domain` does for one
  placeholder?: string;
  filter?: (e: HAEntity) => boolean;
  allowClear?: boolean;
  size?: "sm" | "md";
}) {
  const all = useEntitiesOf(props.domains ?? [props.domain]);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [hl, setHl] = useState(0);
  const ref = useRef<HTMLDivElement>(null);
  const current = all.find((e) => e.entity_id === props.value);
  const results = useMemo(() => {
    const s = q.trim().toLowerCase();
    let list = props.filter ? all.filter(props.filter) : all;
    if (s) list = list.filter((e) => e.entity_id.toLowerCase().includes(s) || e.name.toLowerCase().includes(s) || (e.keypad ?? "").toLowerCase().includes(s));
    return list.slice(0, 60);
  }, [all, q, props.filter]);
  useEffect(() => {
    const on = (ev: MouseEvent) => {
      if (!ref.current?.contains(ev.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", on);
    return () => document.removeEventListener("mousedown", on);
  }, []);
  const pick = (e: HAEntity) => {
    props.onChange(e.entity_id);
    setQ("");
    setOpen(false);
  };
  return (
    <div className="relative w-full" ref={ref}>
      <div className="search">
        <Icon path={mdiMagnify} />
        <input
          type="search"
          className={"input" + (props.size === "md" ? "" : " sm")}
          placeholder={props.placeholder ?? (props.domains ? `Search ${props.domains.map((d) => d + ".*").join(", ")} …` : props.domain ? `Search ${props.domain}.* …` : "Search entities…")}
          value={open ? q : current ? `${current.name}` : props.value ?? ""}
          onFocus={() => {
            setOpen(true);
            setQ("");
          }}
          onChange={(e) => {
            setQ(e.target.value);
            setHl(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") setHl((h) => Math.min(h + 1, results.length - 1));
            else if (e.key === "ArrowUp") setHl((h) => Math.max(h - 1, 0));
            else if (e.key === "Enter" && results[hl]) pick(results[hl]);
            else if (e.key === "Escape") setOpen(false);
          }}
        />
        {props.allowClear !== false && props.value ? (
          <button type="button" className="icon-btn xs clear" title="Clear" aria-label="Clear" onMouseDown={(e) => e.preventDefault()} onClick={() => props.onChange(null)}>
            <Icon path={mdiClose} />
          </button>
        ) : null}
      </div>
      {props.value && !open ? <div className="mono mt-1 truncate text-[11px] muted">{props.value}</div> : null}
      {open ? (
        <div className="menu absolute left-0 right-0 top-full z-50 mt-1" style={{ maxHeight: 280 }}>
          {results.length === 0 ? <div className="menu-title">No matches{all.length === 0 ? " (is Home Assistant connected?)" : ""}</div> : null}
          {results.map((e, i) => (
            <button type="button" key={e.entity_id} className={"menu-item" + (i === hl ? " hl" : "")} onMouseDown={() => pick(e)}>
              <span className="mt">
                <span>{e.name}</span>
                <small className="mono">
                  {e.entity_id}
                  {e.keypad ? ` · ${e.keypad}` : ""}
                </small>
              </span>
              <span className="hint" style={{ color: "var(--accent)" }}>
                {e.state}
              </span>
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

// ------------------------------------------------------------------ small inputs
export function NumberInput(props: { value: number | null | undefined; onChange: (v: number | null) => void; step?: number; min?: number; max?: number; width?: number; placeholder?: string; className?: string; size?: "sm" | "md"; label?: string }) {
  return (
    <input
      type="number"
      aria-label={props.label}
      className={"input " + (props.size === "md" ? "" : "sm ") + (props.className ?? "")}
      style={{ width: props.width ?? 90 }}
      step={props.step ?? 1}
      min={props.min}
      max={props.max}
      placeholder={props.placeholder}
      value={props.value ?? ""}
      onChange={(e) => props.onChange(e.target.value === "" ? null : Number(e.target.value))}
    />
  );
}

/** What is wrong with what a field holds, a line each, under the field; nothing for none. */
export function Warnings({ of }: { of: string[] }) {
  return of.map((w) => (
    <p key={w} className="help warn-text">
      {w}
    </p>
  ));
}

/** The picker of a default: none, worded by `none`, then the storyline's chapters by name. One whose chapter is gone shows
 * "(missing chapter)"; while the chapters are not known (null: they could not be loaded) the one picked shows "(unknown
 * chapter)", and can still be taken off. */
export function DefaultSelect(props: { value: string | null; none: string; chapters: ChapterDef[] | null; label?: string; onChange: (id: string | null) => void }) {
  const unlisted = props.value !== null && !props.chapters?.some((d) => d.id === props.value);
  return (
    <select className="select sm w-full" aria-label={props.label} value={props.value ?? ""} onChange={(e) => props.onChange(e.target.value || null)}>
      <option value="">{props.none}</option>
      {unlisted ? <option value={props.value!}>{props.chapters ? "(missing chapter)" : "(unknown chapter)"}</option> : null}
      {byName(props.chapters ?? []).map((d) => (
        <option key={d.id} value={d.id}>
          {d.name}
        </option>
      ))}
    </select>
  );
}

/** A labelled control. With `tuck`, the help waits behind an "i" next to the label. */
export function Field(props: { label: React.ReactNode; help?: React.ReactNode; tuck?: boolean; children: React.ReactNode; className?: string }) {
  const [show, setShow] = useState(false);
  const tucked = !!props.help && !!props.tuck;
  return (
    <div className={"field " + (props.className ?? "")}>
      {tucked ? (
        <span className="label with-info">
          {props.label}
          <InfoBtn open={show} onToggle={() => setShow((v) => !v)} />
        </span>
      ) : (
        <label>{props.label}</label>
      )}
      {props.children}
      {props.help && (!tucked || show) ? <p className="help">{props.help}</p> : null}
    </div>
  );
}

export function Loading({ text }: { text?: string }) {
  return (
    <div className="loading">
      <Icon path={mdiLoading} className="spin" /> {text ?? "Loading…"}
    </div>
  );
}

/** Collapsible card with a header line (chapters, variants…). */
export function Fold(props: { open: boolean; onToggle: () => void; head: React.ReactNode; right?: React.ReactNode; children?: React.ReactNode; dim?: boolean; className?: string; innerRef?: React.Ref<HTMLDivElement> }) {
  return (
    <div ref={props.innerRef} className={"fold" + (props.open ? " open" : "") + (props.dim ? " dim" : "") + (props.className ? " " + props.className : "")}>
      <div className="fold-head" onClick={props.onToggle} role="button" tabIndex={0} onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), props.onToggle())}>
        {props.head}
        <span className="ml-auto flex items-center gap-1" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
          {props.right}
        </span>
        <Icon path={mdiChevronDown} className="chev" size="sm" />
      </div>
      {props.open ? <div className="fold-body">{props.children}</div> : null}
    </div>
  );
}

/** The small dot that says something is edited and not saved, with the same words for assistive technology. */
export function UnsavedDot() {
  return (
    <span className="tab-dot" title="Unsaved changes">
      <span className="sr-only">unsaved changes</span>
    </span>
  );
}

/** A closed fold at the foot of a page or tab, for what rarely needs changing: a title and a line under it; a press
 *  on the head opens or closes it; `dot` shows the small unsaved-changes dot on the head, for an edit out of sight inside; `right` sits before the arrow. It is closed each time it mounts, unless `defaultOpen` says to start open. (`Fold` above is the card that a caller opens.) */
export function Disclosure(props: { title: string; note?: string; dot?: boolean; right?: React.ReactNode; defaultOpen?: boolean; children: React.ReactNode }) {
  const [open, setOpen] = useState(!!props.defaultOpen);
  return (
    <div className={"disclosure" + (open ? " open" : "")}>
      <button type="button" className="disclosure-head" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="disclosure-text">
          <span className="disclosure-title">
            {props.title}
            {props.dot ? <UnsavedDot /> : null}
          </span>
          {props.note ? <span className="disclosure-note">{props.note}</span> : null}
        </span>
        {props.right}
        <Icon path={mdiChevronDown} className="chev" size="sm" />
      </button>
      {open ? <div className="disclosure-body">{props.children}</div> : null}
    </div>
  );
}

/** Centred dialog with a backdrop. `label` names it for assistive technology when the title is not plain text.
 * It is drawn in its own layer at the end of the page, so one opened from a pane or from another dialog sits on top
 * of it and is not clipped by it. When a press on it closes it (a choice, the X, the backdrop), the second press of a
 * double-click falls on whatever is beneath: the page swallows that one. */
export function Dialog(props: { open: boolean; onClose: () => void; title: React.ReactNode; label?: string; icon?: string; children: React.ReactNode; sm?: boolean; head?: React.ReactNode; foot?: React.ReactNode }) {
  const layer = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!props.open) return;
    // Escape closes the dialog on top only: one opened from another leaves the one under it open.
    const key = (e: KeyboardEvent) => {
      const layers = document.querySelectorAll(".dlg-layer");
      if (e.key === "Escape" && layers[layers.length - 1] === layer.current) props.onClose();
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [props.open, props.onClose]);
  const pressedAt = useRef(-Infinity);
  const pressed = () => (pressedAt.current = performance.now());
  // As the closing is drawn, not after it: the next press may come at once. (Not when it closes long after the press, an answer
  // having been waited for, or by Escape: no second press is on its way then.)
  useLayoutEffect(() => {
    if (!props.open) return;
    return () => {
      if (performance.now() - pressedAt.current < SETTLE_MS) swallowPresses();
    };
  }, [props.open]);
  if (!props.open) return null;
  return createPortal(
    <div className="dlg-layer" ref={layer} onPointerDownCapture={pressed} onClickCapture={pressed}>
      <div className="backdrop" onMouseDown={props.onClose} />
      <div className={"dialog" + (props.sm ? " sm" : "")} role="dialog" aria-label={props.label ?? (typeof props.title === "string" ? props.title : undefined)}>
        <header className="content-head">
          {props.icon ? <Icon path={props.icon} className="muted" /> : null}
          <h2>{props.title}</h2>
          {props.head}
          <button type="button" className="close" onClick={props.onClose} aria-label="Close">
            <Icon path={mdiClose} />
          </button>
        </header>
        <div className="body">{props.children}</div>
        {props.foot ? <div className="pane-foot">{props.foot}</div> : null}
      </div>
    </div>,
    document.body,
  );
}

/**
 * For `onClickCapture`: a press within SETTLE_MS of the component mounting, and with `afterPress` of the press before
 * it, is swallowed before anything inside sees it.
 */
export function useSettle(afterPress: boolean): { settle: (e: React.MouseEvent) => void; settling: () => boolean } {
  const opened = useRef(performance.now());
  const lastPress = useRef(-Infinity);
  const settling = () => {
    const t = performance.now();
    return t - opened.current < SETTLE_MS || (afterPress && t - lastPress.current < SETTLE_MS);
  };
  const settle = (e: React.MouseEvent) => {
    if (settling()) {
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    lastPress.current = performance.now();
  };
  return { settle, settling };
}

export function chapterColor(c: string | null | undefined): { base: string; fill: string; line: string } {
  const hex = c && /^#[0-9a-f]{6}$/i.test(c) ? c : "#7fb1d6";
  const r = parseInt(hex.slice(1, 3), 16),
    g = parseInt(hex.slice(3, 5), 16),
    b = parseInt(hex.slice(5, 7), 16);
  return { base: hex, fill: `rgba(${r},${g},${b},0.28)`, line: `rgba(${r},${g},${b},0.75)` };
}

/** CSS custom properties a chapter block needs: the raw colour plus its fill/line pair. */
export function chapterVars(c: string | null | undefined): React.CSSProperties {
  const col = chapterColor(c);
  return { "--c": col.base, "--c-fill": col.fill, "--c-line": col.line } as React.CSSProperties;
}

/** Open state for a popover: it closes on a press outside `ref` and on Escape. */
export function usePopover<T extends HTMLElement = HTMLDivElement>() {
  const [open, setOpen] = useState(false);
  const ref = useRef<T>(null);
  useEffect(() => {
    if (!open) return;
    const out = (ev: MouseEvent) => {
      if (!ref.current?.contains(ev.target as Node)) setOpen(false);
    };
    const key = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", out);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", out);
      document.removeEventListener("keydown", key);
    };
  }, [open]);
  return { open, setOpen, ref };
}

export type DropItem =
  | { label: React.ReactNode; onClick: () => void; icon?: string; swatch?: string | null; disabled?: boolean; danger?: boolean; confirm?: string } // `confirm`: press once to arm, again to run
  | { title: string }
  | { note: string }
  | { divider: true }
  | { group: string; chips: { label: string; onClick: () => void }[] };

/** A button of the caller's making that opens a menu under it; near the right or bottom edge the menu opens the other way. */
export function DropMenu(props: { items: DropItem[]; children: (p: { open: boolean; toggle: () => void }) => React.ReactNode; width?: number; className?: string }) {
  const { open, setOpen, ref } = usePopover();
  const [place, setPlace] = useState({ right: false, up: false });
  const [armed, setArmed] = useState<number | null>(null);
  const armedAt = useRef(0);
  const width = props.width ?? 240;
  const toggle = () => {
    const r = ref.current?.getBoundingClientRect();
    const tall = Math.min(320, props.items.length * 40 + 12);
    // The room below is measured to the bottom of the scroller the menu sits in (at phone width .body ends above the
    // tab strip), or the window when it sits in none (a dialog).
    const bottom = ref.current?.closest(".body")?.getBoundingClientRect().bottom ?? window.innerHeight;
    if (r) setPlace({ right: r.left + width + 8 > window.innerWidth, up: r.bottom + tall + 8 > Math.min(bottom, window.innerHeight) && r.top > tall + 8 });
    setArmed(null);
    setOpen((o) => !o);
  };
  return (
    <div className={"relative " + (props.className ?? "")} ref={ref}>
      {props.children({ open, toggle })}
      {open ? (
        <div className={"menu absolute z-50 " + (place.up ? "bottom-full mb-1 " : "top-full mt-1 ") + (place.right ? "right-0" : "left-0")} role="menu" style={{ width }}>
          {props.items.map((it, i) => {
            if ("divider" in it) return <div key={i} className="menu-sep" />;
            if ("title" in it)
              return (
                <div key={i} className="menu-title">
                  {it.title}
                </div>
              );
            if ("note" in it)
              return (
                <p key={i} className="help menu-note">
                  {it.note}
                </p>
              );
            if ("group" in it)
              return (
                <div key={i}>
                  <div className="menu-title">{it.group}</div>
                  <div className="chips px-3 pb-2">
                    {it.chips.map((c) => (
                      <Chip
                        key={c.label}
                        sm
                        onClick={() => {
                          setOpen(false);
                          c.onClick();
                        }}
                      >
                        {c.label}
                      </Chip>
                    ))}
                  </div>
                </div>
              );
            const arm = armed === i;
            return (
              <button
                key={i}
                type="button"
                role="menuitem"
                className={"menu-item" + (it.danger ? " danger" : "")}
                disabled={it.disabled}
                onClick={() => {
                  if (it.confirm && !arm) {
                    armedAt.current = performance.now();
                    return setArmed(i);
                  }
                  if (arm && performance.now() - armedAt.current < SETTLE_MS) return; // a double-tap must not confirm
                  setOpen(false);
                  it.onClick();
                }}
              >
                {it.swatch !== undefined ? <span className="swatch" style={{ background: it.swatch ?? "#556" }} /> : null}
                {it.icon ? <Icon path={arm ? mdiCheck : it.icon} size="sm" /> : null}
                <span className="truncate">{arm ? it.confirm : it.label}</span>
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}

export const COLORS = ["#3a4a7a", "#e8b45a", "#f0c86a", "#7fb1d6", "#9cc9a0", "#e89a5a", "#c4706e", "#9a6ab8", "#6ed3c6", "#8a9bb0", "#2a3350"];

/** A hex colour as typed, made into the `#rrggbb` form everything else expects; null when it is not one yet. */
export function parseHex(text: string): string | null {
  const t = text.trim().replace(/^#/, "").toLowerCase();
  return /^[0-9a-f]{6}$/.test(t) ? "#" + t : null;
}

/** One dot showing the colour; pressing it opens the palette and a field for any other colour as hex. With `onClear`, the
 *  palette also offers to have none. */
export function ColorPicker({ value, onChange, onClear, label }: { value: string | null | undefined; onChange: (c: string) => void; onClear?: () => void; label?: string }) {
  const { open, setOpen, ref } = usePopover();
  const [text, setText] = useState("");
  const [fromRight, setFromRight] = useState(false);
  const current = parseHex(value ?? "");
  const custom = current != null && !COLORS.includes(current);
  const typed = parseHex(text);
  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        className={"color-pick" + (open ? " on" : "")}
        aria-label={label ?? "Colour"}
        aria-haspopup="dialog"
        aria-expanded={open}
        title={current ?? "No colour"}
        onClick={() => {
          setText(current ?? "");
          // near the right edge the palette opens leftwards, so it never runs off the page
          const left = ref.current?.getBoundingClientRect().left ?? 0;
          setFromRight(left + 230 > window.innerWidth);
          setOpen((o) => !o);
        }}
      >
        <span className={"color-dot" + (current ? "" : " none")} style={current ? { background: current } : undefined} />
        <Icon path={mdiChevronDown} />
      </button>
      {open ? (
        <div className={"menu color-menu absolute top-full z-50 mt-1 " + (fromRight ? "right-0" : "left-0")} role="dialog" aria-label={label ?? "Colour"}>
          <div className="color-grid">
            {COLORS.map((col) => (
              <button
                key={col}
                type="button"
                className={"color-dot" + (current === col ? " on" : "")}
                style={{ background: col }}
                aria-label={col}
                aria-pressed={current === col}
                onClick={() => {
                  onChange(col);
                  setOpen(false);
                }}
              />
            ))}
          </div>
          <div className="menu-sep" />
          <label className="color-hex">
            <span>Custom</span>
            <input
              type="color"
              aria-label="Pick a custom colour"
              value={typed ?? current ?? "#7fb1d6"}
              onChange={(e) => {
                setText(e.target.value);
                onChange(e.target.value);
              }}
            />
            <input
              type="text"
              className={"input sm mono" + (text.trim() && !typed ? " bad" : "") + (custom ? " on" : "")}
              aria-label="Custom colour as hex"
              placeholder="#rrggbb"
              spellCheck={false}
              maxLength={7}
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                const hex = parseHex(e.target.value);
                if (hex) onChange(hex);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && typed) setOpen(false);
              }}
            />
          </label>
          {onClear && current ? (
            <button
              type="button"
              className="pill-btn sm ghost self-start"
              onClick={() => {
                onClear();
                setOpen(false);
              }}
            >
              No colour
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

// ------------------------------------------------------------------------- double tap
//
// Double-click on a mouse, or two quick taps on touch (iOS Safari fires no dblclick for taps).
// Keyed so the same helper serves many elements in a render loop without hook rules.
const taps = new Map<string, { t: number; x: number; y: number; touch: number }>();
export function doubleTapHandlers(key: string, cb: () => void) {
  const get = () => {
    let l = taps.get(key);
    if (!l) taps.set(key, (l = { t: 0, x: 0, y: 0, touch: 0 }));
    return l;
  };
  return {
    onPointerUp: (e: React.PointerEvent) => {
      if (e.pointerType !== "touch") return;
      const l = get();
      const now = performance.now();
      if (now - l.t < 350 && Math.hypot(e.clientX - l.x, e.clientY - l.y) < 24) {
        l.t = 0;
        l.touch = now;
        cb();
      } else {
        l.t = now;
        l.x = e.clientX;
        l.y = e.clientY;
      }
    },
    onDoubleClick: (e: React.MouseEvent) => {
      e.preventDefault();
      e.stopPropagation();
      if (performance.now() - get().touch < 600) return; // already handled as a double tap
      cb();
    },
  };
}
