"use strict";

const WorkOrders = (() => {
  const storageKey = "kernel-panic-accepted-orders-v1";
  const commissioningCustomers = {
    assignment_01_first_shift: "Northline Foods",
    assignment_02_critical_section: "Aster Robotics",
    assignment_03_special_delivery: "Morrow Medical",
  };
  const assignmentNotes = {
    assignment_01_first_shift: "A late safety check leaves the plant without confirmation when the line starts. Adjust how QNX prioritizes the existing workers and watch which finishes first.",
    assignment_02_critical_section: "Delayed calibration holds up the arm controller. Investigate what happens when one worker holds a resource that another needs while diagnostics also wants processor time.",
    assignment_03_special_delivery: "A dispatch request loses time while it waits for the service process. Configure the existing system and follow the request and reply on the graph.",
    batch_ledger: "Commissioning gave you existing systems to tune. Here you decide what work the controller does, which threads do it, and when to publish the ledger. Use as many threads as your design needs. A mutex or message channel is optional.",
    shared_actuator: "Design how the controller keeps track of two contributions. The order checks both the final value and how the contributions were coordinated.",
    telemetry_router: "Design how the controller carries source values and acknowledgements through the system. The order checks message delivery as well as the reported plant total.",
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
      role: assignmentNotes[assignment.assignment_id] || assignment.engineering_context,
      notes: assignmentNotes[assignment.assignment_id] ? [assignment.engineering_context] : [],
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
        <h2 id="work-order-heading">Work order</h2>
        <p class="order-brief-client" data-brief-client></p>
      </header>
      <div class="order-brief-body">
        <section aria-label="Customer briefing">
          <h3>Customer request</h3>
          <p data-brief-copy></p>
          <h3>Your assignment</h3>
          <p data-brief-role></p>
          <details data-brief-notes><summary>Engineering notes</summary><div></div></details>
        </section>
        <section aria-label="Acceptance requirements">
          <h3>Acceptance requirements</h3>
          <ul data-brief-requirements></ul>
          <details data-brief-constraints><summary>Engineering constraints</summary><ul></ul></details>
          <details data-brief-cases><summary>Test cases</summary><div class="order-case-list"></div></details>
        </section>
      </div>
      <footer class="order-brief-footer">
        <p>Run checks one workload or set of inputs. Certify checks the same design against every required test case on QNX.</p>
        <button type="button" class="button button-secondary" data-close-work-order>Close briefing</button>
        <button type="button" class="training-primary" data-accept-work-order>Accept Work Order <span aria-hidden="true">→</span></button>
      </footer>`;
    trigger.disabled = true;
    trigger.addEventListener("click", () => open());
    within("[data-close-work-order]").addEventListener("click", () => dialog.close());
    within("[data-accept-work-order]").addEventListener("click", () => {
      remember(order.id);
      dialog.close("accepted");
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
    within("[data-brief-register]").textContent = `Axiom Systems · Work order ${String(order.number).padStart(2, "0")}${revision}`;
    document.getElementById("customer-line").textContent = within("[data-brief-client]").textContent = order.customer;
    within("[data-brief-copy]").textContent = order.briefing;
    within("[data-brief-role]").textContent = order.role || assignmentNotes[order.id];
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

const CampaignRegister = (() => {
  const sectionNames = {
    engineer_commissioning: "Commissioning",
    customer_work_orders: "Engineering qualification",
    field_contracts: "Field contracts",
  };
  let dialog, sections, choose;
  function element(tag, className, value) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (value) node.textContent = value;
    return node;
  }

  function open() {
    if (dialog.open) return;
    dialog.showModal();
    dialog.querySelector("h2").focus();
  }

  function mount(onChoose) {
    dialog = document.getElementById("campaign-register");
    sections = dialog.querySelector(".register-sections");
    choose = onChoose;
    document.getElementById("browse-orders").addEventListener("click", open);
  }

  function render(assignments, activeId) {
    const labels = new Map(assignments.map(order => [order.puzzle_id, order.title]));
    sections.replaceChildren();
    for (const [section, title] of Object.entries(sectionNames)) {
      const orders = assignments.filter(order => order.section === section);
      if (!orders.length) continue;
      const group = element("section", "register-group");
      const grid = element("div", "register-grid");
      group.append(element("h3", "", title), grid);
      for (const order of orders) {
        const current = order.puzzle_id === activeId;
        const button = element("button", "register-order");
        const available = order.available || order.completed;
        button.type = "button";
        button.disabled = !available;
        button.dataset.order = order.puzzle_id;
        button.dataset.registerStatus = order.completed && !order.requires_revalidation ? "certified" : available ? "available" : "locked";
        if (current) button.setAttribute("aria-current", "step");
        const number = String(order.campaign_order).padStart(2, "0");
        const status = order.requires_revalidation ? "Recertify"
          : order.completed ? "Certified" : order.available ? "Available" : "Locked";
        button.append(element("span", "register-order-number", number),
          element("strong", "", order.title), element("span", "register-order-status", status));
        const missing = order.blocked_by?.map(id => labels.get(id)).filter(Boolean) || [];
        if (!available && missing.length) {
          const displayed = missing.length > 2 ? `${missing.length} prior orders` : missing.join(" and ");
          button.append(element("span", "register-order-requires", `Requires ${displayed}`));
        }
        button.addEventListener("click", () => {
          if (choose(order.puzzle_id) !== false) dialog.close();
        });
        grid.append(button);
      }
      sections.append(group);
    }
  }

  return { mount, render, open };
})();

if (typeof module !== "undefined") module.exports = WorkOrders;
