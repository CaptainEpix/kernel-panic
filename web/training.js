"use strict";

// Lesson data describes presentation and observations. The campaign alone
// decides whether a native result earns credit.
const Training = (() => {
  const first = "assignment_01_first_shift";
  const critical = "assignment_02_critical_section";
  const delivery = "assignment_03_special_delivery";
  const ledger = "batch_ledger";
  const step = (title, instruction, expect, show, focus, button, explanation) =>
    ({ title, instruction, expect, show: show.split(" "), focus, button, explanation });
  const exercise = (instruction, focus = "#run-button") =>
    step("Your turn", instruction, "passed", "inspector run result timeline", focus);
  const certify = step("Certify your design", "Run case tests one workload. Certify all cases tests this design against the full Work Order on QNX.",
    "certified", "inspector run result timeline certify", "#certify-button", null,
    "Validation checks the configuration and limits before a run. Evaluation checks the recorded behavior. You can revise and certify a design again.");
  const next = (title, destination, label) =>
    { return { ...step(title, "This Work Order is certified. The next one is open.",
      "next", "inspector run result timeline certify campaign"), destination, button: label }; };

  const lessons = {
    [first]: [
      step("Meet a worker", "Select Safety Check. Each worker here is a thread, a sequence of instructions QNX can schedule.",
        "worker:safety", "", '[data-worker="safety"]'),
      step("Run the starter", "Choose Run case with the current settings. You’ll see what the original design does on QNX.",
        "native", "inspector run", "#run-button"),
      step("Watch who finishes first", "The workers become ready together on one processor. Watch who finishes first, then check the result.",
        "continue", "inspector run result", "#result-summary", "I’ve read the result",
        "On one processor, QNX chooses among ready threads. A graph bar spans recorded application events and can include time spent waiting."),
      step("Find the finish marker", "Select the highlighted finish marker on Quality Log’s lane.",
        "event:CPU_COMPLETE:quality_log", "run result timeline", ".timeline-panel"),
      step("Change one priority", "Select Production Update and set its priority to 45. Leave Safety Check as it is.",
        "parameter:production_priority:45", "inspector run result", '[data-worker="production"], [data-parameter="production_priority"]'),
      step("Run the same case", "Run the case again. Watch for a different finish order.",
        "changed-run", "inspector run result", "#run-button"),
      step("Compare the two runs", "Which worker finished first this time? Compare the order with the earlier run.",
        "continue", "inspector run result timeline", "#result-summary", "Try the customer exercise"),
      exercise("Get Safety Check to finish before both other workers. Run a case to check your design."),
      certify,
      next("First Shift accepted", critical, "Open Critical Section"),
    ],
    [critical]: [
      step("Meet the mutex", "Select Maintenance. It locks the calibration resource before Controller can use it. A mutex gives only one thread ownership at a time.",
        "worker:maintenance", "", '[data-worker="maintenance"]'),
      step("Watch the handoff", "Run the starter. The striped bar spans the recorded lock attempt and acquisition.",
        "native", "inspector run", "#run-button"),
      step("Find who took the lock", "Select the highlighted lock marker to see when Maintenance acquired the mutex.",
        "event:MUTEX_ACQUIRED:maintenance", "inspector run result timeline", ".timeline-panel"),
      step("Why urgent work can wait", "Controller depends on a thread with lower base priority. That’s priority inversion. Compare Maintenance’s priority sample with its base priority.",
        "continue", "inspector run result timeline", "#result-summary", "Try the customer exercise",
        "An inheriting mutex lets QNX temporarily raise the lock owner’s effective priority. Controller still waits for the lock to be released."),
      exercise("Get Controller through the mutex before Diagnostics finishes. Keep the required base-priority order."),
      certify,
      next("Critical Section accepted", delivery, "Open Special Delivery"),
    ],
    [delivery]: [
      step("Meet the client", "Select Dispatch Client. It sends a request to Service in another process and waits for a reply.",
        "worker:dispatch_client", "", '[data-worker="dispatch_client"]', null,
        "A process has its own address space and can contain several threads. QNX messages can cross that address-space boundary."),
      step("Run the starter", "Run the case to see the request and reply.",
        "native", "inspector run", "#run-button"),
      step("Find the request", "Follow the blue arrow to Service and select the receive marker.",
        "event:MESSAGE_RECEIVED:service", "inspector run result timeline", ".timeline-panel"),
      step("Find the reply", "Select Service’s reply marker. The client can proceed once it receives the reply.",
        "event:MESSAGE_REPLY:service", "inspector run result timeline", ".timeline-panel"),
      step("A request can carry priority", "Inspect the priority sample on Service’s lane. QNX can raise the receiving thread’s effective priority to the client’s priority.",
        "continue", "inspector run result timeline", "#result-summary", "Try the customer exercise"),
      exercise("Get a valid reply back before Background finishes. Keep Service within its base-priority limit."),
      certify,
      next("Commissioning complete", ledger, "Open construction training"),
    ],
    [ledger]: [
      step("Build your first worker", "In commissioning you tuned existing systems. Here you decide what each thread does. Start with a draft that reads and reports one number.",
        "practice", "canvas", "#canvas", "Start practice draft",
        "The practice draft is separate from your customer design. A single thread can do several operations. Add a thread when you need another independently scheduled sequence."),
      step("Add a thread", "Create a worker thread in the Component bay. This thread will read and report a number.",
        "add-worker", "canvas palette", "#add-worker", null,
        "Construction workers are QNX threads in one process. Each thread runs its operations in the order you specify."),
      step("Select your worker", "Select the new thread. You’ll give it work in the inspector.",
        "select-practice-worker", "canvas palette editor", "[data-practice-worker]"),
      step("Add an operation", "Choose Load Input and click Add. An operation is one action the thread performs.",
        "add-load", "canvas editor", ".add-operation"),
      step("Read an input", "Open Load Input’s operands. Switch Range Low from Start to End. The thread keeps that number as a local value.",
        "configure-input", "canvas editor", ".operation-list", null,
        "Operands tell an operation what to read or write. Other threads can receive a local value through a message or an explicit shared-storage operation."),
      step("Publish the value", "Add Publish Output and open its operands. This operation sends the number out as ledger_total, where the test can check it.",
        "inspect-publish", "canvas editor", ".operation-list"),
      step("Find the mutex", "Select Practice Lock. A lock operation uses this mutex when you select it as an operand.",
        "select-resource", "canvas editor", '[data-id="practice_lock"]'),
      step("Take and release the lock", "Select your thread. Add Mutex Lock, then Mutex Unlock. Choose Practice Lock in both operations.",
        "use-resource", "canvas editor", "[data-practice-worker], .add-operation"),
      step("Wait for setup", "Under “Wait for these threads to finish”, select Setup Worker. Your thread’s operations will wait for it to finish.",
        "dependency", "canvas editor", ".dependency-list", null,
        "The dependency changes when work can start. Moving a box on the diagram changes its position. Compare the finish and dependency markers after the run."),
      step("Run the practice draft", "Choose Run case. Check that the thread reads and publishes the expected number.",
        "native", "canvas editor run", "#run-button"),
      step("Find the output", "Select the highlighted output marker. Compare the published number with what the case expected.",
        "event:FUNCTIONAL_OUTPUT", "canvas editor run result timeline", ".timeline-side", null,
        "The inspector highlights the publish operation. Intermediate values appear in playback when the executor records them."),
      step("Return to the customer design", "Return to your design and open the Work Order. The customer checks the total and what happened before you published it.",
        "leave-practice", "canvas editor run result timeline", "#briefing-button", "Return to my design",
        "Functional checks look at what you deliver. Behavioral checks look at how the system gets there, such as finishing both calculations before it reports the total."),
      { ...exercise("Calculate both lot ranges and publish one total. Run a case to check it."),
        show: ["canvas", "palette", "editor", "run", "result", "timeline", "design"] },
      { ...certify, show: ["canvas", "palette", "editor", "run", "result", "timeline", "certify", "design"] },
      { ...next("Batch Ledger accepted", "shared_actuator", "Open Shared Actuator"),
        show: ["canvas", "palette", "editor", "run", "result", "timeline", "certify", "campaign", "design"],
        instruction: "Open Personal records to revisit a certified design and its measurements. Shared Actuator is your first job coordinating two contributions." },
    ],
    shared_actuator: [
      step("Coordinate shared work", "Two contributions can arrive close together. Check the Work Order for what the customer accepts. The Field handbook explains mutexes and shared slots.", "continue",
        "canvas palette editor run result timeline certify campaign design", "#handbook-button", "Open the workbench"),
    ],
    telemetry_router: [
      step("Follow a message", "A QNX channel receives client requests. After a run, follow each send, receipt, reply, and client completion.", "continue",
        "canvas palette editor run result timeline certify campaign design", "#handbook-button", "Open the workbench"),
    ],
  };

  const goals = {
    [first]: "Finish the safety check before the production update and quality logging.",
    [critical]: "Hand the calibration resource to the controller before diagnostics finishes.",
    [delivery]: "Deliver a valid reply before background work finishes. Keep the service’s base priority within its limit.",
    [ledger]: "Publish one correct ledger total calculated from both customer ranges.",
    shared_actuator: "Publish both command contributions and their final actuator state. Coordinate access to the shared state.",
    telemetry_router: "Route each source through a complete message exchange and publish the trusted aggregate.",
  };
  const workerNames = { safety: "Safety Check", production: "Production Update", quality_log: "Quality Log",
    maintenance: "Maintenance", controller: "Controller", diagnostic: "Diagnostics",
    dispatch_client: "Dispatch Client", service: "Service", background: "Background" };

  const key = "kernel-panic-training-v1";
  const empty = () => ({ introSeen: false, forceIntro: false, skipped: false, lessons: {}, practice: null, comparison: {} });
  let data = empty();
  try {
    const saved = JSON.parse(localStorage.getItem(key));
    if (saved?.lessons && typeof saved.lessons === "object") data = { ...empty(), ...saved };
  } catch { /* Training remains available if browser storage is disabled. */ }
  let context, adapter, stage, card, welcome, title, instruction, action, restart, skip, wasIntro = false;
  let focused, focusKey, focusFrame, priorDescription;

  function persist() {
    try { localStorage.setItem(key, JSON.stringify(data)); } catch { /* Session-only progress. */ }
  }

  function element(id) { return document.getElementById(id); }

  function render() {
    if (!context) return;
    const lesson = lessons[context.id];
    const index = data.lessons[context.id] || 0;
    stage = !data.skipped && context.available !== false ? lesson?.[index] : undefined;
    const introductory = !data.introSeen && !context.construction;
    welcome.hidden = !introductory;
    GameAudio.setScene(introductory ? "campaign" : "workstation");
    document.body.removeAttribute("data-training-loading");
    document.body.toggleAttribute("data-training-intro", introductory);
    card.hidden = !stage || introductory;
    document.body.toggleAttribute("data-guided", Boolean(stage) && !introductory);
    document.body.dataset.lessonShow = stage?.show.filter(Boolean).join(" ") || "";
    if (introductory && !wasIntro) element("begin-training").focus();
    wasIntro = introductory;
    if (card.hidden) { highlightEvents(); return; }
    element("lesson-number").textContent = `Guided practice · ${index + 1} of ${lesson.length}`;
    title.textContent = stage.title;
    instruction.textContent = stage.instruction;
    const comparison = element("lesson-comparison");
    comparison.hidden = stage.title !== "Compare the two runs";
    if (!comparison.hidden) {
      const format = order => order?.map(workerName).join(" → ") || "No earlier capture";
      comparison.textContent = `Before: ${format(data.comparison.before)}. After: ${format(data.comparison.after)}.`;
    }
    const note = element("lesson-engineering-note");
    const explanation = stage.explanation || "";
    if (note.lastElementChild.textContent !== explanation) {
      note.open = false;
      note.lastElementChild.textContent = explanation;
    }
    note.hidden = !explanation;
    action.hidden = !stage.button;
    action.disabled = Boolean(stage.button && stage.focus === "#result-summary" &&
      document.querySelector(".verdict-pending"));
    action.textContent = stage.button || "";
    highlightEvents();
  }

  function available(selector) {
    return [...document.querySelectorAll(selector)].find(node => !node.disabled && node.getClientRects().length &&
      !node.closest("details:not([open]) :not(summary)") && !node.closest("[hidden], [inert]"));
  }

  function findTarget() {
    if (document.querySelector("[data-work-order][open]")) return null;
    if (!stage || card.hidden) return wasIntro ? available("#begin-training") : null;
    const [kind, name, worker] = stage.expect.split(":");
    const evaluation = element("evaluation-dialog");
    if (evaluation?.open) {
      if (kind === "certified") return available("#certify-button");
      return evaluationAction() ? available("#evaluation-lesson-action") : null;
    }
    if (evaluation && kind === "certified") return evaluationTarget();
    if (kind === "event") {
      const selector = `[data-event-name="${name}"]${worker ? `[data-event-worker="${worker}"]` : ""}`;
      const marker = available(`.graph-event${selector}`);
      if (document.body.hasAttribute("data-capture-playing")) return available("#capture-play");
      return marker || available("#capture-play") || available("#run-button");
    }
    if (kind === "parameter") return available(`[data-parameter="${name}"]`) || available('[data-worker="production"]');
    const sample = {
      "Why urgent work can wait": "mutex_contention",
      "Urgency can travel with a request": "after_MsgReceive",
    }[stage.title];
    if (sample) return available(`.graph-event[data-event-detail="${sample}"]`) ||
      available("#capture-play") || action;
    if (["add-load", "configure-input", "inspect-publish", "use-resource", "dependency"].includes(kind)) {
      return constructionTarget(kind);
    }
    if (stage.button && kind === "continue" && available("#capture-play.capture-continue")) {
      return available(".graph-event.graph-current") || available("#capture-play.capture-continue");
    }
    if (stage.button && stage.focus === "#result-summary" && !available("#result-summary")) {
      return evaluation ? evaluationTarget() : available("#capture-play") || available("#run-button");
    }
    if (stage.button && stage.focus !== "#result-summary" && kind !== "continue") return action;
    return (stage.focus && available(stage.focus)) || (stage.button ? action : null);
  }

  function evaluationTarget() {
    const review = !document.body.hasAttribute("data-verdict-pending") && available("#open-evaluation:enabled");
    return review || available("#capture-play") || available("#run-button");
  }

  function evaluationAction() {
    if (card?.hidden || !stage) return null;
    return stage.expect === "leave-practice" ||
      (stage.expect === "continue" && stage.focus === "#result-summary") ? stage.button : null;
  }

  function constructionTarget(kind) {
    const worker = available("[data-practice-worker]");
    if (!worker?.classList.contains("selected")) return worker;
    const select = available(".add-operation select");
    const add = operation => select?.value === operation ? available(".add-operation button") : select;
    const cardFor = operation => `[data-operation="${operation}"]`;
    if (kind === "add-load") return add("load_input");
    if (kind === "configure-input") {
      const input = available(`${cardFor("load_input")} [data-operand="input_id"]`);
      return (input?.value === "range_low" ? available(`${cardFor("load_input")} [data-operand="field"]`) : input)
        || available(`${cardFor("load_input")} summary`) || add("load_input");
    }
    if (kind === "inspect-publish") {
      return available(`${cardFor("publish_output")} summary`) || add("publish_output");
    }
    if (kind === "use-resource") {
      for (const op of ["mutex_lock", "mutex_unlock"]) {
        const summary = available(`${cardFor(op)} summary`);
        if (!summary) return add(op);
        const operand = summary.parentElement.querySelector('[data-operand="resource_id"]');
        if (operand.value !== "practice_lock") return summary.parentElement.open ? operand : summary;
      }
    }
    return available('[data-dependency="setup_worker"]') || worker;
  }

  function highlightEvents() {
    if (focusFrame) return;
    focusFrame = requestAnimationFrame(() => {
      focusFrame = 0;
      if (!card.hidden && stage?.button) action.disabled = stage.focus === "#result-summary" &&
        Boolean(document.querySelector(".verdict-pending"));
      const target = findTarget();
      if (!card.hidden) {
        const prepare = stage.expect.startsWith("event:") && {
          "run-button": "Choose Run case to record a new run.",
        }[target?.id];
        const copy = prepare
          ? prepare + " Then " + stage.instruction.charAt(0).toLowerCase() + stage.instruction.slice(1)
          : stage.instruction;
        if (instruction.textContent !== copy) instruction.textContent = copy;
      }
      if (target === focused) return;
      focused?.classList.remove("lesson-focus");
      if (focused) {
        if (priorDescription) focused.setAttribute("aria-describedby", priorDescription);
        else focused.removeAttribute("aria-describedby");
      }
      focused = target;
      if (!target) { focusKey = null; return; }
      priorDescription = target.getAttribute("aria-describedby");
      target.classList.add("lesson-focus");
      if (!wasIntro) target.setAttribute("aria-describedby", [priorDescription, "lesson-instruction"].filter(Boolean).join(" "));
      const nextKey = [stage?.expect, target.id, target.className, target.dataset.operation,
        target.dataset.operand, target.dataset.eventName, target.value].join("|");
      if (focusKey !== nextKey) {
        // Native playback should keep the board visible until a teaching moment pauses it.
        if (!document.body.hasAttribute("data-capture-playing") || target.id !== "capture-play") {
          target.scrollIntoView({ block: "nearest", inline: "nearest" });
        }
        focusKey = nextKey;
      }
    });
  }

  function signal(token) {
    if (!stage || card.hidden) return false;
    const confirmed = token === stage.expect || (stage.expect === "event:FUNCTIONAL_OUTPUT" &&
      token.startsWith("event:FUNCTIONAL_OUTPUT:"));
    if (!confirmed) return false;
    data.lessons[context.id] = (data.lessons[context.id] || 0) + 1;
    persist();
    render();
    return true;
  }

  function setContext(nextContext, callbacks) {
    context = nextContext;
    adapter = callbacks;
    if (!data.introSeen && !data.forceIntro && (context.established || context.construction)) {
      data.introSeen = true;
      if (context.established) data.skipped = true;
      persist();
    }
    element("customer-goal").textContent = goals[context.id] || context.goal;
    restart.hidden = !lessons[context.id];
    render();
  }

  function nativeResult(job, practice = false) {
    const result = job.result;
    if (!context || job.puzzle_id !== context.id || !result || result.cleanup_verified !== true ||
        result.cancelled || !["PASS", "FAIL"].includes(result.overall_result)) return;
    const batches = result.case_results || result.evaluation_cases || [];
    const trials = batches.flatMap(batch => batch.trials || []);
    if (!trials.length || !trials.every(trial => trial.native_execution === true &&
        trial.execution_validity === "VALID" && trial.target_identity?.verified_qnx_8_0 === true &&
        (trial.native_events || trial.worker_events)?.length)) return;
    if (job.mode === "certify") {
      if (result.overall_result === "PASS" && (result.certified === true || result.evaluation_scope === "ALL_CASES")) {
        if (stage?.expect !== "certified" && stage?.expect !== "next" && !data.skipped) {
          const step = lessons[context.id]?.findIndex(item => item.expect === "certified");
          if (step >= 0) {
            data.lessons[context.id] = step;
            render();
          }
        }
        signal("certified");
      }
    } else if (stage?.expect === "changed-run") {
      const production = trials[0].worker_events?.find(event => event.worker_id === "production" &&
        event.requested_priority === 45);
      if (production) {
        data.comparison.after = completionOrder(trials[0]);
        signal("changed-run");
      }
    } else if (stage?.expect === "native" &&
        (context.id !== ledger || (practice && result.overall_result === "PASS"))) {
      if (context.id === first && (data.lessons[first] || 0) === 1) {
        data.comparison.before = completionOrder(trials[0]);
      }
      signal("native");
    } else if (result.overall_result === "PASS" && !practice) {
      signal("passed");
    }
    render();
  }

  function mount() {
    element("training-introduction").innerHTML = `
      <section id="training-welcome" class="training-welcome" aria-labelledby="welcome-title" hidden>
        <div class="welcome-copy">
        <p class="training-kicker">Axiom Systems · Field Engineering</p>
        <h1 id="welcome-title">Welcome to Axiom Systems</h1>
        <p>You’re Axiom’s new field engineer. We build controllers for customers who care what happens first.</p>
        <p>Tune existing designs on a real QNX target. Once you’ve learned the workstation, you’ll build controllers of your own.</p>
        <p><strong>First job</strong> Get Northline’s safety check to finish first.</p>
        <div class="training-actions">
          <button id="begin-training" class="training-primary" type="button">Begin training <span aria-hidden="true">→</span></button>
          <button id="welcome-skip" class="training-link" type="button">Open workstation without guidance</button>
        </div>
        </div>
        <div class="commissioning-panel" aria-hidden="true">
          <div class="commissioning-emblem"><i></i><i></i><i></i></div>
        </div>
      </section>`;
    element("training-slot").innerHTML = `
      <section id="training-card" class="training-card" aria-labelledby="lesson-title" hidden>
        <div class="lesson-copy" aria-live="polite">
          <div class="lesson-heading">
            <p id="lesson-number" class="training-kicker"></p>
            <h2 id="lesson-title" tabindex="-1"></h2>
          </div>
          <p id="lesson-instruction"></p>
          <details id="lesson-engineering-note" class="lesson-engineering-note" hidden><summary>How it works</summary><p></p></details>
          <p id="lesson-comparison" hidden></p>
        </div>
        <button id="lesson-action" class="training-primary" type="button" hidden></button>
      </section>`;
    const menu = document.createElement("details");
    menu.className = "training-menu";
    menu.innerHTML = `<summary>Training &amp; help</summary><div>
      <button id="training-handbook" type="button">Field notes for this order</button>
      <button id="training-replay" type="button">Replay this lesson</button>
      <button id="training-skip" type="button">Skip guided assistance</button>
      <button id="training-reset" type="button">Reset training progress</button>
      <small>Training settings never reset campaign progress.</small>
    </div>`;
    document.querySelector(".topbar-right").prepend(menu);
    menu.addEventListener("click", event => { if (event.target.matches("button")) menu.open = false; });
    element("training-handbook").addEventListener("click", () => adapter?.handbook());
    card = element("training-card");
    welcome = element("training-welcome");
    title = element("lesson-title");
    instruction = element("lesson-instruction");
    action = element("lesson-action");
    restart = element("training-replay");
    skip = element("training-skip");
    new MutationObserver(highlightEvents).observe(document.body, {
      childList: true, subtree: true, attributes: true,
      attributeFilter: ["open", "hidden", "data-capture-playing"],
    });
    window.addEventListener("resize", () => focused?.scrollIntoView({ block: "nearest", inline: "nearest" }));
    const reveal = () => { data.introSeen = true; data.forceIntro = false; persist(); render(); title?.focus(); };
    element("begin-training").addEventListener("click", reveal);
    element("welcome-skip").addEventListener("click", () => { data.skipped = true; reveal(); });
    skip.addEventListener("click", () => { adapter?.exitPractice?.(); data.skipped = true; persist(); render(); });
    restart.addEventListener("click", () => {
      if (!lessons[context?.id]) return;
      adapter?.exitPractice?.();
      data.skipped = false;
      data.lessons[context.id] = 0;
      persist();
      render();
      title.focus();
    });
    element("training-reset").addEventListener("click", () => {
      adapter?.exitPractice?.();
      data = empty();
      data.introSeen = Boolean(context?.construction);
      data.forceIntro = !context?.construction;
      persist();
      if (data.forceIntro && context?.id !== first) adapter?.navigate(first);
      else render();
    });
    action.addEventListener("click", () => {
      if (stage?.destination) {
        const destination = stage.destination;
        signal("next");
        adapter.navigate(destination);
      } else if (stage?.expect === "practice") {
        adapter.startPractice();
        signal("practice");
      } else if (stage?.expect === "leave-practice") {
        adapter.exitPractice();
        signal("leave-practice");
      } else {
        signal("continue");
      }
    });
  }

  function practiceSnapshot(value) {
    if (value !== undefined) {
      data.practice = value;
      persist();
    }
    return !data.skipped ? data.practice : null;
  }

  function workerName(id) { return workerNames[id] || id.replaceAll("_", " "); }

  function completionOrder(trial) {
    return trial.worker_events.filter(event => event.event === "CPU_COMPLETE")
      .sort((left, right) => left.t_ns - right.t_ns).map(event => event.worker_id);
  }

  const goal = () => !card?.hidden ? stage?.expect : null;
  const playbackMoment = event => {
    const expect = goal();
    return expect === `event:${event.event}:${event.worker_id}` ||
      expect === `event:${event.event}` ||
      (stage?.title === "Why urgent work can wait" && event.detail === "mutex_contention");
  };
  return { mount, setContext, signal, render, highlightEvents, nativeResult, practiceSnapshot,
    launchState: () => ({ started: data.introSeen, restarting: data.forceIntro }),
    hasProgress: id => Boolean(data.lessons[id]),
    hasSeenPlayback: () => [first, critical, delivery].some(id => data.lessons[id] >= 2),
    workerName, goal, playbackMoment, evaluationAction, guided: () => Boolean(goal() && goal() !== "passed") };
})();
