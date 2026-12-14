"use strict";

const $ = id => document.getElementById(id);
const clone = value => JSON.parse(JSON.stringify(value));
const state = {
  assignment: null, solution: null, layout: null, saved: false, completed: false, requiresRevalidation: false,
  assignmentId: "batch_ledger", available: false, campaign: [],
  personalRecords: {},
  selected: null, validation: null, designHash: null, edits: 0, dirty: false,
  history: [], redo: [], latestResult: null, latestResultHash: null,
  resultStale: false, evaluationError: false, activeJob: null, events: [], selectedEvent: -1,
  selectedCase: null, playback: null, validationTimer: null, toastTimer: null,
  pendingRunIds: [], pollingJobId: null, safetyRequestPending: false, jobStarting: false, eventMarkers: [],
  practice: null,
  leaving: false, campaignFinished: false,
  eventRunLabel: "NATIVE QNX RESULT",
};

const isActiveJob = job => !!job && ["queued", "running", "cancelling"].includes(job.state);

const OPERATION_INFO = {
  load_input: "Load one locked integer field from the selected customer input into a typed local value.",
  sum_range: "Iteratively add every integer in the locked inclusive range. Cost grows with range length.",
  arithmetic_series_sum: "Compute the same inclusive range total using the arithmetic-series formula.",
  add_values: "Add two previously defined local integer values with signed 64-bit overflow checks.",
  bounded_work: "Perform bounded CPU work. This consumes execution but does not produce a functional answer.",
  ipc_send: "Send a local integer synchronously to a declared QNX channel client/server relationship.",
  ipc_receive: "Receive the next synchronous request at the endpoint's declared server thread.",
  ipc_reply: "Reply to the request most recently received by this server operation sequence.",
  mutex_lock: "Acquire the named native pthread mutex. A missing or contended resource can block the worker.",
  mutex_unlock: "Release the named native pthread mutex previously acquired by this thread.",
  shared_add: "Add a defined local value to a protected shared integer slot while holding its mutex.",
  shared_load: "Copy a protected shared integer slot into a new local value while holding its mutex.",
  publish_output: "Publish one required customer output. The evaluator checks the observed value and count.",
};

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

async function request(path, method = "GET", body = undefined) {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  const payload = await response.json();
  if (!response.ok) {
    const error = new Error(payload.error || `Local service returned ${response.status}`);
    error.details = payload.details;
    throw error;
  }
  return payload;
}

function showToast(message) {
  const toast = $("toast");
  toast.textContent = message;
  toast.classList.add("visible");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => toast.classList.remove("visible"), 2800);
}

function currentObjects() {
  return [
    ...(state.solution?.components || []).map(item => ({ ...item, objectType: "worker" })),
    ...(state.solution?.endpoints || []).map(item => ({ ...item, objectType: "endpoint" })),
    ...(state.solution?.resources || []).map(item => ({ ...item, objectType: "resource" })),
  ];
}

function findObject(id, type = null) {
  if (type === "worker") return state.solution.components.find(item => item.id === id);
  if (type === "endpoint") return state.solution.endpoints.find(item => item.id === id);
  if (type === "resource") return state.solution.resources.find(item => item.id === id);
  return state.solution.components.find(item => item.id === id) ||
    state.solution.endpoints.find(item => item.id === id) ||
    state.solution.resources.find(item => item.id === id);
}

function selectedObject() {
  return state.selected ? findObject(state.selected.id, state.selected.type) : null;
}

function findWorker(id) {
  return state.solution.components.find(item => item.id === id);
}

function nextId(prefix) {
  const ids = new Set(currentObjects().map(item => item.id));
  for (let index = 1; index < 1000; index += 1) {
    const candidate = `${prefix}_${String(index).padStart(2, "0")}`;
    if (!ids.has(candidate)) return candidate;
  }
  return `${prefix}_${Date.now().toString(36)}`;
}

function snapshotDesign() {
  return { solution: clone(state.solution), layout: clone(state.layout) };
}

function pushUndo(snapshot = snapshotDesign()) {
  state.history.push(snapshot);
  if (state.history.length > 80) state.history.shift();
  state.redo = [];
  updateHistoryButtons();
}

function restoreSnapshot(snapshot) {
  state.solution = clone(snapshot.solution);
  state.layout = clone(snapshot.layout);
  const object = selectedObject();
  if (!object) state.selected = null;
  state.validation = null;
  markEdited("Design restored; validate before native execution.");
}

function updateHistoryButtons() {
  $("undo-button").disabled = state.history.length === 0;
  $("redo-button").disabled = state.redo.length === 0;
}

function undo() {
  if (!state.history.length) return;
  state.redo.push(snapshotDesign());
  restoreSnapshot(state.history.pop());
  updateHistoryButtons();
}

function redo() {
  if (!state.redo.length) return;
  state.history.push(snapshotDesign());
  restoreSnapshot(state.redo.pop());
  updateHistoryButtons();
}

function markEdited(message = "Unsaved revision. Draft validation is running.") {
  stopPlayback();
  state.edits += 1;
  state.dirty = true;
  state.validation = null;
  if (state.latestResult) state.resultStale = true;
  $("validation-message").textContent = message;
  renderAll();
  savePracticeSnapshot();
  Training.render();
  clearTimeout(state.validationTimer);
  state.validationTimer = setTimeout(validateDesign, 220);
}

function canvasSlots(columns, rows) {
  const coordinate = (index, size, inset) => size < 2 ? 50 : inset + index * (100 - inset * 2) / (size - 1);
  return Array.from({ length: columns * rows }, (_, index) => ({
    x: coordinate(index % columns, columns, 9),
    y: coordinate(Math.floor(index / columns), rows, 8),
  }));
}

function arrangedPositions(objects) {
  if (!objects.length) return {};
  const columns = objects.length <= 3 ? objects.length : Math.ceil(Math.sqrt(objects.length));
  const slots = canvasSlots(columns, Math.ceil(objects.length / columns));
  return Object.fromEntries(objects.map((object, index) => [object.id, slots[index]]));
}

function fillCanvasPositions(objects) {
  const existing = new Map(Object.entries(state.layout.positions));
  if (!existing.size) {
    state.layout.positions = arrangedPositions(objects);
    return;
  }
  for (const object of objects) {
    if (existing.has(object.id)) continue;
    let chosen = null;
    let clearance = -1;
    for (const slot of canvasSlots(5, 5)) {
      const distance = Math.min(...[...existing.values()].map(point => Math.hypot(slot.x - point.x, slot.y - point.y)));
      if (distance > clearance) {
        chosen = slot;
        clearance = distance;
      }
    }
    existing.set(object.id, chosen);
  }
  state.layout.positions = Object.fromEntries(existing);
}

function arrangeCanvas() {
  const objects = currentObjects();
  if (!objects.length) return;
  pushUndo();
  state.layout.positions = arrangedPositions(objects);
  state.dirty = true;
  renderCanvas();
  savePracticeSnapshot();
  showToast("Diagram arranged. Save the draft to keep these positions.");
}

function objectProblem(object) {
  if (object.objectType === "endpoint") {
    if (!findWorker(object.server)) return "SERVER UNRESOLVED";
    if (!object.clients.length || object.clients.some(id => !findWorker(id))) return "CLIENT LINK INCOMPLETE";
  }
  if (object.objectType === "worker") {
    for (const dependency of object.start_after) if (!findWorker(dependency)) return "DEPENDENCY UNRESOLVED";
    for (const operation of object.operations) {
      if (["mutex_lock", "mutex_unlock", "shared_add", "shared_load"].includes(operation.op) &&
          !state.solution.resources.some(item => item.id === operation.resource_id)) return "RESOURCE UNRESOLVED";
      if (["ipc_send", "ipc_receive", "ipc_reply"].includes(operation.op) &&
          !state.solution.endpoints.some(item => item.id === operation.endpoint_id)) return "CHANNEL UNRESOLVED";
    }
  }
  return "";
}

function renderBudget() {
  const budget = state.assignment.budget;
  const counts = {
    workers: state.solution.components.length,
    endpoints: state.solution.endpoints.length,
    resources: state.solution.resources.length,
    operations: state.solution.components.reduce((sum, item) => sum + item.operations.length, 0),
  };
  const rows = [
    ["THREADS", counts.workers, budget.max_components],
    ["CHANNELS", counts.endpoints, budget.max_endpoints],
    ["MUTEXES", counts.resources, budget.max_resources],
    ["OPERATIONS", counts.operations, budget.max_total_operations],
  ];
  const root = $("budget-list");
  root.replaceChildren();
  for (const [label, used, limit] of rows) {
    const item = node("div", "budget-item");
    const row = node("div", "budget-row");
    row.append(node("span", "", label), node("strong", "", `${used} / ${limit}`));
    const meter = node("div", `budget-meter${used > limit ? " over" : ""}`);
    const fill = node("i");
    fill.style.width = `${Math.min(100, limit ? used / limit * 100 : 0)}%`;
    meter.append(fill);
    item.append(row, meter);
    root.append(item);
  }
  for (const [button, used, limit] of [
    ["add-worker", counts.workers, budget.max_components],
    ["add-endpoint", counts.endpoints, budget.max_endpoints],
    ["add-resource", counts.resources, budget.max_resources],
  ]) $(button).disabled = used >= limit;
}

function connectionLine(a, b, kind, eventMatch = false) {
  const start = state.layout.positions[a.id];
  const end = state.layout.positions[b.id];
  const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
  line.setAttribute("x1", String(start.x * 10));
  line.setAttribute("y1", String(start.y * 5));
  line.setAttribute("x2", String(end.x * 10));
  line.setAttribute("y2", String(end.y * 5));
  line.setAttribute("class", `connection-line ${kind}${eventMatch ? " event-highlight" : ""}`);
  $("connections").append(line);
  if (eventMatch && kind === "ipc") {
    const mark = document.createElementNS(line.namespaceURI, "circle");
    mark.setAttribute("class", "connection-message");
    mark.setAttribute("cx", String((start.x + end.x) * 5));
    mark.setAttribute("cy", String((start.y + end.y) * 2.5));
    mark.setAttribute("r", "6");
    $("connections").append(mark);
  }
}

function eventRelatesTo(object) {
  const event = schematicEvent();
  if (!event) return false;
  return (object.objectType === "worker" && event.worker_id === object.id) ||
    (object.objectType === "endpoint" && event.endpoint_id === object.id) ||
    (object.objectType === "resource" && event.resource_id === object.id);
}

