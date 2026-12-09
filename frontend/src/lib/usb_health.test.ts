import { test } from "node:test";
import assert from "node:assert/strict";
import { usbHealthNote, type UsbHealth } from "./usb_health.ts";

const base: UsbHealth = { supported: true, state: "ok", message: null, present: 2, failed: [], last_seen: null };

test("a USB failure the operator found replaces the generic no-camera text", () => {
  const h: UsbHealth = { ...base, state: "usb_failed", present: 0, message: "Windows can't read 4 USB devices (error code 43)" };
  assert.equal(usbHealthNote(h), "Windows can't read 4 USB devices (error code 43)");
  assert.equal(usbHealthNote({ ...h, state: "missing", message: "Windows doesn't see any camera" }), "Windows doesn't see any camera");
  assert.equal(usbHealthNote({ ...h, state: "partial", message: "1 camera connected, but" }), "1 camera connected, but");
});

test("nothing to add when cameras are fine, the check is unsupported, failed, or not loaded", () => {
  assert.equal(usbHealthNote(base), null);
  assert.equal(usbHealthNote({ supported: false }), null);
  assert.equal(usbHealthNote({ ...base, state: "unknown", message: null }), null);
  assert.equal(usbHealthNote(null), null);
});
