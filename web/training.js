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
  const certify = step("Make it official", "A test case gives your design a different workload or set of inputs. Choose Certify to test this same design against every required case on QNX.",
    "certified", "inspector run result timeline certify", "#certify-button", null,
    "Validation checks whether QNX can run this design under the work order’s limits. The native case results check what the design actually did. After certification you can improve the design and certify a new revision.");
  const next = (title, destination, label) =>
    { return { ...step(title, "The customer accepted this order. Open the next work order when you are ready.",
      "next", "inspector run result timeline certify campaign"), destination, button: label }; };

  const lessons = {
    [first]: [
      step("Meet a worker", "Each box is a worker with one responsibility. These workers are threads, separate sequences of instructions that QNX can schedule. Select Safety Check in the schematic.",
        "worker:safety", "", '[data-worker="safety"]'),
      step("Try the starter", "The inspector shows the selected worker’s settings. Leave them as they are for now. Press Run Case to send one test to the QNX machine.",
        "native", "inspector run", "#run-button"),
      step("Watch who finishes first", "The workers become ready together and share one processor. Watch who finishes first, then continue playback to compare that order with the customer’s requirement.",
        "continue", "inspector run result", "#result-summary", "I’ve read the result",
        "Concurrent work can overlap in time even on one processor. QNX chooses which ready thread gets processor time. The graph joins recorded application events, so a bar can include time spent waiting for the processor."),
      step("Find where a worker finished", "Select the highlighted end marker on the Quality Log lane to revisit that point in the capture.",
        "event:CPU_COMPLETE:quality_log", "run result timeline", ".timeline-panel"),
      step("Try a priority change", "Scheduling is how QNX decides which ready thread runs. In this fixed scheduling policy, higher priority takes precedence. Select Production Update and change its priority from 30 to 45. Leave Safety Check as it is for this experiment.",
        "parameter:production_priority:45", "inspector run result", '[data-worker="production"], [data-parameter="production_priority"]'),
      step("Run the experiment", "Run the same case again with Production Update at priority 45. Compare which worker finishes first with the earlier run.",
        "changed-run", "inspector run result", "#run-button"),
      step("Compare the two runs", "Compare the finish order below the graph with the previous capture. Look for the worker whose bar now ends first.",
        "continue", "inspector run result timeline", "#result-summary", "Try the customer exercise"),
      exercise("Try your own settings so Safety Check finishes before both other workers. Run a case and use the customer checks to see what still needs work."),
      certify,
      next("First Shift accepted", critical, "Open Critical Section"),
    ],
    [critical]: [
      step("Meet a shared resource", "Both the controller and maintenance need the same calibration resource. A mutex gives one worker ownership at a time, like a single key. Select Maintenance, which takes the key first.",
        "worker:maintenance", "", '[data-worker="maintenance"]'),
      step("Watch the handoff", "Run the starter. When two workers need the same mutex, the second makes an attempt and waits for its turn. The striped bar connects the recorded attempt and acquisition.",
        "native", "inspector run", "#run-button"),
      step("Find the key changing hands", "Select the highlighted lock marker on the Maintenance lane. That is when Maintenance recorded taking the key.",
        "event:MUTEX_ACQUIRED:maintenance", "inspector run result timeline", ".timeline-panel"),
      step("Why urgent work can wait", "The urgent controller depends on a less urgent lock owner. That is priority inversion. Compare Maintenance’s sampled priority with its configured base as playback continues.",
        "continue", "inspector run result timeline", "#result-summary", "Try the customer exercise",
        "With mutex priority inheritance enabled, QNX can temporarily raise the owner’s effective priority while the urgent worker waits. It helps the owner finish and release the lock. The graph shows individual samples."),
      exercise("Adjust the setup so the Controller gets the key before Diagnostics finishes. Keep the required base-priority order and use Run to test your choices."),
      certify,
      next("Critical Section accepted", delivery, "Open Special Delivery"),
    ],
    [delivery]: [
      step("Meet the message sender", "The dispatch client asks a service in another process to do work. The client waits for the reply before proceeding. Select Dispatch Client.",
        "worker:dispatch_client", "", '[data-worker="dispatch_client"]', null,
        "A process is a running program with its own address space. A process can contain more than one thread. QNX messages let threads exchange information across a process boundary."),
      step("Follow a live request", "Run the starter to capture the message and reply between the two processes.",
        "native", "inspector run", "#run-button"),
      step("Find the request", "A request carries information to the service. Follow the blue arrow and select the receipt marker to see where the service took the request.",
        "event:MESSAGE_RECEIVED:service", "inspector run result timeline", ".timeline-panel"),
      step("Find the reply", "A synchronous exchange holds up the sending thread until the service replies. Follow the reply arrow and select the highlighted marker on Service’s lane.",
        "event:MESSAGE_REPLY:service", "inspector run result timeline", ".timeline-panel"),
      step("Urgency can travel with a request", "Select the highlighted priority sample on Service’s lane. QNX can let a service handle a synchronous request at the client’s urgency. The base priority stays within the customer’s limit.",
        "continue", "inspector run result timeline", "#result-summary", "Try the customer exercise"),
      exercise("Make the Service deliver a valid reply before Background finishes. Test your choice without exceeding the Service’s base-priority limit."),
      certify,
      next("Commissioning complete", ledger, "Open construction training"),
    ],
    [ledger]: [
      step("Build your first worker", "You tuned existing systems in commissioning. In Batch Ledger you design what the controller does and how to divide the work. Start with a small practice draft to follow one number from input to output.",
        "practice", "canvas", "#canvas", "Start practice draft",
        "Your customer design stays separate. A thread gives you a place to assign a responsibility. One thread can do several operations. Add threads when their ability to do independently scheduled work helps your design."),
      step("Add a thread", "A thread is a sequence of work QNX can schedule independently. Create one in the Component Bay. Its job in this practice is to read a number and report it.",
        "add-worker", "canvas palette", "#add-worker", null,
        "All workers in this construction editor are native QNX threads in one process. The editor gives each thread an ordered list of supported operations."),
      step("Select the new worker", "Select your new worker to see its responsibilities. The inspector is where you assign the steps it will perform.",
        "select-practice-worker", "canvas palette editor", "[data-practice-worker]"),
      step("Give the worker one operation", "An operation is one action the worker performs. Choose Load Input and click Add so the thread can get information from the test case.",
        "add-load", "canvas editor", ".add-operation"),
      step("Read a trusted input", "The test case supplies Range Low. Open Load Input’s operands and switch from Start to End. The operation stores that number in a named local value for this worker to use later.",
        "configure-input", "canvas editor", ".operation-list", null,
        "Operands specify what an operation reads or writes. A local value belongs to this worker. Another worker can receive information through an explicit message or shared resource when the design calls for it."),
      step("Publish the value", "A number kept inside a worker is still private to its operation list. Add Publish Output and open its operands. Publishing delivers that local value under the output name ledger_total so the test can check it.",
        "inspect-publish", "canvas editor", ".operation-list"),
      step("Find the shared resource", "Select Practice Lock on the canvas. It is a mutex, like the key in Critical Section. Workers reference a mutex by selecting it in a lock operation’s operands.",
        "select-resource", "canvas editor", '[data-id="practice_lock"]'),
      step("Reference the mutex", "Select your worker again. Add Mutex Lock and then Mutex Unlock. Both operations should reference Practice Lock. The two operations take and return the same key.",
        "use-resource", "canvas editor", "[data-practice-worker], .add-operation"),
      step("Put the workers in order", "Your worker starts after Setup Worker finishes. Under ‘Wait for these threads to finish’, select Setup Worker. QNX enforces that order when the plan runs.",
        "dependency", "canvas editor", ".dependency-list", null,
        "A start dependency holds a worker’s operations until a prerequisite finishes. Repositioning a box only changes the drawing. When you run, look for Setup Worker finishing and the next worker’s dependency check on the graph."),
      step("Run the practice draft", "The validated plan can be sent to QNX. Press Run Case to see whether the worker reads and publishes the correct number for this practice case.",
        "native", "canvas editor run", "#run-button"),
      step("Find the published value", "Select the highlighted output marker on your worker’s lane. The graph shows the number QNX recorded at publication. Matching the expected number is the functional check for this practice case.",
        "event:FUNCTIONAL_OUTPUT", "canvas editor run result timeline", ".timeline-side", null,
        "The inspector identifies the operation that published the number. Playback displays recorded values and events. A private intermediate value appears only if the native executor recorded it."),
      step("Return to the customer design", "The customer order checks both what you publish and what happens before publication. Return to your design, then open Work Order for the full contract.",
        "leave-practice", "canvas editor run result timeline", "#briefing-button", "Return to my design",
        "Functional requirements check the delivered numbers. Behavioral requirements check how the observed work happened, such as completing both calculations before reporting the total."),
      { ...exercise("Choose how to calculate both customer ranges and publish the required total. Run a case, then use its customer checks to see what still needs work."),
        show: ["canvas", "palette", "editor", "run", "result", "timeline", "design"] },
      { ...certify, show: ["canvas", "palette", "editor", "run", "result", "timeline", "certify", "design"] },
      { ...next("Batch Ledger accepted", "shared_actuator", "Open Shared Actuator"),
        show: ["canvas", "palette", "editor", "run", "result", "timeline", "certify", "campaign", "design"],
        instruction: "Certification stores measurements for designs that pass. Personal Records lets you revisit a certified design. The next order asks you to coordinate access to shared state." },
    ],
    shared_actuator: [
      step("Shared state in the construction editor", "Two contributions can reach the controller close together. A shared value needs clear ownership when it is read or updated. Use the Work Order to see what evidence the customer accepts, and the Field Handbook for mutexes and shared slots.", "continue",
        "canvas palette editor run result timeline certify campaign design", "#handbook-button", "Open the workbench"),
    ],
    telemetry_router: [
      step("Follow a route through the system", "A channel is where QNX delivers client requests to a service. After a run, follow send, receipt, reply and client completion. Those events let you check how each source reached the reported total.", "continue",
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
          "run-button": "Press Run Case to make a new capture.",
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
        <h1 id="welcome-title">Welcome to commissioning</h1>
        <p>You’re a new field engineer at Axiom Systems. We build controllers for factories, medical dispatch and other systems where the order of events matters.</p>
        <p>Your job is to adjust and test designs on a real QNX machine. Commissioning gives you a safe place to learn the workstation before you build systems for customers.</p>
        <p><strong>Start with First Shift.</strong> You’ll meet one worker, run one test and read what happened.</p>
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
