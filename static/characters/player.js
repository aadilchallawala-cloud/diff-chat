/* Sprite clocks belong to participants. Scrolling through history never starts a new animation. */
(() => {
  const manifests = new Map();
  const resources = new Map();
  const unavailable = new Set();
  const players = new Set();
  const visible = new Set();
  const byCanvas = new WeakMap();
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const actors = new Map();
  function register(id, manifest) {
    if (!manifest || actors.has(id)) return;
    manifests.set(id, new URL(manifest, location.origin));
    actors.set(id, {state:"idle", since:0, next:"idle", messageId:"", slotKey:"", pending:null});
  }
  const sleepDelay = 10 * 60 * 1000;
  let enabled = true, frameRequest = 0, frameTimer = 0, sleepTimer = 0;
  let lastActivity = Date.now(), hiddenSince = document.hidden ? performance.now() : null;
  let currentRun = null, discussionRound = 0;

  async function load(name) {
    if (resources.has(name) || unavailable.has(name)) return;
    const resource = {};
    resources.set(name, resource);
    const manifestUrl = manifests.get(name);
    try {
      const response = await fetch(manifestUrl);
      if (!response.ok) throw Error("Sprite manifest unavailable");
      const manifest = await response.json();
      const atlas = new Image();
      atlas.src = new URL(manifest.atlas.webp, manifestUrl);
      try { await atlas.decode(); }
      catch { atlas.src = new URL(manifest.atlas.png, manifestUrl); await atlas.decode(); }
      Object.assign(resource, {manifest, atlas});
      schedule();
    } catch {
      // A failed asset leaves the speaker's color dot in place.
      resources.delete(name);
      unavailable.add(name);
      for (const player of players) if (player.provider === name) detach(player);
    }
  }

  const intersection = new IntersectionObserver(entries => {
    for (const entry of entries) {
      const player = byCanvas.get(entry.target);
      if (!player) continue;
      if (entry.isIntersecting) visible.add(player);
      else visible.delete(player);
    }
    schedule();
  });

  function detach(player) {
    intersection.unobserve(player.canvas);
    players.delete(player);
    visible.delete(player);
    byCanvas.delete(player.canvas);
    player.canvas.remove();
  }

  // A chat switch discards its rows. Moving a row into a comparison preserves its player.
  const observer = new MutationObserver(changes => {
    for (const change of changes) for (const node of change.removedNodes) {
      if (node.nodeType !== 1 || node.isConnected) continue;
      if (byCanvas.has(node)) detach(byCanvas.get(node));
      else if (node.childElementCount) {
        for (const canvas of node.querySelectorAll("canvas.diff-character")) {
          const player = byCanvas.get(canvas);
          if (player) detach(player);
        }
      }
    }
  });

  function mount(label, provider, inChat) {
    const canvas = document.createElement("canvas");
    canvas.className = "diff-character " + (inChat ? "character-head" : "character-body");
    canvas.setAttribute("aria-hidden", "true");
    label.prepend(canvas);
    const player = {canvas, provider, inChat, id: "", resting: "idle", painted: ""};
    players.add(player);
    byCanvas.set(canvas, player);
    intersection.observe(canvas);
    if (enabled) load(provider);
    return player;
  }

  function panel(heading, provider) {
    const label = heading.querySelector("h3");
    if (label && actors.has(provider) && !unavailable.has(provider) && !label.querySelector(".diff-character")) mount(label, provider, false);
  }

  function message(record, entry) {
    const container = record.article;
    let player = record.characterPlayer;
    if (player && (player.provider !== entry.speaker || player.canvas.parentElement !== container)) {
      detach(player);
      player = record.characterPlayer = null;
    }
    if (!actors.has(entry.speaker) || unavailable.has(entry.speaker)) return;
    if (!player) player = record.characterPlayer = mount(container, entry.speaker, true);
    const resting = entry.error && !/\bstopp?ed\b/i.test(entry.error.message || "") ? "error" : "idle";
    if (player.id !== entry.message_id || player.resting !== resting) {
      player.id = entry.message_id || "";
      player.resting = resting;
      player.painted = "";
      schedule();
    }
  }

  function draw(player, resource, state, index) {
    const {canvas} = player;
    const scale = Math.min(3, devicePixelRatio || 1);
    const pixels = Math.round(canvas.clientWidth * scale);
    if (!pixels) return;
    const key = state + "/" + index + "/" + pixels;
    if (player.painted === key) return;
    const clip = resource.manifest.states[state];
    const [sx, sy, sw, sh] = clip.frames[index];
    if (canvas.width !== pixels || canvas.height !== pixels) canvas.width = canvas.height = pixels;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, pixels, pixels);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(resource.atlas, sx, sy, sw, sh, 0, 0, pixels, pixels);
    player.painted = key;
    canvas.dataset.pose = state;
    canvas.dataset.frame = String(index);
    canvas.dataset.ready = "true";
  }

  function stopClock() {
    if (frameRequest) cancelAnimationFrame(frameRequest);
    clearTimeout(frameTimer);
    frameRequest = frameTimer = 0;
  }

  function schedule() {
    if (!enabled || document.hidden || !visible.size) { stopClock(); return; }
    clearTimeout(frameTimer);
    frameTimer = 0;
    if (!frameRequest) frameRequest = requestAnimationFrame(paint);
  }

  function pose(actor, state, next = "idle") {
    actor.state = state;
    actor.since = performance.now();
    actor.next = next;
  }

  function paint(now) {
    frameRequest = 0;
    let wait = Infinity;
    // Long-hidden or offscreen one-shot gestures settle before the next visible draw.
    for (const [provider, actor] of actors) {
      const states = resources.get(provider)?.manifest?.states;
      if (!states) continue;
      const clip = states[actor.state];
      if (!clip) {
        // Partial atlases use idle. An unillustrated gesture must not hold up the next pose.
        const pending = actor.pending;
        actor.pending = null;
        pose(actor, pending && states[pending.state] ? pending.state : "idle", pending?.next);
        continue;
      }
      if (clip.loop) continue;
      const remaining = clip.frames.length * 1000 / clip.fps - (now - actor.since);
      if (remaining <= 0) {
        const intent = actor.pending;
        actor.pending = null;
        pose(actor, intent?.state || actor.next, intent?.next);
      } else wait = Math.min(wait, remaining);
    }
    for (const player of visible) {
      const resource = resources.get(player.provider);
      if (!resource?.atlas) continue;
      const actor = actors.get(player.provider);
      const live = !player.inChat || (player.id && player.id === actor.messageId);
      const requested = live ? actor.state : player.resting;
      const state = resource.manifest.states[requested] ? requested : "idle";
      const clip = resource.manifest.states[state];
      const tick = 1000 / clip.fps;
      const elapsed = Math.max(0, now - actor.since);
      let index = clip.staticFrame || 0;
      if (live && !reduced.matches) {
        const raw = Math.floor(elapsed / tick);
        index = clip.loop ? raw % clip.frames.length : Math.min(raw, clip.frames.length - 1);
        wait = Math.min(wait, tick - elapsed % tick);
      }
      draw(player, resource, state, index);
    }
    // rAF drives presentation; low-fps poses leave the browser idle between frames.
    if (Number.isFinite(wait)) frameTimer = setTimeout(schedule, Math.max(1, wait));
  }

  function setEnabled(value) {
    enabled = value !== false;
    document.documentElement.dataset.characters = enabled ? "on" : "off";
    if (enabled) for (const player of players) load(player.provider);
    schedule();
  }

  function wake() {
    const now = Date.now();
    if (now - lastActivity < 500 && sleepTimer) return;
    lastActivity = now;
    for (const actor of actors.values()) if (actor.state === "sleep") pose(actor, actor.next);
    armSleep();
    schedule();
  }

  function armSleep() {
    clearTimeout(sleepTimer);
    sleepTimer = 0;
    if (currentRun) return;
    sleepTimer = setTimeout(() => {
      sleepTimer = 0;
      for (const actor of actors.values()) {
        if (actor.state === "idle" || actor.state === "waiting") pose(actor, "sleep", actor.state);
      }
      schedule();
    }, Math.max(0, lastActivity + sleepDelay - Date.now()));
  }

  function intent(actor, key, state, next = "idle") {
    if (actor.slotKey === key) return;
    actor.slotKey = key;
    if (actor.pending && actor.state === "disagree") actor.pending = {state, next};
    else pose(actor, state, next);
  }

  function updateRun(event) {
    const {runId, kind, stopped, done, discussion} = event.detail;
    if (!runId) return;
    const isNew = currentRun !== runId;
    if (isNew) {
      discussionRound = 0;
      currentRun = runId;
    }
    lastActivity = Date.now();
    armSleep();
    const list = event.detail.slots || [];
    const all = done && !list.length ? (event.detail.finishedSlots ||
      (event.detail.messages || []).filter(entry => entry.turn_id === runId)) : list;
    const advanced = discussionRound > 0 && discussion?.round > discussionRound;
    if (discussion?.round) discussionRound = discussion.round;
    for (const [name, actor] of actors) {
      const slot = all.findLast(entry => entry.speaker === name);
      if (isNew) actor.pending = null;
      if (slot) {
        actor.runId = runId;
        actor.messageId = slot.message_id || "";
      }
      if (done && discussion && actor.runId === runId && ["agreed", "limit"].includes(discussion.status)) {
        actor.pending = null;
        intent(actor, runId + discussion.status, discussion.status === "agreed" ? "agree" : "disagree");
        continue;
      }
      if (stopped && (actor.runId === runId)) {
        actor.pending = null;
        intent(actor, runId + "stopped", "stopped");
        continue;
      }
      if (!slot && (!done || actor.runId !== runId)) continue;
      let state;
      if (slot?.error || slot?.status === "error") state = "error";
      else if (slot?.status === "queued") state = "waiting";
      else if (slot?.status === "thinking") state = slot.text ? "writing" : "thinking";
      else if (!slot && done && actor.state === "error") state = "error";
      else state = "done";
      const next = kind === "respond" && state === "done" ? "waiting" : "idle";
      if (advanced && !done) {
        pose(actor, "disagree");
        actor.pending = {state, next};
      }
      intent(actor, runId + "/" + actor.messageId + "/" + state, state, next);
    }
    if (done) { currentRun = null; armSleep(); }
    schedule();
  }

  document.addEventListener("transcript:run-state", updateRun);
  document.addEventListener("transcript:chat-opened", () => {
    currentRun = null;
    for (const actor of actors.values()) {
      actor.messageId = actor.slotKey = "";
      actor.runId = actor.pending = null;
      pose(actor, "idle");
    }
    lastActivity = Date.now();
    armSleep();
    schedule();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      hiddenSince = performance.now();
      stopClock();
    } else {
      if (hiddenSince !== null) {
        const now = performance.now();
        for (const actor of actors.values()) actor.since += now - Math.max(hiddenSince, actor.since);
        hiddenSince = null;
      }
      armSleep();
      schedule();
    }
  });
  for (const event of ["pointerdown", "pointermove", "keydown", "input", "scroll"]) {
    document.addEventListener(event, wake, {passive: true, capture: true});
  }
  reduced.addEventListener("change", schedule);
  window.addEventListener("resize", schedule);
  observer.observe(document.body, {childList: true, subtree: true});
  armSleep();
  setEnabled(true);
  window.DiffCharacters = {register, message, panel, setEnabled};
})();
