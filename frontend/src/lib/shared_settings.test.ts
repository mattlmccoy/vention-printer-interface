import { test } from "node:test";
import assert from "node:assert/strict";
import { sharedRows, sharedSummary } from "./shared_settings.ts";

// Shape captured from GET /api/shared-settings on the simulator operator.
const ON = {
  enabled: true, folder: "/Dropbox/binderjet/code/rfam-web/VPI shared settings", machine: "lab-pc",
  items: {
    print_settings: { state: "in sync", machine: "mac", at: 1797300000 },
    limits: { state: "waiting for the print to end", machine: "mac", at: 1797300100 },
    camera_settings: { state: "not set yet", machine: null, at: null },
  },
};

test("rows name each item in plain words with who changed it last", () => {
  const rows = sharedRows(ON);
  assert.deepEqual(rows.map((r) => r.label), ["Print settings", "Speed limits", "Camera settings"]);
  assert.match(rows[0].detail, /in sync · last changed on mac/);
  assert.equal(rows[1].tone, "warn");
  assert.equal(rows[2].detail, "not set yet");
});

test("the summary says when sharing is off, and never reads off as fine", () => {
  assert.equal(sharedSummary({ enabled: false, folder: null, machine: "x", items: {} }).tone, "warn");
  assert.match(sharedSummary(ON).text, /1 waiting for the print to end/);
  assert.equal(sharedSummary(null).tone, "warn");
});
