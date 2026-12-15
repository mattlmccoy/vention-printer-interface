import { test } from "node:test";
import assert from "node:assert/strict";
import { adoptServerCameraSettings } from "./camera_settings_sync.ts";
import { loadCameraSettings } from "./overview_settings.ts";

function memStorage(): Storage {
  const m = new Map<string, string>();
  return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => void m.set(k, v), removeItem: (k) => void m.delete(k), clear: () => m.clear(), key: () => null, get length() { return m.size; } } as Storage;
}

test("the operator's camera settings win over this browser's", () => {
  const st = memStorage();
  const server = { science: { resolution: "5120x3840", frameRate: 5, manual: { exposureTime: 120 } } };
  assert.deepEqual(adoptServerCameraSettings(st, server), ["science"]);
  assert.equal(loadCameraSettings(st, "science").resolution, "5120x3840");
  assert.deepEqual(adoptServerCameraSettings(st, server), []); // already the same
});

test("malformed operator settings are ignored", () => {
  const st = memStorage();
  assert.deepEqual(adoptServerCameraSettings(st, { overview: { resolution: 3 } as never, nonsense: {} } as never), []);
});