function renderCanvas() {
  const objects = currentObjects();
  const nodes = $("canvas-nodes");
  const svg = $("connections");
  nodes.replaceChildren();
  svg.replaceChildren();
  svg.setAttribute("viewBox", "0 0 1000 500");
  svg.setAttribute("preserveAspectRatio", "none");
  $("canvas-empty").classList.toggle("hidden", objects.length > 0);
  const byId = new Map(objects.map(item => [item.id, item]));
  fillCanvasPositions(objects);
  for (const object of objects) {
    const position = state.layout.positions[object.id];
    const button = node("button", `component-node ${object.objectType}`);
    button.type = "button";
    button.dataset.id = object.id;
    button.dataset.kind = object.objectType;
    button.toggleAttribute("data-practice-worker", object.id === state.practice?.worker);
    button.style.left = `${position.x}%`;
    button.style.top = `${position.y}%`;
    if (state.selected?.id === object.id && state.selected.type === object.objectType) button.classList.add("selected");
    if (eventRelatesTo(object)) button.classList.add("event-highlight");
    const kind = object.objectType === "worker" ? "QNX thread" :
      object.objectType === "endpoint" ? "QNX channel" : "Shared mutex";
    button.append(node("span", "node-kind", kind));
    const name = Training.workerName(object.id);
    button.append(node("span", "node-name", state.practice
      ? name.replace(/(^| )\w/g, text => text.toUpperCase()) : name));
    let meta = "";
    if (object.objectType === "worker") meta = `P${object.priority} / ${object.scheduling_policy.replace("SCHED_", "")}`;
    if (object.objectType === "endpoint") meta =
      `${object.clients.length} ${object.clients.length === 1 ? "client" : "clients"} · ${object.channel_priority === "inherit" ? "Inherit" : "Fixed"}`;
    if (object.objectType === "resource") meta = object.priority_protocol === "inherit" ? "Inherits priority" : "Base priority";
    button.title = `${name} · ${kind} · ${meta}`;
    button.append(node("span", "node-meta", meta));
    const problem = objectProblem(object);
    if (problem) button.append(node("span", "node-problem", problem));
    button.addEventListener("click", () => {
      if (state.dragMoved) return;
      state.selected = { id: object.id, type: object.objectType };
      renderCanvas();
      renderInspector();
      $("delete-component").disabled = false;
      if (state.practice) {
        if (object.id === state.practice.worker) Training.signal("select-practice-worker");
        if (object.id === "practice_lock") Training.signal("select-resource");
        savePracticeSnapshot();
        Training.render();
      }
    });
    button.addEventListener("pointerdown", startDrag);
    nodes.append(button);
  }

  drawConnections(byId);
  paintSchematic();
}

let dragState = null;
function startDrag(event) {
  if (event.button !== 0) return;
  const target = event.currentTarget;
  const id = target.dataset.id;
  const type = target.dataset.kind;
  state.selected = { id, type };
  renderInspector();
  $("delete-component").disabled = false;
  dragState = {
    pointerId: event.pointerId, id, type, target, startX: event.clientX, startY: event.clientY,
    before: snapshotDesign(), moved: false,
  };
  target.setPointerCapture(event.pointerId);
  target.addEventListener("pointermove", moveDraggedNode);
  target.addEventListener("pointerup", finishDraggedNode, { once: true });
  target.addEventListener("pointercancel", finishDraggedNode, { once: true });
}

function moveDraggedNode(event) {
  if (!dragState || event.pointerId !== dragState.pointerId) return;
  const dx = event.clientX - dragState.startX;
  const dy = event.clientY - dragState.startY;
  if (Math.abs(dx) + Math.abs(dy) > 4) dragState.moved = true;
  if (!dragState.moved) return;
  const rect = $("canvas-nodes").getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const x = Math.max(5, Math.min(95, (event.clientX - rect.left) / rect.width * 100));
  const y = Math.max(8, Math.min(92, (event.clientY - rect.top) / rect.height * 100));
  state.layout.positions[dragState.id] = { x: Number(x.toFixed(1)), y: Number(y.toFixed(1)) };
  dragState.target.style.left = `${x}%`;
  dragState.target.style.top = `${y}%`;
  const object = findObject(dragState.id);
  if (object) {
    const objects = currentObjects();
    const byId = new Map(objects.map(item => [item.id, item]));
    $("connections").replaceChildren();
    drawConnections(byId);
  }
}

function drawConnections(byId) {
  const selectedEvent = schematicEvent();
  for (const worker of state.solution.components) for (const dependency of worker.start_after) {
    if (byId.has(dependency)) connectionLine(byId.get(dependency), worker, "dependency",
      selectedEvent?.worker_id === worker.id && (selectedEvent.event === "DEPENDENCY_WAIT" ||
        (selectedEvent.event === "OP_START" && selectedEvent.operation_index === 0)));
  }
  for (const endpoint of state.solution.endpoints) {
    if (byId.has(endpoint.server)) connectionLine(endpoint, byId.get(endpoint.server), "ipc",
      selectedEvent?.endpoint_id === endpoint.id);
    for (const client of endpoint.clients) if (byId.has(client)) connectionLine(byId.get(client), endpoint, "ipc",
      selectedEvent?.endpoint_id === endpoint.id);
  }
  for (const worker of state.solution.components) {
    const used = new Set(worker.operations
      .filter(operation => ["mutex_lock", "mutex_unlock", "shared_add", "shared_load"].includes(operation.op))
      .map(operation => operation.resource_id));
    for (const resourceId of used) if (byId.has(resourceId)) connectionLine(worker, byId.get(resourceId), "resource",
      selectedEvent?.resource_id === resourceId);
  }
}

function finishDraggedNode(event) {
  if (!dragState || event.pointerId !== dragState.pointerId) return;
  const dragged = dragState;
  dragged.target.removeEventListener("pointermove", moveDraggedNode);
  dragged.target.removeEventListener("pointerup", finishDraggedNode);
  dragged.target.removeEventListener("pointercancel", finishDraggedNode);
  dragState = null;
  state.dragMoved = dragged.moved;
  if (dragged.moved) {
    pushUndo(dragged.before);
    markEdited("Visual layout updated; execution topology is unchanged.");
  }
  setTimeout(() => { state.dragMoved = false; }, 0);
}

function labelFor(field) {
  return ({
    input_id: "Trusted input", field: "Input field", output_id: "Output value / key",
    left_id: "Left value", right_id: "Right value", units: "Work units",
    endpoint_id: "QNX endpoint", value_id: "Local value", resource_id: "Mutex resource",
    slot_id: "Shared slot",
  })[field] || field.replaceAll("_", " ");
}

function knownInputs() {
  return state.assignment.input_cases[0]?.inputs.map(item => item.id) || [];
}

function knownOutputs() {
  return [...new Set(state.assignment.required_outputs || [])];
}

function operationOutputs(component, beforeIndex = component.operations.length) {
  const outputOps = new Set(["load_input", "sum_range", "arithmetic_series_sum", "add_values", "ipc_receive", "shared_load"]);
  return component.operations.slice(0, beforeIndex).filter(item => outputOps.has(item.op)).map(item => item.output_id);
}

function makeReferenceSelect(field, current, component, operationIndex) {
  let choices = [];
  if (field === "input_id") choices = knownInputs();
  else if (field === "endpoint_id") choices = state.solution.endpoints.map(item => item.id);
  else if (field === "resource_id") choices = state.solution.resources.map(item => item.id);
  else if (["value_id", "left_id", "right_id"].includes(field)) choices = operationOutputs(component, operationIndex);
  else if (field === "output_id") choices = knownOutputs();
  if (current && !choices.includes(current)) choices.unshift(current);
  const select = node("select");
  if (!choices.length) {
    const option = node("option", "", "— add a referenced component/value —");
    option.value = current || "";
    select.append(option);
  }
  for (const choice of choices) {
    const unresolved = (field === "endpoint_id" && !state.solution.endpoints.some(item => item.id === choice)) ||
      (field === "resource_id" && !state.solution.resources.some(item => item.id === choice)) ||
      (field === "input_id" && !knownInputs().includes(choice)) ||
      (["value_id", "left_id", "right_id"].includes(field) && !operationOutputs(component, operationIndex).includes(choice));
    const option = node("option", "", unresolved ? `UNRESOLVED: ${choice}` : choice);
    option.value = choice;
    select.append(option);
  }
  select.value = current || "";
  return select;
}

function fieldControl(operation, field, component, operationIndex) {
  let control;
  if (["input_id", "endpoint_id", "resource_id", "value_id", "left_id", "right_id"].includes(field) ||
      (field === "output_id" && operation.op === "publish_output")) {
    control = makeReferenceSelect(field, operation[field], component, operationIndex);
  } else if (field === "field") {
    control = node("select");
    for (const value of ["start", "end"]) {
      const option = node("option", "", value.toUpperCase()); option.value = value; control.append(option);
    }
    control.value = operation[field];
  } else if (field === "units") {
    control = node("input"); control.type = "number"; control.min = "1";
    control.max = String(Math.min(200000, state.assignment.budget.duration_limit_ms * 100));
    control.step = "1"; control.value = String(operation[field]);
  } else {
    control = node("input"); control.type = "text"; control.maxLength = 31;
    control.pattern = "[A-Za-z0-9_-]{1,31}"; control.value = operation[field];
  }
  control.dataset.operand = field;
  control.setAttribute("aria-label", labelFor(field));
  control.addEventListener("change", () => {
    pushUndo();
    let value = control.value;
    if (field === "units") value = Number(value);
    operation[field] = value;
    markEdited();
    renderInspector();
    $("inspector").querySelector(`[data-operation-index="${operationIndex}"] details`)?.setAttribute("open", "");
    if (component.id === state.practice?.worker && operation.op === "load_input" &&
        operation.input_id === "range_low" && operation.field === "end") Training.signal("configure-input");
    checkPracticeMutex(component);
  });
  return control;
}

function makeFieldRow(label, control, description = "") {
  const row = node("div", "field-row");
  control.setAttribute("aria-label", label);
  const labelNode = node("label", "", label);
  row.append(labelNode, control);
  if (description) row.append(node("div", "field-description", description));
  return row;
}

function addNamedInput(container, label, value, onChange, description = "") {
  const input = node("input");
  input.type = "text"; input.maxLength = 31; input.pattern = "[A-Za-z0-9_-]{1,31}";
  input.value = value;
  input.addEventListener("change", () => onChange(input.value));
  container.append(makeFieldRow(label, input, description));
}

function addNumericInput(container, label, value, min, max, onChange, description = "") {
  const input = node("input");
  input.type = "number"; input.min = String(min); input.max = String(max); input.step = "1"; input.value = String(value);
  input.addEventListener("change", () => onChange(Number(input.value)));
  container.append(makeFieldRow(label, input, description));
}

function addSelect(container, label, value, choices, onChange, description = "") {
  const select = node("select");
  for (const [key, title] of choices) {
    const option = node("option", "", title); option.value = key; select.append(option);
  }
  select.value = value;
  select.addEventListener("change", () => onChange(select.value));
  container.append(makeFieldRow(label, select, description));
}

function changeField(object, field, value, rerender = true) {
  pushUndo();
  if (field === "id") {
    const old = object.id;
    object.id = value;
    if (state.layout.positions[old]) {
      state.layout.positions[value] = state.layout.positions[old];
      delete state.layout.positions[old];
    }
    if (state.selected?.id === old) state.selected.id = value;
  } else object[field] = value;
  markEdited();
  if (rerender) renderInspector();
}

function operationReadout(operation) {
  const label = value => String(value ?? "—").replaceAll("_", " ");
  const { op, input_id, output_id, value_id, resource_id, slot_id, endpoint_id } = operation;
  switch (op) {
    case "load_input": return `${label(input_id)} · ${operation.field} → ${label(output_id)}`;
    case "sum_range":
    case "arithmetic_series_sum": return `${label(input_id)} → ${label(output_id)}`;
    case "add_values": return `${label(operation.left_id)} + ${label(operation.right_id)} → ${label(output_id)}`;
    case "publish_output": return `${label(value_id)} → ${label(output_id)}`;
    case "ipc_send": return `${label(value_id)} → ${label(endpoint_id)}`;
    case "ipc_receive": return `${label(endpoint_id)} → ${label(output_id)}`;
    case "ipc_reply": return label(endpoint_id);
    case "mutex_lock":
    case "mutex_unlock": return label(resource_id);
    case "shared_add": return `${label(value_id)} → ${label(slot_id)}`;
    case "shared_load": return `${label(slot_id)} → ${label(output_id)}`;
    case "bounded_work": return `${operation.units} work units`;
    default: return "Operands";
  }
}

