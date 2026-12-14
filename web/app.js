"use strict";

const state = {
  campaign: [], puzzle: null, solution: null, available: false, selectedWorker: null,
  validation: { valid: false, constraints: [] }, activeJob: null, currentResult: null,
  liveResult: null, previousResult: null, resultMode: null, recording: false, recordingOrigin: null,
  trials: [], events: [], selectedEvent: -1, target: null, playback: null, verifiedRecording: false,
  validationTimer: null, busy: false, draftRevision: 0, assignmentRequest: 0,
  eventMarkers: [], evaluationAvailable: false,
  savedChanges: null, leaving: false,
};

const $ = (id) => document.getElementById(id);
const make = (tag, className = "", text = null) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
};

async function request(path, options = {}) {
  const response = await fetch(path, {
    cache: "no-store",
    ...options,
    headers: { ...(options.body ? { "Content-Type": "application/json" } : {}), ...(options.headers || {}) }
  });
  let payload;
  try { payload = await response.json(); }
  catch { throw new Error(`Local service returned HTTP ${response.status}.`); }
  if (!response.ok) {
    const detail = payload.details && Array.isArray(payload.details)
      ? payload.details.filter(item => !item.passed).map(item => item.description).join(" ") : "";
    throw new Error([payload.error || `HTTP ${response.status}`, detail].filter(Boolean).join(" "));
  }
  return payload;
}

function showToast(message) {
  const toast = $("toast");
  toast.textContent = message;
  toast.classList.add("visible");
  clearTimeout(showToast.timeout);
  showToast.timeout = setTimeout(() => toast.classList.remove("visible"), 2800);
}

function setBusy(value) {
  state.busy = value;
  const hasPuzzle = Boolean(state.puzzle);
  const canEdit = hasPuzzle && state.available && !value && !state.recording;
  document.querySelectorAll(".parameter-control").forEach(control => { control.disabled = !canEdit; });
  $("run-button").disabled = !canEdit || !state.validation.valid;
  $("certify-button").disabled = !canEdit || !state.validation.valid;
  $("open-evaluation").disabled = value || !state.evaluationAvailable;
  $("cancel-button").disabled = !value;
  $("save-button").disabled = !hasPuzzle || value || state.recording;
  $("load-button").disabled = !hasPuzzle || value || state.recording;
  $("reset-button").disabled = !hasPuzzle || value || state.recording;
  $("case-select").disabled = !hasPuzzle || value || state.recording;
  $("refresh-target").disabled = value;
  $("leave-recording").hidden = !state.recording;
}

function campaignLabel(assignment) {
  if (assignment.completed) return "CERTIFIED";
  if (assignment.available) return assignment.has_saved_solution ? "SAVED DESIGN" : "AVAILABLE";
  return "LOCKED ORDER";
}

function chooseCampaignOrder(puzzleId) {
  if (state.busy) return false;
  const assignment = campaignFor(puzzleId);
  if (!assignment?.available) return false;
  if (assignment.engine_version === 2) {
    void leaveWorkspace(CampaignNavigation.route(assignment));
  } else if (state.recording && state.recordingOrigin?.puzzle.puzzle_id === puzzleId) {
    returnToDesign();
  } else if (state.recording || state.puzzle?.puzzle_id !== puzzleId) {
    void leaveWorkspace(CampaignNavigation.route(assignment));
  }
  return true;
}

async function refreshCampaign() {
  const payload = await request("/api/campaign");
  state.campaign = payload.assignments || [];
  const list = $("campaign-list");
  list.replaceChildren();
  list.dataset.section = "";
  for (const assignment of state.campaign) {
    const section = assignment.section === "field_contracts" ? "FIELD CONTRACTS"
      : assignment.section === "customer_work_orders" ? "CUSTOMER WORK ORDERS" : "ENGINEER COMMISSIONING";
    if (list.dataset.section !== section) {
      list.append(make("div", "campaign-section-label", section));
      list.dataset.section = section;
    }
    const button = make("button", `campaign-entry${assignment.completed ? " completed" : ""}${assignment.available ? "" : " locked"}`);
    button.type = "button";
    button.dataset.puzzle = assignment.puzzle_id;
    const number = make("span", "order-number", String(assignment.campaign_order).padStart(2, "0"));
    const details = make("span");
    details.append(make("span", "campaign-name", assignment.title));
    details.append(make("span", "campaign-sub", campaignLabel(assignment)));
    button.append(number, details, make("span", "campaign-mark", assignment.completed ? "✓" : assignment.available ? "›" : "·"));
    const current = state.puzzle?.puzzle_id === assignment.puzzle_id;
    button.classList.toggle("current", current);
    if (current) button.setAttribute("aria-current", "step");
    button.addEventListener("click", () => chooseCampaignOrder(assignment.puzzle_id));
    list.append(button);
  }
  const qualification = $("qualification-button");
  if (qualification) {
    const trainingOrders = state.campaign.filter(item =>
      ["engineer_commissioning", "customer_work_orders"].includes(item.section));
    qualification.hidden = trainingOrders.length < 6 || !trainingOrders.every(item => item.completed);
  }
  if (state.puzzle) updateAssignmentStamp();
}

async function selectAssignment(puzzleId, preserveResult = false) {
  if (state.busy) return;
  const requestId = ++state.assignmentRequest;
  try {
    const data = await request(`/api/assignments/${encodeURIComponent(puzzleId)}`);
    if (requestId !== state.assignmentRequest || state.busy) return;
    clearTimeout(state.validationTimer);
    state.draftRevision += 1;
    state.puzzle = data.puzzle;
    if (!preserveResult) history.replaceState(null, "", `/?assignment=${encodeURIComponent(puzzleId)}`);
    state.solution = data.solution;
    if (!preserveResult) {
      state.savedChanges = JSON.stringify(data.solution.changes);
      CampaignNavigation.remember(puzzleId);
    }
    state.available = data.available;
    state.selectedWorker = state.puzzle.initial_system_configuration.workers[0]?.id || null;
    state.validation = { valid: false, constraints: [] };
    if (!preserveResult) {
      state.currentResult = null;
      state.recording = false;
      state.recordingOrigin = null;
      state.resultMode = null;
    }
    WorkOrders.present(WorkOrders.commissioning(state.puzzle), { available: data.available,
      previouslyUsed: data.completed || data.has_saved_solution || Training.hasProgress(puzzleId),
      reviewOnly: preserveResult });
    renderAssignment();
    WorkOrders.open({ automatic: true });
    await validateDraft();
    await refreshCampaign();
    return true;
  } catch (error) {
    showToast(error.message);
  }
}

