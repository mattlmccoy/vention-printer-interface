/** Page header readouts. Unknown must look unknown: a dash, never a fake 0 (spec anti-goal). */
export type NextKind = "ok" | "warn" | "err" | "info";

export interface Readout {
  label: string;
  value: number | string | null | undefined;
  unit?: string;
  digits?: number;
}

export function fmtReadout(value: Readout["value"], digits?: number): string {
  if (value == null || value === "") return "—";
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return "—";
    return digits == null ? String(value) : value.toFixed(digits);
  }
  return value;
}

export const isUnknown = (value: Readout["value"]): boolean => fmtReadout(value) === "—";
