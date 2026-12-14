"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const nav = require("../web/campaign-navigation.js");
const map = require("../web/campaign.js");
const app = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const commissioning = ["assignment_01_first_shift", "assignment_02_critical_section", "assignment_03_special_delivery"];

function campaign(completed) {
  return [...commissioning.map((puzzle_id, index) => ({
    puzzle_id, engine_version: 1, available: index <= completed, completed: index < completed,
  })), { puzzle_id: "batch_ledger", engine_version: 2, available: completed === 3, completed: false },
  { puzzle_id: "harbor_exchange", engine_version: 2, available: false, completed: false }];
}

const fresh = { started: false, restarting: false };

test("a new profile enters the workshop welcome, an established profile opens the campaign", () => {
  assert.equal(nav.launch(campaign(0), null, fresh), null);
  assert.equal(nav.launch(campaign(0), null, { ...fresh, started: true }), "/campaign");
  assert.equal(nav.launch(campaign(3), null, fresh), "/campaign");
  assert.equal(nav.launch(campaign(3), null, { ...fresh, restarting: true }), null);
  const draft = campaign(0);
  draft[0].has_saved_solution = true;
  assert.equal(nav.launch(draft, null, fresh), "/campaign");
});

test("deep links open unlocked orders and redirect locked orders for inspection", () => {
  assert.equal(nav.launch(campaign(3), commissioning[0], fresh), null);
  assert.equal(nav.launch(campaign(3), "batch_ledger", fresh), "/construction?assignment=batch_ledger");
  assert.equal(nav.launch(campaign(0), commissioning[1], fresh), `/campaign?order=${commissioning[1]}`);
  assert.equal(nav.launch(campaign(3), "harbor_exchange", fresh), "/campaign?order=harbor_exchange");
});

test("resume uses saved navigation and falls back to a currently available assignment", () => {
  assert.equal(nav.resume(campaign(3)).puzzle_id, "batch_ledger");
  const values = new Map();
  global.localStorage = { setItem: (key, value) => values.set(key, value), getItem: key => values.get(key) };
  try {
    nav.remember(commissioning[1]);
    assert.equal(nav.resume(campaign(3)).puzzle_id, commissioning[1]);
    nav.remember("harbor_exchange");
    assert.equal(nav.resume(campaign(3)).puzzle_id, "batch_ledger");
  } finally { delete global.localStorage; }
});

test("campaign status represents historical, current and active work separately", () => {
  assert.equal(map.status({ available: false, completed: true }), "locked");
  assert.equal(map.status({ available: true, completed: true, requires_revalidation: true }), "revised");
  assert.equal(map.status({ available: true, completed: true }), "certified");
  assert.equal(map.status({ available: true, puzzle_id: "ledger" }, "ledger"), "working");
  assert.equal(map.status({ available: true, has_saved_solution: true }), "working");
  assert.equal(map.status({ available: true }, "another"), "available");
});

test("the map reduces transitive prerequisites into readable converging branches", () => {
  const orders = new Map([
    ["commissioning", { prerequisites: [] }],
    ["signal", { prerequisites: ["commissioning"] }],
    ["upper", { prerequisites: ["commissioning", "signal"] }],
    ["lower", { prerequisites: ["commissioning", "signal"] }],
    ["final", { prerequisites: ["commissioning", "signal", "upper", "lower"] }],
  ]);
  assert.deepEqual(map.immediateParents(orders.get("final"), orders), ["upper", "lower"]);
  assert.deepEqual(map.immediateParents(orders.get("upper"), orders), ["signal"]);
  assert.deepEqual(map.immediateParents(orders.get("signal"), orders), ["commissioning"]);
});

test("returning to the recorded order restores its live draft and rejects locked selections", () => {
  const calls = [];
  const context = vm.createContext({ calls, commissioning, CampaignNavigation: nav, document: { addEventListener() {} } });
  vm.runInContext(app, context);
  vm.runInContext(`
    state.campaign = commissioning.map((puzzle_id, index) => ({ puzzle_id, engine_version: 1, available: index < 2 }));
    state.puzzle = state.campaign[1];
    state.recording = true;
    state.recordingOrigin = { puzzle: state.campaign[0] };
    leaveWorkspace = url => calls.push(url);
    returnToDesign = () => calls.push("restored");
    chooseCampaignOrder(commissioning[0]);
    chooseCampaignOrder(commissioning[1]);
    chooseCampaignOrder(commissioning[2]);
  `, context);
  assert.deepEqual(calls, ["restored", `/?assignment=${commissioning[1]}`]);
});
