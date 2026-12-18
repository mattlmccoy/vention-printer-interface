import { test } from "node:test";
import assert from "node:assert/strict";
import { loadSkin, nextSkin, SKIN_LABEL } from "./skin.ts";

const store = (v: string | null) => ({ getItem: () => v });

test("look: classic by default; ?skin= wins over the saved choice", () => {
  assert.equal(loadSkin(store(null), ""), "classic");
  assert.equal(loadSkin(store("ids"), ""), "ids");
  assert.equal(loadSkin(store("ids"), "?skin=classic"), "classic");
  assert.equal(loadSkin(store(null), "?skin=ids"), "ids");
  assert.equal(loadSkin(store("bogus"), "?skin=nope"), "classic");
});

test("look: the button flips between the two and names the one you'd switch to", () => {
  assert.equal(nextSkin("classic"), "ids");
  assert.equal(nextSkin("ids"), "classic");
  assert.equal(SKIN_LABEL.ids, "IDS");
});
