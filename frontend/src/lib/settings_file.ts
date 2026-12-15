/** Print settings as a file: Save downloads the current plan as JSON; Load reads one (a saved file,
 *  or the print_settings.json inside any run's zip), lists what changes, and on confirm sends it to
 *  the operator, which bounds every value exactly as it does for an edit in the panel. */
import type { PrintSettings } from "./print_settings.ts";

export type ParseResult = { ok: true; plan: PrintSettings } | { ok: false; error: string };

export function parseSettingsFile(text: string): ParseResult {
  let data: unknown;
  try { data = JSON.parse(text); } catch { return { ok: false, error: "not a JSON file" }; }
  const d = data as Record<string, unknown> | null;
  if (!d || typeof d !== "object" || !d.printing || !d.thin_precoat || typeof d.printhead_end_mm !== "number")
    return { ok: false, error: "not a print settings file (no printing/thin_precoat phases)" };
  return { ok: true, plan: d as unknown as PrintSettings };
}

function flat(o: unknown, prefix = "", out: Record<string, string> = {}): Record<string, string> {
  if (o && typeof o === "object" && !Array.isArray(o)) {
    for (const [k, v] of Object.entries(o as Record<string, unknown>)) flat(v, prefix ? `${prefix}.${k}` : k, out);
  } else out[prefix] = JSON.stringify(o ?? null);
  return out;
}

/** "field: old → new" for every value that differs, sorted by field path. */
export function planChanges(current: PrintSettings, loaded: PrintSettings): string[] {
  const a = flat(current), b = flat(loaded);
  return Object.keys({ ...a, ...b }).sort()
    .filter((k) => a[k] !== b[k])
    .map((k) => `${k}: ${(a[k] ?? "—").replace(/^"|"$/g, "")} → ${(b[k] ?? "—").replace(/^"|"$/g, "")}`);
}
