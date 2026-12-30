import { test } from "node:test";
import assert from "node:assert/strict";
import { SETTINGS_GROUPS } from "./settings_groups.ts";

// The 14 sections Settings had, plus "placement" (2026-12-10: the one-time placement-in-the-cylinder
// calibration moved here from the Print page), plus "limits" (2026-12-14: per-axis speed limits had no
// editor since the first UI), plus "lighting" (2026-12-29: even-lighting correction for photos).
// None may be lost or duplicated.
const OLD_KEYS = ["pistons", "assign", "camset", "board", "calib", "validate", "history", "pose", "manual", "unattended", "offload", "pacing", "remote", "update", "placement", "limits", "shared", "appearance", "lighting"];

test("every existing section survives exactly once", () => {
  const keys = SETTINGS_GROUPS.flatMap((g) => g.items.map((i) => i.key));
  assert.deepEqual([...keys].sort(), [...OLD_KEYS].sort());
});

test("calibration is in first-time order", () => {
  assert.deepEqual(SETTINGS_GROUPS[0].items.map((i) => i.key), ["board", "pose", "calib", "validate", "lighting", "history", "manual", "placement"]);
});

test("groups in the agreed order", () => {
  assert.deepEqual(SETTINGS_GROUPS.map((g) => g.title), ["Calibration", "Cameras", "Machine", "Data and access", "Display"]);
});