function renderAssignment() {
  const puzzle = state.puzzle;
  if (!puzzle) return;
  $("assignment-order").textContent = `ORDER ${String(puzzle.campaign_order).padStart(2, "0")}`;
  $("assignment-title").textContent = puzzle.title;
  $("evaluation-order").textContent = puzzle.title;
  $("certify-description").textContent = `Certification tests this design against all ${puzzle.evaluation_cases.length} cases.`;
  $("technical-explanation").textContent = puzzle.technical_explanation;
  updateAssignmentStamp();

  const cases = $("case-select");
  cases.replaceChildren();
  for (const item of puzzle.evaluation_cases) {
    const option = make("option", "", item.title);
    option.value = item.case_id;
    cases.append(option);
  }
  renderSchematic();
  renderInspector();
  renderResult(null);
  clearTimeline();
  if (state.campaign.some(item => item.completed)) state.playback.reveal();
  setBusy(false);
  $("run-button").disabled = !state.available || !state.validation.valid;
  $("certify-button").disabled = !state.available || !state.validation.valid;
  Training.setContext({ id: puzzle.puzzle_id, established: CampaignNavigation.established(state.campaign),
    available: state.available }, {
    navigate(id) {
      const assignment = campaignFor(id);
      if (assignment?.available) void leaveWorkspace(CampaignNavigation.route(assignment));
    },
    handbook: () => WorkOrders.open({ notes: true }),
  });
}

function campaignFor(puzzleId) {
  return state.campaign.find(item => item.puzzle_id === puzzleId);
}

function updateAssignmentStamp() {
  if (!state.puzzle) return;
  const completed = campaignFor(state.puzzle.puzzle_id)?.completed === true;
  const stamp = $("assignment-stamp");
  stamp.textContent = completed ? "Certified" : state.available ? "Open order" : "Locked order";
  stamp.classList.toggle("completed", completed);
}

function parameterValue(parameter) {
  const changes = state.recording && state.currentResult?.solution?.changes
    ? state.currentResult.solution.changes : state.solution.changes;
  return Object.prototype.hasOwnProperty.call(changes, parameter.id)
    ? changes[parameter.id] : parameter.initial;
}

function workerPriority(worker) {
  const parameter = state.puzzle.editable_parameters.find(item => item.path === `workers.${worker.id}.priority`);
  return parameter ? parameterValue(parameter) : worker.priority;
}

function workerPolicy(worker) {
  const parameter = state.puzzle.editable_parameters.find(item => item.path === `workers.${worker.id}.scheduling_policy`);
  return parameter ? parameterValue(parameter) : worker.scheduling_policy;
}

function renderSchematic() {
  const puzzle = state.puzzle;
  const container = $("schematic");
  container.replaceChildren();
  const roles = { holder: "Resource holder", waiter: "Resource user",
    server: "Service process", client: "Client process", competitor: "Worker thread" };
  puzzle.initial_system_configuration.workers.forEach((worker, index) => {
    const node = make("button", `worker-node${state.selectedWorker === worker.id ? " selected" : ""}`);
    node.type = "button";
    node.dataset.worker = worker.id;
    node.setAttribute("aria-label", `Inspect ${Training.workerName(worker.id)}`);
    node.append(make("span", "worker-index", `W${String(index + 1).padStart(2, "0")}`));
    node.append(make("span", "worker-id", Training.workerName(worker.id)));
    node.append(make("span", "worker-role", roles[worker.role] || "Worker"));
    const priority = make("span", "worker-priority");
    priority.append(make("span", "", `P${workerPriority(worker)}`));
    priority.append(make("small", "", workerPolicy(worker).replace("SCHED_", "")));
    node.append(priority);
    node.addEventListener("click", () => {
      state.selectedWorker = worker.id;
      renderSchematic();
      renderInspector();
      if (!state.recording) Training.signal(`worker:${worker.id}`);
      Training.render();
    });
    container.append(node);
  });
  renderRelationships();
  if (canPlayTrial()) paintSchematic(state.events[state.selectedEvent]);
  const locked = puzzle.locked_parameters.map(item => `${item.path} = ${JSON.stringify(item.value)}`);
  $("system-locked").textContent = locked.length ? `LOCKED / CUSTOMER-SPECIFIED · ${locked.join("  ·  ")}` : "No locked parameters.";
}

function renderRelationships() {
  const workers = state.puzzle.initial_system_configuration.workers;
  const root = $("relationships");
  root.replaceChildren();
  const mutexUsers = [];
  const ipcServers = [];
  const ipcClients = [];
  for (const worker of workers) {
    for (const operation of worker.operations) {
      if (operation.op.startsWith("mutex_")) mutexUsers.push({ worker, resource: operation.resource });
      if (operation.op === "ipc_receive" || operation.op === "ipc_reply") ipcServers.push({ worker, channel: operation.channel });
      if (operation.op === "ipc_send") ipcClients.push({ worker, channel: operation.channel });
    }
  }
  const resources = new Map();
  for (const item of mutexUsers) {
    const current = resources.get(item.resource) || new Set();
    current.add(item.worker.id);
    resources.set(item.resource, current);
  }
  for (const [resource, users] of resources) {
    const link = make("div", "relationship mutex", `Mutex · ${[...users].map(Training.workerName).join(" ↔ ")}`);
    link.dataset.resource = resource;
    root.append(link);
  }
  for (const client of ipcClients) {
    const server = ipcServers.find(item => item.channel === client.channel);
    if (server) {
      const link = make("div", "relationship", `Message channel · ${Training.workerName(client.worker.id)} ↔ ${Training.workerName(server.worker.id)}`);
      link.dataset.channel = client.channel;
      root.append(link);
    }
  }
  for (const worker of workers) {
    for (const dependency of worker.depends_on) {
      root.append(make("div", "relationship", `START DEPENDENCY / ${dependency} → ${worker.id}`));
    }
  }
  if (!root.childElementCount) root.append(make("div", "relationship", "SYNCHRONIZATION / release gate and bounded CPU contention"));
}

