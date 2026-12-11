import { test } from "node:test";
import assert from "node:assert/strict";
import { METEOR_TABS, meteorTab } from "./meteor_tabs.ts";

test("four Meteor tabs, organised around what the operator does", () => {
  assert.deepEqual(METEOR_TABS.map(([k]) => k), ["printing", "nozzles", "heads", "setup"]);
  assert.deepEqual(METEOR_TABS.map(([, l]) => l), ["Printing", "Nozzles", "Heads", "Setup"]);
});

test("old tab keys open where their content went", () => {
  assert.equal(meteorTab("live"), "printing");
  assert.equal(meteorTab("operate"), "nozzles");
  assert.equal(meteorTab("health"), "heads");
  assert.equal(meteorTab("nozzles"), "nozzles");
  assert.equal(meteorTab("setup"), "setup");
});

test("current keys pass through; unknown or missing keys open Printing", () => {
  for (const [k] of METEOR_TABS) assert.equal(meteorTab(k), k);
  assert.equal(meteorTab(null), "printing");
  assert.equal(meteorTab(undefined), "printing");
  assert.equal(meteorTab("bogus"), "printing");
  assert.equal(meteorTab("constructor"), "printing");  // not an inherited object key
});
