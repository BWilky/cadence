import { STORYLINE, navigate, runningStorylines, useStorylines } from "../api";

/** Which storyline the app shows, by name, and the way to another: `page`'s top there. Nothing on a site with one. The
 * choice is made by the address, so until that has changed (unsaved edits may stop it) this one stays picked. */
export function StorylineSwitch({ page }: { page: string }) {
  const list = runningStorylines(useStorylines());
  if (list.length < 2) return null;
  const color = list.find((s) => s.id === STORYLINE)?.color;
  return (
    <div className="storyline">
      {color ? <span className="swatch" style={{ background: color }} /> : null}
      <select className="select sm" aria-label="Storyline" value={STORYLINE} onChange={(e) => navigate(page, e.target.value)}>
        {list.map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
      </select>
    </div>
  );
}
