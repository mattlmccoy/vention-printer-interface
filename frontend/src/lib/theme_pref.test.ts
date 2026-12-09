import { test } from "node:test";
import assert from "node:assert/strict";
import { resolveTheme, THEME_KEY } from "./theme_pref.ts";

test("defaults to light when nothing is stored", () => assert.equal(resolveTheme(null, null), "light"));
test("a stored v2 choice wins", () => assert.equal(resolveTheme(null, "dark"), "dark"));
test("?theme= beats storage", () => assert.equal(resolveTheme("light", "dark"), "light"));
test("junk values fall back to light", () => assert.equal(resolveTheme("blue", "x"), "light"));
test("the key is versioned so the old auto-written value is ignored", () => assert.equal(THEME_KEY, "vpi.theme.v2"));
