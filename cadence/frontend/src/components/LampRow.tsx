import { mdiClose, mdiPlus } from "@mdi/js";
import { useEffect, useRef, useState } from "react";
import type { LampColour, LampLevel, LampLive } from "../types";
import { Btn, Chip, IconBtn, Segmented, Slider, Switch, toneTrack } from "./ui";

// ------------------------------------------------------------------ colour
//
// A colour is stored as hue 0–360 and saturation 0–100 (Home Assistant's hs_color, at full value);
// <input type="color"> speaks "#rrggbb". These two are the only conversions between them.

/** Hue and saturation at full value, as "#rrggbb". */
export function hsToHex([h, s]: [number, number]): string {
  const sat = Math.max(0, Math.min(100, s)) / 100;
  const part = (n: number) => {
    const k = (n + h / 60) % 6;
    return Math.round((1 - sat * Math.max(0, Math.min(k, 4 - k, 1))) * 255);
  };
  return "#" + [part(5), part(3), part(1)].map((v) => v.toString(16).padStart(2, "0")).join("");
}

/** "#rrggbb" as hue (0–360) and saturation (0–100); its brightness is dropped. */
export function hexToHs(hex: string): [number, number] {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex);
  if (!m) return [0, 0];
  const n = parseInt(m[1], 16);
  const r = ((n >> 16) & 255) / 255,
    g = ((n >> 8) & 255) / 255,
    b = (n & 255) / 255;
  const max = Math.max(r, g, b),
    d = max - Math.min(r, g, b);
  let h = 0;
  if (d) h = max === r ? ((g - b) / d + 6) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [Math.round(h * 60) % 360, max ? Math.round((d / max) * 100) : 0];
}

/** " · 2700 K" or " · colour"; empty for no colour. */
export function colourText(c: LampColour | null | undefined): string {
  if (c?.kelvin != null) return ` · ${c.kelvin} K`;
  if (c?.hs) return " · colour";
  return "";
}

/** "40% · 2700 K", "off". */
export function levelText(l: LampLevel, isSwitch = false): string {
  if (isSwitch) return l.brightness > 0 ? "on" : "off"; // a switch has no percentage
  return l.brightness > 0 ? `${l.brightness}%${colourText(l.colour)}` : "off";
}

/** What the lamp is doing now: "now 55% · 2700 K", "now off", "unreachable". */
export function nowText(lamp: LampLive): string {
  if (!lamp.reachable || !lamp.level) return "unreachable";
  return "now " + levelText(lamp.level, lamp.entity_id.startsWith("switch."));
}

/** Whether a lamp gets a brightness slider. A lamp with no state at all says it can do nothing; it is given the slider
 *  so a level saved for it is never flattened to on or off while it is away. */
export function dimmable(lamp: LampLive): boolean {
  if (lamp.entity_id.startsWith("switch.")) return false; // a switch is on or off, reached or not
  const known = lamp.reachable || lamp.can.dim || lamp.can.tone || lamp.can.colour;
  return lamp.can.dim || !known;
}

/** Said beside a colour picker: a committed colour snaps to its full-brightness form. */
export const COLOUR_HELP = "Colours are shown at full brightness";

/** A colour picker that reports only the committed colour (the native change event), not every move. */
export function ColourInput(props: { hs: [number, number]; onChange: (hs: [number, number]) => void; label: string }) {
  const ref = useRef<HTMLInputElement>(null);
  const hex = hsToHex(props.hs);
  const [shown, setShown] = useState(hex);
  const commit = useRef(props.onChange);
  commit.current = props.onChange;
  useEffect(() => setShown(hex), [hex]);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const on = () => commit.current(hexToHs(el.value));
    el.addEventListener("change", on);
    return () => el.removeEventListener("change", on);
  }, []);
  return <input ref={ref} type="color" className="h-8 w-12 shrink-0 cursor-pointer rounded-md" value={shown} onChange={(e) => setShown(e.target.value)} aria-label={props.label} title={props.label} />;
}

// ------------------------------------------------------------------ the row

type Mode = "follow" | "tone" | "colour";

/** One lamp in the lamp scene editor: what it is doing now and the level the scene holds for it.
 *  `onChange` gets committed values only; `undefined` means "not in this scene". */
