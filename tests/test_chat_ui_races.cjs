"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.join(__dirname, "..");

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

class FakeClassList {
  constructor() { this.set = new Set(); }
  add(...names) { names.forEach(n => this.set.add(n)); }
  remove(...names) { names.forEach(n => this.set.delete(n)); }
  toggle(name, force) {
    if (force === undefined) {
      if (this.set.has(name)) { this.set.delete(name); return false; }
      this.set.add(name); return true;
    }
    if (force) this.set.add(name); else this.set.delete(name);
    return Boolean(force);
  }
  contains(name) { return this.set.has(name); }
  [Symbol.iterator]() { return this.set[Symbol.iterator](); }
}

class FakeElement {
  constructor(tag = "div") {
    this.tagName = tag.toUpperCase();
    this.id = "";
    this.className = "";
    this.classList = new FakeClassList();
    this.dataset = {};
    this.attributes = new Map();
    this.style = {
      setProperty() {},
      removeProperty() {},
      height: "",
      overflowY: "",
    };
    this.children = [];
    this.parentNode = null;
    this.hidden = false;
    this.disabled = false;
    this.value = "";
    this.textContent = "";
    this.title = "";
    this.innerHTML = "";
    this.scrollHeight = 40;
    this.clientHeight = 400;
    this.scrollTop = 0;
    this.files = [];
    this.listeners = new Map();
  }
  get isConnected() {
    let cur = this;
    while (cur) {
      if (cur._root) return true;
      cur = cur.parentNode;
    }
    return false;
  }
  get options() { return this.children; }
  get firstElementChild() { return this.children[0] || null; }
  get nextElementSibling() {
    if (!this.parentNode) return null;
    const idx = this.parentNode.children.indexOf(this);
    return idx >= 0 ? this.parentNode.children[idx + 1] || null : null;
  }
  get childElementCount() { return this.children.length; }
  setAttribute(k, v) { this.attributes.set(k, String(v)); }
  getAttribute(k) { return this.attributes.get(k) ?? null; }
  removeAttribute(k) { this.attributes.delete(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  removeEventListener(type, fn) {
    const list = this.listeners.get(type);
    if (!list) return;
    const idx = list.indexOf(fn);
    if (idx >= 0) list.splice(idx, 1);
  }
  dispatchEvent(event) {
    event.target ||= this;
    for (const fn of [...(this.listeners.get(event.type) || [])]) fn(event);
    return true;
  }
  append(...nodes) {
    for (const node of nodes) {
      if (node && typeof node === "object") {
        if (node._isFragment) {
          this.append(...node.children);
          node.children = [];
          continue;
        }
        node.remove();
        node.parentNode = this;
        this.children.push(node);
      } else if (node !== undefined && node !== null) {
        this.textContent += String(node);
      }
    }
  }
  prepend(...nodes) {
    for (const node of [...nodes].reverse()) {
      if (node && typeof node === "object") {
        node.remove();
        node.parentNode = this;
        this.children.unshift(node);
      }
    }
  }
  insertBefore(node, ref) {
    node.remove();
    node.parentNode = this;
    const idx = ref ? this.children.indexOf(ref) : -1;
    if (idx >= 0) this.children.splice(idx, 0, node);
    else this.children.push(node);
  }
  after(...nodes) {
    if (!this.parentNode) return;
    const idx = this.parentNode.children.indexOf(this);
    for (let i = 0; i < nodes.length; i++) {
      const node = nodes[i];
      node.remove();
      node.parentNode = this.parentNode;
      this.parentNode.children.splice(idx + 1 + i, 0, node);
    }
  }
  before(...nodes) {
    if (!this.parentNode) return;
    const idx = this.parentNode.children.indexOf(this);
    for (let i = 0; i < nodes.length; i++) {
      const node = nodes[i];
      node.remove();
      node.parentNode = this.parentNode;
      this.parentNode.children.splice(idx + i, 0, node);
    }
  }
  replaceChildren(...nodes) {
    for (const child of this.children) child.parentNode = null;
    this.children = [];
    this.append(...nodes);
  }
  remove() {
    if (!this.parentNode) return;
    const idx = this.parentNode.children.indexOf(this);
    if (idx >= 0) this.parentNode.children.splice(idx, 1);
    this.parentNode = null;
  }
  contains(node) {
    let cur = node;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parentNode;
    }
    return false;
  }
  closest(selector) {
    if (selector.startsWith(".")) {
      const cls = selector.slice(1);
      let cur = this;
      while (cur) {
        if (cur.className.split(/\s+/).includes(cls) || cur.classList.contains(cls)) return cur;
        cur = cur.parentNode;
      }
    }
    return null;
  }
  querySelectorAll(selector) {
    const out = [];
    const match = node => {
      if (selector === "button") return node.tagName === "BUTTON";
      if (selector.startsWith(".")) {
        const cls = selector.slice(1);
        return node.className.split(/\s+/).includes(cls) || node.classList.contains(cls);
      }
      return false;
    };
    const walk = node => {
      for (const child of node.children) {
        if (match(child)) out.push(child);
        walk(child);
      }
    };
    walk(this);
    return out;
  }
  querySelector(selector) {
    if (selector === ":scope > .message-attachments") {
      return this.children.find(c => c.className.split(/\s+/).includes("message-attachments")) || null;
    }
    return this.querySelectorAll(selector)[0] || null;
  }
  focus() {}
  click() { this.dispatchEvent({ type: "click" }); }
}

function createHarness(options = {}) {
  const storageMap = new Map(Object.entries(options.initialStorage || {}));
  let storageThrows = Boolean(options.storageThrows);
  const localStorage = {
    getItem(k) {
      if (storageThrows && options.throwOnGet) throw new Error("Storage disabled");
      return storageMap.has(k) ? storageMap.get(k) : null;
    },
    setItem(k, v) {
      if (storageThrows) throw new Error("QuotaExceededError");
      storageMap.set(k, String(v));
    },
    removeItem(k) {
      if (storageThrows) throw new Error("QuotaExceededError");
      storageMap.delete(k);
    },
  };

  const body = new FakeElement("body");
  body._root = true;
  const elements = new Map();
  const ids = [
    "desk", "library", "hide-chats", "new-chat", "search-chats", "search-shortcut",
    "chat-list", "export-chat", "open-settings", "chat-title", "chat-stats", "open-chats",
    "inspect", "stage", "reader", "empty", "setup-notice", "entries", "round-actions",
    "discussion-status", "history-notice", "carry", "context-warning", "feedback",
    "compose-form", "attach-input", "attachment-tray", "draft", "attach-files", "stop",
    "send", "char-count", "inspector", "close-inspector", "web-search", "search-state",
    "connect-models", "model-fields", "open-memory", "open-utility", "utility-choice",
    "refresh-usage", "announcement", "dark-wordmark"
  ];
  for (const id of ids) {
    const el = new FakeElement(id === "draft" ? "textarea" : id === "attach-input" ? "input" : "div");
    el.id = id;
    elements.set(id, el);
    body.append(el);
  }
  const workspace = new FakeElement("div");
  workspace.className = "workspace";
  body.append(workspace);
  const participantsTools = new FakeElement("div");
  participantsTools.className = "participants-tools";
  body.append(participantsTools);

  const docListeners = new Map();
  const document = {
    body,
    documentElement: { dataset: {} },
    hidden: false,
    title: "",
    activeElement: null,
    fonts: { ready: Promise.resolve() },
    getElementById(id) {
      if (elements.has(id)) return elements.get(id);
      const find = node => {
        for (const child of node.children) {
          if (child.id === id) return child;
          const hit = find(child);
          if (hit) return hit;
        }
        return null;
      };
      return find(body);
    },
    createElement(tag) { return new FakeElement(tag); },
    createDocumentFragment() {
      const f = new FakeElement("#fragment");
      f._isFragment = true;
      return f;
    },
    querySelector(sel) {
      if (sel === ".workspace") return workspace;
      if (sel === ".participants-tools") return participantsTools;
      return null;
    },
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, []);
      docListeners.get(type).push(fn);
    },
    dispatchEvent(event) {
      for (const fn of [...(docListeners.get(event.type) || [])]) fn(event);
      return true;
    },
  };

  const eventSources = [];
  class FakeEventSource {
    constructor(url) {
      this.url = url;
      this.readyState = FakeEventSource.OPEN;
      this.closed = false;
      this.listeners = new Map();
      eventSources.push(this);
    }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    }
    emit(type, payload) {
      for (const fn of [...(this.listeners.get(type) || [])]) fn(payload);
    }
    close() {
      this.closed = true;
      this.readyState = FakeEventSource.CLOSED;
    }
  }
  FakeEventSource.CONNECTING = 0;
  FakeEventSource.OPEN = 1;
  FakeEventSource.CLOSED = 2;

  const fileReaders = [];
  class FakeFileReader {
    constructor() {
      this.result = null;
      this.onload = null;
      this.onerror = null;
      fileReaders.push(this);
    }
    readAsDataURL(file) {
      this.file = file;
      if (options.autoReadFiles !== false && !file.deferred) {
        this.result = file.dataUrl ?? ("data:" + (file.type || "text/plain") + ";base64,QQ==");
        queueMicrotask(() => this.onload && this.onload());
      }
    }
  }

  const fetchCalls = [];
  const fetchImpl = options.fetch || (async (url, opts) => {
    fetchCalls.push({ url, opts });
    throw new Error("Unexpected fetch: " + url);
  });

  const markdownit = require("../static/vendor/markdown-it.min.js");
  const visualData = require("../static/visual-data.js");

  const windowObj = {
    diffIcon(name) { const s = new FakeElement("svg"); s.dataset.icon = name; return s; },
    diffSession: { streamURL: u => u },
    diffSettings: options.diffSettings || {},
    markdownit,
    addEventListener() {},
    removeEventListener() {},
    getComputedStyle() { return { maxHeight: "200" }; },
    Option: class extends FakeElement {
      constructor(text, value) {
        super("option");
        this.text = text;
        this.textContent = text;
        this.value = value;
      }
    },
  };
  windowObj.window = windowObj;

  const context = vm.createContext({
    window: windowObj,
    document,
    localStorage,
    EventSource: FakeEventSource,
    FileReader: FakeFileReader,
    CustomEvent: class { constructor(type, init = {}) { this.type = type; this.detail = init.detail; } },
    ResizeObserver: class { observe() {} unobserve() {} },
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    navigator: { platform: "MacIntel" },
    location: { href: "http://127.0.0.1:8000/" },
    history: { state: null, replaceState() {} },
    getComputedStyle: windowObj.getComputedStyle,
    Option: windowObj.Option,
    URL,
    URLSearchParams,
    Intl,
    visualData,
    replyVisuals: { render: () => null },
    fetch: async (url, opts) => {
      fetchCalls.push({ url, opts });
      return fetchImpl(url, opts);
    },
    setTimeout,
    clearTimeout,
    setInterval: () => 0,
    clearInterval: () => {},
    console,
  });

  for (const file of ["static/drafts.js", "static/app.js", "static/attachments.js"]) {
    const code = fs.readFileSync(path.join(root, file), "utf8");
    vm.runInContext(code, context, { filename: file });
  }

  return {
    context,
    window: windowObj,
    document,
    elements,
    storageMap,
    setStorageThrows(flag) { storageThrows = flag; },
    eventSources,
    fileReaders,
    fetchCalls,
  };
}