function renderWorkerInspector(root, worker, settingsOpen) {
  root.append(node("div", "component-type", "QNX worker thread"));
  root.append(node("h2", "component-title", worker.id.replaceAll("_", " ")));
  const settings = node("details", "thread-settings");
  settings.open = settingsOpen;
  settings.append(node("summary", "", `Thread settings · P${worker.priority} / ${worker.scheduling_policy.replace("SCHED_", "")}`));
  addNamedInput(settings, "Worker ID", worker.id, value => changeField(worker, "id", value),
    "Stable ID used by native evidence and dependency references.");
  addNumericInput(settings, "Base priority", worker.priority, 10, 50,
    value => changeField(worker, "priority", value), "QNX scheduling priority; allowed range 10–50.");
  addSelect(settings, "Policy", worker.scheduling_policy,
    [["SCHED_RR", "Round-robin (RR)"], ["SCHED_FIFO", "First-in, first-out (FIFO)"]],
    value => changeField(worker, "scheduling_policy", value), "Applied to this thread by the native executor.");
  root.append(settings);

  root.append(node("div", "inspector-section", "Wait for these threads to finish"));
  const dependencies = node("div", "dependency-list");
  for (const other of state.solution.components) {
    if (other.id === worker.id) continue;
    const label = node("label", "check-row");
    const checkbox = node("input"); checkbox.type = "checkbox";
    checkbox.dataset.dependency = other.id;
    checkbox.setAttribute("aria-label", `Wait for ${other.id.replaceAll("_", " ")} to finish`);
    checkbox.checked = worker.start_after.includes(other.id);
    checkbox.addEventListener("change", () => {
      pushUndo();
      worker.start_after = checkbox.checked
        ? [...worker.start_after, other.id]
        : worker.start_after.filter(id => id !== other.id);
      markEdited(); renderInspector();
      if (checkbox.checked) GameAudio.effect("connection_established");
      if (worker.id === state.practice?.worker && other.id === "setup_worker" && checkbox.checked) {
        Training.signal("dependency");
      }
    });
    label.append(checkbox, node("span", "", other.id.replaceAll("_", " ")));
    dependencies.append(label);
  }
  const missingDependencies = worker.start_after.filter(id => !state.solution.components.some(item => item.id === id));
  for (const missing of missingDependencies) {
    const label = node("label", "check-row");
    const checkbox = node("input"); checkbox.type = "checkbox"; checkbox.checked = true;
    checkbox.addEventListener("change", () => {
      pushUndo(); worker.start_after = worker.start_after.filter(id => id !== missing);
      markEdited(); renderInspector();
    });
    label.append(checkbox, node("span", "node-problem", `remove unresolved dependency ${missing}`));
    dependencies.append(label);
  }
  if (state.solution.components.length <= 1) dependencies.append(node("span", "field-description", "Add another thread to configure a dependency."));
  root.append(dependencies);

  const header = node("div", "operation-header");
  header.append(node("span", "", `Operations · ${worker.operations.length} / ${state.assignment.budget.max_operations_per_worker}`));
  if (worker.operations.length > 6) {
    const jump = node("select", "operation-jump");
    jump.setAttribute("aria-label", "Jump to operation");
    const placeholder = node("option", "", "Jump to…");
    placeholder.value = "";
    jump.append(placeholder);
    worker.operations.forEach((operation, index) => {
      const option = node("option", "", `${index + 1}. ${operation.op.replaceAll("_", " ")}`);
      option.value = String(index);
      jump.append(option);
    });
    jump.addEventListener("change", () => {
      if (!jump.value) return;
      const summary = root.querySelector(`[data-operation-index="${jump.value}"] summary`);
      summary?.scrollIntoView({ block: "nearest" });
      summary?.focus({ preventScroll: true });
      jump.value = "";
    });
    header.append(jump);
  }
  root.append(header);
  const addRow = node("div", "add-operation");
  const operationSelect = node("select");
  operationSelect.setAttribute("aria-label", "Operation to add");
  for (const op of state.assignment.allowed_operations) {
    const option = node("option", "", op.replaceAll("_", " ").toUpperCase()); option.value = op; operationSelect.append(option);
  }
  const addButton = node("button", "button button-secondary", "Add");
  operationSelect.addEventListener("change", () => Training.render());
  addButton.type = "button";
  addButton.disabled = worker.operations.length >= state.assignment.budget.max_operations_per_worker ||
    state.solution.components.reduce((sum, item) => sum + item.operations.length, 0) >= state.assignment.budget.max_total_operations;
  addButton.addEventListener("click", () => {
    pushUndo();
    worker.operations.push(defaultOperation(operationSelect.value, worker));
    GameAudio.effect("component_insert");
    markEdited("Operation added. Resolve any references before execution.");
    renderInspector();
    if (worker.id === state.practice?.worker && operationSelect.value === "load_input") Training.signal("add-load");
    checkPracticeMutex(worker);
  });
  addRow.append(operationSelect, addButton);
  root.append(addRow);

  const operationList = node("div", "operation-list");
  worker.operations.forEach((operation, operationIndex) => {
    const card = node("div", "operation-card");
    card.dataset.operation = operation.op;
    card.dataset.operationIndex = String(operationIndex);
    if (schematicEvent()?.worker_id === worker.id &&
        schematicEvent()?.operation_index === operationIndex) card.classList.add("selected-operation");
    const title = node("div", "operation-title");
    title.append(node("span", "", `${String(operationIndex + 1).padStart(2, "0")}.`));
    title.append(node("strong", "", operation.op.replaceAll("_", " ")));
    const up = node("button", "", "↑"); up.type = "button"; up.title = "Move operation earlier"; up.disabled = operationIndex === 0;
    up.addEventListener("click", () => moveOperation(worker, operationIndex, -1));
    const down = node("button", "", "↓"); down.type = "button"; down.title = "Move operation later"; down.disabled = operationIndex === worker.operations.length - 1;
    down.addEventListener("click", () => moveOperation(worker, operationIndex, 1));
    const duplicate = node("button", "", "⧉"); duplicate.type = "button"; duplicate.title = "Duplicate operation";
    duplicate.disabled = worker.operations.length >= state.assignment.budget.max_operations_per_worker ||
      state.solution.components.reduce((sum, item) => sum + item.operations.length, 0) >= state.assignment.budget.max_total_operations;
    duplicate.addEventListener("click", () => duplicateOperation(worker, operationIndex));
    const remove = node("button", "", "×"); remove.type = "button"; remove.title = "Remove operation";
    remove.addEventListener("click", () => {
      pushUndo(); worker.operations.splice(operationIndex, 1);
      markEdited("Operation removed; downstream value references may need repair."); renderInspector();
      GameAudio.effect("component_remove");
    });
    title.append(up, down, duplicate, remove); card.append(title);
    const details = node("details", "operation-details");
    const operands = node("summary", "operation-summary", operationReadout(operation));
    operands.title = "Edit operands";
    details.append(operands);
    details.addEventListener("toggle", () => {
      if (details.open && worker.id === state.practice?.worker && operation.op === "publish_output" &&
          operation.output_id === "ledger_total" && operation.value_id ===
          worker.operations.find(item => item.op === "load_input")?.output_id) Training.signal("inspect-publish");
    });
    const fields = Object.keys(operation).filter(key => key !== "op");
    for (const field of fields) {
      const row = node("div", "operation-field");
      row.append(node("label", "", labelFor(field)));
      row.append(fieldControl(operation, field, worker, operationIndex));
      details.append(row);
    }
    details.append(node("div", "operation-help", OPERATION_INFO[operation.op] || "Compiled native operation."));
    card.append(details);
    operationList.append(card);
  });
  if (!worker.operations.length) operationList.append(node("div", "diagnostic-box", "No operations. Draft is saveable, but a worker needs an operation sequence to execute."));
  root.append(operationList);
}

function defaultOperation(op, worker) {
  const firstInput = knownInputs()[0] || "range_low";
  const firstEndpoint = state.solution.endpoints[0]?.id || "channel_main";
  const firstResource = state.solution.resources[0]?.id || "ledger_mutex";
  const outputs = operationOutputs(worker);
  const value = outputs[0] || "missing_value";
  const serial = worker.operations.length + 1;
  const output = `${worker.id.slice(0, 15)}_v${serial}`;
  const templates = {
    load_input: { op, input_id: firstInput, field: "start", output_id: output },
    sum_range: { op, input_id: firstInput, output_id: output },
    arithmetic_series_sum: { op, input_id: firstInput, output_id: output },
    add_values: { op, left_id: value, right_id: value, output_id: output },
    bounded_work: { op, units: 1000 },
    ipc_send: { op, endpoint_id: firstEndpoint, value_id: value },
    ipc_receive: { op, endpoint_id: firstEndpoint, output_id: output },
    ipc_reply: { op, endpoint_id: firstEndpoint },
    mutex_lock: { op, resource_id: firstResource },
    mutex_unlock: { op, resource_id: firstResource },
    shared_add: { op, resource_id: firstResource, slot_id: "ledger_total", value_id: value },
    shared_load: { op, resource_id: firstResource, slot_id: "ledger_total", output_id: output },
    publish_output: { op, output_id: "ledger_total", value_id: value },
  };
  return templates[op];
}

function moveOperation(worker, index, direction) {
  const target = index + direction;
  if (target < 0 || target >= worker.operations.length) return;
  pushUndo();
  [worker.operations[index], worker.operations[target]] = [worker.operations[target], worker.operations[index]];
  markEdited("Operation order changed; verify values are defined before use.");
  renderInspector();
}

function duplicateOperation(worker, index) {
  if (worker.operations.length >= state.assignment.budget.max_operations_per_worker ||
      state.solution.components.reduce((sum, item) => sum + item.operations.length, 0) >= state.assignment.budget.max_total_operations) return;
  pushUndo();
  const duplicate = clone(worker.operations[index]);
  if (duplicate.output_id && duplicate.op !== "publish_output") {
    const used = new Set(worker.operations.map(item => item.output_id).filter(Boolean));
    let serial = worker.operations.length + 1;
    let candidate = `${worker.id.slice(0, 12)}_copy_${serial}`;
    while (used.has(candidate)) {
      serial += 1;
      candidate = `${worker.id.slice(0, 12)}_copy_${serial}`;
    }
    duplicate.output_id = candidate;
  }
  worker.operations.splice(index + 1, 0, duplicate);
  markEdited("Operation duplicated with a fresh output value where applicable; verify inputs and customer outputs.");
  renderInspector();
}

