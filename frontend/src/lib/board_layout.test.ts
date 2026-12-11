import { test } from "node:test";
import assert from "node:assert/strict";
import { clearHidden, clearLayout, loadHidden, loadLayout, moveItem, resolveLayout, saveHidden, saveLayout } from "./board_layout.ts";

const DEF = [["now", "swaths", "queue", "events"], ["encoder", "health"]];
const ALL = ["now", "swaths", "queue", "events", "encoder", "health"];

function mapStore() {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => { m.set(k, v); }, removeItem: (k: string) => { m.delete(k); } };
}

test("resolve keeps the saved order", () => {
  const saved = [["encoder", "now"], ["health", "swaths", "queue", "events"]];
  assert.deepEqual(resolveLayout(saved, DEF, ALL), saved);
});

test("resolve drops ids the code no longer has", () => {
  assert.deepEqual(resolveLayout([["gone", "now"], ["encoder"]], DEF, ALL),
    [["now", "swaths", "queue", "events"], ["encoder", "health"]]);
});

test("a box added after the layout was saved goes to its default column, at the end", () => {
  const saved = [["now", "swaths", "events"], ["encoder", "health"]];  // saved before "queue" existed
  assert.deepEqual(resolveLayout(saved, DEF, ALL), [["now", "swaths", "events", "queue"], ["encoder", "health"]]);
});

test("invalid saved layouts fall back to the defaults", () => {
  for (const bad of ["x", {}, [[1]], [["now"], "health"], null, undefined, [["now"]]]) {
    assert.deepEqual(resolveLayout(bad, DEF, ALL), DEF, JSON.stringify(bad));
  }
});

test("a box that renders nothing right now is skipped; the rest keep their saved order", () => {
  const saved = [["queue", "now"], ["health", "encoder"]];
  assert.deepEqual(resolveLayout(saved, DEF, ["now", "queue", "encoder", "health"]), [["queue", "now"], ["health", "encoder"]]);
});

test("moveItem moves across columns without mutating the input", () => {
  const l = [["a", "b"], ["c"]];
  assert.deepEqual(moveItem(l, "b", 1, 0), [["a"], ["b", "c"]]);
  assert.deepEqual(l, [["a", "b"], ["c"]]);
});

test("moveItem reorders within a column and clamps the index", () => {
  assert.deepEqual(moveItem([["a", "b", "c"]], "a", 0, 2), [["b", "c", "a"]]);
  assert.deepEqual(moveItem([["a", "b"], []], "a", 1, 99), [["b"], ["a"]]);
});

test("layout storage round-trips per page and clears", () => {
  const s = mapStore();
  saveLayout(s, "meteor-printing", [["a"], ["b"]]);
  assert.deepEqual(loadLayout(s, "meteor-printing"), [["a"], ["b"]]);
  assert.equal(loadLayout(s, "control"), null);
  clearLayout(s, "meteor-printing");
  assert.equal(loadLayout(s, "meteor-printing"), null);
  assert.equal(loadLayout(null, "x"), null);
});

test("hidden quick actions round-trip per page", () => {
  const s = mapStore();
  assert.deepEqual([...loadHidden(s, "print")], []);
  saveHidden(s, "print", new Set(["stop", "clean"]));
  assert.deepEqual([...loadHidden(s, "print")].sort(), ["clean", "stop"]);
  clearHidden(s, "print");
  assert.deepEqual([...loadHidden(s, "print")], []);
  s.setItem("vpi.quickHidden.v1.print", "{not json");
  assert.deepEqual([...loadHidden(s, "print")], []);
});