function renderInspector() {
  const puzzle = state.puzzle;
  if (!puzzle) return;
  const worker = puzzle.initial_system_configuration.workers.find(item => item.id === state.selectedWorker);
  $("inspector-heading").textContent = worker ? Training.workerName(worker.id) : "System settings";
  const root = $("parameters");
  root.replaceChildren();
  const relevant = puzzle.editable_parameters.filter(parameter => {
    if (parameter.path === null || parameter.path.startsWith("options.")) return true;
    return worker && parameter.path.startsWith(`workers.${worker.id}.`);
  });
  for (const parameter of relevant) {
    const row = make("label", "parameter-row");
    const text = make("span", "parameter-label");
    if (parameter.path === null || parameter.path.startsWith("options.")) {
      text.append(make("span", "parameter-global", "SYSTEM-WIDE / "));
    }
    text.append(make("span", "", parameter.id.replaceAll("_", " ").toUpperCase()));
    text.append(make("span", "parameter-description", parameter.description));
    let control;
    const value = parameterValue(parameter);
    if (parameter.type === "boolean" || parameter.type === "enum") {
      control = make("select", "parameter-control");
      const values = parameter.values || [];
      for (const choice of values) {
        const option = make("option", "", String(choice));
        option.value = String(choice);
        option.selected = choice === value;
        control.append(option);
      }
      control.addEventListener("change", () => setParameter(parameter, control.value));
    } else {
      control = make("input", "parameter-control");
      control.type = "number";
      control.step = "1";
      if (Number.isInteger(parameter.minimum)) control.min = String(parameter.minimum);
      if (Number.isInteger(parameter.maximum)) control.max = String(parameter.maximum);
      control.value = String(value);
      control.setAttribute("aria-label", parameter.id);
      control.addEventListener("input", () => setParameter(parameter, control.value));
    }
    control.dataset.parameter = parameter.id;
    control.disabled = !state.available || state.busy;
    row.append(text, control);
    root.append(row);
  }
  if (!relevant.length) root.append(make("div", "validation-box", "No editable settings for this worker. Select another worker or a system-wide control."));
  const locked = puzzle.locked_parameters.filter(item => worker && item.path.startsWith(`workers.${worker.id}.`));
  for (const item of locked) {
    const row = make("div", "parameter-row locked-parameter");
    const label = make("span", "parameter-label");
    label.append(make("span", "", item.path.split(".").slice(2).join(".").replaceAll("_", " ").toUpperCase()));
    label.append(make("span", "parameter-description", item.reason));
    row.append(label, make("span", "locked-value", `LOCKED · ${JSON.stringify(item.value)}`));
    root.append(row);
  }
  setBusy(state.busy);
}

function setParameter(parameter, rawValue) {
  stopPlayback();
  if (state.events.length) $("capture-source").textContent = "Previous configuration · captured values";
  state.draftRevision += 1;
  state.validation = { valid: false, constraints: [] };
  clearTimeout(state.validationTimer);
  let value = rawValue;
  if (parameter.type === "integer") {
    value = rawValue === "" ? "" : Number(rawValue);
    if (!Number.isInteger(value)) {
      showValidation(false, "Enter a whole-number parameter value.");
      return;
    }
  } else if (parameter.type === "boolean") value = rawValue === "true";
  if (value === parameter.initial) delete state.solution.changes[parameter.id];
  else state.solution.changes[parameter.id] = value;
  Training.signal(`parameter:${parameter.id}:${value}`);
  renderSchematic();
  showValidation(null, "Checking configuration against assignment constraints…");
  state.validationTimer = setTimeout(validateDraft, 180);
}

function showValidation(valid, message, constraints = []) {
  const box = $("validation");
  box.className = `validation-box${valid === true ? " valid" : valid === false ? " invalid" : ""}`;
  const failed = constraints.filter(item => !item.passed).map(item => item.description);
  box.textContent = failed.length ? failed.join(" ") : message;
  setBusy(state.busy);
  if (!state.busy && !state.recording) {
    $("run-button").disabled = !state.available || valid !== true;
    $("certify-button").disabled = !state.available || valid !== true;
  }
}

async function validateDraft() {
  if (!state.puzzle || !state.solution) return;
  const revision = state.draftRevision;
  try {
    const result = await request("/api/solutions/validate", {
      method: "POST",
      body: JSON.stringify({ puzzle_id: state.puzzle.puzzle_id, changes: state.solution.changes })
    });
    if (revision !== state.draftRevision || state.recording) return;
    state.validation = result;
    showValidation(result.valid, result.valid ? "Configuration is inside the engineering envelope." : "Configuration needs adjustment.", result.constraints);
  } catch (error) {
    if (revision !== state.draftRevision || state.recording) return;
    state.validation = { valid: false, constraints: [] };
    showValidation(false, error.message);
  }
}

async function saveSolution() {
  try {
    await persistSolution(state.puzzle, state.solution);
    showToast("Draft saved.");
    await refreshCampaign();
  } catch (error) { showToast(error.message); }
}

async function persistSolution(puzzle, solution) {
  const changes = JSON.stringify(solution.changes);
  await request("/api/solutions/save", {
    method: "POST",
    body: JSON.stringify({ puzzle_id: puzzle.puzzle_id, changes: solution.changes }),
  });
  state.savedChanges = changes;
}

async function leaveWorkspace(url) {
  if (state.leaving) return;
  if (state.busy) { showToast("Wait for the QNX run to finish, or cancel it, before leaving."); return; }
  const { puzzle, solution, available } = state.recordingOrigin || state;
  state.leaving = true;
  try {
    while (available && JSON.stringify(solution.changes) !== state.savedChanges) {
      await persistSolution(puzzle, solution);
    }
    location.assign(url);
  } catch (error) {
    state.leaving = false;
    showToast(`Could not save the draft. ${error.message}`);
  }
}

async function loadSolution() {
  const revision = state.draftRevision;
  try {
    const data = await request(`/api/solutions/${encodeURIComponent(state.puzzle.puzzle_id)}`);
    if (revision !== state.draftRevision || state.busy) return;
    clearTimeout(state.validationTimer);
    state.draftRevision += 1;
    state.solution = data.solution;
    state.savedChanges = JSON.stringify(data.solution.changes);
    renderSchematic();
    renderInspector();
    await validateDraft();
    showToast(data.saved ? "Draft loaded." : "No saved draft. Restored the starter design.");
  } catch (error) { showToast(error.message); }
}

async function resetAssignment() {
  if (!confirm("Reset this Work Order? This clears its completion and any later campaign progress.")) return;
  try {
    await request("/api/solutions/reset", {
      method: "POST", body: JSON.stringify({ puzzle_id: state.puzzle.puzzle_id })
    });
    state.currentResult = null;
    state.liveResult = null;
    state.previousResult = null;
    showToast("Work Order reset. Later campaign progress was cleared.");
    await refreshCampaign();
    await selectAssignment(state.puzzle.puzzle_id);
  } catch (error) { showToast(error.message); }
}

async function updateTarget() {
  $("target-title").textContent = "TARGET STATUS / CHECKING";
  try {
    const target = await request("/api/target");
    state.target = target;
    const ready = target.state === "READY" && target.identity?.verified_qnx_8_0;
    $("target-light").className = `status-light ${ready ? "status-ready" : "status-down"}`;
    $("target-title").textContent = ready ? "TARGET STATUS / VERIFIED" : "TARGET STATUS / UNAVAILABLE";
    $("target-message").textContent = target.message;
    $("target-identity").textContent = ready
      ? `${target.identity.sysname} ${target.identity.release} · QNX 8.0 VERIFIED`
      : "NO VERIFIED TARGET";
    $("setup-message").classList.toggle("hidden", ready);
  } catch (error) {
    state.target = { state: "UNAVAILABLE" };
    $("target-light").className = "status-light status-down";
    $("target-title").textContent = "TARGET STATUS / UNAVAILABLE";
    $("target-message").textContent = "Couldn’t check the QNX target. Try refreshing target status.";
    $("target-identity").textContent = "NO VERIFIED TARGET";
    $("setup-message").classList.remove("hidden");
  }
}

