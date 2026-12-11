import { test } from "node:test";
import assert from "node:assert/strict";
import { mutedParts, mutedSummary, muteLine } from "./mute.ts";
import type { MeteorSafety } from "./api.ts";

const none: MeteorSafety = { estop_stops_head: false, muted: [], last_estop: null };

test("which parts of a head are muted", () => {
  const s: MeteorSafety = { ...none, muted: [{ pcc: 1, hdc: 1, whole_board: false, parts: [{ head: 1, part: "rows34" }] }] };
  assert.deepEqual(mutedParts(s, 1, 1, 1), { rows12: false, rows34: true });
  assert.deepEqual(mutedParts(s, 1, 1, 2), { rows12: false, rows34: false });
  const all: MeteorSafety = { ...none, muted: [{ pcc: 1, hdc: 1, whole_board: false, parts: [{ head: 1, part: "all" }] }] };
  assert.deepEqual(mutedParts(all, 1, 1, 1), { rows12: true, rows34: true });
  const board: MeteorSafety = { ...none, muted: [{ pcc: 1, hdc: 1, whole_board: true, parts: [] }] };
  assert.deepEqual(mutedParts(board, 1, 1, 2), { rows12: true, rows34: true });
  assert.deepEqual(mutedParts(null, 1, 1, 1), { rows12: false, rows34: false });
});

test("banner text names what prints blank", () => {
  assert.equal(mutedSummary(none), null);
  assert.equal(mutedSummary(null), null);
  assert.equal(
    mutedSummary({ ...none, muted: [{ pcc: 1, hdc: 1, whole_board: false, parts: [{ head: 1, part: "rows34" }] }] }),
    "Printing blank: head 1 rows 3–4 (HDC 1:1).",
  );
  assert.equal(
    mutedSummary({ ...none, muted: [{ pcc: 1, hdc: 1, whole_board: true, parts: [] }] }),
    "Printing blank: the whole of HDC 1:1 (set by E-STOP).",
  );
});

// Mute folds to one line per head (2026-12-11): the summary says what is muted.
test("muteLine names what is muted on a head", () => {
  assert.equal(muteLine({ rows12: false, rows34: false }), "nothing muted");
  assert.equal(muteLine({ rows12: true, rows34: false }), "rows 1–2 muted");
  assert.equal(muteLine({ rows12: false, rows34: true }), "rows 3–4 muted");
  assert.equal(muteLine({ rows12: true, rows34: true }), "whole head muted");
});