function jsonResponse(data, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    async json() { return data; },
  };
}

function makeChat(id, title, messages = []) {
  return {
    id,
    title,
    updated_at: "2026-12-01T10:00:00Z",
    chars: 100,
    pinned: false,
    web_search: true,
    preferences: { alpha: { model: "alpha-1", effort: "" } },
    messages,
    discussions: [],
  };
}

function makeState(chats, activeRuns = {}) {
  return {
    participants: [{ id: "alpha", label: "Alpha", color: "#111", dark_color: "#eee", default_enabled: true, capabilities: { web_search: true, reasoning_levels: false } }],
    model_options: { alpha: { default_model: "alpha-1", models: [{ id: "alpha-1", label: "Alpha 1", efforts: [] }] } },
    settings: { display_name: "You", summary_threshold: 60000 },
    chats: chats.map(c => ({ id: c.id, title: c.title, updated_at: c.updated_at, chars: c.chars, pinned: c.pinned })),
    active_runs: activeRuns,
  };
}

test("draft store delete preserves a newer unsaved draft when localStorage is unavailable", () => {
  const h = createHarness({ storageThrows: true });
  const store = h.context.createDraftStore();
  store.set("chat-a", "first draft");
  store.set("chat-a", "second draft");
  store.delete("chat-a", "first draft");
  assert.equal(store.get("chat-a"), "second draft");
  store.delete("chat-a", "second draft");
  assert.equal(store.get("chat-a"), "");
});

