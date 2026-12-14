"use strict";

const at = id => document.getElementById(id);

async function loadDemo() {
  const choice = at("demo-recording");
  const status = at("demo-status");
  const verdict = at("demo-results");
  const seek = at("demo-event");
  const caseSelect = at("demo-trial");
  let events = [];
  const playback = Playback.mount(position => {
    const event = events[position];
    const frame = Playback.describe(event, events.slice(0, position + 1));
    playback.display(frame, position);
    seek.value = position;
    at("demo-event-detail").textContent = `${event.t_ns} ns · ${frame.title} · ${frame.detail || event.detail || "Recorded marker"}`;
  }, verdict, caseSelect);
  seek.addEventListener("input", () => playback.seek(Number(seek.value)));
  try {
    const response = await fetch("recordings.json");
    if (!response.ok) throw new Error("Recording data could not be loaded.");
    const { recordings } = await response.json();
    const verified = recordings.flatMap(({ title, capture }) => {
      const result = capture.result;
      if (capture.provenance !== "VERIFIED_NATIVE_QNX" || capture.campaign_credit !== false ||
          !Playback.complete(result)) return [];
      return result.evaluation_cases.flatMap(entry => entry.trials.filter(Playback.ready)
        .map(trial => ({ title, result, entry, trial })));
    });
    if (!verified.length) throw new Error("No verified recordings were found. Extract the complete source archive.");
    verified.forEach(({ title, entry }, index) => {
      choice.add(new Option(`${title} · ${entry.title || entry.case_id}`, index));
    });
    function selectRecording() {
      const { result, entry, trial } = verified[Number(choice.value)];
      events = [...trial.worker_events].sort((left, right) => left.t_ns - right.t_ns);
      seek.max = events.length - 1;
      caseSelect.replaceChildren(new Option(entry.title || entry.case_id));
      caseSelect.disabled = true;
      Playback.presentOutcome(verdict, Playback.outcome(result), "Historical evaluation");
      playback.open(events, "Verified historical QNX 8.0 capture");
    }
    choice.addEventListener("change", selectRecording);
    choice.disabled = false;
    selectRecording();
    status.textContent = "Choose a Work Order and press Play, or step through the evidence.";
  } catch (error) {
    status.textContent = error.message;
  }
}

document.addEventListener("DOMContentLoaded", loadDemo);