async function startNative(mode) {
  if (!state.puzzle || !state.validation.valid || state.busy || state.recording) return;
  $("evaluation-dialog").close();
  $("toast").classList.remove("visible");
  state.previousResult = state.liveResult;
  state.currentResult = null;
  renderResult(null);
  setBusy(true);
  state.playback.setProcessing("Preparing the native workload");
  $("job-state").textContent = mode === "run" ? "Running one case" : "Testing all required cases";
  try {
    const body = {
      puzzle_id: state.puzzle.puzzle_id,
      changes: state.solution.changes
    };
    if (mode === "run") body.case_id = $("case-select").value;
    const job = await request(mode === "run" ? "/api/run" : "/api/certify", {
      method: "POST", body: JSON.stringify(body)
    });
    state.activeJob = job.job_id;
    GameAudio.effect("native_run_start");
    $("result-provenance").textContent = mode === "run" ? "PROVISIONAL / ONE CASE" : "CERTIFICATION / ALL CASES";
    await pollJob(job.job_id, mode);
  } catch (error) {
    state.playback.setProcessing(null);
    clearTimeline();
    const started = Boolean(state.activeJob);
    if (started) GameAudio.effect("infrastructure_warning");
    $("job-state").textContent = started ? "Run status unavailable" : "Run could not start";
    $("result-provenance").textContent = "No engineering verdict";
    unavailableEvaluation(started ? "Native status unavailable" : "Native job could not start", error.message);
    setBusy(false);
    showEvaluation();
  }
}

async function pollJob(jobId, mode) {
  while (state.activeJob === jobId) {
    const job = await request(`/api/jobs/${jobId}`);
    $("job-state").textContent = `${job.state.toUpperCase()} / ${job.phase.toUpperCase()}`;
    if (["complete", "cancelled", "error"].includes(job.state)) {
      state.playback.setProcessing(null);
      state.activeJob = null;
      let playResult;
      let announce = () => { if (job.state !== "cancelled") GameAudio.effect("infrastructure_warning"); };
      if (job.result) {
        state.currentResult = job.result;
        state.liveResult = job.result;
        state.recording = false;
        state.resultMode = mode === "certify" ? "CERTIFY" : "RUN";
        $("result-provenance").textContent = job.result.cancelled
          ? "CANCELLED / NO CAMPAIGN CREDIT"
          : mode === "certify" ? "NATIVE CERTIFICATION / TARGET VERIFIED PER JOB"
            : "NATIVE RUN / PROVISIONAL OBJECTIVES";
        const previousCampaign = state.campaign;
        await refreshCampaign().catch(error => showToast(error.message));
        renderResult(job.result, state.resultMode);
        const complete = Playback.complete(job.result);
        const certified = mode === "certify" && complete && job.result.overall_result === "PASS" &&
          campaignFor(job.puzzle_id)?.completed;
        announce = () => GameAudio.result(job.result, complete, certified);
        const advanceGuide = () => {
          if (mode !== "certify" || campaignFor(job.puzzle_id)?.completed) Training.nativeResult(job);
        };
        const deferGuide = canPlayTrial() && (mode === "certify" || Training.goal() === "passed");
        if (!deferGuide) advanceGuide();
        if (canPlayTrial()) playResult = () => state.playback.open(state.events, trialSource(), true, {
          key: `${job.puzzle_id}/${state.trials[Number($("trial-select").value)].caseId}`,
          onVerdict: () => {
            if (deferGuide) advanceGuide();
            announce();
            showEvaluation();
          },
        });
        if (mode === "certify" && Playback.complete(job.result) && job.result.overall_result === "PASS" &&
            state.campaign.find(item => item.puzzle_id === state.puzzle.puzzle_id)?.completed) {
          CampaignNavigation.certificationCues(previousCampaign, state.campaign);
          const next = state.campaign.find(item =>
            item.campaign_order > state.puzzle.campaign_order && item.available && !item.completed);
          const note = $("result-summary").querySelector(".outcome-note");
          if (note && next) note.append(` · ${next.title} unlocked`);
          else if (note && state.campaign.length >= 6 && state.campaign.every(item => item.completed)) {
            note.append(" · Axiom engineering qualification complete");
          }
        }
        void updateTarget();
      } else {
        clearTimeline();
        renderResult(null);
        unavailableEvaluation("No engineering verdict", job.message || "The native job did not return a result.");
        $("result-provenance").textContent = "No engineering verdict";
      }
      setBusy(false);
      if (playResult) playResult();
      else { announce(); showEvaluation(); }
      showToast(job.message || "QNX run finished.");
      return;
    }
    state.playback.setProcessing(job.phase || "Running on QNX");
    setBusy(true);
    await new Promise(resolve => setTimeout(resolve, 600));
  }
}

async function cancelNative() {
  if (!state.activeJob) return;
  try {
    await request("/api/cancel", { method: "POST", body: "{}" });
    $("job-state").textContent = "CANCELLING / WAITING FOR CLEANUP VERIFICATION";
    state.playback.setProcessing("Cancelling and verifying cleanup");
    $("cancel-button").disabled = true;
  } catch (error) { showToast(error.message); }
}