test("switching chats while send is in flight clears sent chat draft and does not hijack the new chat", async () => {
  const chatA = makeChat("chat-a", "Chat A");
  const chatB = makeChat("chat-b", "Chat B");
  const state = makeState([chatA, chatB]);
  const runPost = deferred();

  const h = createHarness({
    initialStorage: {
      "transcript.draft.chat-a": "Send from A",
      "transcript.draft.chat-b": "Draft in B",
    },
    fetch: async (url, opts) => {
      if (url === "/api/state") return jsonResponse(state);
      if (url === "/api/chats/chat-a") return jsonResponse(chatA);
      if (url === "/api/chats/chat-b") return jsonResponse(chatB);
      if (url === "/api/chats/chat-a/runs" && opts?.method === "POST") return runPost.promise;
      throw new Error("Unexpected fetch: " + url);
    },
  });

  await h.context.openChat("chat-a");
  assert.equal(h.elements.get("draft").value, "Send from A");

  const sendPromise = h.context.startTurn("send");
  // Let startTurn reach POST /api/chats/chat-a/runs
  await new Promise(r => setImmediate(r));

  // User switches to Chat B while the POST is still in flight (e.g. via Search / Cmd+K)
  await h.context.openChat("chat-b");
  assert.equal(h.elements.get("chat-title").textContent, "Chat B");
  assert.equal(h.elements.get("draft").value, "Draft in B");

  // Chat A's POST now resolves
  runPost.resolve(jsonResponse({ run_id: "run-a" }));
  await sendPromise;

  // Chat A's sent draft must be removed from storage, while Chat B stays intact
  assert.equal(h.storageMap.has("transcript.draft.chat-a"), false);
  assert.equal(h.elements.get("draft").value, "Draft in B");
  assert.equal(h.elements.get("chat-title").textContent, "Chat B");
  assert.equal(h.eventSources.length, 0);
});

