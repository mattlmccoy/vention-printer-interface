/** Arrange boxes (2026-12-11): which box sits in which column on a page, remembered per page on
 *  this computer. Pages hand over their defaults and the ids they render right now; a saved layout
 *  is reconciled against those so stale, missing or corrupt saves never lose or crash a box. */

export type Layout = string[][];
export type Store = Pick<Storage, "getItem" | "setItem" | "removeItem"> | null;

const LAYOUT_KEY = (page: string) => `vpi.layout.v1.${page}`;
const HIDDEN_KEY = (page: string) => `vpi.quickHidden.v1.${page}`;

const isLayout = (x: unknown, cols: number): x is Layout =>
  Array.isArray(x) && x.length === cols && x.every((c) => Array.isArray(c) && c.every((id) => typeof id === "string"));

/** Saved order for the ids present now; a present id the save doesn't know goes to the end of its
 *  default column (column 0 if the defaults don't place it). Invalid saves → the defaults. */
export function resolveLayout(saved: unknown, defaults: Layout, present: readonly string[]): Layout {
  const here = new Set(present);
  const base = isLayout(saved, defaults.length) ? saved : defaults;
  const seen = new Set<string>();
  const out = base.map((col) => col.filter((id) => here.has(id) && !seen.has(id) && (seen.add(id), true)));
  for (const id of present) {
    if (seen.has(id)) continue;
    const c = defaults.findIndex((col) => col.includes(id));
    out[c < 0 ? 0 : c].push(id);
    seen.add(id);
  }
  return out;
}

export function moveItem(layout: Layout, id: string, toCol: number, toIndex: number): Layout {
  const out = layout.map((col) => col.filter((x) => x !== id));
  const col = out[toCol];
  if (!col) return layout.map((c) => [...c]);
  col.splice(Math.max(0, Math.min(toIndex, col.length)), 0, id);
  return out;
}

function read(store: Store, key: string): unknown {
  try {
    const raw = store?.getItem(key);
    return raw ? JSON.parse(raw) as unknown : null;
  } catch {
    return null;
  }
}
function write(store: Store, key: string, v: unknown): void {
  try { store?.setItem(key, JSON.stringify(v)); } catch { /* private mode / quota */ }
}
function remove(store: Store, key: string): void {
  try { store?.removeItem(key); } catch { /* private mode */ }
}

export const loadLayout = (store: Store, page: string): unknown => read(store, LAYOUT_KEY(page));
export const saveLayout = (store: Store, page: string, l: Layout): void => write(store, LAYOUT_KEY(page), l);
export const clearLayout = (store: Store, page: string): void => remove(store, LAYOUT_KEY(page));

export function loadHidden(store: Store, page: string): Set<string> {
  const v = read(store, HIDDEN_KEY(page));
  return new Set(Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);
}
export const saveHidden = (store: Store, page: string, s: ReadonlySet<string>): void => write(store, HIDDEN_KEY(page), [...s]);
export const clearHidden = (store: Store, page: string): void => remove(store, HIDDEN_KEY(page));
