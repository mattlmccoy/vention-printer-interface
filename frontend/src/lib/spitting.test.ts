import { test } from "node:test";
import assert from "node:assert/strict";
import { readSpitting } from "./spitting.ts";

// Lab 2026-12-15: "I'm still not seeing the nozzle auto spit and prime parameters in print settings".
test("reads the prime + keep-wet fields from a saved plan", () => {
  assert.deepEqual(
    readSpitting({ spit_count: 800, prime_repeats: 3, spit_settle_s: 0.5, interlayer_spit_count: 1200, spit_interval_s: 2 }),
    { spit_count: 800, prime_repeats: 3, spit_settle_s: 0.5, interlayer_spit_count: 1200, spit_interval_s: 2 });
});

test("an older plan without them gets the shipped defaults (1500 spits, once, keep-wet every 2.5 s)", () => {
  assert.deepEqual(readSpitting({}),
    { spit_count: 1500, prime_repeats: 1, spit_settle_s: 0.2, interlayer_spit_count: 1500, spit_interval_s: 2.5 });
});