function renderEndpointInspector(root, endpoint) {
  root.append(node("div", "component-type", "QNX NATIVE MESSAGE CHANNEL / EDITABLE"));
  root.append(node("h2", "component-title", endpoint.id));
  addNamedInput(root, "Endpoint ID", endpoint.id, value => changeField(endpoint, "id", value));
  addSelect(root, "Transport", endpoint.transport, [["qnx_msg", "QNX synchronous MsgSend"]],
    value => changeField(endpoint, "transport", value), "This is the only supported v2 transport.");
  const workerChoices = state.solution.components.map(item => [item.id, item.id]);
  if (!workerChoices.some(([id]) => id === endpoint.server)) workerChoices.unshift([endpoint.server, `UNRESOLVED: ${endpoint.server}`]);
  addSelect(root, "Server thread", endpoint.server, [["", "— choose server —"], ...workerChoices],
    value => {
      const changed = endpoint.server !== value;
      changeField(endpoint, "server", value);
      if (changed && value) GameAudio.effect("connection_established");
    }, "Must match ipc_receive and ipc_reply operations.");
  addSelect(root, "Channel priority", endpoint.channel_priority,
    [["inherit", "Message-driven inheritance"], ["fixed_priority", "Fixed channel priority"]],
    value => changeField(endpoint, "channel_priority", value), "Affects native ChannelCreate behavior, not mutexes.");
  root.append(node("div", "inspector-section", "CLIENT THREAD CONNECTIONS"));
  const clients = node("div", "client-list");
  for (const worker of state.solution.components) {
    const label = node("label", "check-row");
    const checkbox = node("input"); checkbox.type = "checkbox"; checkbox.checked = endpoint.clients.includes(worker.id);
    checkbox.disabled = worker.id === endpoint.server && !checkbox.checked;
    checkbox.addEventListener("change", () => {
      pushUndo(); endpoint.clients = checkbox.checked
        ? [...endpoint.clients, worker.id]
        : endpoint.clients.filter(id => id !== worker.id);
      markEdited(); renderInspector();
      if (checkbox.checked) GameAudio.effect("connection_established");
    });
    label.append(checkbox, node("span", worker.id === endpoint.server && checkbox.checked ? "node-problem" : "",
      worker.id === endpoint.server ? `${worker.id} is server; remove client role` : `${worker.id} sends requests`)); clients.append(label);
  }
  for (const missing of endpoint.clients.filter(id => !state.solution.components.some(item => item.id === id))) {
    const label = node("label", "check-row");
    const checkbox = node("input"); checkbox.type = "checkbox"; checkbox.checked = true;
    checkbox.addEventListener("change", () => {
      pushUndo(); endpoint.clients = endpoint.clients.filter(id => id !== missing);
      markEdited(); renderInspector();
    });
    label.append(checkbox, node("span", "node-problem", `remove unresolved client ${missing}`));
    clients.append(label);
  }
  if (!state.solution.components.length) clients.append(node("span", "field-description", "Add worker threads to connect this endpoint."));
  root.append(clients);
  root.append(node("div", "diagnostic-box", "Connections are executable only when the selected server has sufficient receive/reply operations and every client uses this channel."));
}

function renderResourceInspector(root, resource) {
  root.append(node("div", "component-type", "SHARED INTEGER RESOURCE / NATIVE MUTEX"));
  root.append(node("h2", "component-title", resource.id));
  addNamedInput(root, "Resource ID", resource.id, value => changeField(resource, "id", value));
  addSelect(root, "Kind", resource.kind, [["mutex", "pthread mutex"]],
    value => changeField(resource, "kind", value));
  addSelect(root, "Priority protocol", resource.priority_protocol,
    [["none", "No priority inheritance"], ["inherit", "Priority inheritance"]],
    value => changeField(resource, "priority_protocol", value), "Worker operations must acquire this mutex before shared-slot access.");
  const users = state.solution.components.filter(worker => worker.operations.some(operation =>
    ["mutex_lock", "mutex_unlock", "shared_add", "shared_load"].includes(operation.op) && operation.resource_id === resource.id));
  root.append(node("div", "inspector-section", "REFERENCING THREADS"));
  root.append(node("div", "field-description", users.length ? users.map(item => item.id).join(" · ") : "No worker operation references this resource yet."));
}

function renderInspector() {
  const root = $("inspector");
  const object = selectedObject();
  const key = object ? `${state.selected.type}/${object.id}` : "";
  const sameSelection = root.dataset.component === key;
  const settingsOpen = sameSelection && root.querySelector(".thread-settings")?.open === true;
  root.dataset.component = key;
  root.replaceChildren();
  $("delete-component").disabled = !object;
  if (!object) {
    root.append(node("div", "inspector-empty", "SELECT A COMPONENT"));
    root.lastChild.append(node("small", "", "or add one from the component bay"));
    return;
  }
  if (state.selected.type === "worker") renderWorkerInspector(root, object, settingsOpen);
  else if (state.selected.type === "endpoint") renderEndpointInspector(root, object);
  else renderResourceInspector(root, object);
}

function renderAll() {
  if (!state.solution || !state.assignment) return;
  renderBudget();
  renderCanvas();
  renderInspector();
  updateControls();
}

function updateControls() {
  const valid = state.validation?.executable === true;
  const active = isActiveJob(state.activeJob);
  const busy = active || state.jobStarting;
  const cleanupVerified = state.activeJob?.cleanup_verified ?? state.activeJob?.result?.cleanup_verified;
  const cleanupBlocked = !busy && (state.pendingRunIds.length > 0 ||
    (cleanupVerified === false && !state.activeJob.cleanup_recovered));
  $("run-button").disabled = !valid || !state.available || busy || cleanupBlocked;
  $("certify-button").disabled = !valid || !state.available || busy || cleanupBlocked || Boolean(state.practice);
  $("cancel-button").disabled = !active || state.activeJob.state === "cancelling";
  $("save-button").disabled = !state.solution;
  $("load-button").disabled = !state.solution;
  $("reset-button").disabled = !state.solution || !!busy;
  $("open-evaluation").disabled = !evaluationAvailable();
  $("show-full-result").disabled = !state.latestResult || state.evaluationError;
  const status = $("contract-status");
  status.classList.toggle("valid", valid);
  status.classList.toggle("invalid", !valid);
  status.replaceChildren(node("span", `status-square ${valid ? "green" : "red"}`));
  status.append(node("span", "", valid ? "EXECUTABLE PLAN VALIDATED" :
    state.validation?.draft_valid ? "DRAFT VALID / EXECUTION BLOCKED" : "PLAN NOT VALIDATED"));
  if (cleanupBlocked) {
    const pending = state.pendingRunIds.find(id => id !== "registry-unreadable");
    $("validation-message").textContent = pending
      ? `Cleanup is unverified for ${pending}. Run exact-ID scoped recovery before another native job.`
      : "Cleanup state is unreadable or unverified. Verify the scoped target cleanup before another native job.";
  } else if (state.validation?.executable &&
             $("validation-message").textContent.startsWith("Cleanup is unverified")) {
    $("validation-message").textContent =
      "All trusted cases compose safely. Native evidence is still required for objectives.";
  }
  if (!state.available && state.assignment) {
    $("validation-message").textContent = "LOCKED ORDER / prior native certifications are required before execution.";
  }
  if (state.activeJob && !state.evaluationError) {
    $("job-stage").textContent = `${state.activeJob.state.toUpperCase()} / ${state.activeJob.phase || "NATIVE JOB"}`;
  }
}

async function validateDesign() {
  if (!state.solution) return;
  const editAtRequest = state.edits;
  try {
    const result = await request("/api/v2/validate", "POST", {
      solution: state.solution, layout: state.layout, assignment_id: state.assignmentId,
    });
    if (editAtRequest !== state.edits) return;
    state.validation = result;
    state.designHash = result.design_hash;
    state.resultStale = !!state.latestResultHash && state.latestResultHash !== state.designHash;
    $("validation-message").textContent = result.executable
      ? "All trusted cases compose safely. Native evidence is still required for objectives."
      : (result.diagnostics?.[0] || "Resolve plan validation before native execution.");
    updateControls();
    if (state.latestResult && !state.evaluationError) renderResult(state.latestResult, state.resultStale);
  } catch (error) {
    if (editAtRequest !== state.edits) return;
    state.validation = { draft_valid: false, executable: false, diagnostics: [error.message] };
    $("validation-message").textContent = error.message;
    updateControls();
    if (state.latestResult && !state.evaluationError) renderResult(state.latestResult, true);
  }
}

function setTargetStatus(target) {
  const pill = $("target-pill");
  const text = pill.querySelector("span");
  if (target.state === "READY") {
    pill.className = "target-pill ready";
    text.textContent = `READY / ${target.identity?.release || "QNX 8.0"}`;
  } else {
    pill.className = "target-pill unavailable";
    text.textContent = "TARGET UNAVAILABLE";
    pill.title = `${target.message} Native acceptance still requires target identity verification.`;
  }
}

function renderBriefing() {
  const caseSelect = $("case-select"); caseSelect.replaceChildren();
  for (const testCase of state.assignment.input_cases) {
    const option = node("option", "", testCase.id.replaceAll("_", " ").toUpperCase());
    option.value = testCase.id; caseSelect.append(option);
  }
  renderCaseInputs();
  $("assignment-title").textContent = state.assignment.title;
  $("evaluation-order").textContent = state.assignment.title;
  $("certify-description").textContent =
    `Certify runs your current design through all ${state.assignment.input_cases.length} required test cases, each with different customer inputs.`;
  $("assignment-order").textContent = `WORK ORDER ${String(state.assignment.campaign_order).padStart(2, "0")}`;
  renderCertificationStatus();
  renderReference();
  renderPersonalRecords();
  renderCampaignNavigation();
}

function renderCertificationStatus() {
  const stamp = $("completion-stamp");
  stamp.textContent = state.requiresRevalidation ? `RECERTIFY REV. ${state.assignment.contract_revision}`
    : state.completed ? "NATIVE CERTIFIED" : "NOT CERTIFIED";
  stamp.classList.toggle("complete", state.completed && !state.requiresRevalidation);
  stamp.title = state.requiresRevalidation
    ? "Your earlier certification keeps your campaign access. Certify again to meet the current Work Order." : "";
}

function renderCaseInputs() {
  const selected = state.assignment.input_cases.find(item => item.id === $("case-select").value);
  const values = $("case-input-values");
  $("case-inputs").hidden = !selected;
  values.replaceChildren();
  for (const input of selected?.inputs || []) {
    const row = node("div");
    row.append(node("dt", "", input.id.replaceAll("_", " ")),
      node("dd", "", input.start === input.end ? String(input.start) : `${input.start}–${input.end} inclusive`));
    values.append(row);
  }
}

const RECORD_LABELS = {
  worker_count: "WORKER THREADS",
  endpoint_count: "QNX ENDPOINTS",
  mutex_count: "MUTEX RESOURCES",
  static_operation_count: "STATIC OPERATIONS",
  observed_executed_operation_count: "OBSERVED OPERATIONS",
  observed_message_transactions: "IPC TRANSACTIONS",
  observed_functional_completion_latency_ns: "FUNCTIONAL LATENCY (NS)",
};

function renderPersonalRecords() {
  const root = $("personal-records");
  if (!root) return;
  root.replaceChildren();
  const entries = Object.entries(state.personalRecords || {});
  if (!entries.length) {
    root.textContent = "No native certification record. Run and Certify use native QNX evidence; host tests never create personal records.";
    return;
  }
  for (const [metric, record] of entries) {
    const row = node("div", "personal-record-row");
    row.append(node("span", "", RECORD_LABELS[metric] || metric.toUpperCase()),
      node("strong", "", String(record.value)));
    const button = node("button", "text-button record-open", "REOPEN DESIGN");
    button.type = "button"; button.dataset.recordMetric = metric;
    row.append(button); root.append(row);
  }
}