function renderResult(result, mode = state.resultMode) {
  $("evaluation-next-order").hidden = true;
  const objectiveRoot = $("objectives");
  const diagnostics = $("diagnostics");
  document.body.toggleAttribute("data-native-issue", Boolean(result && !Playback.complete(result)));
  setEvaluationAvailable(Boolean(result));
  $("comparison").classList.add("hidden");
  $("evaluation-dialog").querySelector(".evaluation-measurements").open = false;
  objectiveRoot.replaceChildren();
  diagnostics.replaceChildren();
  if (!result) {
    delete $("result-summary").dataset.verdict;
    $("result-summary").className = "result-summary";
    $("result-summary").textContent = "Run a case to check the customer’s requirements.";
    $("metrics").textContent = "No native measurement recorded.";
    $("compare-button").disabled = true;
    return;
  }
  const identity = result.target_identity;
  const identityVerified = identity?.verified_qnx_8_0 === true;
  const nativeVerified = result.native_execution === true && identityVerified;
  const trueCertification = mode === "CERTIFY" && !state.recording &&
    result.overall_result === "PASS" && result.evaluation_scope === "ALL_CASES" &&
    nativeVerified && result.cleanup_verified === true;
  $("evaluation-next-order").hidden = !trueCertification;
  const summary = $("result-summary");
  summary.dataset.verdict = trueCertification ? "CERTIFIED" : result.overall_result;
  summary.className = `result-summary status-${result.overall_result || "INCONCLUSIVE"}`;
  const identityLabel = identityVerified
    ? `${identity.sysname} ${identity.release} · ${result.recording ? "Original target verified" : Playback.complete(result) ? "Verified native execution" : "Target verified · Execution incomplete"}`
    : "No verified QNX target";
  const heading = trueCertification ? "Certified" : result.recording ? "Saved recording" : Playback.outcome(result);
  const credit = trueCertification ? "Work Order complete" : result.recording ? "Read-only · No campaign credit"
    : mode === "RUN" && result.overall_result === "PASS" ? "Provisional result · Certify all cases to complete this order" : "";
  Playback.presentOutcome(summary, heading, [credit, identityLabel].filter(Boolean).join(" · "));
  for (const objective of result.behavioral_objectives || []) {
    const row = make("div", "objective-row");
    const status = Playback.complete(result) ? objective.status || "INCONCLUSIVE" : "INCONCLUSIVE";
    row.append(make("span", `objective-status ${status}`, status === "INCONCLUSIVE" ? "No evidence" : status));
    const requirement = state.puzzle?.mandatory_objectives.find(item => item.id === objective.id)?.description;
    const statement = make("div", "objective-copy", requirement || objective.description);
    if (status === "FAIL") {
      const explanation = describeObjective(objective);
      if (explanation !== statement.textContent) statement.append(make("p", "objective-evidence", explanation));
    }
    row.append(statement);
    const testCase = state.puzzle?.evaluation_cases.find(item => item.case_id === objective.case_id);
    if (testCase) row.append(make("span", "objective-case", testCase.title));
    objectiveRoot.append(row);
  }
  const constraints = result.engineering_constraints || [];
  const repeatedDiagnostics = new Set((result.behavioral_objectives || []).filter(item => item.status === "FAIL")
    .map(item => item.diagnostic));
  const additionalDiagnostics = (result.diagnostics || []).filter(line => !repeatedDiagnostics.has(line));
  if (constraints.length || additionalDiagnostics.length) {
    const checks = make("details", "technical-checks");
    checks.open = constraints.some(constraint => !constraint.passed);
    checks.append(make("summary", "", "Design checks and diagnostics"));
    for (const constraint of constraints) {
      const row = make("div", "objective-row");
      const status = constraint.passed ? "PASS" : "FAIL";
      row.append(make("span", `objective-status ${status}`, status), make("span", "", constraint.description));
      checks.append(row);
    }
    for (const line of additionalDiagnostics) checks.append(make("p", "", line));
    diagnostics.append(checks);
  }
  if (result.infrastructure_error) {
    diagnostics.append(make("p", "", result.infrastructure_error));
  }
  if (result.cancelled) diagnostics.append(make("p", "", result.cleanup_verified
    ? "Run cancelled. Target cleanup verified."
    : "Target cleanup is unverified. Recover this run before retrying."));
  renderMetrics(result);
  setupResultTrials(result);
  $("compare-button").disabled = !state.previousResult;
}

function setEvaluationAvailable(available) {
  state.evaluationAvailable = available;
  $("open-evaluation").disabled = state.busy || !available;
}

function unavailableEvaluation(title, detail) {
  $("evaluation-next-order").hidden = true;
  const summary = $("result-summary");
  summary.dataset.verdict = "INFRASTRUCTURE_ERROR";
  Playback.presentOutcome(summary, title, detail);
  setEvaluationAvailable(true);
}

function showEvaluation() {
  Playback.openEvaluation({
    available: state.evaluationAvailable,
    certify: !state.recording && Playback.complete(state.currentResult),
    pause: stopPlayback,
  });
}

function describeObjective(objective) {
  let details = objective.diagnostic || objective.description || "The native evidence did not confirm this check.";
  if (details === `Required native evidence was not observed for ${objective.id}.`) {
    return "Check the Event recorder for the expected event.";
  }
  for (const worker of state.puzzle?.initial_system_configuration.workers || []) {
    details = details.replaceAll(new RegExp(`\\b${worker.id}\\b`, "g"), Training.workerName(worker.id));
  }
  return details.replaceAll("CPU_COMPLETE", "finished the work").replaceAll("MUTEX_ACQUIRED", "acquired the mutex")
    .replaceAll("MUTEX_ATTEMPT", "tried to lock the mutex").replaceAll("MUTEX_RELEASED", "released the mutex")
    .replaceAll("MESSAGE_REPLY", "sent the reply").replaceAll("IPC_COMPLETE", "received the reply");
}

function renderMetrics(result) {
  const root = $("metrics");
  root.replaceChildren();
  const rows = [];
  const metrics = result.performance_metrics || {};
  const timing = result.execution_timing?.cases || [];
  const add = (name, value) => rows.push([name, value]);
  const eventSpan = metrics.event_span_ns || {};
  if (eventSpan.median !== undefined) add("OBSERVED EVENT SPAN / MEDIAN", formatNs(eventSpan.median));
  const firstTrial = resultTrialAt(null, result);
  if (firstTrial?.completion_order?.length) add("COMPLETION ORDER", firstTrial.completion_order.join(" → "));
  add("NATIVE WORKER COUNT", state.puzzle?.initial_system_configuration.workers.length ?? "—");
  for (const observation of (firstTrial?.base_and_effective_priorities || []).slice(0, 6)) {
    add(`${observation.worker_id} / ${observation.event}`,
      `base ${observation.requested_priority} → observed ${observation.effective_priority} (${observation.policy})`);
  }
  const response = metrics.ipc_response_latency_ns || {};
  if (response.median !== undefined) add("IPC RESPONSE / MEDIAN", formatNs(response.median));
  add("CONFIGURATION CHANGES", metrics.architecture_change_count ?? "—");
  add("PRIORITY ADJUSTMENTS", metrics.priority_adjustments?.count ?? "—");
  add("END-TO-END WALL", result.end_to_end_latency_ms == null ? "—" : `${result.end_to_end_latency_ms.toFixed(1)} ms`);
  for (const entry of timing) {
    const stages = entry.stages_ms || {};
    add(`${entry.case_id.toUpperCase()} / BUILD`, `${(stages.native_build_ms || 0).toFixed(1)} ms${stages.build_cache_reused ? " · cached" : ""}`);
    add(`${entry.case_id.toUpperCase()} / VM START`, `${(stages.vm_start_ms || 0).toFixed(1)} ms`);
    add(`${entry.case_id.toUpperCase()} / IDENTITY CHECK`, `${(stages.target_identity_check_ms || 0).toFixed(1)} ms`);
    add(`${entry.case_id.toUpperCase()} / DEPLOY`, `${(stages.deployment_ms || 0).toFixed(1)} ms`);
    add(`${entry.case_id.toUpperCase()} / PROCESS START`, `${(stages.remote_process_startup_ms || 0).toFixed(1)} ms`);
    add(`${entry.case_id.toUpperCase()} / PROCESS WAIT`, `${(stages.remote_process_wait_ms || 0).toFixed(1)} ms`);
    add(`${entry.case_id.toUpperCase()} / TELEMETRY RETRIEVAL`, `${(stages.telemetry_retrieval_ms || 0).toFixed(1)} ms`);
    add(`${entry.case_id.toUpperCase()} / EVENT PARSE`, `${(stages.event_parse_ms || 0).toFixed(1)} ms`);
    add(`${entry.case_id.toUpperCase()} / EVALUATION`, `${((stages.engine_evaluation_ms || 0) + (stages.game_evaluation_ms || 0)).toFixed(1)} ms`);
    const nativeSpan = stages.native_execution_event_span_ns || [];
    if (nativeSpan.length) add(`${entry.case_id.toUpperCase()} / QNX EVENT SPAN`, formatNs(nativeSpan[0]));
    add(`${entry.case_id.toUpperCase()} / CLEANUP`, `${(stages.cleanup_ms || 0).toFixed(1)} ms`);
  }
  for (const [name, value] of rows) {
    const row = make("div", "metric-row");
    row.append(make("span", "", name), make("strong", "", value));
    root.append(row);
  }
}

