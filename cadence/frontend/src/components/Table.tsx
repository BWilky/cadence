import { mdiDotsVertical } from "@mdi/js";
import { DropMenu, IconBtn } from "./ui";
import type { DropItem } from "./ui";

/* ----------------------------------------------------------------------------
   A table that reads like the app's lists: one row per thing, a header that
   stays in view while the page body scrolls, and a ⋮ menu at the end of each
   row. Styles are `.tbl` in styles.css.
   -------------------------------------------------------------------------- */

export interface Column<T> {
  key: string;
  head: React.ReactNode;
  cell: (row: T, index: number) => React.ReactNode;
  narrowHide?: boolean; // hidden under 700 px
  className?: string; // for a fixed-width or right-aligned column
  link?: boolean; // with the table's `rowHref`, this column's cell is wrapped in a link to the row's page
}

export function Table<T>(props: {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  onRowClick?: (row: T) => void;
  rowHref?: (row: T) => string; // `href("scenes/<id>")`: the address of the row's page; the `link` columns point at it
  menu?: (row: T, index: number) => DropItem[]; // adds a last column with a RowMenu
  menuLabel?: (row: T) => string; // aria-label of the ⋮ button
  dim?: (row: T) => boolean;
  empty: string; // shown in place of rows when there are none
}) {
  const cls = (c: Column<T>) => [c.className, c.narrowHide ? "narrow-hide" : null].filter(Boolean).join(" ") || undefined;
  const open = props.onRowClick;
  const href = props.rowHref;
  return (
    <table className="tbl">
      <thead>
        <tr>
          {props.columns.map((c) => (
            <th key={c.key} className={cls(c)}>
              {c.head}
            </th>
          ))}
          {props.menu ? <th className="tbl-act" /> : null}
        </tr>
      </thead>
      <tbody>
        {props.rows.map((row, i) => (
          <tr
            key={props.rowKey(row)}
            className={[open ? "opens" : null, props.dim?.(row) ? "dim" : null].filter(Boolean).join(" ") || undefined}
            tabIndex={open && !href ? 0 : undefined} // with a link, the link is the keyboard way in
            onClick={open ? () => open(row) : undefined}
            onKeyDown={
              open && !href
                ? (e) => {
                    // only Enter on the row itself opens it: a key pressed in its menu is the menu's
                    if (e.key !== "Enter" || e.target !== e.currentTarget) return;
                    e.preventDefault();
                    open(row);
                  }
                : undefined
            }
          >
            {props.columns.map((c) => (
              <td key={c.key} className={cls(c)}>
                {href && c.link ? (
                  // the click stops here so the browser follows the link once (and a Cmd-click does not also move this tab)
                  <a className="tbl-link" href={href(row)} onClick={(e) => e.stopPropagation()}>
                    {c.cell(row, i)}
                  </a>
                ) : (
                  c.cell(row, i)
                )}
              </td>
            ))}
            {props.menu ? (
              <td className="tbl-act" onClick={(e) => e.stopPropagation()}>
                <RowMenu items={props.menu(row, i)} label={props.menuLabel?.(row) ?? "More"} />
              </td>
            ) : null}
          </tr>
        ))}
        {props.rows.length === 0 ? (
          <tr className="tbl-none">
            <td className="empty" colSpan={props.columns.length + (props.menu ? 1 : 0)}>
              {props.empty}
            </td>
          </tr>
        ) : null}
      </tbody>
    </table>
  );
}

/** The ⋮ at the end of a row, opening that row's menu. */
export function RowMenu(props: { items: DropItem[]; label: string }) {
  return <DropMenu items={props.items}>{({ toggle }) => <IconBtn icon={mdiDotsVertical} size="sm" label={props.label} onClick={toggle} />}</DropMenu>;
}
