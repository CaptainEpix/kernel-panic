"use strict";

const WorkOrders = (() => {
  const storageKey = "kernel-panic-accepted-orders-v1";
  const commissioningCustomers = {
    assignment_01_first_shift: "Northline Foods",
    assignment_02_critical_section: "Aster Robotics",
    assignment_03_special_delivery: "Morrow Medical",
  };
  const assignmentNotes = {
    assignment_01_first_shift: "Tune the worker priorities and check the finish order.",
    assignment_02_critical_section: "Use the recorded lock handoff to see where Controller waits.",
    assignment_03_special_delivery: "Follow the request and reply to check where the dispatch waits.",
    batch_ledger: "Build the design yourself. Decide which operations the controller needs and how to divide them among threads.",
  };
  const accepted = new Set();
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey));
    if (Array.isArray(saved)) for (const id of saved) {
      if (typeof id === "string" && /^[A-Za-z0-9_-]{1,31}$/.test(id)) accepted.add(id);
    }
  } catch { /* Acceptance remains available for this session. */ }

  let dialog, trigger, criteria, order, promptEligible = false, firstEntry = false;
  const within = selector => dialog.querySelector(selector);

  function commissioning(puzzle) {
    return {
      id: puzzle.puzzle_id, number: puzzle.campaign_order, title: puzzle.title,
      customer: commissioningCustomers[puzzle.puzzle_id], briefing: puzzle.briefing,
      requirements: puzzle.mandatory_objectives.map(item => item.description),
      constraints: [...new Set(puzzle.engineering_constraints.map(item => item.description))],
      notes: [puzzle.educational_context, puzzle.technical_explanation],
      cases: puzzle.evaluation_cases.map(item => ({ title: item.title, details: [item.scenario] })),
    };
  }

  function construction(assignment) {
    const requirements = [...assignment.requirements];
    const calculation = assignment.mandatory_objectives.find(item => item.type === "input_calculations_before_output");
    if (calculation) {
      const inputs = calculation.inputs.map(id => id.replaceAll("_", " ")).join(" and ");
      requirements.splice(1, 0, `Complete the calculations for ${inputs} before publishing ${calculation.output}.`);
    }
    const constraints = [];
    if (assignment.mandatory_objectives.some(item => item.type === "all_messages_replied")) {
      constraints.push("If the design sends messages, each request must receive a reply and complete.");
    }
    const budget = assignment.budget;
    constraints.push(`Up to ${budget.max_components} threads, ${budget.max_endpoints} message channels, ${budget.max_resources} mutexes, and ${budget.max_shared_slots} shared slots.`,
      `Up to ${budget.max_operations_per_worker} operations per thread and ${budget.max_total_operations} in the design.`,
      `Native evidence limit of ${budget.max_events} events and a ${budget.duration_limit_ms / 1000}-second workload limit.`);
    return {
      id: assignment.assignment_id, number: assignment.campaign_order, title: assignment.title,
      revision: assignment.contract_revision,
      customer: assignment.customer, briefing: assignment.briefing, requirements, constraints,
      role: assignmentNotes[assignment.assignment_id],
      notes: [assignment.engineering_context],
      cases: assignment.input_cases.map(item => ({ title: item.id.replaceAll("_", " "),
        details: item.inputs.map(input => `${input.id}: ${input.start} to ${input.end} inclusive`) })),
    };
  }

  function textElement(tag, text) {
    const element = document.createElement(tag);
    element.textContent = text;
    return element;
  }

  function remember(id) {
    accepted.add(id);
    try { localStorage.setItem(storageKey, JSON.stringify([...accepted])); } catch { /* Session only. */ }
  }

  function bindPopover(details) {
    document.addEventListener("pointerdown", event => {
      if (details.open && !details.contains(event.target)) details.open = false;
    });
    details.addEventListener("keydown", event => {
      if (event.key === "Escape" && details.open) {
        details.open = false;
        details.querySelector("summary").focus();
      }
    });
  }

  function mount() {
    dialog = document.querySelector("[data-work-order]");
    trigger = document.querySelector("[data-open-work-order]");
    criteria = document.getElementById("order-criteria");
    dialog.innerHTML = `
      <header class="order-brief-head">
        <p class="training-kicker" data-brief-register></p>
        <h2 id="work-order-heading">Work Order</h2>
        <p class="order-brief-client" data-brief-client></p>
      </header>
      <div class="order-brief-body">
        <section aria-label="Customer briefing">
          <h3>Customer request</h3>
          <p data-brief-copy></p>
          <p data-brief-role></p>
          <details data-brief-notes><summary>Engineering notes</summary><div></div></details>
        </section>
        <section aria-label="Requirements">
          <h3>Requirements</h3>
          <ul data-brief-requirements></ul>
          <details data-brief-constraints><summary>Design limits</summary><ul></ul></details>
          <details data-brief-cases><summary>Test cases</summary><div class="order-case-list"></div></details>
        </section>
      </div>
      <footer class="order-brief-footer">
        <button type="button" class="button button-secondary" data-close-work-order>Close briefing</button>
        <button type="button" class="training-primary" data-accept-work-order>Accept Work Order <span aria-hidden="true">→</span></button>
      </footer>`;
    trigger.disabled = true;
    trigger.addEventListener("click", () => open());
    within("[data-close-work-order]").addEventListener("click", () => dialog.close());
    within("[data-accept-work-order]").addEventListener("click", () => {
      remember(order.id);
      dialog.close("accepted");
      GameAudio.effect("work_order_accepted");
      const lesson = document.getElementById("lesson-title");
      (lesson?.getClientRects().length ? lesson : document.getElementById("assignment-title")).focus();
    });
    dialog.addEventListener("cancel", event => { if (firstEntry) event.preventDefault(); });
    bindPopover(criteria);
    for (const details of document.querySelectorAll("details[data-popover]")) bindPopover(details);
  }

  function present(nextOrder, { available, previouslyUsed, reviewOnly = false }) {
    if (order?.id !== nextOrder.id) {
      criteria.open = false;
      for (const detail of dialog.querySelectorAll("details")) detail.open = false;
    }
    order = nextOrder;
    promptEligible = available && !reviewOnly;
    if (previouslyUsed && !accepted.has(order.id)) remember(order.id);
    trigger.disabled = false;
    const [requirements, constraints, notes] = [order.requirements, order.constraints, order.notes];
    within("#work-order-heading").textContent = order.title;
    const revision = order.revision ? ` · Revision ${order.revision}` : "";
    within("[data-brief-register]").textContent = `Axiom Systems · Work Order ${String(order.number).padStart(2, "0")}${revision}`;
    document.getElementById("customer-line").textContent = within("[data-brief-client]").textContent = order.customer;
    within("[data-brief-copy]").textContent = order.briefing;
    const role = order.role || assignmentNotes[order.id];
    within("[data-brief-role]").textContent = role || "";
    within("[data-brief-role]").hidden = !role;
    within("[data-brief-notes] div").replaceChildren(...notes.map(note => textElement("p", note)));
    within("[data-brief-notes]").hidden = !notes.length;
    within("[data-brief-requirements]").replaceChildren(...requirements.map(item => textElement("li", item)));
    within("[data-brief-constraints] ul").replaceChildren(...constraints.map(item => textElement("li", item)));
    within("[data-brief-constraints]").hidden = !constraints.length;
    within("[data-brief-cases] > div").replaceChildren(...order.cases.map(item => {
      const group = textElement("div", "");
      group.append(textElement("strong", item.title), ...item.details.map(line => textElement("p", line)));
      return group;
    }));
    criteria.querySelector("ul").replaceChildren(...requirements.map(item => textElement("li", item)));
    criteria.hidden = false;
  }

  function open({ automatic = false, notes = false } = {}) {
    if (!order || dialog.open) return;
    firstEntry = promptEligible && !accepted.has(order.id);
    if (automatic && (!firstEntry || document.body.hasAttribute("data-training-intro"))) return;
    criteria.open = false;
    notes &&= !within("[data-brief-notes]").hidden;
    within("[data-brief-notes]").open = notes;
    within("[data-close-work-order]").hidden = firstEntry;
    within("[data-accept-work-order]").hidden = !firstEntry;
    dialog.showModal();
    within(firstEntry ? "[data-accept-work-order]" : notes ? "[data-brief-notes] summary" : "[data-close-work-order]").focus();
  }

  return { commissioning, construction, mount, present, open };
})();

if (typeof module !== "undefined") module.exports = WorkOrders;