function formatNs(value) {
  if (value === null || value === undefined) return "—";
  return value >= 1_000_000 ? `${(value / 1_000_000).toFixed(2)} ms` : `${(value / 1000).toFixed(1)} µs`;
}

function setupResultTrials(result) {
  state.trials = [];
  for (const evaluationCase of result.evaluation_cases || []) {
    for (const trial of evaluationCase.trials || []) {
      state.trials.push({ caseId: evaluationCase.case_id, caseTitle: evaluationCase.title, trial });
    }
  }
  const select = $("trial-select");
  select.replaceChildren();
  state.trials.forEach((entry, index) => {
    const option = make("option", "", `${entry.caseTitle} · Trial ${entry.trial.trial ?? index + 1}`);
    option.value = String(index);
    select.append(option);
  });
  select.disabled = state.trials.length === 0;
  if (state.trials.length) {
    const failed = state.trials.findIndex(entry => entry.trial.status === "FAIL");
    select.value = String(Math.max(0, failed));
    loadTrial();
  } else clearTimeline();
}

function trialSource() {
  const entry = state.trials[Number($("trial-select").value)];
  return `${entry.caseTitle || entry.caseId} · Trial ${entry.trial.trial || 1}${state.recording ? " · Historical capture" : ""}`;
}

function canPlayTrial() {
  return state.events.length && Playback.complete(state.currentResult) &&
    Playback.ready(state.trials[Number($("trial-select").value)]?.trial) &&
    (!state.recording || state.verifiedRecording);
}

function loadTrial(caseChange = false) {
  const trial = state.trials[Number($("trial-select").value)]?.trial;
  renderTimeline(trial?.worker_events || []);
  const trusted = canPlayTrial();
  state.playback.open(trusted ? state.events : [], trusted ? trialSource() : "", false, { caseChange });
}

function clearTimeline() {
  stopPlayback();
  state.playback.open([], "");
  state.eventMarkers = [];
  state.events = [];
  state.selectedEvent = -1;
  Playback.setRecorderAvailable(false);
  $("timeline").className = "timeline-empty";
  $("timeline").textContent = "Run a native case or load a clearly labeled recording to inspect its captured events.";
  $("timeline-scrubber").disabled = true;
  $("timeline-scrubber").max = "0";
  $("timeline-position").textContent = "NO EVENT DATA";
  $("event-detail").textContent = "Select an event marker for its recorded worker, priority, timestamp, and detail.";
  paintSchematic();
}

function renderTimeline(rawEvents) {
  stopPlayback();
  state.eventMarkers = [];
  const events = [...(rawEvents || [])].filter(event => Number.isInteger(event.t_ns) && typeof event.worker_id === "string")
    .sort((a, b) => a.t_ns - b.t_ns);
  state.events = events;
  Playback.setRecorderAvailable(Boolean(events.length));
  state.selectedEvent = events.length ? 0 : -1;
  const root = $("timeline");
  root.replaceChildren();
  if (!events.length) { clearTimeline(); return; }
  root.className = "timeline";
  const minimum = events[0].t_ns;
  const maximum = events[events.length - 1].t_ns;
  const span = Math.max(1, maximum - minimum);
  const workers = [...new Set(events.map(event => event.worker_id))];
  const pct = (timestamp) => Math.max(0, Math.min(100, (timestamp - minimum) / span * 100));
  for (const workerId of workers) {
    const lane = make("div", "timeline-lane");
    lane.append(make("div", "lane-name", Training.workerName(workerId)));
    const track = make("div", "lane-track");
    const workerEvents = events.filter(event => event.worker_id === workerId);
    const cpuStart = workerEvents.find(event => event.event === "CPU_START");
    const cpuComplete = workerEvents.find(event => event.event === "CPU_COMPLETE" && cpuStart && event.t_ns >= cpuStart.t_ns);
    if (cpuStart && cpuComplete) {
      const bracket = make("div", "derived-span");
      bracket.style.left = `${pct(cpuStart.t_ns)}%`;
      bracket.style.width = `${Math.max(.5, pct(cpuComplete.t_ns) - pct(cpuStart.t_ns))}%`;
      bracket.title = "Derived application CPU_START to CPU_COMPLETE bracket; not CPU residency.";
      track.append(bracket);
    }
    events.forEach((event, index) => {
      if (event.worker_id !== workerId) return;
      const marker = make("button", `event-marker ${eventClass(event.event)}${index === state.selectedEvent ? " selected" : ""}`);
      marker.type = "button";
      marker.dataset.eventName = event.event;
      marker.dataset.eventWorker = event.worker_id;
      marker.dataset.eventDetail = event.detail;
      marker.style.left = `${pct(event.t_ns)}%`;
      marker.title = `${event.event} / ${workerId} / ${formatNs(event.t_ns - minimum)}`;
      marker.setAttribute("aria-label", `${event.event} for ${workerId} at ${event.t_ns} nanoseconds`);
      marker.addEventListener("click", () => inspectEvent(index));
      state.eventMarkers[index] = marker;
      track.append(marker);
    });
    lane.append(track);
    root.append(lane);
  }
  const slider = $("timeline-scrubber");
  slider.disabled = false;
  slider.min = "0";
  slider.max = String(events.length - 1);
  slider.value = "0";
  selectEvent(0);
  Training.highlightEvents();
}

function eventClass(name) {
  if (name.includes("ERROR")) return "event-error";
  if (name.startsWith("MUTEX")) return "event-mutex";
  if (name.startsWith("IPC") || name.startsWith("MESSAGE")) return "event-ipc";
  if (name.includes("COMPLETE")) return "event-complete";
  return "event-cpu";
}