function renderCampaignNavigation() {
  const select = $("campaign-select");
  if (!select) return;
  select.replaceChildren();
  let currentSection = "";
  let group = null;
  for (const item of state.campaign) {
    const section = item.engine_version === 1 ? "ENGINEER COMMISSIONING"
      : item.section === "field_contracts" ? "FIELD CONTRACTS" : "CUSTOMER WORK ORDERS";
    if (!group || currentSection !== section) {
      group = document.createElement("optgroup"); group.label = section; select.append(group);
      currentSection = section;
    }
    const status = item.requires_revalidation ? " · RECERTIFY"
      : item.completed ? " · CERTIFIED" : item.available ? "" : " · LOCKED";
    const option = node("option", "", `${String(item.campaign_order).padStart(2, "0")} / ${item.title}${status}`);
    option.value = item.puzzle_id;
    option.selected = item.puzzle_id === state.assignmentId;
    option.disabled = !item.available;
    group.append(option);
  }
}

function renderReference() {
  const roots = [$("reference-content"), $("handbook-content")].filter(Boolean);
  const entries = [
    ["Threads and processes", "A process is a running program with its own address space. A thread is one sequence of work the operating system can schedule. The construction editor puts all your worker threads inside one QNX process. Special Delivery shows a client and server in separate processes."],
    ["Scheduling priorities", "QNX schedules runnable threads according to their policy and priority. A base priority is configured; an observed effective priority can temporarily change through native inheritance. Priority numbers and measured event ordering are not a complete scheduler trace."],
    ["Thread", "A pthread worker inside the single native executor process. Its priority and FIFO/RR policy are configured on QNX. It is not a separate process."],
    ["Start dependency", "A native completion dependency. The dependent thread is released only after every named prerequisite has completed."],
    ["QNX message channel", "A ChannelCreate endpoint with declared server/client thread roles. ipc_send is synchronous and must be matched by receive/reply operations."],
    ["Mutex resource", "A pthread mutex. Shared-slot operations require the worker to hold the matching resource; priority inheritance is an actual mutex protocol setting."],
    ["Synchronous IPC", "A QNX client blocks in MsgSend until the server receives and replies. The recorder shows send, receive, reply and completion markers; latency is measured on the native monotonic clock."],
    ["Operations and local values", "An operation tells a worker what to do. Its operands name the information it reads or writes. A local value is a named number later operations in that same worker can use. The editor uses signed 64-bit integers."],
    ["Trusted input", "Assignment-owned ranges are read-only to the player. The same saved system is composed against every trusted case during certification."],
    ["Functional and behavioral checks", "Publishing sends a named result to the evaluator. Functional checks compare the number and how often it was published. Behavioral checks use events to verify what happened before or around publication. A correct number can still miss a required behavior."],
    ["Complete input calculation", "Batch Ledger requires a native CPU_COMPLETE marker for each locked range before its ledger output is published. A correct total that skips even a zero-valued range is incomplete; the requirement does not mandate a worker count, mutex, or IPC channel."],
    ["Event timeline", "Markers represent recorded application instrumentation with monotonic timestamps and worker/operation IDs. Marker gaps do not imply CPU idle time or preemption."],
    ["Validate, run and certify", "Validation checks whether your design satisfies the rules for sending it to QNX. Run tests one case. Certify tests all the required cases and records a passing design. You can improve a certified design and certify it again to update a personal record."],
  ];
  if (state.assignment.assignment_id === "inspection_latch") {
    entries.unshift(["Protected snapshots", "A snapshot is a value saved for later readers. An operation that loads a locked slot can reuse the released reading. Start dependencies let readers wait until the writer is finished. Follow the deposit, the shared-load operation and the published book in the recorder."]);
  }
  if (state.assignment.assignment_id === "meter_exchange") {
    entries.unshift(["Reusing a local value", "Reading the same input twice takes two instruction slots. Operations can read a previously defined local value multiple times in the same thread."]);
  }
  if (state.assignment.assignment_id === "twin_dispatch") {
    entries.unshift(["Message identity", "A number does not identify its sender. Separate channels keep traffic apart. A shared channel can also separate work by time when the recorder can attribute each receipt to its waiting client."]);
  }
  for (const root of roots) {
    root.replaceChildren();
    for (const [title, description] of entries) {
      const card = node("article", "reference-card");
      card.append(node("h3", "", title.toUpperCase()), node("p", "", description)); root.append(card);
    }
    for (const op of state.assignment.allowed_operations) {
      const card = node("article", "reference-card");
      card.append(node("h3", "", op.replaceAll("_", " ").toUpperCase()),
        node("p", "", OPERATION_INFO[op])); root.append(card);
    }
  }
}

function defaultLayout() {
  return { schema_version: 1, positions: {} };
}

function savePracticeSnapshot() {
  if (state.practice) Training.practiceSnapshot({
    ...snapshotDesign(), worker: state.practice.worker, selected: state.selected,
  });
}

function checkPracticeMutex(worker) {
  if (worker.id !== state.practice?.worker) return;
  const lock = worker.operations.findIndex(op => op.op === "mutex_lock" && op.resource_id === "practice_lock");
  if (lock >= 0 && worker.operations.slice(lock + 1).some(op =>
      op.op === "mutex_unlock" && op.resource_id === "practice_lock")) Training.signal("use-resource");
}

function startPractice(saved = null) {
  if (state.practice || state.assignmentId !== "batch_ledger") return;
  state.practice = { worker: saved?.worker ?? null, original: {
    ...snapshotDesign(), saved: state.saved, dirty: state.dirty, selected: state.selected,
    history: state.history, redo: state.redo, latestResult: state.latestResult,
    latestResultHash: state.latestResultHash,
  }};
  document.body.setAttribute("data-practice-draft", "");
  $("practice-goal").hidden = false;
  state.solution = saved?.solution || {
    schema_version: 2, assignment_id: "batch_ledger",
    components: [{ id: "setup_worker", kind: "thread", priority: 30, scheduling_policy: "SCHED_RR",
      start_after: [], operations: [{ op: "bounded_work", units: 1000 }] }],
    resources: [{ id: "practice_lock", kind: "mutex", priority_protocol: "inherit" }], endpoints: [],
  };
  state.layout = saved?.layout || { schema_version: 1, positions: {
    setup_worker: { x: 26, y: 36 }, practice_lock: { x: 68, y: 30 },
  }};
  state.selected = saved?.selected || null;
  state.history = []; state.redo = []; state.saved = false;
  state.latestResult = null; state.latestResultHash = null;
  clearTimeline();
  renderResult(null);
  markEdited("Practice draft open. This is separate from the customer design.");
}

function exitPractice() {
  if (!state.practice) return;
  const original = state.practice.original;
  state.practice = null;
  document.body.removeAttribute("data-practice-draft");
  $("practice-goal").hidden = true;
  Training.practiceSnapshot(null);
  Object.assign(state, original);
  clearTimeline();
  if (state.latestResult) renderResult(state.latestResult, true);
  else renderResult(null);
  markEdited("Customer design restored. Validate it before running.");
  state.dirty = original.dirty;
}

async function loadWorkspace() {
  try {
    const campaign = await request("/api/campaign");
    state.campaign = campaign.assignments || [];
    state.campaignFinished = campaign.completion?.finished === true;
    const requested = new URLSearchParams(location.search).get("assignment") || "batch_ledger";
    const selected = state.campaign.find(item => item.puzzle_id === requested && item.engine_version === 2);
    if (!selected?.available) { location.replace(CampaignNavigation.home(requested)); return; }
    state.assignmentId = selected.puzzle_id;
    CampaignNavigation.remember(state.assignmentId);
    const [data, target, latest, current] = await Promise.all([
      request(`/api/v2/assignments/${encodeURIComponent(state.assignmentId)}`),
      request("/api/target").catch(() => ({ state: "UNAVAILABLE" })),
      request(`/api/v2/results/${encodeURIComponent(state.assignmentId)}`).catch(() => ({ latest: null })),
      request("/api/jobs/current").catch(() => ({ job: null })),
    ]);
    state.assignment = data.assignment;
    state.solution = data.solution;
    state.layout = data.layout || defaultLayout();
    state.saved = data.saved;
    state.completed = data.completed;
    state.requiresRevalidation = data.requires_revalidation;
    state.available = data.available;
    if (state.available) state.playback.reveal();
    state.personalRecords = data.optimization_records || {};
    state.designHash = data.design_hash;
    const sameOrder = current.job?.version === "v2" && current.job.puzzle_id === state.assignmentId;
    state.activeJob = isActiveJob(current.job) || sameOrder || current.job?.cleanup_verified === false
      ? current.job : null;
    state.pendingRunIds = current.pending_run_ids || [];
    const currentResult = sameOrder && !current.job.practice ? current.job.result : null;
    const savedResult = latest.latest;
    if (currentResult) {
      state.latestResult = currentResult;
      state.latestResultHash = current.job.design_hash;
    } else if (savedResult?.result) {
      state.latestResult = savedResult.result;
      state.latestResultHash = savedResult.design_hash;
    }
    renderBriefing();
    WorkOrders.present(WorkOrders.construction(state.assignment), { available: state.available,
      previouslyUsed: state.completed || state.saved || Boolean(state.latestResult) || Training.hasProgress(state.assignmentId) });
    Training.setContext({ id: state.assignmentId, construction: true, available: state.available,
      established: state.completed, goal: state.assignment.objective_summary || state.assignment.requirements[0] }, {
      startPractice,
      exitPractice,
      handbook: () => openDialog("handbook-dialog"),
      navigate: id => location.assign(`/construction?assignment=${encodeURIComponent(id)}`),
    });
    const savedPractice = Training.practiceSnapshot();
    if (state.assignmentId === "batch_ledger" && savedPractice?.solution?.assignment_id === state.assignmentId) {
      startPractice(savedPractice);
    }
    setTargetStatus(target);
    if (!state.activeJob) $("job-stage").textContent = "IDLE / NO NATIVE JOB";
    renderAll();
    WorkOrders.open({ automatic: true });
    await validateDesign();
    if (isActiveJob(state.activeJob) || sameOrder) pollJob(state.activeJob.job_id, isActiveJob(state.activeJob));
  } catch (error) {
    $("validation-message").textContent = `WORKSTATION ERROR / ${error.message}`;
    $("contract-status").lastElementChild.textContent = "ASSIGNMENT LOAD FAILED";
  }
}

function addWorker() {
  if (state.solution.components.length >= state.assignment.budget.max_components) return;
  pushUndo();
  const worker = {
    id: nextId("worker"), kind: "thread", priority: 30, scheduling_policy: "SCHED_RR",
    start_after: [], operations: [],
  };
  state.solution.components.push(worker);
  if (state.practice && !state.practice.worker) state.practice.worker = worker.id;
  state.selected = { id: worker.id, type: "worker" };
  state.layout.positions[worker.id] = state.practice && worker.id === state.practice.worker
    ? { x: 48, y: 66 }
    : { x: 25 + (state.solution.components.length % 3) * 25, y: 25 + (state.solution.components.length % 2) * 32 };
  markEdited("Thread added. Add operations and define its native role.");
  GameAudio.effect("component_insert");
  if (state.practice) Training.signal("add-worker");
}

