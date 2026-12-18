/** The console's look (Matt 2026-12-17): "classic" (the Binder Jet console) or "ids" (styled like the
 *  RFAM Ink Delivery System GUI). Same layout and features; only colours, type and chrome change.
 *  Stamped on <html data-skin>, remembered per browser; ?skin= overrides for one visit. */
export type Skin = "classic" | "ids";
export const SKIN_KEY = "vpi.skin";
export const SKIN_LABEL: Record<Skin, string> = { classic: "Classic", ids: "IDS" };

export function loadSkin(storage: { getItem(k: string): string | null } | null, search: string): Skin {
  const q = new URLSearchParams(search).get("skin");
  if (q === "ids" || q === "classic") return q;
  return storage?.getItem(SKIN_KEY) === "ids" ? "ids" : "classic";
}

export const nextSkin = (s: Skin): Skin => (s === "ids" ? "classic" : "ids");
