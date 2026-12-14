"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const WorkOrders = require("../web/work-orders.js");

function assignments(folder) {
  const directory = path.join(__dirname, "../config", folder);
  return fs.readdirSync(directory).filter(name => name.endsWith(".json")).map(name =>
    JSON.parse(fs.readFileSync(path.join(directory, name), "utf8")));
}

for (const puzzle of assignments("puzzles")) {
  test(`${puzzle.title} briefing uses its trusted briefing, criteria, constraints and cases`, () => {
    const order = WorkOrders.commissioning(puzzle);
    assert.ok(order.customer);
    assert.equal(order.briefing, puzzle.briefing);
    assert.deepEqual(order.requirements, puzzle.mandatory_objectives.map(item => item.description));
    assert.deepEqual(order.constraints, [...new Set(puzzle.engineering_constraints.map(item => item.description))]);
    assert.deepEqual(order.cases.map(item => item.title), puzzle.evaluation_cases.map(item => item.title));
  });
}

for (const assignment of assignments("puzzles_v2")) {
  test(`${assignment.title} briefing preserves trusted criteria without including expected answers`, () => {
    const order = WorkOrders.construction(assignment);
    assert.equal(order.customer, assignment.customer);
    assert.equal(order.briefing, assignment.briefing);
    for (const requirement of assignment.requirements) assert.ok(order.requirements.includes(requirement), requirement);
    for (const [index, entry] of order.cases.entries()) {
      assert.deepEqual(entry.details, assignment.input_cases[index].inputs.map(input =>
        `${input.id}: ${input.start} to ${input.end} inclusive`));
      assert.deepEqual(Object.keys(entry), ["title", "details"]);
    }
    if (assignment.assignment_id === "batch_ledger") {
      assert.ok(order.requirements.includes("Complete the calculations for range low and range high before publishing ledger_total."));
    }
    if (assignment.campaign_order >= 7) {
      assert.equal(order.role, undefined);
      assert.deepEqual(order.notes, [assignment.engineering_context]);
      assert.ok(assignment.objective_summary.length <= 160);
    }
  });
}