export function LampRow(props: { lamp: LampLive; level: LampLevel | undefined; tone: LampColour | null; onChange: (l: LampLevel | undefined) => void }) {
  const { lamp, level, tone } = props;
  const can = lamp.can;
  const isSwitch = lamp.entity_id.startsWith("switch.");
  const floor = Math.max(1, Math.min(100, lamp.min_percent));
  const kMin = can.min_kelvin ?? 2000;
  const kMax = can.max_kelvin ?? 6500;
  const clampK = (k: number) => Math.max(kMin, Math.min(kMax, k));
  const lastOn = useRef(level && level.brightness > 0 ? level.brightness : 100);
  const [dragB, setDragB] = useState<number | null>(null);
  const [dragK, setDragK] = useState<number | null>(null);

  const head = (
    <div className="min-w-40 flex-1">
      <div className="lbl truncate" title={lamp.entity_id}>
        {lamp.name}
      </div>
      <div className="val">
        {nowText(lamp)}
        {lamp.left_alone ? (
          <Chip sm className="ml-1.5" title="Changed by hand: Cadence will not touch it again until the night ends">
            Left alone tonight
          </Chip>
        ) : lamp.by_hand ? (
          <Chip sm className="ml-1.5" title="Left as it is until the next look">
            changed by hand
          </Chip>
        ) : null}
      </div>
    </div>
  );

  if (!level) {
    const add = () => {
      const now = lamp.level && lamp.level.brightness > 0 ? lamp.level.brightness : 100;
      props.onChange({ brightness: isSwitch ? 100 : Math.max(floor, now), colour: null });
    };
    return (
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        {head}
        <div className="flex items-center gap-2">
          <span className="help">Not in this scene</span>
          <Btn sm icon={mdiPlus} onClick={add}>
            Add
          </Btn>
        </div>
      </div>
    );
  }

  const b = level.brightness;
  const set = (patch: Partial<LampLevel>) => props.onChange({ ...level, ...patch });
  const turn = (on: boolean) => {
    if (!on) lastOn.current = b > 0 ? b : lastOn.current;
    set({ brightness: on ? (isSwitch ? 100 : Math.max(floor, Math.min(100, lastOn.current))) : 0 });
  };
  const mode: Mode = level.colour == null ? "follow" : level.colour.kelvin != null ? "tone" : "colour";
  const options: { value: Mode; label: string }[] = [{ value: "follow", label: "Follows the scene" }];
  if (!isSwitch && (can.tone || mode === "tone")) options.push({ value: "tone", label: "Own tone" });
  if (!isSwitch && (can.colour || mode === "colour")) options.push({ value: "colour", label: "Own colour" });
  const setMode = (m: Mode) => {
    if (m === "follow") set({ colour: null });
    else if (m === "tone") set({ colour: { kelvin: clampK(tone?.kelvin ?? lamp.level?.colour?.kelvin ?? 2700) } });
    else set({ colour: { hs: tone?.hs ?? lamp.level?.colour?.hs ?? [30, 70] } });
  };
  const known = lamp.reachable || can.dim || can.tone || can.colour;
  const keepsOwn = known && !isSwitch && ((mode === "follow" && tone != null && !(tone.kelvin != null ? can.tone : can.colour)) || (mode === "tone" && !can.tone) || (mode === "colour" && !can.colour));
  const kelvin = level.colour?.kelvin ?? 2700;

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      {head}
      <div className="flex min-w-64 flex-[2] flex-col gap-2">
        <div className="slider-row">
          <Switch sm checked={b > 0} onChange={turn} label={`${lamp.name} on`} />
          {dimmable(lamp) ? (
            <>
              <Slider
                sm
                min={floor}
                max={100}
                value={b > 0 ? b : floor}
                label={`${lamp.name} brightness`}
                onInput={setDragB}
                onChange={(n) => {
                  setDragB(null);
                  set({ brightness: n });
                }}
              />
              <span className="val w-10 shrink-0 text-right">{dragB != null ? `${dragB}%` : b > 0 ? `${b}%` : "off"}</span>
            </>
          ) : (
            <span className="val flex-1">{b > 0 ? "on" : "off"}</span>
          )}
          <IconBtn icon={mdiClose} size="sm" label="Take out of this scene" onClick={() => props.onChange(undefined)} />
        </div>
        {b > 0 && (options.length > 1 || keepsOwn) ? (
          <div className="flex flex-wrap items-center gap-2">
            {options.length > 1 ? <Segmented sm fit value={mode} options={options} onChange={setMode} /> : null}
            {mode === "tone" && can.tone ? (
              <div className="slider-row min-w-40 flex-1">
                <Slider
                  sm
                  min={kMin}
                  max={kMax}
                  step={50}
                  value={clampK(kelvin)}
                  track={toneTrack(kMin, kMax)}
                  label={`${lamp.name} tone`}
                  onInput={setDragK}
                  onChange={(k) => {
                    setDragK(null);
                    set({ colour: { kelvin: k } });
                  }}
                />
                <span className="val w-14 shrink-0 text-right">{dragK ?? kelvin} K</span>
              </div>
            ) : null}
            {mode === "colour" && can.colour && level.colour?.hs ? (
              <>
                <ColourInput hs={level.colour.hs} onChange={(hs) => set({ colour: { hs } })} label={`${lamp.name} colour`} />
                <span className="help">{COLOUR_HELP}</span>
              </>
            ) : null}
            {!known && mode === "tone" ? <span className="val">{kelvin} K</span> : null}
            {!known && mode === "colour" && level.colour?.hs ? <span className="swatch" style={{ background: hsToHex(level.colour.hs) }} title="Its own colour" /> : null}
            {keepsOwn ? <span className="help">keeps its own tone</span> : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}
