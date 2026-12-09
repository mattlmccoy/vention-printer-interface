import { test } from "node:test";
import assert from "node:assert/strict";
import { remoteStateLabel } from "./remote.ts";
import { needsRemoteLogin, remoteLoginUrl } from "./api.ts";

test("remote state label", () => {
  assert.equal(remoteStateLabel({ state: "stopped", url: null, started_at: null }), "off");
  assert.equal(remoteStateLabel({ state: "starting", url: null, started_at: 1 }), "starting…");
  assert.equal(remoteStateLabel({ state: "running", url: "u", started_at: 1000 }, 1030), "on · just started");
  assert.equal(remoteStateLabel({ state: "running", url: "u", started_at: 1000 }, 1000 + 25 * 60), "on · 25 min");
  assert.equal(remoteStateLabel({ state: "running", url: "u", started_at: 1000 }, 1000 + 5 * 3600), "on · 5 h");
  assert.equal(remoteStateLabel({ state: "error", url: null, started_at: null }), "problem (see below)");
});

test("an expired remote session sends you to the login page", () => {
  assert.equal(needsRemoteLogin(401, "remote access: log in first"), true);
  assert.equal(needsRemoteLogin(401, "wrong passcode"), false);
  assert.equal(needsRemoteLogin(403, "remote access: log in first"), false);
  assert.equal(remoteLoginUrl("/settings?x=1"), "/remote-login?next=%2Fsettings%3Fx%3D1");
  assert.equal(remoteLoginUrl(""), "/remote-login?next=%2F");
});