test("switching chats while checkUsageBudget is pending cancels the stale send and never sends the new chat's attachments", async () => {
  const chatA = makeChat("chat-a", "Chat A");
  const chatB = makeChat("chat-b", "Chat B");
  const state = makeState([chatA, chatB]);
  const budgetGate = deferred();
  let postedToA = null;

  const h = createHarness({
    initialStorage: { "transcript.draft.chat-a": "Question A" },
    fetch: async (url, opts) => {
      if (url === "/api/state") return jsonResponse(state);
      if (url === "/api/chats/chat-a") return jsonResponse(chatA);
      if (url === "/api/chats/chat-b") return jsonResponse(chatB);
      if (url === "/api/chats/chat-a/runs") {
        postedToA = JSON.parse(opts.body);
        return jsonResponse({ run_id: "run-a" });
      }
      throw new Error("Unexpected fetch: " + url);
    },
  });

  // Attach a file to Chat B first
  await h.context.openChat("chat-b");
  const input = h.elements.get("attach-input");
  input.files = [{ name: "b-secret.txt", type: "text/plain", size: 10, dataUrl: "data:text/plain;base64,Qg==" }];
  input.dispatchEvent({ type: "change" });
  await new Promise(r => setImmediate(r));

  // Open Chat A and start sending while usage budget confirmation is pending
  await h.context.openChat("chat-a");
  h.window.checkUsageBudget = () => budgetGate.promise;
  const sendPromise = h.context.startTurn("send");
  await new Promise(r => setImmediate(r));

  // Switch back to Chat B before usage budget resolves
  await h.context.openChat("chat-b");
  budgetGate.resolve(true);
  await sendPromise;

  assert.equal(postedToA, null);
});

