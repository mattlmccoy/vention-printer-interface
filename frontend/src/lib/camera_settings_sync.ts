/** Camera settings live on the operator (GET/PUT /api/camera-settings) so every computer's browser
 *  uses the same ones, and the operator's shared folder carries them between computers. This
 *  browser's localStorage stays as the offline cache; the operator's copy wins. */
import { loadCameraSettings, saveCameraSettings, type OverviewSettings, type SettingsRole } from "./overview_settings.ts";

const ROLES: SettingsRole[] = ["overview", "science"];

function valid(v: unknown): v is OverviewSettings {
  if (!v || typeof v !== "object") return false;
  const o = v as Record<string, unknown>;
  return typeof o.resolution === "string" && typeof o.frameRate === "number" && !!o.manual && typeof o.manual === "object";
}

/** Write the operator's settings into this browser (operator wins). Returns the roles that changed. */
export function adoptServerCameraSettings(storage: Storage | null, server: Record<string, unknown> | null | undefined): SettingsRole[] {
  if (!server) return [];
  const changed: SettingsRole[] = [];
  for (const role of ROLES) {
    const v = server[role];
    if (!valid(v)) continue;
    const mine = loadCameraSettings(storage, role);
    if (JSON.stringify(mine) === JSON.stringify(v)) continue;
    saveCameraSettings(storage, role, v, false);
    changed.push(role);
  }
  return changed;
}
