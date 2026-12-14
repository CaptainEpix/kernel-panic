"use strict";

const CampaignMap = (() => {
  const byId = orders => new Map(orders.map(order => [order.puzzle_id, order]));
  const number = order => String(order.campaign_order).padStart(2, "0");
  const sections = {
    engineer_commissioning: "Commissioning", customer_work_orders: "Qualification",
    field_contracts: "Field contract", final_assignment: "Final assignment",
  };
  const labels = {
    locked: ["Locked", "lock"], available: ["Available", "→"],
    working: ["In progress", "◐"], certified: ["Certified", "✓"],
    revised: ["Recertify", "↻"],
  };

  function status(order, recentId) {
    if (!order.available) return "locked";
    if (order.requires_revalidation) return "revised";
    if (order.completed) return "certified";
    if (order.has_saved_solution || order.last_result || order.puzzle_id === recentId) return "working";
    return "available";
  }

  function immediateParents(order, indexed) {
    const parents = order.prerequisites;
    const ancestors = new Set(parents.flatMap(id => indexed.get(id)?.prerequisites || []));
    return parents.filter(id => !ancestors.has(id));
  }

  function positions(orders, parents) {
    const placements = new Map();
    const offsets = { engineer_commissioning: 0, customer_work_orders: 0 };
    for (const order of orders) {
      const id = order.puzzle_id;
      const section = order.section;
      if (section === "engineer_commissioning" || section === "customer_work_orders") {
        const index = offsets[section]++;
        placements.set(id, section === "engineer_commissioning" ? [1 + 6 * index, 2] : [13 - 6 * index, 4]);
      } else if (section === "final_assignment") {
        placements.set(id, [13, 6, 2]);
      } else {
        const parent = parents.get(id)[0];
        const [column, row, span] = placements.get(parent) || [];
        if (row < 6 || !row) {
          placements.set(id, [1, 6, 2]);
        } else if (span === 2) {
          const secondBranch = [...placements.values()].some(([placed]) => placed === column + 3);
          placements.set(id, [column + 3, secondBranch ? 7 : 6]);
        } else {
          placements.set(id, [column + 3, row]);
        }
      }
    }
    return placements;
  }

  function node(tag, className, copy) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (copy !== undefined) item.textContent = copy;
    return item;
  }

  function drawWires(svg, cards, parents, indexed) {
    const frame = svg.getBoundingClientRect();
    const point = card => {
      const box = card.getBoundingClientRect();
      return { left: box.left - frame.left, right: box.right - frame.left,
        top: box.top - frame.top, bottom: box.bottom - frame.top,
        x: box.left + box.width / 2 - frame.left, y: box.top + box.height / 2 - frame.top };
    };
    svg.replaceChildren();
    for (const [childId, links] of parents) {
      const target = point(cards.get(childId));
      for (const parentId of links) {
        const source = point(cards.get(parentId));
        let path;
        if (target.top >= source.bottom && Math.abs(target.x - source.x) < 24) {
          const middle = (source.bottom + target.top) / 2;
          path = `M ${source.x} ${source.bottom} V ${middle} H ${target.x} V ${target.top}`;
        } else {
          const right = target.x > source.x;
          const start = right ? source.right : source.left;
          const end = right ? target.left : target.right;
          const middle = (start + end) / 2;
          path = `M ${start} ${source.y} H ${middle} V ${target.y} H ${end}`;
        }
        const wire = document.createElementNS(svg.namespaceURI, "path");
        wire.setAttribute("d", path);
        wire.dataset.earned = CampaignNavigation.current(indexed.get(parentId));
        svg.append(wire);
      }
    }
  }

  function render(payload) {
    const $ = id => document.getElementById(id);
    const orders = payload.assignments;
    const indexed = byId(orders);
    const parents = new Map(orders.map(order => [order.puzzle_id, immediateParents(order, indexed)]));
    const placements = positions(orders, parents);
    const resume = CampaignNavigation.resume(orders);
    const recentId = CampaignNavigation.recent();
    const cards = new Map();
    const grid = $("campaign-grid");
    const main = $("campaign-main");
    const requested = new URLSearchParams(location.search).get("order");
    let selected = null;

    function select(order, sound = false) {
      if (!order) return;
      if (selected) cards.get(selected.puzzle_id).setAttribute("aria-pressed", "false");
      selected = order;
      cards.get(order.puzzle_id).setAttribute("aria-pressed", "true");
      if (sound) CampaignNavigation.cue("assignment-selected", { assignment: order.puzzle_id });
      $("selected-number").textContent = `WORK ORDER ${number(order)} / ${sections[order.section]}`;
      $("selected-title").textContent = order.title;
      const state = status(order, recentId);
      $("selected-status").dataset.state = state;
      $("selected-status").textContent = labels[state][0];
      $("selected-customer").hidden = !order.customer;
      $("selected-customer").textContent = order.customer || "";
      $("selected-briefing").textContent = order.briefing;
      const missing = order.blocked_by.map(id => indexed.get(id).title);
      const final = order.section === "final_assignment";
      const gate = $("selected-gate");
      const progress = final ? `${order.prerequisites.length - missing.length} of ${order.prerequisites.length} prerequisites certified.` : "";
      gate.hidden = !final && !missing.length && !order.requires_revalidation;
      gate.textContent = order.requires_revalidation && order.available
        ? "Your earlier certification is part of your record. Certify again to meet the current contract."
        : [final ? `Requires current certification for all preceding orders. ${progress}` : "",
          missing.length > 0 && missing.length <= 4 ? `Still required: ${missing.join(", ")}.` : "",
          !final && missing.length > 4 ? `${missing.length} prerequisite Work Orders remain.` : ""].filter(Boolean).join(" ");
      const enter = $("enter-order");
      enter.hidden = !order.available;
      enter.textContent = order.requires_revalidation ? "Open Work Order to recertify →" :
        order.completed ? "Revisit Work Order →" : state === "working" ? "Continue Work Order →" : "Enter Work Order →";
      if (order.available) enter.href = CampaignNavigation.route(order);
      else enter.removeAttribute("href");
      $("resume-order").hidden = !resume || resume.puzzle_id === order.puzzle_id;
    }

    for (const order of orders) {
      const id = order.puzzle_id;
      const state = status(order, recentId);
      const [label, symbol] = labels[state];
      const [column, row, span = 1] = placements.get(id);
      const card = node("button", "map-order");
      card.type = "button";
      card.dataset.order = id;
      card.dataset.state = state;
      card.dataset.section = order.section;
      card.style.gridColumn = `${column} / span 3`;
      card.style.gridRow = `${row} / span ${span}`;
      card.setAttribute("aria-pressed", "false");
      const top = node("span", "map-node-head");
      const icon = node("span", `node-icon${symbol === "lock" ? " lock-icon" : ""}`, symbol === "lock" ? "" : symbol);
      icon.setAttribute("aria-hidden", "true");
      top.append(node("span", "node-number", number(order)), icon);
      card.append(top, node("strong", "node-title", order.title), node("span", "node-status", label));
      card.addEventListener("click", () => select(order, true));
      cards.set(id, card);
      grid.append(card);
    }
    if (resume) {
      $("resume-order").href = CampaignNavigation.route(resume);
      $("resume-order").textContent = `Resume ${resume.title} →`;
    }
    select(indexed.get(requested) || resume || orders[0]);
    $("view-ending").hidden = !payload.completion.finished;
    $("campaign-count").textContent = `${payload.completion.certified} / ${payload.completion.total}`;
    const progress = $("campaign-progress");
    progress.max = payload.completion.total;
    progress.value = payload.completion.certified;
    $("campaign-completion").hidden = false;
    main.hidden = false;
    const wires = $("campaign-wires");
    new ResizeObserver(() => drawWires(wires, cards, parents, indexed)).observe(grid);
    $("enter-order").addEventListener("click", () => CampaignNavigation.cue("assignment-entered", { assignment: selected.puzzle_id }));
    $("resume-order").addEventListener("click", () => CampaignNavigation.cue("assignment-entered", { assignment: resume.puzzle_id }));
  }

  async function start() {
    const message = document.getElementById("campaign-message");
    try {
      const response = await fetch("/api/campaign", { cache: "no-store" });
      if (!response.ok) throw new Error("Campaign unavailable");
      const data = await response.json();
      const scene = document.body.dataset.audioScene;
      if (scene === "completion") {
        if (!data.completion.finished) { location.replace("/campaign"); return; }
        document.getElementById("ending-count").textContent = `${data.completion.certified} / ${data.completion.total}`;
        document.getElementById("ending").hidden = false;
      } else {
        render(data);
      }
      message.hidden = true;
      CampaignNavigation.cue("scene", { scene });
      if (scene === "completion") CampaignNavigation.cue("completion-flourish");
    } catch {
      message.textContent = "Could not read the local campaign. Reload this page to try again.";
    }
  }

  return { start, immediateParents, positions, status };
})();

if (typeof module !== "undefined") module.exports = CampaignMap;
else {
  void CampaignMap.start();
  window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
}