function selectEvent(index, inspected = false) {
  if (!state.events.length) return;
  if (inspected) stopPlayback();
  state.eventMarkers[state.selectedEvent]?.classList.remove("selected");
  state.selectedEvent = Math.max(0, Math.min(state.events.length - 1, index));
  state.eventMarkers[state.selectedEvent]?.classList.add("selected");
  $("timeline-scrubber").value = String(state.selectedEvent);
  $("timeline-position").textContent = `EVENT ${String(state.selectedEvent + 1).padStart(3, "0")} / ${state.events.length}`;
  const event = state.events[state.selectedEvent];
  const detail = $("event-detail");
  detail.textContent = `${event.event}  ·  worker=${event.worker_id}  ·  t=${event.t_ns} ns  ·  base=${event.requested_priority}  ·  observed=${event.actual_priority}  ·  ${event.detail}`;
  if (canPlayTrial()) {
    paintSchematic(event);
    if (inspected && !state.recording) Training.signal(`event:${event.event}:${event.worker_id}`);
  }
}

function inspectEvent(index) {
  if (!state.playback.seek(index)) selectEvent(index, true);
}

function paintSchematic(event) {
  const prefix = state.events.slice(0, state.selectedEvent + 1);
  for (const worker of document.querySelectorAll(".worker-node")) {
    worker.classList.toggle("event-highlight", worker.dataset.worker === event?.worker_id);
    worker.querySelector(".schematic-readout")?.remove();
    if (!event) continue;
    const id = worker.dataset.worker;
    const sample = prefix.findLast(item => item.worker_id === id && item.actual_priority > 0);
    const phase = prefix.findLast(item => item.worker_id === id &&
      ["WORKER_READY", "WORKER_RELEASED", "WORKER_COMPLETE", "CPU_START", "CPU_COMPLETE"].includes(item.event));
    const phases = { WORKER_READY: "Ready recorded", WORKER_RELEASED: "Released", WORKER_COMPLETE: "Finished",
      CPU_START: "Work start recorded", CPU_COMPLETE: "Work finished" };
    if (sample) worker.append(make("span", "schematic-readout",
      `P${sample.actual_priority} sampled${phase ? ` · ${phases[phase.event]}` : ""}`));
  }
  let relation;
  for (const link of document.querySelectorAll(".relationship")) {
    const mutex = !!link.dataset.resource && (event?.event.startsWith("MUTEX") ||
      (event?.event === "SCHED_OBSERVED" && event.detail === "mutex_contention"));
    const ipc = !!link.dataset.channel && /^(IPC|MESSAGE)_/.test(event?.event || "");
    link.classList.toggle("event-highlight", mutex || ipc);
    link.querySelector(".message-mark")?.remove();
    if (mutex) relation = { name: "Calibration resource", mutex: true, matches: item => item.detail === "shared_resource" };
    if (ipc) {
      const direction = ["MESSAGE_REPLY", "IPC_COMPLETE"].includes(event.event) ? "← Reply" : "Request →";
      link.append(make("span", "message-mark", direction));
      relation = { name: link.dataset.channel.replaceAll("_", " ") };
    }
  }
  if (!event) return;
  const operation = { CPU_START: "Bounded work", CPU_COMPLETE: "Bounded work", MUTEX_ATTEMPT: "Take key",
    MUTEX_ACQUIRED: "Take key", MUTEX_RELEASED: "Return key", SCHED_OBSERVED: "Scheduling probe",
    IPC_SEND_ATTEMPT: "Send request", MESSAGE_RECEIVED: "Receive request", MESSAGE_REPLY: "Reply", IPC_COMPLETE: "Check reply" };
  const frame = Playback.describe(event, prefix, relation, operation[event.event]);
  const completion = prefix.filter(item => item.event === "CPU_COMPLETE").map(item => Training.workerName(item.worker_id));
  state.playback.display(frame, state.selectedEvent, completion.length ? `Work finished: ${completion.join(" → ")}` : "");
}

function stopPlayback() { state.playback?.pause(); }

function resultTrialAt(caseId, result) {
  const firstCase = result?.evaluation_cases?.find(item => !caseId || item.case_id === caseId);
  return firstCase?.trials?.[0] || null;
}

function showComparison() {
  const previous = state.previousResult;
  const current = state.currentResult;
  if (!previous || !current) return;
  const box = $("comparison");
  box.replaceChildren();
  const rows = [
    `RESULT / ${previous.overall_result || "—"} → ${current.overall_result || "—"}`,
    `SOLUTION / ${previous.solution_id || "recording"} → ${current.solution_id || "recording"}`,
    `OBJECTIVES / ${passedObjectives(previous)} PASS → ${passedObjectives(current)} PASS`,
    `COMPLETION / ${completionOrder(previous)} → ${completionOrder(current)}`,
    `PRIORITIES / ${prioritySummary(previous)} → ${prioritySummary(current)}`,
    `CONFIGURATION / ${JSON.stringify(previous.performance_metrics?.architecture_changes || [])} → ${JSON.stringify(current.performance_metrics?.architecture_changes || [])}`
  ];
  const previousLatency = previous.performance_metrics?.ipc_response_latency_ns?.median;
  const currentLatency = current.performance_metrics?.ipc_response_latency_ns?.median;
  if (previousLatency != null && currentLatency != null) {
    rows.push(`IPC MEDIAN / ${formatNs(previousLatency)} → ${formatNs(currentLatency)} (VM scheduling variation applies)`);
  }
  rows.forEach(line => box.append(make("div", "", line)));
  box.classList.remove("hidden");
}

function passedObjectives(result) {
  return (result.behavioral_objectives || []).filter(item => item.status === "PASS").length;
}

function completionOrder(result) {
  const trial = resultTrialAt(null, result);
  return trial?.completion_order?.join(" → ") || "not captured";
}

function prioritySummary(result) {
  const trial = resultTrialAt(null, result);
  const observations = trial?.base_and_effective_priorities || [];
  const latest = new Map();
  for (const item of observations) latest.set(item.worker_id, item.effective_priority);
  return latest.size ? [...latest].map(([worker, priority]) => `${worker}:P${priority}`).join(", ") : "not captured";
}

async function refreshRecordings() {
  const result = await request("/api/recordings");
  const select = $("recording-select");
  select.replaceChildren(make("option", "", "No recording selected"));
  for (const recording of result.recordings || []) {
    const title = campaignFor(recording.puzzle_id)?.title || "Work Order";
    const source = recording.curated_demo ? "Demo" : "Your run";
    const verdict = { PASS: "Pass", FAIL: "Fail" }[recording.overall_result] || "No verdict";
    const date = recording.created_at || "";
    const day = `${date.slice(4, 6)}/${date.slice(6, 8)}`;
    const time = [date.slice(9, 11), date.slice(11, 13), date.slice(13, 15)].join(":");
    const detail = recording.curated_demo ? verdict : `${day} ${time} UTC · ${verdict}`;
    const option = make("option", "", `${title} · ${source} · ${detail}`);
    option.value = recording.recording_id;
    option.title = recording.recording_id;
    select.append(option);
  }
  $("replay-button").disabled = !(result.recordings || []).length;
}

