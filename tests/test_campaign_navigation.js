"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const app = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const commissioning = ["assignment_01_first_shift", "assignment_02_critical_section", "assignment_03_special_delivery"];

async function openCampaign(completed, requested = "") {
  const campaign = commissioning.map((puzzle_id, index) => ({
    puzzle_id, engine_version: 1, available: index <= completed, completed: index < completed,
  }));
  campaign.push({ puzzle_id: "batch_ledger", engine_version: 2, available: completed === 3, completed: false });
  campaign.push({ puzzle_id: "signal_marshalling", section: "field_contracts",
    engine_version: 2, available: false, completed: false });
  const calls = [];
  const context = vm.createContext({
    campaign, calls, URLSearchParams,
    location: { search: requested && `?assignment=${requested}`, replace: url => calls.push(url) },
    document: { addEventListener() {}, querySelectorAll: () => [], getElementById: () => ({
      addEventListener() {}, closest: () => null,
    }) },
    Training: { mount() {} },
    WorkOrders: { mount() {} },
    CampaignRegister: { mount() {} },
    Playback: { mount() {}, bindEvaluation() {} },
    setInterval() {},
  });
  vm.runInContext(app, context);
  await vm.runInContext(`
    refreshCampaign = async () => { state.campaign = campaign; };
    selectAssignment = async id => calls.push(id);
    request = async () => ({ job: null });
    updateTarget = refreshRecordings = async () => {};
    showToast = message => { throw new Error(message); };
    initialize();
  `, context);
  return calls;
}

test("Campaign stays on commissioning after all three orders pass", async () => {
  assert.deepEqual(await openCampaign(3), [commissioning[2]]);
});

test("Campaign resumes the next unfinished commissioning order", async () => {
  assert.deepEqual(await openCampaign(0), [commissioning[0]]);
  assert.deepEqual(await openCampaign(1), [commissioning[1]]);
});

test("Explicit orders still open in their own workstation", async () => {
  assert.deepEqual(await openCampaign(3, commissioning[0]), [commissioning[0]]);
  assert.deepEqual(await openCampaign(3, "batch_ledger"), ["/construction?assignment=batch_ledger"]);
  assert.deepEqual(await openCampaign(3, "signal_marshalling"), ["/construction?assignment=signal_marshalling"]);
});

test("Choosing the interrupted work order during a recording restores the live draft", () => {
  const calls = [];
  const context = vm.createContext({ calls, commissioning, document: { addEventListener() {} } });
  vm.runInContext(app, context);
  vm.runInContext(`
    state.campaign = commissioning.map(puzzle_id => ({ puzzle_id, engine_version: 1 }));
    state.puzzle = state.campaign[1];
    state.recording = true;
    state.recordingOrigin = { puzzle: state.campaign[0] };
    selectAssignment = id => calls.push(id);
    returnToDesign = () => calls.push("restored");
    chooseCampaignOrder(commissioning[0]);
    chooseCampaignOrder(commissioning[1]);
  `, context);
  assert.deepEqual(calls, ["restored", commissioning[1]]);
});