for (const navigation of ["return to A", "failed switch to B"]) {
  test("an accepted send reconnects to chat A after a " + navigation, async () => {
    const a = makeChat("chat-a", "Chat A"), b = makeChat("chat-b", "Chat B");
    const state = makeState([a, b]);
    const post = deferred(), bResponse = deferred();
    const h = createHarness({
      initialStorage: { "transcript.draft.chat-a": "Send from A" },
      fetch: async url => {
        if (url === "/api/state") return jsonResponse(state);
        if (url === "/api/chats/chat-a") return jsonResponse(a);
        if (url === "/api/chats/chat-b") return bResponse.promise;
        if (url === "/api/chats/chat-a/runs") return post.promise;
        throw new Error("Unexpected request: " + url);
      },
    });
    await h.context.openChat(a.id);
    const send = h.context.startTurn("send");
    await new Promise(resolve => setImmediate(resolve));
    const openB = h.context.openChat(b.id);
    if (navigation === "return to A") {
      bResponse.resolve(jsonResponse(b));
      await openB;
      await h.context.openChat(a.id);
    }
    state.active_runs[a.id] = "run-a";
    post.resolve(jsonResponse({ run_id: "run-a" }));
    if (navigation === "failed switch to B") {
      await new Promise(resolve => setImmediate(resolve));
      bResponse.resolve(jsonResponse({ detail: "Unavailable" }, 500));
      await openB;
    }
    await send;
    assert.equal(h.elements.get("chat-title").textContent, a.title);
    assert.equal(h.elements.get("draft").value, "");
    assert.deepEqual(h.eventSources.map(stream => stream.url), ["/api/runs/run-a/events"]);
  });
}

test("active stream close or summary redirect during openChat does not cancel navigation to the selected chat", async () => {
  const chatA = makeChat("chat-a", "Chat A");
  const chatB = makeChat("chat-b", "Chat B");
  const chatSummary = makeChat("chat-summary", "Summary Chat");
  const stateWithRun = makeState([chatA, chatB, chatSummary], { "chat-a": "run-a" });
  const chatBRequest = deferred();

  const h = createHarness({
    fetch: async (url) => {
      if (url === "/api/state") return jsonResponse(stateWithRun);
      if (url === "/api/chats/chat-a") return jsonResponse(chatA);
      if (url === "/api/chats/chat-b") return chatBRequest.promise;
      if (url === "/api/chats/chat-summary") return jsonResponse(chatSummary);
      throw new Error("Unexpected fetch: " + url);
    },
  });

  await h.context.openChat("chat-a");
  assert.equal(h.eventSources.length, 1);
  const streamA = h.eventSources[0];

  // User starts switching to Chat B
  const navPromise = h.context.openChat("chat-b");
  await new Promise(r => setImmediate(r));

  // Before /api/chats/chat-b responds, Chat A's stream closes with an error
  streamA.readyState = 2; // EventSource.CLOSED
  streamA.emit("error", {});
  await new Promise(r => setImmediate(r));

  // Now /api/chats/chat-b resolves — Chat B must win, not Chat A
  chatBRequest.resolve(jsonResponse(chatB));
  await navPromise;
  assert.equal(h.elements.get("chat-title").textContent, "Chat B");
});

test("attachments reset file input even when selection is rejected for size or count", async () => {
  const chatA = makeChat("chat-a", "Chat A");
  const state = makeState([chatA]);
  const h = createHarness({
    fetch: async (url) => {
      if (url === "/api/state") return jsonResponse(state);
      if (url === "/api/chats/chat-a") return jsonResponse(chatA);
      throw new Error("Unexpected fetch: " + url);
    },
  });

  await h.context.openChat("chat-a");
  const input = h.elements.get("attach-input");
  input.value = "C:\\fakepath\\huge.bin";
  input.files = [{ name: "huge.bin", type: "application/octet-stream", size: 9 * 1024 * 1024 }];
  input.dispatchEvent({ type: "change" });
  await new Promise(r => setImmediate(r));

  assert.match(h.elements.get("feedback").textContent, /8 MB/);
  assert.equal(input.value, "");
});

