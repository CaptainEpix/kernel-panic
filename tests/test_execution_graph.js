"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { build } = require("../web/execution-graph");

function event(name, worker, t, fields = {}) {
  return { event: name, worker_id: worker, t_ns: t, detail: "", ...fields };
}

test("keeps recorded order through equal timestamps and compresses large gaps", () => {
  const source = [0, 0, 20, 40, 60, 60000000].map(t => event("WORKER_READY", "worker", t));
  const { x } = build(source);
  assert.equal(x[0], 1);
  assert.equal(x.at(-1), 99);
  assert.ok(x.every((position, index) => index === 0 || position > x[index - 1]));
  assert.ok((x.at(-1) - x.at(-2)) < 60);
  assert.equal(source.at(-1).t_ns, 60000000);
});

test("connects matched work markers in their own lanes", () => {
  const source = [
    event("CPU_START", "one", 0, { detail: "bounded" }),
    event("CPU_COMPLETE", "two", 1, { detail: "bounded" }),
    event("CPU_COMPLETE", "one", 2, { detail: "bounded" }),
    event("WORKER_COMPLETE", "one", 3),
    event("CPU_START", "three", 4, { detail: "bounded" }),
  ];
  const model = build(source);
  assert.deepEqual(model.spans, [{ start: 0, end: 2, kind: "operation", lane: "one", label: "Observed work" }]);
  assert.deepEqual(model.finish, [3]);
});

test("uses operation pairs for construction and leaves standalone events discrete", () => {
  const fields = { operation_index: 0, detail: "load_input" };
  const source = [
    event("DEPENDENCY_WAIT", "setup", 0, { operation_index: -1 }),
    event("OP_START", "setup", 1, fields),
    event("OP_COMPLETE", "setup", 2, fields),
    event("FUNCTIONAL_OUTPUT", "publisher", 3, { operation_index: 1, value: 17 }),
  ];
  assert.deepEqual(build(source).spans, [
    { start: 1, end: 2, kind: "operation", lane: "setup", label: "load input" },
  ]);
});

test("requires unambiguous ownership and retains paired attempt-to-acquire brackets", () => {
  const lock = { detail: "shared_resource" };
  const source = [
    event("MUTEX_ACQUIRED", "holder", 0, lock),
    event("MUTEX_ATTEMPT", "next", 1, lock),
    event("MUTEX_ACQUIRED", "next", 2, lock),
    event("MUTEX_RELEASED", "holder", 3, lock),
    event("MUTEX_RELEASED", "next", 4, lock),
    event("MUTEX_ATTEMPT", "last", 5, lock),
  ];
  const model = build(source);
  assert.deepEqual(model.spans.map(({ start, end, kind }) => [start, end, kind]), [[1, 2, "wait"], [2, 4, "ownership"]]);
  assert.ok(model.lanes.includes("mutex:shared_resource"));
});

test("links only unique IPC observations and preserves observed reveal order", () => {
  const source = [
    event("IPC_SEND_ATTEMPT", "client", 0),
    event("MESSAGE_RECEIVED", "server", 1),
    event("IPC_COMPLETE", "client", 2),
    event("MESSAGE_REPLY", "server", 3),
  ];
  assert.deepEqual(build(source).links, [
    { from: "client", to: "server", reveal: 1, label: "Request" },
    { from: "server", to: "client", reveal: 3, label: "Reply" },
  ]);
  const v2 = source.map(record => ({ ...record, operation_index: 0, endpoint_id: "channel", value: 17 }));
  v2.push(event("IPC_SEND_ATTEMPT", "other", 4, { operation_index: 0, endpoint_id: "channel", value: 17 }));
  assert.deepEqual(build(v2).links, []);
});

test("identifies effective priority only at a recorded sample", () => {
  const source = [
    event("WORKER_CREATE", "worker", 0, { actual_priority: 10, requested_priority: 20 }),
    event("WORKER_READY", "worker", 1, { actual_priority: 20, requested_priority: 20 }),
    event("SCHED_OBSERVED", "worker", 2, { actual_priority: 45, requested_priority: 20 }),
    event("CPU_START", "worker", 3, { actual_priority: 45, requested_priority: 20 }),
    event("CPU_COMPLETE", "worker", 4, { actual_priority: 20, requested_priority: 20 }),
  ];
  assert.deepEqual([...build(source).priorityChanges], [2, 4]);
});
