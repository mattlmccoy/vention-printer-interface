/** Nozzle maintenance during a print (Matt 2026-12-15): what Print shows for it. The operator
 *  finishes a jet pass in flight, then parks the printhead at the maintenance position. */

export interface MaintenanceState { pending: boolean; active: boolean; position_mm?: number; head_was_mm?: number | null; error?: string }

export function maintenanceView(p: { state: string; maintenance?: MaintenanceState }): { button: boolean; banner: string | null } {
  const m = p.maintenance;
  if (m?.active) {
    const where = m.position_mm != null ? ` at ${m.position_mm} mm` : "";
    const err = m.error ? ` (couldn't park: ${m.error})` : "";
    return { button: false, banner: `Nozzle maintenance: head parked${where}${err}. RESUME primes at the spittoon, returns the head and carries on.` };
  }
  if (m?.pending) return { button: false, banner: "Nozzle maintenance: finishing this pass, then the head parks…" };
  return { button: p.state === "running", banner: null };
}
