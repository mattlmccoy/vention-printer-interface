import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { printChecklist, type ChecklistInput } from "./print_checklist.ts";
import { feedBudgetLine } from "./feed_budget.ts";

// Captured from the lab Mac's operator on 2026-12-09 (printer disconnected, no job).
const fx = JSON.parse(readFileSync(join(dirname(fileURLToPath(import.meta.url)), "fixtures", "print_sources_20261209.json"), "utf8"));
const real: ChecklistInput = {
  planValid: true, reasons: [], dirty: false, prime: fx.primed.status, powder: feedBudgetLine(fx.feed_budget),
  connected: false, controllable: false, job: false, meteor: fx.meteor,
};
const byId = (rows: ReturnType<typeof printChecklist>, id: string) => rows.find((r) => r.id === id)!;

test("rows in the order you'd fix them", () => {
  assert.deepEqual(printChecklist(real).map((r) => r.id), ["printer", "settings", "bed", "powder"]);
});
test("a job adds the firing row", () => {
  assert.deepEqual(printChecklist({ ...real, job: true }).map((r) => r.id), ["printer", "settings", "bed", "powder", "firing"]);
});
test("disconnected printer is a blocker", () => {
  assert.deepEqual(byId(printChecklist(real), "printer"), { id: "printer", label: "Printer", state: "bad", note: "Not connected. Connect the printer to start." });
});
test("read-only is a warning that says how to fix it", () => {
  assert.equal(byId(printChecklist({ ...real, connected: true }), "printer").state, "warn");
});
test("saved valid settings are ok", () => assert.equal(byId(printChecklist(real), "settings").state, "ok"));
test("unsaved settings offer save", () => {
  const r = byId(printChecklist({ ...real, dirty: true }), "settings");
  assert.equal(r.state, "warn"); assert.equal(r.action, "save");
});
test("invalid settings list the reasons", () => {
  assert.deepEqual(byId(printChecklist({ ...real, planValid: false, reasons: ["precoat too thick", "no layers"] }), "settings"),
    { id: "settings", label: "Settings", state: "bad", note: "precoat too thick · no layers" });
});
test("a bed primed before the plan was recorded is a warning with re-prime (real operator state)", () => {
  assert.deepEqual(byId(printChecklist(real), "bed"),
    { id: "bed", label: "Bed primed", state: "warn", note: "The bed was primed before the console recorded which plan it was for", action: "reprime" });
});
test("an unprimed bed blocks and offers prime", () => {
  const r = byId(printChecklist({ ...real, prime: { state: "none", reason: "the bed hasn't been primed" } }), "bed");
  assert.equal(r.state, "bad"); assert.equal(r.action, "prime");
});
test("no prime report is never ready", () => {
  assert.equal(byId(printChecklist({ ...real, prime: null }), "bed").state, "warn");
});
test("a ready bed is ok", () => {
  assert.equal(byId(printChecklist({ ...real, prime: { state: "ready", reason: "primed for this plan" } }), "bed").state, "ok");
});
test("unverifiable powder is a warning, never ok (real operator state)", () => {
  const r = byId(printChecklist(real), "powder");
  assert.equal(r.state, "warn"); assert.match(r.note, /2\.4 mm needed/);
});
test("firing not ready shows Meteor's reason", () => {
  assert.deepEqual(byId(printChecklist({ ...real, job: true }), "firing"),
    { id: "firing", label: "Printhead firing", state: "warn", note: "No job selected — select the sliced job Meteor will fire" });
});
test("firing status unavailable is a warning", () => {
  assert.equal(byId(printChecklist({ ...real, job: true, meteor: null }), "firing").state, "warn");
});
