import { test } from "node:test";
import assert from "node:assert/strict";
import { fmtReadout } from "./page_header.ts";

test("unknown is a dash", () => { for (const v of [null, undefined, NaN, ""]) assert.equal(fmtReadout(v), "—"); });
test("zero is a real zero", () => assert.equal(fmtReadout(0), "0"));
test("digits round", () => assert.equal(fmtReadout(19.2345, 1), "19.2"));
test("strings pass through", () => assert.equal(fmtReadout("PASSTEST_FILL"), "PASSTEST_FILL"));