test("attachments reading in one chat does not block sending or attaching in another chat, or resurrect cleared files", async () => {
  const chatA = makeChat("chat-a", "Chat A");
  const chatB = makeChat("chat-b", "Chat B");
  const state = makeState([chatA, chatB]);
  const h = createHarness({
    fetch: async (url) => {
      if (url === "/api/state") return jsonResponse(state);
      if (url === "/api/chats/chat-a") return jsonResponse(chatA);
      if (url === "/api/chats/chat-b") return jsonResponse(chatB);
      throw new Error("Unexpected fetch: " + url);
    },
  });

  await h.context.openChat("chat-a");
  const input = h.elements.get("attach-input");

  // Start a slow read in Chat A
  input.files = [{ name: "slow-a.txt", type: "text/plain", size: 12, deferred: true }];
  input.dispatchEvent({ type: "change" });
  const slowReader = h.fileReaders[0];
  assert.ok(slowReader);

  // Switch to Chat B while Chat A's file is still reading
  await h.context.openChat("chat-b");

  // Chat B should NOT be blocked from sending or attaching its own files
  assert.deepEqual(JSON.parse(JSON.stringify(h.window.diffAttachments.forSend("chat-b"))), []);
  input.files = [{ name: "fast-b.txt", type: "text/plain", size: 5, dataUrl: "data:text/plain;base64,Qg==" }];
  input.dispatchEvent({ type: "change" });
  await new Promise(r => setImmediate(r));
  assert.deepEqual(JSON.parse(JSON.stringify(h.window.diffAttachments.forSend("chat-b"))), [
    { name: "fast-b.txt", type: "text/plain", data: "Qg==" },
  ]);

  // If Chat A's slow read fails while viewing Chat B, Chat B's feedback must stay clean
  slowReader.onerror();
  await new Promise(r => setImmediate(r));
  assert.equal(h.elements.get("feedback").textContent, "");

  // Removing or clearing attachments while another read is in flight must not resurrect them
  await h.context.openChat("chat-a");
  input.files = [{ name: "first-a.txt", type: "text/plain", size: 4, dataUrl: "data:text/plain;base64,QQ==" }];
  input.dispatchEvent({ type: "change" });
  await new Promise(r => setImmediate(r));
  input.files = [{ name: "second-a.txt", type: "text/plain", size: 0, deferred: true }];
  input.dispatchEvent({ type: "change" });
  const secondReader = h.fileReaders.at(-1);
  h.window.diffAttachments.didSend("chat-a");
  secondReader.result = "data:";
  secondReader.onload();
  await new Promise(r => setImmediate(r));
  assert.deepEqual(JSON.parse(JSON.stringify(h.window.diffAttachments.forSend("chat-a"))), [
    { name: "second-a.txt", type: "text/plain", data: "" },
  ]);
});

test("stale 409 error from previous chat send does not snap back or overwrite current chat feedback", async () => {
  const chatA = makeChat("chat-a", "Chat A");
  const chatB = makeChat("chat-b", "Chat B");
  const state = makeState([chatA, chatB]);
  const runPost = deferred();

  const h = createHarness({
    initialStorage: { "transcript.draft.chat-a": "Send from A" },
    fetch: async (url, opts) => {
      if (url === "/api/state") return jsonResponse(state);
      if (url === "/api/chats/chat-a") return jsonResponse(chatA);
      if (url === "/api/chats/chat-b") return jsonResponse(chatB);
      if (url === "/api/chats/chat-a/runs" && opts?.method === "POST") return runPost.promise;
      throw new Error("Unexpected fetch: " + url);
    },
  });

  await h.context.openChat("chat-a");
  const sendPromise = h.context.startTurn("send");
  await new Promise(r => setImmediate(r));
  await h.context.openChat("chat-b");

  runPost.resolve(jsonResponse({ detail: "Another turn is already running." }, 409));
  await sendPromise;

  assert.equal(h.elements.get("chat-title").textContent, "Chat B");
  assert.equal(h.elements.get("feedback").textContent, "");
});

test("summary completion redirect during openChat does not cancel navigation to the selected chat", async () => {
  const chatA = makeChat("chat-a", "Chat A");
  const chatB = makeChat("chat-b", "Chat B");
  const chatSummary = makeChat("chat-summary", "Summary Chat");
  const stateWithRun = makeState([chatA, chatB, chatSummary], { "chat-a": "run-a" });
  const chatBRequest = deferred();

  const h = createHarness({
    fetch: async (url) => {
      if (url === "/api/state") return jsonResponse(stateWithRun);
      if (url === "/api/chats/chat-a") return jsonResponse(chatA);
      if (url === "/api/chats/chat-b") return chatBRequest.promise;
      if (url === "/api/chats/chat-summary") return jsonResponse(chatSummary);
      throw new Error("Unexpected fetch: " + url);
    },
  });

  await h.context.openChat("chat-a");
  const streamA = h.eventSources[0];
  const navPromise = h.context.openChat("chat-b");
  await new Promise(r => setImmediate(r));

  streamA.emit("state", {
    data: JSON.stringify({
      chat: chatA,
      slots: [],
      kind: "summary",
      done: true,
      new_chat_id: "chat-summary",
    }),
  });
  await new Promise(r => setImmediate(r));

  chatBRequest.resolve(jsonResponse(chatB));
  await navPromise;
  assert.equal(h.elements.get("chat-title").textContent, "Chat B");
});
