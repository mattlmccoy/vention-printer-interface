/** Jet & clean window (lab 2026-12-15): jet a count or clean for a time at a frequency,
 *  wherever the head is stopped (no spittoon check, no confirm). Not while a print is printing. */

export interface JetPanelInput {
  printState: string | null;
  meteorReachable: boolean;
  positionKnown: boolean;
  cleaning: boolean;
}

export function jetPanelState(i: JetPanelInput): { why: string | null; jetOk: boolean; cleanOk: boolean; duringPrint: boolean } {
  const why = !i.meteorReachable ? "Meteor isn't reachable."
    : i.printState === "running" ? "A print is printing. Pause it (or use NOZZLE MAINTENANCE) first."
    : !i.positionKnown ? "Connect the controller: the head's position is logged with every jet."
    : null;
  const ok = why == null && !i.cleaning;
  return { why, jetOk: ok, cleanOk: ok, duringPrint: i.printState === "paused" };
}

const SNAP_PX = 40;
const MARGIN = 12;

/** Keep the panel on screen; within SNAP_PX of the right edge it snaps there. */
export function placePanel(at: { x: number; y: number }, size: { w: number; h: number }, view: { w: number; h: number }):
  { x: number; y: number; snapped: boolean } {
  const right = view.w - size.w - MARGIN;
  const y = Math.max(0, Math.min(at.y, view.h - size.h));
  if (at.x >= right - SNAP_PX) return { x: right, y, snapped: true };
  return { x: Math.max(0, at.x), y, snapped: false };
}

export type JetMode = "float" | "dock";
type Store = Pick<Storage, "getItem" | "setItem"> | null;
const MODE_KEY = "vpi.jetPanel.mode";

export function loadJetMode(store: Store): JetMode {
  return store?.getItem(MODE_KEY) === "dock" ? "dock" : "float";
}

export function saveJetMode(store: Store, mode: JetMode): void {
  try { store?.setItem(MODE_KEY, mode); } catch { /* private mode */ }
}

const MORE_KEY = "vpi.jetPanel.more";

/** The window's extras (maintenance, auto-spit) start collapsed; opening them is remembered. */
export function loadMoreOpen(store: Store): boolean {
  return store?.getItem(MORE_KEY) === "1";
}

export function saveMoreOpen(store: Store, open: boolean): void {
  try { store?.setItem(MORE_KEY, open ? "1" : "0"); } catch { /* private mode */ }
}
