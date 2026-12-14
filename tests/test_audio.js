"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { preferences, resultCue } = require("../web/audio.js");

test("audio starts at the owner-approved independent gains and sanitizes stored settings", () => {
  assert.deepEqual(preferences(), { master: .8, interface: .65, execution: .25, music: .15, muted: false });
  assert.deepEqual(preferences({ master: 1.5, interface: .1, execution: -.5, music: "bad", muted: true }),
    { master: 1, interface: .1, execution: 0, music: .15, muted: true });
});

test("audio distinguishes complete certification, provisional pass and engineering failure", () => {
  assert.equal(resultCue({ overall_result: "PASS" }, true), "evaluation_success");
  assert.equal(resultCue({ overall_result: "PASS" }, true, true), "certification");
  assert.equal(resultCue({ overall_result: "PASS" }, true, true, true), "engineering_qualification");
  assert.equal(resultCue({ overall_result: "FAIL" }, true), "evaluation_failure");
});

test("cancelled, incomplete, and historical runs cannot play an engineering verdict sting", () => {
  assert.equal(resultCue({ cancelled: true, overall_result: "PASS" }, true, true), null);
  assert.equal(resultCue({ recording: true, overall_result: "PASS" }, true, true), null);
  assert.equal(resultCue({ overall_result: "PASS" }, false, true), "infrastructure_warning");
  assert.equal(resultCue({ overall_result: "INCONCLUSIVE" }, false), "infrastructure_warning");
});
