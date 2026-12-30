/** Settings as grouped lists (macOS System Settings style). Same 14 sections as before, grouped
 *  by what you're doing; Calibration keeps its first-time order. Keys are unchanged so saved
 *  selections and deep links (e.g. the "cameras" view → assign) still land. */
export type SettingsKey =
  | "board" | "pose" | "calib" | "validate" | "lighting" | "history" | "manual" | "placement"
  | "assign" | "camset" | "unattended"
  | "pistons" | "pacing" | "limits"
  | "offload" | "remote" | "update" | "shared"
  | "appearance";

export type SettingsIcon =
  | "board" | "pose" | "target" | "ruler" | "history" | "pencil"
  | "camera" | "sliders" | "list" | "piston" | "timer" | "drive" | "globe" | "download";

export interface SettingsItem { key: SettingsKey; title: string; sub: string; icon: SettingsIcon }
export interface SettingsGroup { id: "calibration" | "cameras" | "machine" | "data" | "display"; title: string; items: SettingsItem[] }

export const SETTINGS_GROUPS: readonly SettingsGroup[] = [
  { id: "calibration", title: "Calibration", items: [
    { key: "board", title: "Calibration board", sub: "ChArUco / checkerboard", icon: "board" },
    { key: "pose", title: "Capture pose", sub: "Where the recoater stops for photos", icon: "pose" },
    { key: "calib", title: "Calibrate", sub: "Lens and bed plane", icon: "target" },
    { key: "validate", title: "Validate", sub: "Dimensional check, ±0.1 mm", icon: "ruler" },
    { key: "lighting", title: "Even lighting", sub: "Removes uneven light from science photos", icon: "sliders" },
    { key: "history", title: "Calibration history", sub: "Every saved calibration", icon: "history" },
    { key: "manual", title: "Manual calibration", sub: "Advanced: image ↔ world points", icon: "pencil" },
    { key: "placement", title: "Placement in the cylinder", sub: "One-time: where the image lands", icon: "target" },
  ] },
  { id: "cameras", title: "Cameras", items: [
    { key: "assign", title: "Assign cameras", sub: "Identify overview and science", icon: "camera" },
    { key: "camset", title: "Camera settings", sub: "Resolution, fps, exposure", icon: "sliders" },
    { key: "unattended", title: "Camera inventory", sub: "Ignore list, science UID", icon: "list" },
  ] },
  { id: "machine", title: "Machine", items: [
    { key: "pistons", title: "Pistons", sub: "Per-cylinder travel", icon: "piston" },
    { key: "pacing", title: "Print pacing", sub: "Wait between moves", icon: "timer" },
    { key: "limits", title: "Speed limits", sub: "Max speed and acceleration per axis", icon: "sliders" },
  ] },
  { id: "data", title: "Data and access", items: [
    { key: "offload", title: "Data offload", sub: "Copy runs to a drive", icon: "drive" },
    { key: "remote", title: "Remote access", sub: "Use the console from anywhere", icon: "globe" },
    { key: "update", title: "Update & install", sub: "Operator version and commands", icon: "download" },
    { key: "shared", title: "Shared settings", sub: "Same settings on every computer", icon: "globe" },
  ] },
  { id: "display", title: "Display", items: [
    { key: "appearance", title: "Appearance", sub: "Theme (dark / light) and look (Classic / IDS)", icon: "sliders" },
  ] },
];

export const SETTINGS_ITEMS: readonly SettingsItem[] = SETTINGS_GROUPS.flatMap((g) => g.items);
export const groupOf = (key: SettingsKey): SettingsGroup => SETTINGS_GROUPS.find((g) => g.items.some((i) => i.key === key))!;