async function replayRecording() {
  const id = $("recording-select").value;
  if (!id || !state.puzzle || state.busy) return;
  try {
    const response = await request(`/api/recordings/${encodeURIComponent(id)}`);
    if (state.busy || $("recording-select").value !== id) return;
    const result = response.result;
    const origin = state.recordingOrigin || {
      puzzle: state.puzzle, available: state.available, solution: state.solution,
      selectedWorker: state.selectedWorker, caseId: $("case-select").value,
      result: state.currentResult, previousResult: state.previousResult, resultMode: state.resultMode,
      jobStatus: $("job-state").textContent, provenance: $("result-provenance").textContent,
    };
    if (result.puzzle_id && state.puzzle?.puzzle_id !== result.puzzle_id) {
      if (!(await selectAssignment(result.puzzle_id, true))) return;
    }
    state.recordingOrigin = origin;
    state.previousResult = state.liveResult;
    state.currentResult = result;
    state.recording = true;
    state.resultMode = "RECORDING";
    result.recording = true;
    result.campaign_credit = false;
    const provenance = response.provenance === "VERIFIED_NATIVE_QNX"
      ? "VERIFIED HISTORICAL QNX" : "UNVERIFIED RECORDING";
    state.verifiedRecording = response.provenance === "VERIFIED_NATIVE_QNX";
    renderSchematic();
    renderInspector();
    showValidation(null, "READ-ONLY RECORDING / historical settings shown; replay cannot edit or certify.");
    $("result-provenance").textContent = `${provenance} / ${id} / NO CAMPAIGN CREDIT`;
    $("job-state").textContent = "REPLAY / RECORDED EVENTS ONLY";
    renderResult(result, "RECORDING");
  } catch (error) { showToast(error.message); }
}

function returnToDesign() {
  const origin = state.recordingOrigin;
  if (!origin || state.busy) return;
  state.assignmentRequest += 1;
  state.draftRevision += 1;
  state.recording = false;
  state.recordingOrigin = null;
  state.puzzle = origin.puzzle;
  state.available = origin.available;
  state.solution = origin.solution;
  state.selectedWorker = origin.selectedWorker;
  state.currentResult = origin.result;
  state.previousResult = origin.previousResult;
  state.resultMode = origin.resultMode;
  state.validation = { valid: false, constraints: [] };
  const assignment = campaignFor(state.puzzle.puzzle_id);
  WorkOrders.present(WorkOrders.commissioning(state.puzzle), { available: state.available,
    previouslyUsed: assignment?.completed || assignment?.has_saved_solution || Training.hasProgress(state.puzzle.puzzle_id) });
  renderAssignment();
  $("case-select").value = origin.caseId;
  $("job-state").textContent = origin.jobStatus;
  $("result-provenance").textContent = origin.provenance;
  if (origin.result) renderResult(origin.result, origin.resultMode);
  void validateDraft();
  void refreshCampaign().catch(error => showToast(error.message));
  $("assignment-title").focus({ preventScroll: true });
}

function clock() {
  $("clock").textContent = new Date().toLocaleTimeString("en-GB", { hour12: false });
}

async function initialize() {
  Training.mount();
  WorkOrders.mount();
  CampaignNavigation.bindLeave(leaveWorkspace);
  for (const id of ["begin-training", "welcome-skip"]) {
    $(id).addEventListener("click", () => WorkOrders.open({ automatic: true }));
  }
  state.playback = Playback.mount(selectEvent, $("evaluation-dialog"), $("trial-select"), showEvaluation);
  clock();
  setInterval(clock, 1000);
  $("run-button").addEventListener("click", () => startNative("run"));
  $("certify-button").addEventListener("click", () => startNative("certify"));
  Playback.bindEvaluation(showEvaluation);
  $("cancel-button").addEventListener("click", cancelNative);
  $("save-button").addEventListener("click", saveSolution);
  $("load-button").addEventListener("click", loadSolution);
  $("reset-button").addEventListener("click", resetAssignment);
  $("refresh-target").addEventListener("click", updateTarget);
  $("replay-button").addEventListener("click", replayRecording);
  $("leave-recording").addEventListener("click", returnToDesign);
  $("recording-select").addEventListener("change", () => { $("replay-button").disabled = !$("recording-select").value; });
  $("trial-select").addEventListener("change", () => loadTrial(true));
  $("timeline-scrubber").addEventListener("input", () => inspectEvent(Number($("timeline-scrubber").value)));
  $("compare-button").addEventListener("click", showComparison);
  $("qualification-button").addEventListener("click", () => $("qualification-dialog").showModal());
  document.querySelectorAll(".close-modal").forEach(button => {
    button.addEventListener("click", () => button.closest("dialog").close());
  });
  try {
    await refreshCampaign();
    const requested = new URLSearchParams(location.search).get("assignment");
    const requestedAssignment = state.campaign.find(item => item.puzzle_id === requested);
    const destination = CampaignNavigation.launch(state.campaign, requested, Training.launchState());
    if (destination) {
      location.replace(destination);
      return;
    }
    const commissioning = state.campaign.filter(item => item.engine_version === 1);
    const first = requestedAssignment || commissioning.find(item => item.available && !item.completed) ||
      commissioning.findLast(item => item.completed) || commissioning[0];
    if (first) await selectAssignment(first.puzzle_id);
    const active = await request("/api/jobs/current").catch(() => ({ job: null }));
    const job = active.job;
    if (job?.version === "v1" && job.puzzle_id === state.puzzle?.puzzle_id) {
      if (["queued", "running", "cancelling"].includes(job.state)) {
        state.activeJob = job.job_id;
        setBusy(true);
        state.playback.setProcessing(job.phase || "Running on QNX");
        pollJob(job.job_id, job.mode).catch(error => {
          state.activeJob = null;
          state.playback.setProcessing(null);
          setBusy(false);
          showToast(error.message);
        });
      } else if (job.result && !state.currentResult) {
        state.currentResult = state.liveResult = job.result;
        state.resultMode = job.mode === "certify" ? "CERTIFY" : "RUN";
        renderResult(job.result, state.resultMode);
      }
    }
    await Promise.all([updateTarget(), refreshRecordings()]);
  } catch (error) {
    document.body.removeAttribute("data-training-loading");
    showToast(error.message);
  }
}

document.addEventListener("DOMContentLoaded", initialize);
