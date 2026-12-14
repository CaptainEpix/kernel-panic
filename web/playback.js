"use strict";

// Formats complete application telemetry. No host-side execution or scheduling model.
const Playback = (() => {
  const labels = {
    WORKLOAD_START: "Capture started", WORKLOAD_COMPLETE: "Capture completed",
    WORKER_CREATE: "Worker created", WORKER_READY: "Worker ready",
    WORKER_RELEASED: "Worker released", WORKER_COMPLETE: "Worker finished",
    SCHED_OBSERVED: "Priority sampled", CPU_START: "Work began",
    CPU_COMPLETE: "Work finished", OP_START: "Operation began",
    OP_COMPLETE: "Operation finished", OPERATION_ERROR: "Operation error recorded",
    MUTEX_ATTEMPT: "Requested the mutex", MUTEX_ACQUIRED: "Acquired the mutex",
    MUTEX_RELEASED: "Released the mutex", RESOURCE_UPDATE: "Updated shared value",
    IPC_SEND_ATTEMPT: "Request sent", MESSAGE_RECEIVED: "Request received",
    MESSAGE_REPLY: "Reply issued", IPC_COMPLETE: "Reply received by client",
    FUNCTIONAL_OUTPUT: "Published output", DEPENDENCY_WAIT: "Reached dependency check",
  };
  const values = new Set(["IPC_SEND_ATTEMPT", "MESSAGE_RECEIVED", "MESSAGE_REPLY", "IPC_COMPLETE",
    "RESOURCE_UPDATE", "FUNCTIONAL_OUTPUT"]);
  const pace = { slow: 520, normal: 250, fast: 65, instant: 0 };
  const key = "kernel-panic-playback-speed";
  function ready(trial) {
    if (trial?.native_execution !== true || trial.cleanup_verified === false ||
        trial.execution_validity !== "VALID" || trial.target_identity?.verified_qnx_8_0 !== true ||
        !["PASS", "FAIL"].includes(trial.status)) return false;
    if (trial.native_events) {
      // V2 exposes parsed native records and the validated summary. Raw output stays on disk.
      return trial.cleanup_verified === true && trial.summary?.run_id === trial.run_id &&
        trial.summary.event_overflow === false && trial.summary.event_count === trial.native_events.length &&
        trial.native_events[0]?.event === "WORKLOAD_START" &&
        trial.native_events.at(-1)?.event === "WORKLOAD_COMPLETE";
    }
    return trial.worker_events?.length > 0 && typeof trial.native_output === "string" &&
      trial.native_output.includes("WORKLOAD_COMPLETE");
  }
  const complete = result => !result?.cancelled && result?.cleanup_verified === true &&
    ["PASS", "FAIL"].includes(result.overall_result);

  function outcome(result) {
    if (result.cancelled) return "Run cancelled · No engineering verdict";
    if (result.overall_result === "INFRASTRUCTURE_ERROR") return "Native infrastructure failure · No engineering verdict";
    if (result.overall_result === "INCONCLUSIVE") return "Native execution inconclusive · No engineering verdict";
    if (result.overall_result === "PASS") return result.mode === "certify" || result.evaluation_scope === "ALL_CASES"
      ? "All required cases passed" : "This case meets the requirements";
    return "Customer requirements unmet";
  }

  function presentOutcome(root, heading, detail) {
    const title = document.createElement("strong");
    title.className = "outcome-title";
    title.textContent = heading;
    root.replaceChildren(title);
    if (detail) {
      const note = document.createElement("span");
      note.className = "outcome-note";
      note.textContent = detail;
      root.append(note);
    }
  }

  function describe(event, prefix, relation, operation) {
    const name = event.event;
    const workers = event.worker_id === "engine" ? "QNX application" : Training.workerName(event.worker_id);
    const parts = [];
    const prior = prefix.slice(0, -1);
    if (relation?.name) parts.push(relation.name);
    if (operation) parts.push(operation);
    if (event.worker_id !== "engine" && Number.isInteger(event.actual_priority) && event.actual_priority > 0) {
      const changed = event.requested_priority > 0 && event.actual_priority !== event.requested_priority;
      parts.push(changed ? `Effective P${event.actual_priority} sampled · base P${event.requested_priority}`
        : `Observed P${event.actual_priority}`);
      const sample = prior.findLast(item => item.worker_id === event.worker_id && item.actual_priority > 0);
      if (sample && sample.actual_priority !== event.actual_priority) {
        parts.push(`Previous sample P${sample.actual_priority}`);
      }
    }
    if (relation?.mutex && name.startsWith("MUTEX")) {
      const ownerMark = prefix.findLast(item => relation.matches(item) &&
        (item.event === "MUTEX_ACQUIRED" || item.event === "MUTEX_RELEASED"));
      if (ownerMark?.event === "MUTEX_ACQUIRED" &&
          (name === "MUTEX_ACQUIRED" || (name === "MUTEX_ATTEMPT" && ownerMark.worker_id !== event.worker_id))) {
        parts.push(`Last recorded holder: ${Training.workerName(ownerMark.worker_id)}`);
        if (name === "MUTEX_ATTEMPT") parts.push("Contention inferred from recorded markers");
      }
    }
    if (values.has(name) && Number.isFinite(event.value)) {
      const value = event.value_text || String(event.value);
      if (name === "FUNCTIONAL_OUTPUT") parts.push(`${event.detail} = ${value}`);
      else if (name === "RESOURCE_UPDATE") parts.push(`${event.detail}: added ${value}`);
      else parts.push(`Payload ${value}`);
    }
    if (name === "CPU_COMPLETE" && Number.isFinite(event.value) &&
        ["sum_range", "arithmetic_series_sum"].includes(event.detail)) {
      parts.push(`Recorded value ${event.value_text || event.value}`);
    }
    return { title: `${workers} · ${labels[name] || name.toLowerCase().replaceAll("_", " ")}`, detail: parts.join("  /  ") };
  }

  function mount(select, resultRoot, caseSelect, viewResult = () => resultRoot.scrollIntoView({ block: "nearest" })) {
    const root = document.getElementById("schematic-playback");
    root.innerHTML = `
      <div class="capture-tools">
        <div class="capture-heading"><span>Recorded QNX playback</span><strong>Execution graph</strong></div>
        <button id="capture-play" type="button">Play</button>
        <button id="capture-step" type="button">Step</button>
        <label>Speed <select id="capture-speed">
          <option value="slow">Slow</option><option value="normal">Normal</option>
          <option value="fast">Fast</option><option value="instant">Instant</option>
        </select></label>
        <button id="capture-replay" type="button">Replay case</button>
        <button id="capture-results" type="button">Skip to results</button>
        <button id="capture-expand" type="button" aria-pressed="false">Expand graph</button>
        <button id="capture-recorder" type="button" aria-haspopup="dialog">Event recorder</button>
        <span id="capture-case-slot"></span>
      </div>
      <div class="graph-panel" aria-label="Animated native execution graph">
        <div class="graph-header"><span id="capture-state">Paused</span><strong id="graph-clock"></strong>
          <span>Spaced for playback · exact timestamps in Event Recorder</span></div>
        <div class="graph-viewport"></div>
        <p class="capture-empty">Run a case to see its recorded execution.</p>
        <div class="graph-controls">
          <label for="graph-scrubber">Scrub events</label><input id="graph-scrubber" type="range" min="0" value="0">
          <div class="graph-legend" aria-label="Graph legend">
            <span class="graph-key-work">Operation span</span>
            <span class="graph-key-mutex">Mutex marks</span>
            <span class="graph-key-wait">Attempt → acquire</span>
            <span class="graph-key-ipc">IPC link</span>
            <span class="graph-key-finish">Completion / output</span>
          </div>
        </div>
        <div id="graph-finish"></div><p id="graph-comparison" hidden></p>
      </div>
      <div class="capture-readout">
        <span id="capture-position" class="mono"></span>
        <strong id="capture-event"></strong>
        <span id="capture-detail"></span>
      </div>
      <div id="capture-output" class="capture-output" hidden></div>
      <div class="capture-foot"><span id="capture-source"></span>
        <span>Bars connect application markers · CPU residency is unknown</span></div>
      <div class="capture-processing" hidden>
        <div class="capture-processing-card" role="status">
          <strong>Processing…</strong>
          <span id="capture-phase"></span>
        </div>
      </div>`;
    const at = id => document.getElementById(id);
    const recorderControls = caseSelect.parentElement;
    const recorder = at("recorder-dialog");
    let events = [], index = 0, frameRequest, playing = false, guided = false;
    let verdictOpen = true, preferred = "normal", progress = 0, verdictCallback, previous;
    const recent = new Map();
    const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
    const graph = ExecutionGraph.mount(root, seek);
    const speed = at("capture-speed");
    const introducedKey = "kernel-panic-graph-introduced-v1";
    const tools = root.querySelector(".capture-tools");
    const plot = root.querySelector(".graph-panel");
    const empty = root.querySelector(".capture-empty");
    const processingCard = root.querySelector(".capture-processing");
    const playbackControls = ["capture-play", "capture-step", "capture-replay", "capture-results",
      "capture-recorder", "graph-scrubber"].map(at);
    let processing = false, introduced = Training.hasSeenPlayback();
    try { preferred = localStorage.getItem(key) || preferred; } catch { /* Session preference only. */ }
    try { introduced ||= localStorage.getItem(introducedKey) === "yes"; } catch { /* Session only. */ }
    if (!Object.hasOwn(pace, preferred)) preferred = "normal";

    function updateVisibility() {
      root.hidden = !introduced;
      document.body.toggleAttribute("data-capture-open", introduced);
      empty.hidden = Boolean(events.length);
      playbackControls.forEach(control => { control.disabled = !events.length; });
    }

    function reveal() {
      if (introduced) return;
      introduced = true;
      try { localStorage.setItem(introducedKey, "yes"); } catch { /* Session only. */ }
      updateVisibility();
    }

    function setProcessing(phase) {
      if (phase) {
        reveal();
        if (!processing) {
          pause();
          recorder.close();
        }
        if (at("capture-phase").textContent !== phase) at("capture-phase").textContent = phase;
      }
      processing = Boolean(phase);
      tools.inert = processing;
      plot.inert = processing;
      at("open-event-recorder").disabled = processing;
      processingCard.hidden = !processing;
      root.toggleAttribute("data-processing", processing);
    }

    function showVerdict() {
      verdictOpen = true;
      resultRoot.classList.remove("verdict-pending");
      document.body.removeAttribute("data-verdict-pending");
      if (!playing && events.length && index === events.length - 1) {
        at("capture-state").textContent = "Capture complete";
      }
      at("capture-results").textContent = "View results";
      at("graph-comparison").textContent = previous ? `Previous capture · ${previous}` : "";
      at("graph-comparison").hidden = !previous;
      const callback = verdictCallback;
      verdictCallback = undefined;
      callback?.();
      Training.highlightEvents();
    }

    function pause(keepCue = false) {
      if (!keepCue) GameAudio.stopExecution();
      cancelAnimationFrame(frameRequest);
      playing = false;
      document.body.removeAttribute("data-capture-playing");
      at("capture-play").textContent = "Play";
      at("capture-state").textContent = !events.length ? "Awaiting capture"
        : index === events.length - 1 ? "Capture complete" : "Paused";
    }

    function showFrame(position, inspect = false, sonify = false) {
      const next = Math.max(0, Math.min(events.length - 1, position));
      progress = 0;
      if (next === index) graph.frame(next);
      select(next, inspect);
      if (sonify) GameAudio.recorded(events[next]);
      if (index === events.length - 1) showVerdict();
    }

    function seek(position) {
      if (!events.length || processing) return false;
      pause();
      at("capture-play").classList.remove("capture-continue");
      showFrame(position, true);
      return true;
    }

    function tick() {
      if (!playing) return;
      if (index >= events.length - 1) {
        pause(true);
        return;
      }
      const delay = pace[speed.value];
      if (!delay) {
        showFrame(events.length - 1);
        pause();
        return;
      }
      const next = events[index + 1];
      const quick = next.event.startsWith("OP_") || next.event === "WORKER_CREATE" || next.event.endsWith("_CONFIGURED");
      const paced = delay * (quick ? .36 : 1);
      const bounded = guided && delay === pace.slow ? paced : Math.min(paced, Math.max(12, 15000 / events.length));
      const start = performance.now() - bounded * progress;
      function advance(now) {
        progress = Math.min(1, Math.max(0, (now - start) / bounded));
        if (progress < 1) {
          if (!reducedMotion.matches) graph.animate(index, progress);
          frameRequest = requestAnimationFrame(advance);
          return;
        }
        showFrame(index + 1, false, true);
        if (guided && (Training.playbackMoment(next) ||
            (next.event === "CPU_COMPLETE" && next.worker_id === "quality_log" && Training.goal() === "continue"))) {
          pause(true);
          at("capture-play").textContent = "Continue playback";
          at("capture-play").classList.add("capture-continue");
          Training.render();
        } else tick();
      }
      frameRequest = requestAnimationFrame(advance);
    }

    function play() {
      if (!events.length || playing || processing) return;
      if (index === events.length - 1) showFrame(0);
      at("capture-play").classList.remove("capture-continue");
      at("capture-play").textContent = "Pause";
      playing = true;
      at("capture-state").textContent = "Playing";
      document.body.setAttribute("data-capture-playing", "");
      tick();
    }

    function open(nextEvents, source, automatic = false, options = {}) {
      const pendingCaseChange = !verdictOpen && nextEvents.length && options.caseChange;
      pause();
      if (events !== nextEvents) graph.load(nextEvents);
      events = nextEvents;
      index = 0;
      progress = 0;
      automatic ||= Boolean(pendingCaseChange);
      guided = automatic && Training.guided();
      speed.value = guided ? "slow" : preferred;
      if (events.length) reveal();
      updateVisibility();
      (events.length ? at("capture-case-slot") : recorderControls).append(caseSelect);
      at("capture-play").classList.remove("capture-continue");
      at("capture-source").textContent = source;
      if (!pendingCaseChange) {
        verdictCallback = undefined;
        previous = undefined;
      }
      if (options.key) {
        previous = recent.get(options.key);
        const order = events.filter(event => event.event === "WORKER_COMPLETE" && event.worker_id !== "engine")
          .map(event => Training.workerName(event.worker_id));
        if (order.length) recent.set(options.key, order.join(" → "));
        if (recent.size > 12) recent.delete(recent.keys().next().value);
      }
      if (events.length) {
        if (automatic) {
          verdictCallback = options.onVerdict || verdictCallback;
          verdictOpen = false;
          resultRoot.classList.add("verdict-pending");
          document.body.setAttribute("data-verdict-pending", "");
          at("graph-comparison").hidden = true;
          at("capture-results").textContent = "Skip to results";
        } else showVerdict();
        showFrame(0);
        if (automatic) {
          play();
          root.scrollIntoView({ block: "start" });
        }
      } else {
        for (const id of ["graph-clock", "capture-position", "capture-event", "capture-detail"]) at(id).textContent = "";
        at("capture-output").hidden = true;
        at("capture-state").textContent = "Awaiting capture";
        showVerdict();
      }
      Training.highlightEvents();
    }

    at("capture-play").addEventListener("click", () => playing ? pause() : play());
    at("capture-step").addEventListener("click", () => {
      if (processing || index >= events.length - 1) return;
      pause();
      at("capture-play").classList.remove("capture-continue");
      showFrame(index + 1, true, true);
    });
    at("capture-replay").addEventListener("click", () => {
      pause();
      guided = false;
      showFrame(0);
      play();
    });
    at("capture-results").addEventListener("click", () => {
      pause();
      if (!verdictOpen) showFrame(events.length - 1);
      showVerdict();
      viewResult();
    });
    const openRecorder = () => {
      if (processing || at("event-recorder").hidden || recorder.open) return;
      pause();
      recorder.showModal();
      at("recorder-title").focus();
    };
    at("capture-recorder").addEventListener("click", openRecorder);
    at("open-event-recorder").addEventListener("click", openRecorder);
    at("capture-expand").addEventListener("click", event => {
      const expanded = root.classList.toggle("graph-expanded");
      event.currentTarget.setAttribute("aria-pressed", String(expanded));
      event.currentTarget.textContent = expanded ? "Standard graph" : "Expand graph";
    });
    speed.addEventListener("change", () => {
      preferred = speed.value;
      try { localStorage.setItem(key, preferred); } catch { /* Session preference only. */ }
      if (!pace[speed.value]) GameAudio.stopExecution();
      if (playing) { cancelAnimationFrame(frameRequest); tick(); }
    });

    function display(frame, position, output) {
      if (index !== position && position < events.length) {
        graph.frame(position);
        progress = 0;
      }
      index = position;
      if (!playing) at("capture-state").textContent = index === events.length - 1 ? "Capture complete" : "Paused";
      at("capture-position").textContent = `Event ${position + 1} / ${events.length}`;
      at("capture-event").textContent = frame.title;
      at("capture-detail").textContent = frame.detail;
      const publication = at("capture-output");
      publication.hidden = !output?.length;
      if (Array.isArray(output)) {
        const readings = document.createElement("dl");
        readings.className = "output-readings";
        readings.setAttribute("aria-label", "Recorded outputs");
        for (const value of output) {
          const entry = document.createElement("div");
          const label = document.createElement("dt");
          const number = document.createElement("dd");
          label.textContent = value.label;
          number.textContent = value.value + (value.review ? " · Check" : "");
          entry.toggleAttribute("data-review", value.review);
          entry.append(label, number);
          readings.append(entry);
        }
        publication.replaceChildren(readings);
      } else publication.textContent = output || "";
      if (events.length && index === events.length - 1 && !verdictOpen) showVerdict();
    }

    at("capture-state").textContent = "Awaiting capture";
    updateVisibility();
    return { open, display, pause, seek, reveal, setProcessing };
  }

  function openEvaluation({ available, certify, pause }) {
    if (!available || document.body.hasAttribute("data-verdict-pending") ||
        document.querySelector("dialog[open]")) return;
    const at = id => document.getElementById(id);
    pause();
    const action = Training.evaluationAction();
    at("evaluation-lesson-action").hidden = !action;
    at("evaluation-lesson-action").textContent = action || "";
    const canCertify = certify && (!document.body.hasAttribute("data-guided") ||
      document.body.dataset.lessonShow.split(" ").includes("certify"));
    at("certify-button").hidden = !canCertify;
    at("certify-description").hidden = !canCertify;
    at("evaluation-dialog").showModal();
    at("evaluation-title").focus();
    Training.highlightEvents();
  }

  function bindEvaluation(show) {
    const at = id => document.getElementById(id);
    at("open-evaluation").addEventListener("click", show);
    at("evaluation-lesson-action").addEventListener("click", () => {
      at("evaluation-dialog").close();
      at("lesson-action").click();
    });
  }

  function setRecorderAvailable(available) {
    document.getElementById("event-recorder").hidden = !available;
    document.getElementById("open-event-recorder").hidden = !available;
    if (!available) document.getElementById("recorder-dialog").close();
  }

  return { mount, ready, complete, describe, outcome, presentOutcome, openEvaluation, bindEvaluation, setRecorderAvailable };
})();
