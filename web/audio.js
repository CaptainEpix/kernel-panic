"use strict";

const GameAudio = (() => {
  const sampleRate = 44100;
  const defaults = Object.freeze({ master: .80, interface: .65, execution: .25, music: .15, muted: false });
  const prefsKey = "kernel-panic-audio-v1";
  const resumeKey = "kernel-panic-music-position-v1";
  const tracks = {
    campaign: { file: "title.wav", frames: 1380652, trim: .74 },
    workstation: { file: "workstation.wav", frames: 3023820, trim: .64 },
    completion: { file: "ending.mp3", trim: .78 },
  };
  const trims = {
    workstation_click: .25, component_insert: .46, component_remove: .64, connection_established: .55,
    work_order_accepted: .58, native_run_start: .58, evaluation_success: .58, evaluation_failure: 1.35,
    certification: .60, infrastructure_warning: .40, engineering_qualification: .65, campaign_complete: .64,
    ipc_request: .23, ipc_reply: .20, mutex_acquire: .32, mutex_release: .29, output_publish: .34,
  };
  const samples = {
    IPC_SEND_ATTEMPT: "ipc_request", MESSAGE_REPLY: "ipc_reply", MUTEX_ACQUIRED: "mutex_acquire",
    MUTEX_RELEASED: "mutex_release", FUNCTIONAL_OUTPUT: "output_publish",
  };
  const tones = {
    WORKER_RELEASED: [196, 32], OP_COMPLETE: [294, 26], CPU_COMPLETE: [294, 32],
    WORKER_COMPLETE: [330, 55], RESOURCE_UPDATE: [246, 35], DEPENDENCY_WAIT: [220, 32],
    MUTEX_ATTEMPT: [175, 32], SCHED_OBSERVED: [262, 22],
  };
  const buffers = new Map(), interfaceVoices = new Set(), executionVoices = new Set();
  const bus = {};
  let ctx, master, root, settings, catalog, prefs = { ...defaults };
  let scene = null, music = null, sequence = 0, pendingScene = null, endingStarted = false;
  let lastExecution = -Infinity, lastIpc = -Infinity, lastInterface = -Infinity;
  let flourish, available = false;

  function preferences(data) {
    const chosen = { ...defaults };
    for (const channel of ["master", "interface", "execution", "music"]) {
      if (Number.isFinite(data?.[channel])) chosen[channel] = Math.min(1, Math.max(0, data[channel]));
    }
    if (typeof data?.muted === "boolean") chosen.muted = data.muted;
    return chosen;
  }

  function resultCue(result, complete, certified = false, qualified = false) {
    if (result?.cancelled || result?.recording) return null;
    if (!complete) return "infrastructure_warning";
    if (result.overall_result === "FAIL") return "evaluation_failure";
    if (result.overall_result !== "PASS") return null;
    if (qualified && certified) return "engineering_qualification";
    return certified ? "certification" : "evaluation_success";
  }

  function read(storage, key) {
    try { return JSON.parse(window[storage].getItem(key)); } catch { return null; }
  }

  function write(storage, key, value) {
    try { window[storage].setItem(key, JSON.stringify(value)); } catch { /* This session still has audio controls. */ }
  }

  function isRunning() { return ctx?.state === "running"; }

  function applyMix() {
    if (ctx) {
      master.gain.setValueAtTime(prefs.muted ? 0 : prefs.master, ctx.currentTime);
      for (const name of Object.keys(bus)) bus[name].gain.setValueAtTime(prefs[name], ctx.currentTime);
      if (prefs.muted || !prefs.execution || !prefs.master) stopExecution();
    }
    if (!root) return;
    const mute = root.querySelector(".audio-mute");
    mute.textContent = prefs.muted ? "Unmute" : "Mute";
    mute.setAttribute("aria-pressed", String(prefs.muted));
    for (const input of settings.querySelectorAll("input")) {
      input.value = Math.round(prefs[input.name] * 100);
      input.nextElementSibling.value = `${input.value}%`;
    }
  }

  function load(file) {
    if (!buffers.has(file)) {
      const decoded = catalog.then(async assets => {
        if (!assets.includes(file)) return null;
        const response = await fetch(`/audio/${file}`);
        if (!response.ok) return null;
        const buffer = await ctx.decodeAudioData(await response.arrayBuffer());
        const track = Object.values(tracks).find(item => item.file === file);
        if (track?.frames && (buffer.length !== track.frames || buffer.sampleRate !== sampleRate ||
            buffer.numberOfChannels !== 2)) return null;
        return buffer;
      }).catch(() => null);
      buffers.set(file, decoded);
      void decoded.then(buffer => { if (buffer) decoded.ready = buffer; });
    }
    return buffers.get(file);
  }

  function unlock() {
    if (!available) return;
    try {
      if (!ctx) {
        const Engine = window.AudioContext || window.webkitAudioContext;
        if (!Engine) return;
        ctx = new Engine({ sampleRate });
        master = ctx.createGain();
        master.connect(ctx.destination);
        for (const name of ["interface", "execution", "music"]) {
          bus[name] = ctx.createGain();
          bus[name].connect(master);
        }
        applyMix();
        void catalog.then(assets => { for (const asset of assets) if (asset.endsWith(".mp3") && asset !== "ending.mp3") void load(asset); });
      }
      if (isRunning()) void syncMusic();
      else void ctx.resume().then(syncMusic).catch(() => {});
    } catch { /* Audio is optional on every screen. */ }
  }

  function playSample(buffer, channel, trim, active, when = ctx.currentTime) {
    const source = ctx.createBufferSource();
    const gain = ctx.createGain();
    source.buffer = buffer;
    gain.gain.value = trim;
    source.connect(gain).connect(bus[channel]);
    active.add(source);
    source.onended = () => { active.delete(source); source.disconnect(); gain.disconnect(); };
    source.start(when);
    return source;
  }

  function stopVoices(voices) {
    for (const source of voices) source.stop();
    voices.clear();
  }

  function stopExecution() { stopVoices(executionVoices); }

  function musicOffset(entry, now) {
    return entry.length ? ((entry.offset + Math.max(0, now - entry.started)) % entry.length) : 0;
  }

  function savePosition() {
    if (music?.length) write("sessionStorage", resumeKey, { scene, offset: musicOffset(music, ctx.currentTime) });
    else if (scene) write("sessionStorage", resumeKey, null);
  }

  function setScene(next) {
    if (!Object.hasOwn(tracks, next) || next === scene) return;
    sequence += 1;
    scene = next;
    pendingScene = null;
    if (music) { music.source.stop(); music = null; }
    if (flourish) { flourish.stop(); flourish = null; }
    stopExecution();
    if (isRunning()) void syncMusic();
  }

  async function syncMusic() {
    if (!scene || !isRunning() || music || pendingScene === sequence) return;
    const finale = scene === "completion";
    if (finale && (endingStarted || prefs.muted || history.state?.endingAudioPlayed)) return;
    const track = tracks[scene];
    const revision = pendingScene = sequence;
    const [buffer, sting] = await Promise.all([load(track.file), finale ? load("campaign_complete.mp3") : null]);
    try {
      if (revision !== sequence || !isRunning()) return;
      const now = ctx.currentTime;
      if (finale && !prefs.muted && (buffer || sting)) {
        endingStarted = true;
        history.replaceState({ ...history.state, endingAudioPlayed: true }, "");
        if (sting) {
          flourish = playSample(sting, "interface", trims.campaign_complete, interfaceVoices, now);
          const currentSting = flourish;
          flourish.addEventListener("ended", () => { if (flourish === currentSting) flourish = null; });
        }
      }
      if (!buffer || (finale && !endingStarted)) return;
      const source = ctx.createBufferSource();
      source.buffer = buffer;
      const gain = ctx.createGain();
      gain.gain.value = track.trim;
      source.connect(gain).connect(bus.music);
      const position = read("sessionStorage", resumeKey);
      const duration = buffer.length / buffer.sampleRate;
      const savedOffset = position?.scene === scene ? position.offset : 0;
      const offset = track.frames && Number.isFinite(savedOffset) && savedOffset >= 0 ? savedOffset % duration : 0;
      const started = now + (sting?.duration ?? 0);
      if (track.frames) {
        source.loop = true;
        source.loopStart = 0;
        source.loopEnd = duration;
      }
      music = { source, offset, started, length: track.frames ? duration : 0 };
      source.onended = () => {
        source.disconnect();
        gain.disconnect();
        if (music?.source === source) music = null;
      };
      write("sessionStorage", resumeKey, null);
      source.start(started, offset);
    } catch { /* A browser audio failure leaves the game running. */ }
    finally { if (revision === pendingScene) pendingScene = null; }
  }

  async function effect(name) {
    if (!isRunning() || prefs.muted || !prefs.master || !prefs.interface || !Object.hasOwn(trims, name)) return;
    const now = ctx.currentTime;
    if (name === "workstation_click" && now - lastInterface < .075) return;
    const currentScene = scene;
    if (name === "workstation_click") lastInterface = now;
    const buffer = await load(`${name}.mp3`);
    if (!buffer || !isRunning() || prefs.muted || scene !== currentScene || ctx.currentTime - now > .18 ||
        interfaceVoices.size >= 4) return;
    playSample(buffer, "interface", trims[name], interfaceVoices);
  }

  function recorded(event) {
    if (!isRunning() || prefs.muted || !prefs.execution || !prefs.master || executionVoices.size >= 2) return;
    const name = event?.event;
    const sample = Object.hasOwn(samples, name) ? samples[name] : null;
    const tone = Object.hasOwn(tones, name) ? tones[name] : null;
    if (!sample && !tone) return;
    const now = ctx.currentTime;
    const ipc = sample === "ipc_request" || sample === "ipc_reply";
    if (now - lastExecution < .085 || (ipc && now - lastIpc < .24)) return;
    if (sample) {
      const buffer = buffers.get(`${sample}.mp3`)?.ready;
      if (!buffer) return;
      playSample(buffer, "execution", trims[sample], executionVoices);
    } else {
      const [frequency, milliseconds] = tone;
      const duration = milliseconds / 1000;
      const voice = ctx.createOscillator();
      const gain = ctx.createGain();
      voice.frequency.value = frequency;
      gain.gain.setValueAtTime(0, now);
      gain.gain.linearRampToValueAtTime(.10, now + .008);
      gain.gain.exponentialRampToValueAtTime(.001, now + duration);
      voice.connect(gain).connect(bus.execution);
      executionVoices.add(voice);
      voice.onended = () => { executionVoices.delete(voice); voice.disconnect(); gain.disconnect(); };
      voice.start(now);
      voice.stop(now + duration);
    }
    lastExecution = now;
    if (ipc) lastIpc = now;
  }

  function result(result, complete, certified, qualified) {
    effect(resultCue(result, complete, certified, qualified));
  }

  function commit() {
    write("localStorage", prefsKey, prefs);
    applyMix();
    void syncMusic();
  }

  function mount() {
    root = document.querySelector(".audio-control");
    if (!root || !(window.AudioContext || window.webkitAudioContext)) return;
    prefs = preferences(read("localStorage", prefsKey));
    settings = document.createElement("dialog");
    settings.className = "audio-settings";
    settings.setAttribute("aria-labelledby", "audio-title");
    settings.innerHTML = `
      <header><h2 id="audio-title">Audio</h2><button type="button" class="audio-close">Close</button></header>
      ${[["master", "Master"], ["interface", "Interface effects"], ["execution", "Execution sounds"], ["music", "Music"]]
        .map(([key, label]) => `<label><span>${label}</span><input name="${key}" type="range" min="0" max="100"><output></output></label>`).join("")}`;
    document.body.append(settings);
    root.innerHTML = `<button type="button" class="audio-mute" aria-pressed="false" aria-keyshortcuts="M" title="Mute or unmute (M)">Mute</button>
      <button type="button" class="audio-open" aria-haspopup="dialog">Audio</button>`;
    root.querySelector(".audio-open").addEventListener("click", () => settings.showModal());
    root.querySelector(".audio-mute").addEventListener("click", () => { prefs.muted = !prefs.muted; commit(); });
    settings.querySelector(".audio-close").addEventListener("click", () => settings.close());
    settings.addEventListener("input", event => {
      if (event.target instanceof HTMLInputElement) { prefs[event.target.name] = event.target.valueAsNumber / 100; commit(); }
    });
    applyMix();
    catalog = fetch("/api/audio").then(response => response.ok ? response.json() : null)
      .then(data => Array.isArray(data?.assets) ? data.assets : []).catch(() => []);
    void catalog.then(assets => {
      available = assets.length > 0;
      root.hidden = !available;
      if (available && read("sessionStorage", prefsKey)) unlock();
    });
    window.addEventListener("pagehide", savePosition);
    window.addEventListener("storage", event => {
      if (event.key === prefsKey) { prefs = preferences(read("localStorage", prefsKey)); applyMix(); void syncMusic(); }
    });
    document.addEventListener("kernel-panic:audio-cue", event => {
      if (event.detail?.name === "scene") setScene(event.detail.scene);
    });
    const gesture = event => {
      if (!event.isTrusted || isRunning()) return;
      write("sessionStorage", prefsKey, true);
      unlock();
    };
    document.addEventListener("pointerdown", gesture, true);
    document.addEventListener("keydown", event => {
      gesture(event);
      if (available && event.isTrusted && !event.repeat && !event.ctrlKey && !event.metaKey && !event.altKey &&
          event.key.toLowerCase() === "m" && !event.target.closest?.("input,textarea,select,[contenteditable]")) {
        prefs.muted = !prefs.muted;
        commit();
      }
    }, true);
    document.addEventListener("click", event => {
      if (event.isTrusted && event.target.closest("button,summary,a[href]") &&
          !event.target.closest(".audio-control,.audio-settings")) effect("workstation_click");
    }, true);
  }

  return { mount, setScene, effect, result, recorded, stopExecution, preferences, resultCue };
})();

if (typeof module !== "undefined") module.exports = GameAudio;
else GameAudio.mount();
