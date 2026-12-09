import { test } from "node:test";
import assert from "node:assert/strict";
import { RULE_LABEL, stateText } from "./outputs.ts";

test("output state text says what VPI set, or why nothing is set", () => {
  const base = { output: 1, name: "pump", changed_at: null };
  assert.equal(stateText({ ...base, rule: "manual", state: null }), "not set yet");
  assert.equal(stateText({ ...base, rule: "printing", state: null }), "waiting for the rule");
  assert.equal(stateText({ ...base, rule: "printing", state: true }), "on");
  assert.equal(stateText({ ...base, rule: "manual", state: false }), "off");
});

test("rule labels", () => {
  assert.deepEqual(Object.keys(RULE_LABEL), ["manual", "printing", "cleaning"]);
});