function addEndpoint() {
  if (state.solution.endpoints.length >= state.assignment.budget.max_endpoints) return;
  pushUndo();
  const endpoint = {
    id: nextId("channel"), transport: "qnx_msg", server: state.solution.components[0]?.id || "missing_server",
    clients: state.solution.components.slice(1, 2).map(item => item.id), channel_priority: "inherit",
  };
  state.solution.endpoints.push(endpoint);
  state.selected = { id: endpoint.id, type: "endpoint" };
  state.layout.positions[endpoint.id] = { x: 52, y: 78 };
  markEdited("QNX channel added. Choose its server and client threads.");
  GameAudio.effect("component_insert");
}

function addResource() {
  if (state.solution.resources.length >= state.assignment.budget.max_resources) return;
  pushUndo();
  const resource = { id: nextId("mutex"), kind: "mutex", priority_protocol: "inherit" };
  state.solution.resources.push(resource);
  state.selected = { id: resource.id, type: "resource" };
  state.layout.positions[resource.id] = { x: 78, y: 50 };
  markEdited("Native mutex added. Reference it from balanced worker operations.");
  GameAudio.effect("component_insert");
}

function deleteSelected() {
  const object = selectedObject(); if (!object) return;
  pushUndo();
  const id = object.id;
  if (state.selected.type === "worker") state.solution.components = state.solution.components.filter(item => item.id !== id);
  else if (state.selected.type === "endpoint") state.solution.endpoints = state.solution.endpoints.filter(item => item.id !== id);
  else state.solution.resources = state.solution.resources.filter(item => item.id !== id);
  delete state.layout.positions[id];
  state.selected = null;
  markEdited(`${id} deleted. Any dependent references remain visible as validation errors until repaired.`);
  GameAudio.effect("component_remove");
}

async function saveDraft() {
  if (state.practice) { showToast("Practice is saved automatically for this browser."); return; }
  try {
    await persistDraft();
    showToast("Draft saved locally. Certification progress was not changed.");
    renderAll();
  } catch (error) { showToast(`SAVE REJECTED / ${error.message}`); }
}

async function persistDraft() {
  const savedRevision = state.edits;
  const result = await request("/api/v2/save", "POST", {
    solution: state.solution, layout: state.layout, assignment_id: state.assignmentId,
  });
  state.saved = true;
  if (savedRevision === state.edits) {
    state.dirty = false;
    state.designHash = result.design_hash;
  }
}

async function loadSaved() {
  try {
    const data = await request(`/api/v2/assignments/${encodeURIComponent(state.assignmentId)}`);
    if (!data.saved) { showToast("No saved player draft exists yet."); return; }
    pushUndo();
    state.solution = data.solution; state.layout = data.layout; state.saved = true;
    state.designHash = data.design_hash; state.selected = null; state.validation = null;
    state.latestResult && (state.resultStale = true);
    markEdited("Saved design loaded into the editor; native results from other revisions are stale.");
  } catch (error) { showToast(`LOAD FAILED / ${error.message}`); }
}

async function resetDesign() {
  if (!window.confirm("Reset the editable design and visual layout to the inadequate assignment starter? Existing certification progress is preserved.")) return;
  try {
    await request("/api/v2/reset", "POST", { assignment_id: state.assignmentId });
    const data = await request(`/api/v2/assignments/${encodeURIComponent(state.assignmentId)}`);
    pushUndo(); state.solution = data.solution; state.layout = data.layout || defaultLayout();
    state.saved = false; state.selected = null; state.validation = null;
    if (state.latestResult) state.resultStale = true;
    markEdited("Reset to the trusted starter design. Local campaign progress remains intact.");
  } catch (error) { showToast(`RESET FAILED / ${error.message}`); }
}

async function startNative(mode) {
  if (state.practice && mode !== "run") return;
  if (!state.available) { showToast("This work order is locked until prior assignments are certified."); return; }
  if (!state.validation?.executable) { showToast("Design is incomplete or invalid; native execution is blocked."); return; }
  if (state.jobStarting || isActiveJob(state.activeJob)) return;
  state.jobStarting = true;
  updateControls();
  $("evaluation-dialog").close();
  $("toast").classList.remove("visible");
  $("case-inputs").open = false;
  const caseId = $("case-select").value;
  $("job-stage").textContent = "QUEUED / VALIDATING PLAN";
  document.body.removeAttribute("data-native-issue");
  state.playback.setProcessing("Preparing the native workload");
  try {
    const body = { solution: state.solution, layout: state.layout, assignment_id: state.assignmentId };
    if (mode === "run") body.case_id = caseId;
    if (state.practice) body.practice = true;
    const job = await request(`/api/v2/${mode}`, "POST", body);
    state.activeJob = job;
    GameAudio.effect("native_run_start");
    state.evaluationError = false;
    state.resultStale = false;
    $("result-summary").className = "result-summary";
    $("result-summary").textContent = mode === "run"
      ? "RUN / one selected trusted input / provisional evidence only"
      : "CERTIFY / all trusted cases / completion only from verified native passes";
    renderObjectives([]);
    pollJob(job.job_id);
  } catch (error) {
    state.playback.setProcessing(null);
    state.jobStarting = false;
    updateControls();
    $("job-stage").textContent = `Run did not start · ${error.message}`;
    showToast(`${mode.toUpperCase()} NOT STARTED / ${error.message}`);
    return;
  }
  state.jobStarting = false;
  updateControls();
}

async function cancelNative() {
  try {
    const job = await request("/api/cancel", "POST", {});
    state.activeJob = job;
    $("job-stage").textContent = "CANCELLING / WAITING FOR RUN-SCOPED CLEANUP";
    state.playback.setProcessing("Cancelling and verifying cleanup");
    updateControls();
  } catch (error) { showToast(`CANCEL REQUEST / ${error.message}`); }
}

async function pollJob(jobId, present = true) {
  if (state.pollingJobId === jobId) return;
  state.pollingJobId = jobId;
  try {
    while (state.activeJob?.job_id === jobId) {
      const job = await request(`/api/jobs/${jobId}`);
      if (state.activeJob?.job_id !== jobId) return;
      state.activeJob = job;
      $("job-stage").textContent = `${job.state.toUpperCase()} / ${job.phase || "NATIVE EXECUTION"}`;
      updateControls();
      const thisDesign = job.version === "v2" && job.puzzle_id === state.assignmentId &&
        Boolean(job.practice) === Boolean(state.practice);
      state.playback.setProcessing(thisDesign && isActiveJob(job) ? job.phase || "Running on QNX" : null);
      if (["complete", "cancelled", "error"].includes(job.state)) {
        let automaticPlayback = false;
        let announce = () => { if (job.state !== "cancelled") GameAudio.effect("infrastructure_warning"); };
        if (!thisDesign) {
          $("job-stage").textContent = "NATIVE JOB COMPLETE / ANOTHER WORK ORDER";
          await refreshProgress();
          updateControls();
          return;
        } else if (job.result) {
          state.latestResult = job.result;
          state.latestResultHash = job.design_hash;
          state.resultStale = job.design_hash !== state.designHash || state.validation === null;
          renderResult(job.result, state.resultStale);
          const previousCampaign = state.campaign;
          const trainingOrders = previousCampaign.filter(item => item.section === "engineer_commissioning" ||
            item.section === "customer_work_orders");
          const qualified = trainingOrders.length === 6 && trainingOrders.every(item =>
            item.completed || item.puzzle_id === state.assignmentId) && trainingOrders.some(item => !item.completed);
          const complete = Playback.complete(job.result);
          announce = () => GameAudio.result(job.result, complete, job.result.certified === true, qualified);
          if (!state.resultStale) {
            const advanceGuide = () => Training.nativeResult(job, Boolean(state.practice));
            automaticPlayback = present && canPlayCase();
            const deferGuide = automaticPlayback && (job.mode === "certify" || Training.goal() === "passed");
            if (!deferGuide) advanceGuide();
            if (automaticPlayback) state.playback.open(state.events, state.eventRunLabel, true, {
              key: `${state.assignmentId}/${state.selectedCase}/${Boolean(state.practice)}`,
              onVerdict: () => {
                if (deferGuide) advanceGuide();
                announce();
                showEvaluation();
              },
            });
          }
          if (job.result.certification?.progress_error) showToast(job.message);
          if (job.version === "v2" && job.result.certified) {
            state.completed = true;
            state.requiresRevalidation = false;
            renderCertificationStatus();
          }
          await refreshProgress();
          if (state.completed && job.result.certified === true && !state.resultStale) {
            const newlyUnlocked = state.campaign.filter(item => item.engine_version === 2 &&
              item.available && !item.completed && !previousCampaign.some(previous =>
                previous.puzzle_id === item.puzzle_id && previous.available));
            CampaignNavigation.certificationCues(previousCampaign, state.campaign);
            const summary = $("result-summary");
            const detail = newlyUnlocked.length ? `${newlyUnlocked.map(item => item.title).join(" and ")} unlocked`
              : state.campaignFinished ? "Axiom field contracts complete" : "Campaign credit recorded";
            Playback.presentOutcome(summary, "Certified · Customer accepted the design", detail);
            updateCampaignActions(job.result);
            $("job-stage").textContent = "CERTIFIED / CUSTOMER CONTRACT ACCEPTED";
          }
        } else {
          renderInfraFailure(job.message || "Native operation did not produce a complete result record.");
        }
        updateControls();
        if (present && !automaticPlayback) { announce(); showEvaluation(); }
        return;
      }
      await new Promise(resolve => setTimeout(resolve, 450));
    }
  } catch (error) {
    state.playback.setProcessing(null);
    renderInfraFailure(`Unable to retrieve job state: ${error.message}`);
    if (present) GameAudio.effect("infrastructure_warning");
    updateControls();
    if (present) showEvaluation();
  } finally {
    if (state.pollingJobId === jobId) state.pollingJobId = null;
  }
}

async function refreshProgress() {
  try {
    const data = await request(`/api/v2/assignments/${encodeURIComponent(state.assignmentId)}`);
    state.completed = data.completed;
    state.requiresRevalidation = data.requires_revalidation;
    state.available = data.available;
    state.personalRecords = data.optimization_records || {};
    renderCertificationStatus();
    const campaign = await request("/api/campaign");
    state.campaign = campaign.assignments || [];
    state.campaignFinished = campaign.completion?.finished === true;
    renderCampaignNavigation();
    renderPersonalRecords();
  } catch { /* Progress display is supplementary; native result remains visible. */ }
}

async function syncSafetyState() {
  if (state.safetyRequestPending || state.jobStarting || state.pollingJobId) return;
  state.safetyRequestPending = true;
  const jobAtRequest = state.activeJob;
  try {
    const current = await request("/api/jobs/status");
    if (jobAtRequest !== state.activeJob) return;
    state.pendingRunIds = current.pending_run_ids || [];
    const job = current.job;
    state.activeJob = job || null;
    if (isActiveJob(job) || (job && isActiveJob(jobAtRequest) && job.job_id === jobAtRequest.job_id)) {
      pollJob(job.job_id);
    }
    updateControls();
  } catch { /* The existing job view remains conservative until the service responds. */ }
  finally { state.safetyRequestPending = false; }
}

function flattenCaseResults(result) {
  return result?.case_results || [];
}

function caseBatch(result, caseId) {
  return flattenCaseResults(result).find(item => item.case_id === caseId) || null;
}

function representativeTrial(batch) {
  return batch?.trials?.find(trial => trial.status === "FAIL") || batch?.trials?.[0];
}

