import { test } from "node:test";
import assert from "node:assert/strict";
import { handoffPath, jobFolder, withoutOpen } from "./handoff.ts";

test("handoffPath reads ?open and ignores an empty one", () => {
  assert.equal(handoffPath("?open=%2FHot%20Folder%2Fcone"), "/Hot Folder/cone");
  assert.equal(handoffPath("?open="), null);
  assert.equal(handoffPath("?theme=light"), null);
});

test("jobFolder keeps a folder and takes the parent of a file in it", () => {
  assert.equal(jobFolder("/Hot Folder/20261210_cone/"), "/Hot Folder/20261210_cone");
  assert.equal(jobFolder("/Hot Folder/20261210_cone/job_info.json"), "/Hot Folder/20261210_cone");
  assert.equal(jobFolder("C:\\Hot Folder\\cone\\layer_0001.TIF"), "C:\\Hot Folder\\cone");
  assert.equal(jobFolder("C:\\Hot Folder\\cone.v2"), "C:\\Hot Folder\\cone.v2");
});

test("withoutOpen drops only ?open", () => {
  assert.equal(withoutOpen("?open=x&theme=light"), "?theme=light");
  assert.equal(withoutOpen("?open=x"), "");
});
