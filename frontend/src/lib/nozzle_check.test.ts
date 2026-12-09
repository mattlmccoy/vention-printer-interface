import { test } from "node:test";
import assert from "node:assert/strict";
import { checkStatusText, mergeMissing } from "./nozzle_check.ts";

test("found nozzles are merged into Meteor's list, never replacing it", () => {
  assert.deepEqual(mergeMissing("1:50,2:7", "1:37,1:50"), { list: "1:37,1:50,2:7", added: 1 });
  assert.deepEqual(mergeMissing("", "1:200,1:37"), { list: "1:37,1:200", added: 2 });
  assert.deepEqual(mergeMissing("1:5", ""), { list: "1:5", added: 0 });
  assert.deepEqual(mergeMissing(" 1:5 , junk ", "1:6"), { list: "1:5,1:6", added: 1 });
});

test("status text", () => {
  assert.equal(checkStatusText({ status: "ok", missing: [], checked: 320 }), "all 320 nozzles printed a dash");
  assert.equal(checkStatusText({ status: "ok", missing: [37, 200], checked: 320 }), "2 of 320 nozzles left no dash: 37, 200");
  assert.equal(checkStatusText({ status: "too_coarse", message: "too coarse!" }), "too coarse!");
  assert.equal(checkStatusText({ status: "no_calibration", message: "no cal" }), "no cal");
});