function renderResult(result, stale = false) {
  state.evaluationError = false;
  updateCampaignActions(result, stale);
  document.body.toggleAttribute("data-native-issue", Boolean(result && !Playback.complete(result)));
  if (!result) {
    const summary = $("result-summary");
    delete summary.dataset.verdict;
    summary.removeAttribute("data-stale");
    summary.className = "result-summary";
    summary.textContent = "Run a case to see whether the design meets the customer’s requirements.";
    renderObjectives([]);
    $("full-result").textContent = "";
    $("result-case-select").replaceChildren();
    $("result-case-select").disabled = true;
    clearTimeline();
    return;
  }
  const overall = result.overall_result || (result.certified ? "PASS" : "INCONCLUSIVE");
  const summary = $("result-summary");
  summary.className = `result-summary ${overall}`;
  summary.dataset.verdict = result.certified === true && !stale ? "CERTIFIED" : overall;
  summary.toggleAttribute("data-stale", stale);
  const mode = result.practice && overall === "PASS" ? "Practice passed · Published the trusted input value"
    : result.practice && overall === "FAIL" ? "Practice needs another try · Match the published value to the trusted input"
    : Playback.outcome(result);
  const heading = result.certified === true ? "Certified design" : mode;
  const detail = stale ? "Earlier design revision" : result.practice ? "Training exercise · No campaign credit"
    : result.certified === true ? "Customer contract accepted" : overall === "PASS" ? "Provisional · Certify to complete this order" : "";
  Playback.presentOutcome(summary, heading, detail);
  const results = flattenCaseResults(result);
  const caseSelect = $("result-case-select"); caseSelect.replaceChildren();
  for (const caseResult of results) {
    const option = node("option", "", caseResult.case_id.replaceAll("_", " "));
    option.value = caseResult.case_id; caseSelect.append(option);
  }
  caseSelect.disabled = results.length === 0;
  if (results.length) {
    state.selectedCase = (results.find(item => item.counts?.FAIL > 0) || results[0]).case_id;
    caseSelect.value = state.selectedCase;
  }
  renderObjectives(results);
  if (results.length) loadCaseTimeline(state.selectedCase);
  else clearTimeline();
  $("show-full-result").disabled = false;
  $("full-result").textContent = JSON.stringify(result, null, 2);
}

function renderObjectives(results) {
  const choices = $("evaluation-cases");
  choices.replaceChildren();
  choices.hidden = results.length < 2;
  for (const result of results) {
    const button = node("button", "button button-secondary");
    button.type = "button";
    button.dataset.case = result.case_id;
    const counts = result.counts || {};
    const status = counts.INFRASTRUCTURE_ERROR ? "Target issue" : counts.INCONCLUSIVE ? "Inconclusive"
      : counts.FAIL ? "Fail" : counts.PASS ? "Pass" : "No evidence";
    button.append(node("span", "case-name", result.case_id.replaceAll("_", " ")), node("span", "case-status", status));
    button.addEventListener("click", () => selectReviewCase(result));
    choices.append(button);
  }
  selectReviewCase(results.find(result => result.case_id === state.selectedCase) || results[0]);
}

function selectReviewCase(result) {
  const root = $("objective-results");
  root.replaceChildren();
  for (const button of $("evaluation-cases").children) {
    button.setAttribute("aria-pressed", String(button.dataset.case === result?.case_id));
  }
  if (!result) return;
  const trials = result.trials || [];
  const trial = representativeTrial(result);
  const heading = node("h3", "case-name", result.case_id.replaceAll("_", " "));
  root.append(heading);
  if (!trial) {
    root.append(node("p", "", "No trial evidence returned."));
    return;
  }
  const nativeReady = Playback.ready(trial);
  const meta = node("div", "case-meta", nativeReady
    ? `QNX ${trial.target_identity.release} · ${trial.native_events.length} events in this capture`
    : "Complete native evidence unavailable");
  if (trials.length > 1) meta.append(node("span", "",
    `Showing trial ${trial.trial} · ${result.counts.PASS} of ${trials.length} trials passed`));
  root.append(meta);
  const observed = trial.execution_validity === "VALID";
  for (const objective of trial.objectives || []) {
    const row = node("div", "objective-row");
    const status = observed ? objective.passed ? "Pass" : "Fail" : "No evidence";
    const message = observed ? objectiveText(objective) : "No complete capture for this check.";
    row.append(node("span", observed ? status.toLowerCase() : "inconclusive", status), node("span", "", message));
    root.append(row);
  }
  for (const reason of trial.incomplete_reasons || []) root.append(node("p", "evaluation-diagnostic", reason));
  if (trial.cleanup_verified === false) {
    root.append(node("p", "evaluation-diagnostic", "Cleanup was not verified. Further native jobs remain locked."));
  }
  const diagnostics = node("details", "technical-checks");
  diagnostics.append(node("summary", "", "Plan limits and measurements"));
  for (const constraint of trial.engineering_constraints || []) {
    const row = node("div", "objective-row");
    row.append(node("span", constraint.passed ? "pass" : "fail", constraint.passed ? "Pass" : "Limit"),
      node("span", "", `${constraint.id.replaceAll("_", " ")} · ${constraint.observed}`));
    diagnostics.append(row);
  }
  const metrics = trial.performance_metrics;
  if (metrics) {
    diagnostics.append(node("p", "case-meta", `Threads ${metrics.worker_count} · Channels ${metrics.endpoint_count} · Mutexes ${metrics.resource_count} · Operations ${metrics.operation_count} · Messages ${metrics.message_transactions}`));
  }
  if (diagnostics.childElementCount > 1) root.append(diagnostics);
}

function objectiveText(objective) {
  if (objective.type === "functional_outputs") {
    const observed = objective.observed_text || Object.fromEntries(
      Object.entries(objective.observed || {}).map(([id, values]) => [id, values.map(String)]));
    const incorrect = Object.entries(observed)
      .filter(([id, values]) => values.length !== 1 || values[0] !==
        (objective.expected_text?.[id] ?? String(objective.expected?.[id])))
      .map(([id, values]) => `${id.replaceAll("_", " ")} ${values.length ? "(published " + values.join(", ") + ")" : "(missing)"}`);
    return objective.passed ? "Each required customer output was published once with the correct value."
      : `Publish one correct value for each required output. Check ${incorrect.join(", ") || "the published values"}.`;
  }
  if (objective.type === "completion_order") return `Completion order ${objective.observed?.join(" → ") || "not captured"} / required ${objective.required?.join(" → ")}`;
  if (objective.type === "output_order") {
    const required = objective.required_groups.map(group => group.length === 1 ? group[0] :
      `[${group.join(" and ")} in any order]`).join(" → ");
    const observed = objective.observed.join(" → ") || "No required outputs were published";
    return `Publication order. Required: ${required.replaceAll("_", " ")}. Observed: ${observed.replaceAll("_", " ")}.`;
  }
  if (objective.type === "all_workers_complete") return `Workers complete ${objective.completed?.length || 0} / ${objective.expected?.length || 0}`;
  if (objective.type === "all_messages_replied") return `Sends ${objective.sends?.length || 0} · receives ${objective.receives?.length || 0} · replies ${objective.replies?.length || 0} · client completions ${objective.client_completions?.length || 0}`;
  if (objective.type === "input_calculations_before_output") {
    const required = objective.required_inputs || [];
    const observed = objective.observed_inputs || {};
    const output = objective.output.replaceAll("_", " ");
    const calculated = required.filter(id => observed[id]?.some(event =>
      objective.output_t_ns !== null && event.t_ns < objective.output_t_ns)).length;
    if (objective.passed) return `All ${required.length} required calculations finished before ${output} was published.`;
    if (calculated === required.length) return `The calculations finished in time. Check the published value for ${output}.`;
    return `Complete each required calculation before publishing ${output}. The recorder shows ${calculated} of ${required.length} in time.`;
  }
  if (objective.type === "message_routes" || objective.type === "serialized_contributions") {
    return `${objective.aggregate_output.replaceAll("_", " ")} · ${objective.diagnostic}`;
  }
  if (objective.type === "audit_snapshot") return objective.diagnostic;
  if (objective.type === "no_unexpected_errors") return `Unexpected native errors: ${objective.error_events || 0}`;
  return objective.type;
}

function renderInfraFailure(message) {
  state.evaluationError = true;
  updateCampaignActions(null);
  clearTimeline();
  document.body.setAttribute("data-native-issue", "");
  const summary = $("result-summary"); summary.className = "result-summary INFRASTRUCTURE_ERROR";
  summary.removeAttribute("data-stale");
  summary.dataset.verdict = "INFRASTRUCTURE_ERROR";
  summary.textContent = `Native infrastructure failure · No engineering verdict. ${message}`;
  renderObjectives([]);
  $("job-stage").textContent = "NO CERTIFICATION CREDIT / CHECK TARGET AND LOCAL LOGS";
}

function clearTimeline() {
  Playback.setRecorderAvailable(false);
  state.eventMarkers = [];
  stopPlayback();
  state.playback?.open([], "");
  state.events = []; state.selectedEvent = -1;
  $("event-lanes").replaceChildren(node("div", "timeline-placeholder", "No native events for the current result. Host-side plan state is not execution evidence."));
  $("event-scrubber").value = "0"; $("event-scrubber").max = "0"; $("event-scrubber").disabled = true;
  $("event-counter").textContent = "NO EVIDENCE";
  $("event-detail").textContent = "Measured markers only. CPU residency, preemption intervals and kernel states are unknown.";
  if (state.solution) renderCanvas();
}

function canPlayCase() {
  return state.events.length && Playback.complete(state.latestResult) &&
    Playback.ready(representativeTrial(caseBatch(state.latestResult, state.selectedCase)));
}

function schematicEvent() {
  if (state.resultStale || !canPlayCase()) return null;
  return state.events[state.selectedEvent];
}

function loadCaseTimeline(caseId, caseChange = false) {
  const batch = caseBatch(state.latestResult, caseId);
  const trial = representativeTrial(batch);
  if (!trial?.native_events?.length) { clearTimeline(); return; }
  state.events = trial.native_events;
  state.selectedEvent = 0;
  const trialLabel = batch.trials.length > 1 ? ` · Trial ${trial.trial} of ${batch.trials.length}` : "";
  state.eventRunLabel = `${caseId.replaceAll("_", " ")}${trialLabel}${state.resultStale ? " · Earlier design revision" : ""}`;
  renderTimeline();
  state.playback.open(canPlayCase() ? state.events : [], state.eventRunLabel, false, { caseChange });
}

function markerClass(event) {
  if (event.event.includes("ERROR")) return "error";
  if (event.event.startsWith("MUTEX") || event.event.startsWith("RESOURCE")) return "mutex";
  if (event.event.startsWith("IPC") || event.event.startsWith("MESSAGE") || event.event.includes("CHANNEL")) return "ipc";
  if (event.event.includes("COMPLETE")) return "complete";
  return "";
}

