/** Nozzle maintenance (Matt 2026-12-15/16): what Print and Jet & clean show for it. During a print
 *  the operator finishes a jet pass in flight, then parks the printhead at the maintenance
 *  position; RESUME ends it. With no print running it parks right away; DONE ends it. A print
 *  stopped while parked leaves nothing to RESUME, so DONE ends that too. */

export interface MaintenanceState { pending: boolean; active: boolean; idle?: boolean; position_mm?: number; head_was_mm?: number | null; error?: string }

const NO_PRINT = new Set(["idle", "done", "aborted"]);

export function maintenanceView(p: { state: string; maintenance?: MaintenanceState }): { button: boolean; done: boolean; banner: string | null } {
  const m = p.maintenance;
  if (m?.active) {
    const where = m.position_mm != null ? ` at ${m.position_mm} mm` : "";
    const err = m.error ? ` (couldn't park: ${m.error})` : "";
    if (m.idle || p.state !== "paused") { // no paused print to RESUME (e.g. stopped while parked)
      const back = m.head_was_mm != null ? `returns the head to ${m.head_was_mm} mm` : "ends it";
      return { button: false, done: true, banner: `Nozzle maintenance: head parked${where}, heater off${err}. DONE ${back}.` };
    }
    return { button: false, done: false, banner: `Nozzle maintenance: head parked${where}${err}. RESUME primes at the spittoon, returns the head and carries on.` };
  }
  if (m?.pending) return { button: false, done: false, banner: "Nozzle maintenance: finishing this pass, then the head parks…" };
  return { button: p.state === "running" || NO_PRINT.has(p.state), done: false, banner: null };
}
