"use strict";

const ExecutionGraph = (() => {
  const eventLabels = {
    WORKLOAD_START: "Capture opened", WORKLOAD_COMPLETE: "Capture ended",
    WORKER_CREATE: "Created", WORKER_READY: "Ready", WORKER_RELEASED: "Released to start",
    WORKER_COMPLETE: "Worker finished", SCHED_OBSERVED: "Priority sample",
    CPU_START: "Work start", CPU_COMPLETE: "Work end", OP_START: "Operation start", OP_COMPLETE: "Operation end",
    MUTEX_ATTEMPT: "Lock attempt", MUTEX_ACQUIRED: "Lock acquired", MUTEX_RELEASED: "Lock released",
    IPC_SEND_ATTEMPT: "Request issued", MESSAGE_RECEIVED: "Request received",
    MESSAGE_REPLY: "Reply issued", IPC_COMPLETE: "Client completed exchange",
    FUNCTIONAL_OUTPUT: "Output published", RESOURCE_UPDATE: "Shared contribution",
    DEPENDENCY_WAIT: "Dependency check", RESOURCE_CONFIGURED: "Mutex configured", CHANNEL_CREATED: "Channel created",
  };
  const finishNames = new Set(["WORKER_COMPLETE", "WORKLOAD_COMPLETE"]);
  const communication = new Set(["IPC_SEND_ATTEMPT", "MESSAGE_RECEIVED", "MESSAGE_REPLY", "IPC_COMPLETE"]);
  const valueString = event => event.value_text ?? (Number.isSafeInteger(event.value) ? String(event.value) : null);
  const timeUnit = ns => ns === 0 ? "0 ms" : ns < 1000 ? `${ns} ns` : ns < 1000000
    ? `${(ns / 1000).toFixed(1)} µs` : `${(ns / 1000000).toFixed(ns < 1e7 ? 2 : 1)} ms`;
  const readable = text => text.replaceAll("_", " ");
  const resource = event => event.resource_id || (event.event.startsWith("MUTEX_") ? event.detail : "");
  const namedResource = id => id === "shared_resource" ? "Calibration mutex" : readable(id);

  function positions(events) {
    const gaps = events.slice(1).map((event, i) => event.t_ns - events[i].t_ns);
    const positive = gaps.filter(gap => gap > 0).sort((a, b) => a - b);
    const typical = positive[Math.floor(positive.length / 2)] || 1;
    const offsets = [0];
    for (const gap of gaps) offsets.push(offsets.at(-1) + .48 + Math.min(4.6, Math.log1p(gap / typical)));
    const end = offsets.at(-1) || 1;
    return offsets.map(offset => 1 + offset / end * 98);
  }

  function intervals(events, v2) {
    const spans = [];
    const operations = new Map(), attempts = new Map(), acquisitions = new Map();
    const startName = v2 ? "OP_START" : "CPU_START";
    const endName = v2 ? "OP_COMPLETE" : "CPU_COMPLETE";
    events.forEach((event, index) => {
      const name = event.event;
      const id = event.worker_id;
      const op = JSON.stringify([id, event.operation_index ?? -1, event.detail]);
      const lock = resource(event);
      const access = JSON.stringify([id, lock]);
      const pair = (map, key, kind, lane, label) => {
        const start = map.get(key);
        if (start !== undefined) {
          spans.push({ start, end: index, kind, lane, label });
          map.delete(key);
        }
      };
      if (name === startName) operations.set(op, index);
      if (name === endName) pair(operations, op, "operation", id, v2 ? readable(event.detail) : "Observed work");
      if (name === "MUTEX_ATTEMPT") attempts.set(access, index);
      if (name === "MUTEX_ACQUIRED") {
        pair(attempts, access, "wait", id, "Attempt → acquire");
        // An intervening acquisition by another worker makes ownership between
        // the two log statements ambiguous, even when both releases are logged.
        acquisitions.set(lock, { owner: id, index });
      }
      if (name === "MUTEX_RELEASED" && acquisitions.get(lock)?.owner === id) {
        spans.push({ start: acquisitions.get(lock).index, end: index, kind: "ownership",
          lane: `mutex:${lock}`, label: "Acquire → release", owner: id });
        acquisitions.delete(lock);
      }
    });
    return spans;
  }

  function links(events, v2) {
    const exchanges = new Map();
    events.forEach((event, index) => {
      if (!communication.has(event.event)) return;
      // Equal-value concurrent requests have no unique correlation in v2.
      const value = v2 ? valueString(event) : "";
      if (v2 && (!event.endpoint_id || value === null)) return;
      const key = JSON.stringify([event.endpoint_id || "", value]);
      const phases = exchanges.get(key) || new Map();
      const phase = phases.get(event.event) || [];
      phase.push(index);
      phases.set(event.event, phase);
      exchanges.set(key, phases);
    });
    const result = [];
    for (const phases of exchanges.values()) {
      if ([...phases.values()].some(phase => phase.length > 1)) continue;
      for (const [a, b, label] of [["IPC_SEND_ATTEMPT", "MESSAGE_RECEIVED", "Request"],
        ["MESSAGE_REPLY", "IPC_COMPLETE", "Reply"]]) {
        const start = phases.get(a), end = phases.get(b);
        if (start?.length !== 1 || end?.length !== 1) continue;
        const from = events[start[0]].worker_id, to = events[end[0]].worker_id;
        if (from !== to) result.push({ from, to, reveal: Math.max(start[0], end[0]), label });
      }
    }
    return result;
  }

  function build(events) {
    if (!events.length) return { x: [], spans: [], links: [], lanes: [], finish: [], priorityChanges: new Set() };
    const workers = [...new Set(events.map(event => event.worker_id))].filter(id => id !== "engine");
    const resources = [...new Set(events.map(resource).filter(Boolean))];
    const v2 = events.some(event => Number.isInteger(event.operation_index));
    const hasWorkers = workers.length > 0;
    const samples = new Map(), priorityChanges = new Set();
    events.forEach((event, index) => {
      if (event.worker_id === "engine" || event.event === "WORKER_CREATE" ||
          !Number.isInteger(event.actual_priority) || event.actual_priority <= 0) return;
      const prior = samples.get(event.worker_id);
      if ((prior !== undefined && prior !== event.actual_priority) ||
          (event.event === "SCHED_OBSERVED" && event.requested_priority > 0 &&
           event.actual_priority !== event.requested_priority)) priorityChanges.add(index);
      samples.set(event.worker_id, event.actual_priority);
    });
    return { x: positions(events), spans: intervals(events, v2), links: links(events, v2),
      lanes: [...(hasWorkers ? workers : ["engine"]), ...resources.map(id => `mutex:${id}`)],
      finish: events.flatMap((event, i) => event.event === "WORKER_COMPLETE" && event.worker_id !== "engine" ? [i] : []),
      priorityChanges };
  }

  function element(tag, cls, text) {
    const item = document.createElement(tag);
    if (cls) item.className = cls;
    if (text !== undefined) item.textContent = text;
    return item;
  }

  function vector(tag, attrs) {
    const item = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attrs)) item.setAttribute(key, String(value));
    return item;
  }

  function markerKind(event, sample) {
    if (event.event.includes("ERROR")) return "error";
    if (event.event === "FUNCTIONAL_OUTPUT") return "output";
    if (finishNames.has(event.event)) return "finish";
    if (sample) return "priority";
    if (communication.has(event.event)) return "ipc";
    if (resource(event)) return "mutex";
    if (event.event === "DEPENDENCY_WAIT") return "dependency";
    if (event.event.startsWith("OP_") || event.event.startsWith("CPU_")) return "work";
    return "state";
  }

  function mount(root, inspect) {
    const clock = root.querySelector("#graph-clock");
    const slider = root.querySelector("#graph-scrubber");
    const viewport = root.querySelector(".graph-viewport");
    const finish = root.querySelector("#graph-finish");
    let events = [], model = build([]), shown = -1, tracks, markers, arrows, lanes;

    function laneLabel(id) {
      return id.startsWith("mutex:") ? namedResource(id.slice(6))
        : id === "engine" ? "QNX application" : Training.workerName(id);
    }

    function annotate(event, priorityChanged = false) {
      const value = valueString(event);
      if (event.event === "FUNCTIONAL_OUTPUT" && value !== null) return `${readable(event.detail)} = ${value}`;
      if (event.event === "RESOURCE_UPDATE" && value !== null) return `${readable(event.detail)} +${value}`;
      if (communication.has(event.event) && value !== null) return `${eventLabels[event.event]} · ${value}`;
      if (event.event === "SCHED_OBSERVED" || priorityChanged) return `Sample P${event.actual_priority} · base P${event.requested_priority}`;
      if (["OP_START", "OP_COMPLETE"].includes(event.event)) return readable(event.detail);
      if (event.event === "CPU_COMPLETE" && ["sum_range", "arithmetic_series_sum"].includes(event.detail) && value !== null) {
        return `${readable(event.detail)} = ${value}`;
      }
      return eventLabels[event.event] || readable(event.event.toLowerCase());
    }

    function addMarker(event, index, lane, resourceCopy = false) {
      const reposition = [-7, 5, -1][lane.count++ % 3];
      const markedPriority = model.priorityChanges.has(index);
      const kind = markerKind(event, markedPriority && !resource(event) && !communication.has(event.event));
      const marker = element("button", `graph-event is-${kind}`);
      marker.type = "button";
      marker.hidden = true;
      marker.dataset.eventName = event.event;
      marker.dataset.eventWorker = event.worker_id;
      marker.dataset.eventDetail = event.detail;
      marker.dataset.graphEvent = String(index);
      marker.style.left = `${model.x[index]}%`;
      marker.style.setProperty("--marker-offset", `${reposition}px`);
      const detail = annotate(event, kind === "priority");
      marker.title = `${laneLabel(lane.id)} · ${detail} · ${event.t_ns} ns`;
      marker.setAttribute("aria-label", marker.title);
      marker.append(element("span", "graph-point"));
      if (!resourceCopy) {
        const label = element("span", "graph-tag", event.event === "WORKER_COMPLETE"
          ? `#${model.finish.indexOf(index) + 1} finished` : detail);
        label.classList.toggle("graph-tag-left", model.x[index] >= 68);
        marker.append(label);
      }
      marker.addEventListener("click", () => inspect(index));
      lane.track.append(marker);
      return marker;
    }

    function load(nextEvents) {
      events = nextEvents;
      model = build(events);
      shown = -1;
      viewport.replaceChildren();
      finish.replaceChildren();
      if (!events.length) return;
      slider.max = String(events.length - 1);
      const board = element("div", "graph-board");
      board.style.setProperty("--lane-count", String(model.lanes.length));
      const headers = element("div", "graph-labels");
      const plot = element("div", "graph-plot");
      const axis = element("div", "graph-axis");
      const scaleTitle = element("span", "graph-scale-title", "Native elapsed");
      headers.append(scaleTitle);
      const guide = element("div", "graph-guides");
      tracks = element("div", "graph-tracks");
      lanes = new Map();
      for (const id of model.lanes) {
        const head = element("div", "graph-lane-label");
        const readout = element("span", "graph-lane-readout");
        head.append(element("strong", "", laneLabel(id)), readout);
        const track = element("div", "graph-lane");
        if (id.startsWith("mutex:")) {
          head.classList.add("graph-resource");
          track.classList.add("graph-resource");
        }
        const bars = element("div", "graph-bars");
        track.append(bars);
        lanes.set(id, { id, head, track, bars, readout, count: 0 });
        headers.append(head);
        tracks.append(track);
      }
      const ticks = new Set([0, Math.round((events.length - 1) / 3), Math.round((events.length - 1) * 2 / 3), events.length - 1]);
      let lastTick = -12;
      for (const i of ticks) {
        if (model.x[i] - lastTick < 11 || (i !== events.length - 1 && model.x[i] > 88)) continue;
        lastTick = model.x[i];
        const tick = element("span", "graph-tick", timeUnit(events[i].t_ns - events[0].t_ns));
        tick.style.left = `${model.x[i]}%`;
        if (i === 0) tick.classList.add("at-start");
        if (i === events.length - 1) tick.classList.add("at-end");
        axis.append(tick);
        const gridLine = element("i", "graph-gridline");
        gridLine.style.left = tick.style.left;
        guide.append(gridLine);
      }
      for (const span of model.spans) {
        const label = span.owner ? `${laneLabel(span.owner)} · ${span.label}` : span.label;
        const bar = element("span", `graph-bar graph-${span.kind}`, label);
        bar.style.left = `${model.x[span.start]}%`;
        bar.style.width = `${model.x[span.end] - model.x[span.start]}%`;
        bar.title = `${label} · ${timeUnit(events[span.end].t_ns - events[span.start].t_ns)} between recorded marks`;
        lanes.get(span.lane)?.bars.append(bar);
      }
      markers = events.map((event, index) => {
        const result = [];
        const lane = lanes.get(event.worker_id);
        const shared = lanes.get(`mutex:${resource(event)}`);
        if (lane) result.push(addMarker(event, index, lane));
        if (shared) result.push(addMarker(event, index, shared, Boolean(lane)));
        return result;
      });
      const count = model.lanes.length;
      const wires = vector("svg", { class: "graph-wires", viewBox: `0 0 1000 ${count * 100}`,
        preserveAspectRatio: "none", "aria-hidden": "true" });
      arrows = model.links.map(link => {
        const x = model.x[link.reveal] * 10;
        const y = (model.lanes.indexOf(link.from) + .5) * 100;
        const end = (model.lanes.indexOf(link.to) + .5) * 100;
        const direction = Math.sign(end - y);
        const endY = end - direction * 12;
        const stroke = vector("path", { d: `M ${x} ${y} V ${endY} M ${x-6} ${endY-direction*10} L ${x} ${endY} L ${x+6} ${endY-direction*10}` });
        stroke.classList.add("graph-arrow");
        stroke.dataset.direction = link.label.toLowerCase();
        stroke.setAttribute("visibility", "hidden");
        wires.append(stroke);
        return { ...link, stroke };
      });
      tracks.append(guide, wires, element("div", "graph-cursor"));
      plot.append(axis, tracks);
      board.append(headers, plot);
      viewport.append(board);
    }

    function animate(index, fraction = 0) {
      const next = Math.min(index + 1, events.length - 1);
      const cursor = model.x[index] + (model.x[next] - model.x[index]) * fraction;
      tracks.style.setProperty("--revealed", `${cursor}%`);
    }

    function frame(index) {
      if (!events.length) return;
      animate(index);
      const event = events[index];
      clock.textContent = timeUnit(event.t_ns - events[0].t_ns);
      const start = Math.min(index, shown);
      const end = Math.max(index, shown);
      for (let i = Math.max(0, start); i <= end; i++) for (const marker of markers[i]) {
        marker.hidden = i > index;
        marker.classList.toggle("graph-current", i === index);
      }
      for (const arrow of arrows) arrow.stroke.setAttribute("visibility", arrow.reveal <= index ? "visible" : "hidden");
      shown = index;
      slider.value = String(index);
      slider.setAttribute("aria-valuetext", `Event ${index + 1} of ${events.length}, ${annotate(event)}`);
      const observed = events.slice(0, index + 1);
      const completed = model.finish.filter(i => i <= index);
      for (const lane of lanes.values()) {
        const active = lane.id === event.worker_id || lane.id === `mutex:${resource(event)}`;
        lane.head.classList.toggle("graph-lane-active", active);
        lane.track.classList.toggle("graph-lane-active", active);
        if (lane.id.startsWith("mutex:")) {
          const latest = observed.findLast(item => resource(item) === lane.id.slice(6));
          lane.readout.textContent = latest ? `${annotate(latest)}${latest.worker_id === "engine"
            ? "" : ` · ${laneLabel(latest.worker_id)}`}` : "";
          continue;
        }
        const base = observed.findLast(item => item.worker_id === lane.id && item.requested_priority > 0)?.requested_priority;
        const sampled = observed.findLast(item => item.worker_id === lane.id && item.event !== "WORKER_CREATE" && item.actual_priority > 0);
        const rank = completed.findIndex(i => events[i].worker_id === lane.id);
        lane.head.classList.toggle("graph-lane-finished", rank >= 0);
        lane.readout.textContent = [base && `base P${base}`, sampled && `sample P${sampled.actual_priority}`,
          rank >= 0 && `#${rank + 1} finished`].filter(Boolean).join(" · ");
      }
      finish.textContent = completed.length ? `Finish order  ${completed.map(i => laneLabel(events[i].worker_id)).join(" → ")}` : "";
      const active = lanes.get(event.worker_id);
      if (active && viewport.scrollHeight > viewport.clientHeight) {
        const outer = viewport.getBoundingClientRect();
        const row = active.track.getBoundingClientRect();
        if (row.bottom > outer.bottom) viewport.scrollTop += row.bottom - outer.bottom;
        else if (row.top < outer.top) viewport.scrollTop += row.top - outer.top;
      }
    }

    slider.addEventListener("input", () => inspect(Number(slider.value)));
    return { load, frame, animate };
  }

  return { build, mount };
})();

if (typeof module !== "undefined") module.exports = ExecutionGraph;