function renderTimeline() {
  const events = state.events;
  if (!events.length) { clearTimeline(); return; }
  Playback.setRecorderAvailable(true);
  const root = $("event-lanes"); root.replaceChildren();
  const workerEvents = new Map();
  events.forEach((event, index) => {
    if (!workerEvents.has(event.worker_id)) workerEvents.set(event.worker_id, []);
    workerEvents.get(event.worker_id).push([event, index]);
  });
  state.eventMarkers = [];
  const minimum = Math.min(...events.map(event => event.t_ns));
  const maximum = Math.max(...events.map(event => event.t_ns));
  const duration = Math.max(1, maximum - minimum);
  workerEvents.forEach((entries, workerId) => {
    const lane = node("div", "event-lane"); lane.append(node("span", "event-lane-name", workerId));
    const track = node("div", "event-track");
    entries.forEach(([event, index]) => {
      const marker = node("button", `event-marker ${markerClass(event)}${index === state.selectedEvent ? " selected" : ""}`);
      marker.type = "button";
      marker.dataset.eventIndex = String(index);
      marker.style.left = `${Math.max(0, Math.min(100, (event.t_ns - minimum) / duration * 100))}%`;
      marker.title = `${event.event} / ${workerId} / op ${event.operation_index}`;
      marker.setAttribute("aria-label", `${event.event}, ${workerId}, operation ${event.operation_index}`);
      marker.dataset.eventName = event.event;
      marker.dataset.eventWorker = event.worker_id;
      marker.addEventListener("click", () => inspectEvent(index));
      state.eventMarkers[index] = marker;
      track.append(marker);
    });
    lane.append(track); root.append(lane);
  });
  const scrubber = $("event-scrubber"); scrubber.disabled = false; scrubber.min = "0";
  scrubber.max = String(events.length - 1); scrubber.value = String(state.selectedEvent);
  selectEvent(state.selectedEvent);
  Training.highlightEvents();
}

function selectEvent(index, inspected = false) {
  if (!state.events.length) return;
  if (inspected) stopPlayback();
  state.eventMarkers[state.selectedEvent]?.classList.remove("selected");
  state.selectedEvent = Math.max(0, Math.min(state.events.length - 1, index));
  state.eventMarkers[state.selectedEvent]?.classList.add("selected");
  const event = state.events[state.selectedEvent];
  $("event-scrubber").value = String(state.selectedEvent);
  $("event-counter").textContent = `EVENT ${state.selectedEvent + 1} / ${state.events.length}`;
  const detail = `${event.event} / ${event.worker_id} / op ${event.operation_index} / t=${event.t_ns} ns / base P${event.requested_priority} / observed P${event.actual_priority} / ${event.detail}`;
  $("event-detail").textContent = detail;
  $("event-detail").title = `${state.eventRunLabel} · application-instrumented event, not kernel trace`;
  if (inspected && schematicEvent() && findWorker(event.worker_id) && !state.practice) {
    const workerChanged = state.selected?.type !== "worker" || state.selected.id !== event.worker_id;
    state.selected = { id: event.worker_id, type: "worker" };
    if (workerChanged) renderInspector();
  }
  if (canPlayCase()) {
    $("connections").replaceChildren();
    drawConnections(new Map(currentObjects().map(item => [item.id, item])));
    paintSchematic();
    if (inspected && !state.resultStale) Training.signal(`event:${event.event}:${event.worker_id}`);
  }
}

function inspectEvent(index) {
  if (!state.playback.seek(index)) selectEvent(index, true);
}

function paintSchematic() {
  const event = schematicEvent();
  for (const component of $("canvas-nodes").children) {
    const active = event && [event.worker_id, event.resource_id, event.endpoint_id].includes(component.dataset.id);
    component.classList.toggle("event-highlight", Boolean(active));
    component.querySelector(".schematic-readout")?.remove();
    if (active && component.dataset.kind === "worker" && event.operation_index >= 0) {
      const op = findWorker(event.worker_id)?.operations[event.operation_index];
      if (op) component.append(node("span", "schematic-readout",
        `${event.operation_index + 1} · ${op.op.replaceAll("_", " ")}`));
    }
  }
  document.querySelectorAll(".operation-card").forEach(card => card.classList.toggle("selected-operation",
    Boolean(event && state.selected?.id === event.worker_id && Number(card.dataset.operationIndex) === event.operation_index)));
  if (!canPlayCase()) return;
  const captured = state.events[state.selectedEvent];
  const prefix = state.events.slice(0, state.selectedEvent + 1);
  const relation = captured.resource_id ? { name: captured.resource_id, mutex: true,
    matches: item => item.resource_id === captured.resource_id } :
    captured.endpoint_id ? { name: captured.endpoint_id } : null;
  const operation = event && findWorker(event.worker_id)?.operations[event.operation_index];
  const frame = Playback.describe(captured, prefix, relation, operation
    ? `Operation ${event.operation_index + 1} · ${operation.op.replaceAll("_", " ")}` : null);
  if (event?.event === "OP_START" && event.operation_index === 0 &&
      prefix.some(item => item.worker_id === event.worker_id && item.event === "DEPENDENCY_WAIT")) {
    frame.detail += "  /  Dependency fulfilled before this start (derived)";
  }
  if (event?.event === "OP_START" && operation?.input_id) {
    const input = state.assignment.input_cases.find(item => item.id === state.selectedCase)
      ?.inputs.find(item => item.id === operation.input_id);
    if (input) frame.detail += `  /  Trusted input ${input.id.replaceAll("_", " ")} · ${operation.field
      ? `${operation.field} ${input[operation.field]}` : `${input.start}–${input.end}`}`;
  }
  const publications = new Map();
  for (const item of prefix) if (item.event === "FUNCTIONAL_OUTPUT") {
    const entry = publications.get(item.detail) || [];
    entry.push(item.value_text || String(item.value));
    publications.set(item.detail, entry);
  }
  const trial = representativeTrial(caseBatch(state.latestResult, state.selectedCase));
  const evaluation = state.selectedEvent === state.events.length - 1
    ? trial?.objectives?.find(item => item.type === "functional_outputs") : null;
  const outputs = [...publications].map(([id, readings]) => {
    const expected = evaluation?.expected_text?.[id] ?? String(evaluation?.expected?.[id]);
    const wrong = evaluation && (readings.length !== 1 || (evaluation.expected_text?.[id] !== undefined ||
      Number.isSafeInteger(evaluation.expected?.[id])) && readings[0] !== expected);
    return { label: id.replaceAll("_", " "), value: readings.join(", "), review: Boolean(wrong) };
  });
  if (evaluation) for (const id of Object.keys(evaluation.expected)) {
    if (!publications.has(id)) outputs.push({ label: id.replaceAll("_", " "), value: "Missing", review: true });
  }
  state.playback?.display(frame, state.selectedEvent, outputs);
}

function stopPlayback() { state.playback?.pause(); }

function openDialog(id) { $(id).showModal(); }

function evaluationAvailable() {
  return !state.jobStarting && (state.evaluationError || (!isActiveJob(state.activeJob) && !!state.latestResult));
}

function showEvaluation() {
  Playback.openEvaluation({
    available: evaluationAvailable(),
    certify: !state.evaluationError && !state.practice && !state.latestResult?.practice &&
      Playback.complete(state.latestResult),
    pause: stopPlayback,
  });
}

function updateCampaignActions(result, stale = false) {
  const certified = !stale && result?.certified === true && Playback.complete(result);
  const finale = state.campaign.find(item => item.puzzle_id === state.assignmentId)?.section === "final_assignment";
  $("evaluation-next-order").hidden = !certified;
  $("evaluation-ending").hidden = !(certified && finale && state.campaignFinished);
}

async function leaveWorkspace(url) {
  if (state.leaving) return false;
  if (state.jobStarting || isActiveJob(state.activeJob)) {
    showToast("Wait for the native job to finish or cancel it before leaving.");
    return false;
  }
  state.leaving = true;
  try {
    while (state.dirty && !state.practice) await persistDraft();
    location.assign(url);
    return true;
  } catch (error) {
    state.leaving = false;
    showToast(`Could not save the draft. ${error.message}`);
    return false;
  }
}

function bindEvents() {
  state.playback = Playback.mount(selectEvent, $("evaluation-dialog"), $("result-case-select"), showEvaluation);
  Playback.bindEvaluation(showEvaluation);
  CampaignNavigation.bindLeave(leaveWorkspace);
  $("add-worker").addEventListener("click", addWorker);
  $("add-endpoint").addEventListener("click", addEndpoint);
  $("add-resource").addEventListener("click", addResource);
  $("delete-component").addEventListener("click", deleteSelected);
  $("undo-button").addEventListener("click", undo);
  $("redo-button").addEventListener("click", redo);
  $("arrange-canvas").addEventListener("click", arrangeCanvas);
  $("save-button").addEventListener("click", saveDraft);
  $("load-button").addEventListener("click", loadSaved);
  $("reset-button").addEventListener("click", resetDesign);
  $("run-button").addEventListener("click", () => startNative("run"));
  $("case-select").addEventListener("change", renderCaseInputs);
  $("certify-button").addEventListener("click", () => startNative("certify"));
  $("cancel-button").addEventListener("click", cancelNative);
  $("reference-button").addEventListener("click", () => openDialog("reference-dialog"));
  $("handbook-button").addEventListener("click", () => openDialog("handbook-dialog"));
  $("show-full-result").addEventListener("click", () => openDialog("results-dialog"));
  document.querySelectorAll(".close-modal").forEach(button => button.addEventListener("click", () => button.closest("dialog").close()));
  document.querySelectorAll("dialog:not([data-work-order])").forEach(dialog => dialog.addEventListener("click", event => {
    if (event.target === dialog) dialog.close();
  }));
  $("event-scrubber").addEventListener("input", event => inspectEvent(Number(event.target.value)));
  $("result-case-select").addEventListener("change", event => {
    state.selectedCase = event.target.value; loadCaseTimeline(state.selectedCase, true);
  });
  $("campaign-select").addEventListener("change", async event => {
    const target = state.campaign.find(item => item.puzzle_id === event.target.value);
    if (!target?.available || !(await leaveWorkspace(CampaignNavigation.route(target)))) renderCampaignNavigation();
  });
  $("personal-records").addEventListener("click", async event => {
    const button = event.target.closest("[data-record-metric]");
    if (!button) return;
    if (state.dirty && !window.confirm("Replace the unsaved draft with this certified personal-record design?")) return;
    try {
      const record = await request(`/api/v2/records/${encodeURIComponent(state.assignmentId)}/${encodeURIComponent(button.dataset.recordMetric)}`);
      state.solution = record.solution;
      state.layout = { schema_version: 1, positions: {} };
      state.history = []; state.redo = []; state.selected = null;
      state.dirty = true; state.saved = false; state.resultStale = Boolean(state.latestResult);
      state.designHash = null;
      await validateDesign();
      renderAll();
      showToast(`Restored certified record for ${RECORD_LABELS[record.metric] || record.metric}. Save it as a new draft to keep it.`);
    } catch (error) { showToast(`RECORD RESTORE FAILED / ${error.message}`); }
  });
  document.addEventListener("keydown", event => {
    if (!event.ctrlKey || event.altKey || event.target.closest("input, select, textarea, [contenteditable='true']")) return;
    const key = event.key.toLowerCase();
    if (key === "z" && event.shiftKey || key === "y") {
      event.preventDefault(); redo();
    } else if (key === "z") {
      event.preventDefault(); undo();
    } else if (key === "s") {
      event.preventDefault(); saveDraft();
    }
  });
  setInterval(() => { $("clock").textContent = new Date().toLocaleTimeString([], { hour12: false }); }, 1000);
  setInterval(syncSafetyState, 1500);
}

Training.mount();
WorkOrders.mount();
bindEvents();
loadWorkspace();
