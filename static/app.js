"use strict";

const byId = (id) => document.getElementById(id);
const names = {me: "You"};
const models = [];
const registry = new Map();
const participantList = new Intl.ListFormat(undefined, {style:"long", type:"conjunction"});

function participantStyle(node, id) {
  const participant = registry.get(id);
  if (participant) {
    node.dataset.participant = id;
    const tones = (light, dark) => "light-dark(" + light + ", " + dark + ")";
    node.style.setProperty("--model", tones(participant.color, participant.dark_color));
    node.style.setProperty("--model-fill", tones(participant.fill || participant.color, participant.dark_fill || participant.dark_color));
  } else {
    delete node.dataset.participant;
    node.style.removeProperty("--model");
    node.style.removeProperty("--model-fill");
  }
  return node;
}
const outcomeLabels = {
  agreed: "Agreement reached",
  limit: "No agreement",
  revised: "Earlier discussion revised",
  stopped: "Discussion stopped",
  error: "Discussion ended early",
  interrupted: "Discussion interrupted",
};
const reader = byId("reader");
const entries = byId("entries");
const draft = byId("draft");
const mobile = matchMedia("(max-width: 699px)");
const wideInspector = matchMedia("(min-width: 1101px)");
const clock = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const dateLabel = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
const number = new Intl.NumberFormat();
const percentNumber = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });
const resetDate = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
const drafts = createDraftStore();
const enabled = new Set();
const fields = new Map();
const macKeyboard = /Mac|iPhone|iPad/i.test(navigator.platform);
byId("search-shortcut").textContent = macKeyboard ? "⌘K" : "Ctrl K";
byId("search-chats").setAttribute("aria-keyshortcuts", macKeyboard ? "Meta+K" : "Control+K");
const discussionOutcomes = new Map();
let catalog = {};
let preferences = {};
let savedPreferences = {};
let preferenceWrites = Promise.resolve();
let webSearch = true;
let savedWebSearch = true;
let searchRevision = 0;
let usage = {};
let usageRequest = null;
let usageAttempt = 0;
let usageDirty = true;
let chat = null;
let chatList = [];
let threshold = 60000;
let slots = [];
let runId = null;
let activeDiscussion = null;
let activeKind = null;
let retryIndex = null;
let exporting = false;
let source = null;
let stopping = false;
let starting = false;
let navigating = false;
let navigationVersion = 0;
let latestNavigation;
let followNewText = true;
let visibleRecords = [];

function setting(key, fallback) {
  try { return localStorage.getItem("transcript." + key) ?? fallback; }
  catch { return fallback; }
}

function remember(key, value) {
  try { localStorage.setItem("transcript." + key, value); }
  catch { /* The interface also works without browser storage. */ }
}

function element(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content !== undefined) node.textContent = content;
  return node;
}

const markdown = window.markdownit({ html: false, breaks: true, linkify: true, typographer: false });
markdown.linkify.set({ fuzzyLink: false, fuzzyEmail: false });
// markdown-it normally emits inline text-align styles, which the local CSP blocks.
function renderTableCell(tokens, index, options, environment, renderer) {
  const token = tokens[index];
  const style = token.attrIndex("style");
  if (style >= 0) {
    const alignment = /^text-align:\s*(left|center|right);?$/.exec(token.attrs[style][1]);
    if (alignment) token.attrs[style] = ["class", "align-" + alignment[1]];
  }
  return renderer.renderToken(tokens, index, options);
}
markdown.renderer.rules.th_open = renderTableCell;
markdown.renderer.rules.td_open = renderTableCell;
markdown.renderer.rules.image = (tokens, index) => {
  const alt = tokens[index].content;
  return markdown.utils.escapeHtml(alt || "[image]");
};
const standardLink = markdown.renderer.rules.link_open;
markdown.renderer.rules.link_open = (tokens, index, options, env, renderer) => {
  const token = tokens[index];
  const href = token.attrGet("href") || "";
  if (!/^(https?:\/\/|mailto:)/i.test(href)) {
    token.attrs = token.attrs.filter(([name]) => name !== "href");
  }
  token.attrSet("target", "_blank");
  token.attrSet("rel", "noreferrer noopener");
  return standardLink ? standardLink(tokens, index, options, env, renderer) : renderer.renderToken(tokens, index, options);
};

const quantityCharacters = /^[\d\s.,:/$€£¥%‰°≈~<>≤≥±+−–—()'-]+(?:[a-zµμ]{1,5}(?:\/[a-z]{1,5})?)?$/iu;
const scrollableTables = new ResizeObserver((changes) => {
  for (const { target: wrapper } of changes) {
    if (!wrapper.isConnected) {
      scrollableTables.unobserve(wrapper);
      continue;
    }
    if (wrapper.scrollWidth > wrapper.clientWidth + 1) wrapper.tabIndex = 0;
    else wrapper.removeAttribute("tabindex");
  }
});

function wrapTable(table) {
  const bodyRows = table.tBodies[0] ? Array.from(table.tBodies[0].rows) : [];
  for (const row of bodyRows) {
    for (const cell of row.cells) {
      const text = cell.textContent.trim();
      if (text.length <= 24 && /\d/.test(text) && quantityCharacters.test(text)) {
        cell.classList.add("quantity");
      } else if (text.length > 55 && /\s/.test(text)) {
        cell.classList.add("narrative-cell");
      }
    }
  }
  const headers = Array.from(table.tHead?.rows[0]?.cells || []);
  for (const [index, header] of headers.entries()) {
    header.scope = "col";
    const populated = bodyRows.map((row) => row.cells[index]).filter((cell) => cell?.textContent.trim());
    if (populated.length && populated.every((cell) => cell.classList.contains("quantity"))) {
      for (const cell of [header, ...populated]) cell.classList.add("numeric-column");
      if (header.textContent.trim().length <= 24) header.classList.add("compact-heading");
    }
  }
  const scroller = element("div", "table-scroll");
  scroller.setAttribute("role", "region");
  scroller.setAttribute("aria-label", "Table" + (headers.length ? " — " + headers.map((cell) => cell.textContent.trim()).join(", ") : ""));
  table.replaceWith(scroller);
  scroller.append(table);
  scrollableTables.observe(scroller);
}

function fillProse(node, content, interactive = false) {
  for (const oldTable of node.querySelectorAll(".table-scroll")) scrollableTables.unobserve(oldTable);
  node.innerHTML = markdown.render(content);
  for (const table of node.querySelectorAll("table")) wrapTable(table);
  let visualCount = 0;
  for (const pre of node.querySelectorAll("pre")) {
    const code = pre.querySelector("code");
    if (!code) continue;
    const languageClass = Array.from(code.classList).find((name) => name.startsWith("language-"));
    const language = languageClass ? languageClass.slice(9) : "";
    const text = code.textContent;
    if (interactive && language === "diff-ui" && visualCount < 4) {
      const figure = replyVisuals.render(text);
      if (figure) {
        pre.replaceWith(figure);
        visualCount++;
        continue;
      }
    }
    // A large pasted log can use the ordinary, unhighlighted code display.
    if (language && text.length <= 100000 && window.hljs?.getLanguage(language)) {
      code.innerHTML = window.hljs.highlight(text, { language, ignoreIllegals: true }).value;
    }
    const wrapper = element("div", "code-block");
    const tools = element("div", "code-tools");
    const copy = element("button", "copy", "copy");
    copy.type = "button";
    copy.setAttribute("aria-label", "Copy code");
    tools.append(element("span", "", language), copy);
    pre.replaceWith(wrapper);
    wrapper.append(tools, pre);
  }
}

// Batch partial events into readable chunks. Completed Markdown blocks are typeset once.
function streamProse(record, text) {
  if (!record.stream) {
    record.prose.replaceChildren();
    record.stream = {shown: "", pending: "", fixed: 0, tail: element("div", "stream-tail"), timer: 0};
    record.prose.append(record.stream.tail);
  }
  const stream = record.stream;
  stream.pending = text;
  if (stream.timer) return;
  function paint() {
    stream.timer = 0;
    if (record.stream !== stream || !record.article.isConnected) return;
    const value = visualData.streamText(stream.pending, markdown);
    if (!value.startsWith(stream.shown)) {
      stream.shown = "";
      stream.fixed = 0;
      stream.tail.replaceChildren();
      record.prose.replaceChildren(stream.tail);
    }
    if (value === stream.shown) return;
    // Keep an open code fence intact even when it contains blank lines.
    const rest = value.slice(stream.fixed);
    let boundary = rest.lastIndexOf("\n\n");
    if (boundary >= 0 && (rest.slice(0, boundary).match(/^\s*(?:```|~~~)/gm) || []).length % 2 === 0) {
      boundary += 2;
      const block = element("div", "stream-block");
      fillProse(block, rest.slice(0,boundary));
      stream.tail.before(block);
      stream.fixed += boundary;
      stream.tail.replaceChildren();
      stream.shown = value.slice(0, stream.fixed);
    }
    const piece = value.slice(stream.shown.length);
    if (piece) stream.tail.append(element("span", "stream-piece", piece));
    stream.shown = value;
    if (followNewText) reader.scrollTop = reader.scrollHeight;
  }
  if (!stream.shown) paint();
  else stream.timer = setTimeout(paint, 100);
}

function copyMarkdownFallback(button, text) {
  const article = button.closest(".message");
  article.querySelector(".manual-copy")?.remove();
  const panel = element("div", "manual-copy");
  const field = document.createElement("textarea");
  field.readOnly = true;
  field.setAttribute("aria-label", "Answer Markdown to copy");
  field.value = text;
  const done = element("button", "quiet-button", "Done");
  done.type = "button";
  function close() { panel.remove(); button.focus({ preventScroll: true }); }
  done.addEventListener("click", close);
  field.addEventListener("keydown", (event) => { if (event.key === "Escape") close(); });
  panel.append(field, done);
  article.append(panel);
  field.focus({ preventScroll: true });
  field.select();
  try {
    if (document.execCommand("copy")) {
      close();
      return true;
    }
  } catch { /* Leave the raw Markdown selected for manual copying. */ }
  field.scrollIntoView({ block: "nearest" });
  return false;
}

async function copyText(button, text, fallback, isAnswer) {
  const subject = isAnswer ? "Answer" : "Code";
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = isAnswer ? "Copied" : "copied";
    byId("announcement").textContent = subject + " copied.";
  } catch {
    if (isAnswer && copyMarkdownFallback(button, text)) {
      byId("announcement").textContent = "Answer copied.";
      button.textContent = "Copied";
    } else {
      if (!isAnswer) {
        const range = document.createRange();
        range.selectNodeContents(fallback);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
      }
      byId("announcement").textContent = subject + " selected. Use your keyboard’s copy command.";
      button.textContent = isAnswer ? "Selected" : "selected";
    }
  }
  setTimeout(() => {
    if (isAnswer && window.chatActions) button.replaceChildren(window.chatActions.icon("Copy"));
    else button.textContent = "copy";
  }, 1600);
}
entries.addEventListener("click", (event) => {
  const button = event.target.closest("button.copy");
  if (!button) return;
  const code = button.closest(".code-block").querySelector("code");
  copyText(button, code.textContent, code, false);
});

function feedback(message = "", retry = false) {
  const node = byId("feedback");
  node.textContent = message;
  node.hidden = !message;
  if (retry) {
    const button = element("button", "", "Retry");
    button.type = "button";
    button.addEventListener("click", () => openChat());
    node.append(" ", button);
  }
}

async function api(path, body, method = "POST") {
  const options = body === undefined ? {} : {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  let response;
  try { response = await fetch(path, options); }
  catch { throw new Error("Cannot reach the local app. Check the server terminal."); }
  if (!response.ok) {
    const result = await response.json().catch(() => ({}));
    const error = new Error(typeof result.detail === "string" ? result.detail : "The local app returned error " + response.status + ".");
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function applyTheme(value) {
  const media = {system: "(prefers-color-scheme: dark)", light: "not all", dark: "all", codex: "all"};
  const selected = Object.hasOwn(media, value) ? value : "system";
  document.documentElement.dataset.theme = selected;
  byId("dark-wordmark").media = media[selected];
}
applyTheme(setting("theme", "system"));
document.documentElement.dataset.font = setting("font", "theme");
document.documentElement.dataset.accent = setting("accent", "neutral");

function showPanel(open, moveFocus = false) {
  const desk = byId("desk");
  desk.classList.toggle("panel-hidden", !open);
  desk.classList.toggle("mobile-open", mobile.matches && open);
  document.querySelector(".workspace").inert = mobile.matches && open;
  byId("open-chats").setAttribute("aria-expanded", String(open));
  if (!mobile.matches) remember("panel", open ? "open" : "closed");
  if (moveFocus) byId(open ? "hide-chats" : "open-chats").focus();
}
function defaultPanel() { showPanel(!mobile.matches && setting("panel", "open") === "open"); }
defaultPanel();
mobile.addEventListener("change", defaultPanel);
byId("open-chats").addEventListener("click", () => showPanel(true, true));
byId("hide-chats").addEventListener("click", () => showPanel(false, true));
document.addEventListener("keydown", (event) => {
  if (document.querySelector("dialog[open], :popover-open")) return;
  if (event.key === "Escape" && mobile.matches && !byId("desk").classList.contains("panel-hidden")) showPanel(false, true);
});
document.addEventListener("pointerdown", (event) => {
  if (document.querySelector("dialog[open]")) return;
  if (mobile.matches && byId("desk").classList.contains("mobile-open") && !byId("library").contains(event.target)) showPanel(false, true);
});

function showInspector(open, moveFocus = false) {
  byId("inspector").hidden = !open;
  byId("stage").classList.toggle("inspector-open", open);
  byId("inspect").setAttribute("aria-expanded", String(open));
  if (wideInspector.matches) remember("inspector", open ? "open" : "closed");
  if (moveFocus) byId(open ? "close-inspector" : "inspect").focus();
  if (open && fields.size) refreshUsage();
}
function defaultInspector() { showInspector(wideInspector.matches && setting("inspector", "open") === "open"); }
defaultInspector();
wideInspector.addEventListener("change", defaultInspector);
byId("inspect").addEventListener("click", () => showInspector(byId("inspector").hidden, true));
byId("close-inspector").addEventListener("click", () => showInspector(false, true));
document.addEventListener("keydown", (event) => {
  if (document.querySelector("dialog[open], :popover-open")) return;
  if (event.key === "Escape" && !byId("inspector").hidden && (!wideInspector.matches || byId("inspector").contains(document.activeElement))) showInspector(false, true);
});
document.addEventListener("pointerdown", (event) => {
  if (document.querySelector("dialog[open]") || event.target.closest("#reply-actions")) return;
  if (!wideInspector.matches && !byId("inspector").hidden && !byId("inspector").contains(event.target) && !event.target.closest(".select-popover") && !byId("inspect").contains(event.target)) showInspector(false);
});

function effortLabel(value) {
  if (!value) return "";
  if (value === "xhigh") return "Extra high";
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function resolveChoice(provider, choice = {}) {
  const group = catalog[provider];
  if (!group?.models.length) return null;
  const model = group.models.find((item) => item.id === choice.model)
    || group.models.find((item) => item.id === group.default_model) || group.models[0];
  const effort = model.efforts?.includes(choice.effort) ? choice.effort : model.default_effort || "";
  return { model: model.id, effort };
}

function loadPreferences(next) {
  preferences = {};
  for (const provider of models) {
    if (catalog[provider]?.disconnected) {
      enabled.delete(provider);
      remember("enable." + provider, "no");
      fields.get(provider).section.open = false;
    }
    const choice = resolveChoice(provider, next?.[provider]);
    if (choice) preferences[provider] = choice;
  }
  savedPreferences = { ...preferences };
  renderPreferences();
}

function choose(provider, value) {
  if (!chat || navigating || starting) return;
  const chatId = chat.id;
  const choice = resolveChoice(provider, value);
  if (!choice) return;
  preferences[provider] = choice;
  renderPreferences();
  // Preserve edit order even when a slow write overlaps a model or effort change.
  preferenceWrites = preferenceWrites.then(async () => {
    try {
      const saved = await api("/api/chats/" + chatId + "/preferences", { preferences: { [provider]: choice } }, "PATCH");
      savedPreferences[provider] = saved.preferences[provider];
    } catch (error) {
      if (preferences[provider] === choice) preferences[provider] = savedPreferences[provider];
      renderPreferences();
      feedback("Could not save " + names[provider] + " settings. " + error.message);
    }
  });
}

byId("web-search").addEventListener("click", () => {
  if (!chat || navigating || starting) return;
  const chatId = chat.id;
  const revision = ++searchRevision;
  const enabled = !webSearch;
  webSearch = enabled;
  updateControls();
  preferenceWrites = preferenceWrites.then(async () => {
    try {
      const result = await api("/api/chats/" + chatId + "/web-search", { enabled }, "PATCH");
      savedWebSearch = result.web_search;
    } catch (error) {
      if (revision === searchRevision) webSearch = savedWebSearch;
      updateControls();
      feedback("Could not save web search settings. " + error.message);
    }
  });
});

function makeField(section, provider, key, labelText) {
  const row = element("div", "model-field");
  const label = element("label", "", labelText);
  const wrap = element("span", "select-wrap");
  const select = element("select");
  select.id = key + "-" + provider;
  label.htmlFor = select.id;
  select.setAttribute("aria-label", names[provider] + " " + labelText.toLowerCase());
  select.addEventListener("change", () => choose(provider, { ...preferences[provider], [key]: select.value }));
  wrap.append(select);
  row.append(label, wrap);
  section.append(row);
  return select;
}

function createFields(provider) {
  const section = participantStyle(element("details", "model-section " + provider), provider);
  section.open = enabled.has(provider);
  const heading = element("summary", "model-section-head");
  heading.append(element("h3", "", names[provider]));
  window.DiffCharacters?.panel(heading, provider);
  heading.append(window.diffIcon("chevron"));
  section.append(heading);
  const model = makeField(section, provider, "model", "Model");
  const effort = makeField(section, provider, "effort", "Reasoning");
  const detail = element("p", "catalog-detail");
  section.append(detail);
  const plan = element("section", "account-usage");
  const planHead = element("div", "plan-head");
  const planTitle = element("h4", "", "Plan remaining");
  planTitle.id = "plan-" + provider;
  plan.setAttribute("aria-labelledby", planTitle.id);
  const asOf = element("time", "usage-asof");
  const readings = element("div", "readings");
  planHead.append(planTitle, asOf);
  readings.append(element("p", "usage-note", "Checking usage…"));
  plan.append(planHead, readings);
  section.append(plan);
  byId("model-fields").append(section);
  const summary = element("span", "choice-summary");
  byId("toggle-" + provider).append(summary);
  fields.set(provider, {section, model, effort, detail, summary, asOf, readings, planHead});
}

function localMoment(date) {
  const today = new Date();
  if (date.toDateString() === today.toDateString()) return "today at " + clock.format(date);
  const tomorrow = new Date(today);
  tomorrow.setDate(today.getDate() + 1);
  if (date.toDateString() === tomorrow.toDateString()) return "tomorrow at " + clock.format(date);
  const day = date.getFullYear() === today.getFullYear() ? resetDate.format(date) : dateLabel.format(date);
  return day + " at " + clock.format(date);
}

function renderUsage(provider, transportFailed = false) {
  const { readings, asOf, planHead } = fields.get(provider);
  const note = catalog[provider]?.disconnected || usage[provider]?.status === "disconnected"
    ? "Disconnected from diff." : registry.get(provider).usage_note;
  if (note) {
    planHead.hidden = true;
    readings.replaceChildren(element("p", "usage-note", note));
    return;
  }
  planHead.hidden = false;
  const result = usage[provider];
  const checked = Date.parse(result?.checked_at);
  asOf.hidden = !Number.isFinite(checked);
  if (!asOf.hidden) {
    const date = new Date(checked);
    asOf.dateTime = result.checked_at;
    asOf.title = "Last checked " + date.toLocaleString();
    asOf.textContent = "As of " + (date.toDateString() === new Date().toDateString() ? clock.format(date) : resetDate.format(date));
  }
  const fragment = document.createDocumentFragment();
  const windows = Array.isArray(result?.windows) ? result.windows : [];
  for (const item of windows) {
    const value = item?.remaining_percent;
    if (!Number.isFinite(value) || value < 0 || value > 100 || !item.label) continue;
    const percentage = percentNumber.format(value) + "%";
    const row = element("div", "usage-window");
    const caption = element("div", "usage-caption");
    caption.append(element("span", "", item.label), element("span", "percentage", percentage));
    const bar = element("progress", "usage-bar");
    bar.max = 100;
    bar.value = value;
    bar.setAttribute("aria-label", names[provider] + " " + item.label + " remaining");
    bar.setAttribute("aria-valuetext", percentage + " remaining");
    row.append(caption, bar);
    const reset = Date.parse(item.reset_at);
    if (Number.isFinite(reset)) {
      const date = new Date(reset);
      const note = element("time", "usage-reset", (reset < Date.now() ? "Reset due " : "Resets ") + localMoment(date));
      note.dateTime = item.reset_at;
      note.title = date.toLocaleString();
      row.append(note);
    }
    fragment.append(row);
  }
  const hasWindows = Boolean(fragment.childElementCount);
  let detail = result?.detail;
  if (transportFailed) detail = hasWindows ? "Refresh failed. Showing the last reading." : "Could not reach the usage service.";
  if (!detail && !hasWindows) detail = "Usage is unavailable.";
  if (!detail && result?.status === "unavailable") detail = "Showing the last reading.";
  if (detail) fragment.append(element("p", "usage-note", detail));
  readings.replaceChildren(fragment);
}

function refreshUsage(manual = false) {
  if (document.hidden || byId("inspector").hidden || usageRequest) return;
  if (!manual && !usageDirty && Date.now() - usageAttempt < (window.diffSettings?.usage_refresh || 120) * 1000) return;
  usageDirty = false;
  usageAttempt = Date.now();
  const refresh = byId("refresh-usage");
  refresh.disabled = true;
  refresh.textContent = "Checking usage…";
  usageRequest = api("/api/usage" + (manual ? "?refresh=true" : ""))
    .then((result) => {
      usage = result;
      for (const provider of models) renderUsage(provider);
    })
    .catch(() => {
      for (const provider of models) renderUsage(provider, true);
    })
    .finally(() => {
      usageRequest = null;
      refresh.disabled = false;
      refresh.textContent = "Refresh usage";
      if (usageDirty) refreshUsage();
    });
}

byId("refresh-usage").addEventListener("click", () => refreshUsage(true));
document.addEventListener("visibilitychange", () => refreshUsage());
setInterval(() => refreshUsage(), 15000);

function fillOptions(select, options, value) {
  select.replaceChildren(...options.map(([id, label]) => new Option(label, id)));
  select.value = value;
}

function renderPreferences() {
  for (const provider of models) {
    const ui = fields.get(provider);
    const group = catalog[provider];
    const choice = preferences[provider];
    const model = group?.models.find((item) => item.id === choice?.model);
    const title = model ? [model.label, registry.get(provider).capabilities.reasoning_levels && effortLabel(choice.effort)].filter(Boolean).join(" · ") : "";
    ui.summary.textContent = title;
    byId("toggle-" + provider).title = [names[provider], title, "Include in the next turn"].filter(Boolean).join(" · ");
    fillOptions(ui.model, model ? group.models.map((item) => [item.id, item.label]) : [["", "Unavailable"]], choice?.model || "");
    fillOptions(ui.effort, model ? (model.efforts || []).map((value) => [value, effortLabel(value)]) : [["", "Unavailable"]], choice?.effort || "");
    ui.effort.closest(".model-field").hidden = !registry.get(provider).capabilities.reasoning_levels || !ui.effort.options.length;
    ui.detail.hidden = Boolean(model) || !chat;
    ui.detail.textContent = model ? "" : group?.detail || "Model choices are unavailable.";
  }
  updateControls();
}

function dayGroup(date) {
  const today = new Date();
  if (date.toDateString() === today.toDateString()) return "Today";
  today.setDate(today.getDate() - 1);
  if (date.toDateString() === today.toDateString()) return "Yesterday";
  return dateLabel.format(date);
}

function renderChatList() {
  const list = byId("chat-list");
  const focusedId = list.contains(document.activeElement) && document.activeElement.dataset.id;
  const fragment = document.createDocumentFragment();
  let group, previous;
  for (const item of [...chatList].sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)))) {
    const date = new Date(item.updated_at);
    const validDate = Number.isFinite(date.getTime());
    const label = item.pinned ? "Pinned" : validDate ? dayGroup(date) : "Unreadable";
    if (label !== previous) {
      group = element("section", "list-group");
      group.append(element("h3", "list-heading", label));
      fragment.append(group);
      previous = label;
    }
    const button = element("button", "chat-link");
    button.type = "button";
    button.title = item.title;
    button.dataset.id = item.id;
    if (item.id === chat?.id) button.setAttribute("aria-current", "page");
    button.append(element("span", "list-name", item.title));
    if (validDate) {
      const time = element("time", "list-time", clock.format(date));
      time.dateTime = item.updated_at;
      button.append(time);
    }
    const row = element("div", "chat-file-row");
    row.append(button);
    window.addChatMenu?.(row, item);
    group.append(row);
  }
  list.replaceChildren(fragment);
  if (focusedId) Array.from(list.querySelectorAll("button")).find((button) => button.dataset.id === focusedId)?.focus();
}
byId("chat-list").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-id]");
  if (!button || starting) return;
  if (mobile.matches) showPanel(false, true);
  openChat(button.dataset.id);
});

function updateIndex() {
  const brief = { id: chat.id, title: chat.title, updated_at: chat.updated_at, chars: chat.chars, pinned: !!chat.pinned };
  const previous = chatList.find((item) => item.id === chat.id);
  if (!previous || previous.updated_at !== brief.updated_at || previous.title !== brief.title) {
    chatList = chatList.filter((item) => item.id !== chat.id);
    chatList.push(brief);
    chatList.sort((a, b) => b.updated_at.localeCompare(a.updated_at));
    renderChatList();
  }
}

function updateControls() {
  const waiting = !chat || navigating || starting || Boolean(runId);
  const recipients = models.filter(model => enabled.has(model)).map(model => names[model]);
  byId("empty").textContent = recipients.length ? "Send a message to start the conversation." : "Choose a participant to start the conversation.";
  draft.placeholder = recipients.length ? "Message " + participantList.format(recipients) + "…" : "Choose a participant…";
  byId("new-chat").disabled = !chat || navigating || starting;
  byId("open-memory").disabled = !chat || navigating;
  byId("open-utility").disabled = !chat || navigating;
  byId("export-chat").disabled = !chat?.messages.length || navigating || exporting;
  draft.disabled = !chat || navigating;
  byId("send").disabled = waiting || !enabled.size || !draft.value.trim();
  window.chatActions?.refresh();
  byId("carry").disabled = waiting;
  byId("stop").hidden = !runId || activeKind === "discuss";
  byId("stop").disabled = !runId || stopping || navigating;
  byId("web-search").disabled = !chat || navigating || starting || !models.some(id => enabled.has(id) && registry.get(id).capabilities.web_search);
  byId("web-search").setAttribute("aria-checked", String(webSearch));
  byId("search-state").textContent = webSearch ? "On" : "Off";
  for (const model of models) {
    const on = enabled.has(model);
    byId("toggle-" + model).setAttribute("aria-pressed", String(on));
    const ui = fields.get(model);
    ui.model.disabled = !preferences[model] || navigating || starting;
    ui.effort.disabled = ui.model.disabled || ui.effort.options.length < 2;
  }
}

function roundLabel(discussion) {
  return "Round " + discussion.round + " of " + discussion.max_rounds;
}

function followupRequirement(mode) {
  if ((mode === "stress" || mode === "synthesis") &&
      !chat?.messages.some((entry) => models.includes(entry.speaker) && entry.text.trim() && !entry.error)) {
    return "Get a completed model reply in this chat first.";
  }
  if (enabled.size < 2 && mode === "discuss") return "Turn on at least two participants to find agreement.";
  if (enabled.size < 2 && ["stress", "challenge"].includes(mode)) return "Turn on at least two participants for a challenge.";
  if (!enabled.size) return "Turn on a participant to start a turn.";
  return "";
}

function workflowLabel(entry) {
  if (entry.mode === "synthesis") return "Combined · by " + names[entry.speaker];
  if (entry.mode === "challenge") return "Challenge";
  if (entry.mode === "stress") return entry.phase === "critique" ? "Pressure test · Critique" : entry.phase === "evaluation" ? "Pressure test · Evaluation" : "Pressure test";
  return "";
}

function configureParticipants(participants) {
  for (const participant of participants) {
    const id = participant.id;
    if (registry.has(id)) continue;
    registry.set(id, participant);
    models.push(id);
    names[id] = participant.label;
    if (setting("enable." + id, participant.default_enabled ? "yes" : "no") === "yes") enabled.add(id);
    window.DiffCharacters?.register(id, participant.character);
    const chip = participantStyle(element("button", "model-toggle " + id), id);
    chip.id = "toggle-" + id;
    chip.type = "button";
    chip.setAttribute("aria-label", names[id]);
    chip.setAttribute("aria-pressed", String(enabled.has(id)));
    const check = element("span", "check");
    check.setAttribute("aria-hidden", "true");
    chip.append(check, names[id]);
    document.querySelector(".participants-tools").append(chip);
    createFields(id);
    chip.addEventListener("click", () => {
      if (!enabled.has(id) && window.diffNeedsConnection?.(id)) {
        window.openDiffConnections(id);
        return;
      }
      if (enabled.has(id)) enabled.delete(id);
      else enabled.add(id);
      fields.get(id).section.open = enabled.has(id);
      remember("enable." + id, enabled.has(id) ? "yes" : "no");
      updateControls();
    });
  }
}

function resizeDraft() {
  const count = Array.from(draft.value).length;
  const counter = byId("char-count");
  counter.hidden = count === 0;
  counter.textContent = count ? number.format(count) + (count === 1 ? " character" : " characters") : "";
  draft.style.height = "auto";
  const limit = parseFloat(getComputedStyle(draft).maxHeight);
  const height = Math.min(limit, draft.scrollHeight);
  draft.style.height = height + "px";
  draft.style.overflowY = draft.scrollHeight > height ? "auto" : "hidden";
}
draft.addEventListener("input", () => {
  if (chat) drafts.set(chat.id, draft.value);
  resizeDraft();
  updateControls();
});
window.addEventListener("resize", resizeDraft);
document.fonts.ready.then(resizeDraft);

function createRecord() {
  const article = element("article", "message");
  const byline = element("div", "byline");
  const name = element("span", "speaker");
  const stamp = element("time", "stamp");
  const elapsed = element("span", "elapsed");
  const choice = element("span", "reply-choice");
  const round = element("span", "round-stamp");
  const workflow = element("span", "reply-workflow");
  const copy = element("button", "copy-answer", "Copy answer");
  copy.type = "button";
  copy.hidden = true;
  byline.append(name, workflow, stamp, elapsed, choice, round, copy);
  const prose = element("div", "prose");
  const citations = element("div", "sources");
  const failure = element("div", "failure");
  article.append(byline, prose, citations, failure);
  entries.append(article);
  const record = { article, name, workflow, stamp, elapsed, choice, round, copy, prose, citations, failure };
  copy.addEventListener("click", () => copyText(copy, record.rawText, prose, true));
  window.chatActions?.mountMessageTools(record);
  return record;
}

function citationUrl(value) {
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) && !url.username && !url.password ? url : null;
  } catch { return null; }
}

function sourceLinks(sources, seen = new Set()) {
  const links = [];
  for (const source of Array.isArray(sources) ? sources : []) {
    const url = citationUrl(source?.url);
    if (!url || seen.has(url.href)) continue;
    seen.add(url.href);
    const title = typeof source.title === "string" && source.title.trim();
    const label = title || url.host + (url.pathname === "/" ? "" : url.pathname) + url.search;
    links.push({ href: url.href, label });
  }
  return links;
}

function renderSources(record, sources) {
  const wasOpen = record.citations.querySelector("details")?.open;
  record.citations.replaceChildren();
  if (record.status === "thinking" || record.status === "queued") return;
  if (record.searchedWeb) record.citations.append(element("span", "source-label", "Searched the web"));
  if (!sources.length) return;
  const linked = new Set(Array.from(record.prose.querySelectorAll("a[href]"), (link) => link.href));
  const list = element("ul");
  for (const { href, label } of sourceLinks(sources, linked)) {
    const anchor = element("a", "", label);
    anchor.href = href;
    anchor.title = href;
    anchor.target = "_blank";
    anchor.rel = "noopener noreferrer";
    const item = element("li");
    item.append(anchor);
    list.append(item);
  }
  if (list.childElementCount) {
    const details = element("details", "source-results");
    details.open = Boolean(wasOpen);
    const label = record.entry.mode === "synthesis" ? "Conversation sources" : "Search results";
    details.append(element("summary", "", label + " (" + list.childElementCount + ")"), list);
    record.citations.append(details);
  }
}

function renderElapsed(record) {
  let label = "";
  if (record.status === "queued") label = "queued";
  else if (record.status === "thinking") {
    const seconds = Math.max(0, Math.floor((Date.now() - record.started) / 1000));
    label = (record.searchedWeb ? "Searching the web… " : "thinking… ") + seconds + "s";
  } else if (record.speaker !== "me" && Number.isFinite(record.duration)) {
    label = (record.duration / 1000).toFixed(1) + "s";
  }
  if (record.elapsed.textContent !== label) record.elapsed.textContent = label;
}

function updateRecord(record, entry) {
  record.entry = entry;
  const { speaker, text, error } = entry;
  window.diffAttachments?.render(record.article, entry);
  const timestamp = entry.timestamp || entry.started_at || "";
  const round = entry.discussion_id && entry.round ? "Round " + entry.round : "";
  if (record.round.textContent !== round) record.round.textContent = round;
  const role = workflowLabel(entry);
  if (record.workflow.textContent !== role) record.workflow.textContent = role;
  if (record.speaker !== speaker || record.name.textContent !== names[speaker]) {
    record.article.className = "message " + speaker;
    participantStyle(record.article, speaker);
    record.article.setAttribute("aria-label", names[speaker] + " message");
    record.name.textContent = names[speaker];
    record.speaker = speaker;
    record.copy.setAttribute("aria-label", "Copy answer from " + names[speaker]);
  }
  if (entry.model !== record.model || entry.effort !== record.effort) {
    record.model = entry.model;
    record.effort = entry.effort;
    const label = catalog[speaker]?.models.find((item) => item.id === entry.model)?.label || entry.model;
    const summary = [label, registry.get(speaker)?.capabilities.reasoning_levels && entry.effort && effortLabel(entry.effort)].filter(Boolean).join(" · ");
    record.choice.textContent = summary;
    record.choice.title = [entry.model, entry.effort].filter(Boolean).join(" · ");
  }
  if (record.timestamp !== timestamp) {
    record.timestamp = timestamp;
    record.stamp.hidden = !timestamp;
    if (timestamp) {
      const date = new Date(timestamp);
      record.stamp.dateTime = timestamp;
      record.stamp.textContent = clock.format(date);
      record.stamp.title = date.toLocaleString();
    }
  }
  record.started = timestamp ? Date.parse(timestamp) : Date.now();
  record.status = entry.status || (error ? "error" : "done");
  window.DiffCharacters?.message(record, entry);
  record.searchedWeb = entry.searched_web === true;
  record.duration = entry.duration_ms;
  renderElapsed(record);
  const interactive = registry.has(speaker) && !error;
  const proseKey = [chat.id, entry.message_id || "", speaker, interactive].join("/");
  const textChanged = text !== record.rawText || proseKey !== record.proseKey;
  record.proseKey = proseKey;
  const streaming = Boolean(entry.status === "thinking" && text && !error);
  if (streaming && textChanged) {
    streamProse(record, text);
  } else if (!streaming && (textChanged || record.stream)) {
    clearTimeout(record.stream?.timer);
    record.stream = null;
    fillProse(record.prose, text, interactive);
  }
  record.rawText = text;
  const sources = Array.isArray(entry.sources) ? entry.sources : [];
  const finished = record.status !== "thinking" && record.status !== "queued";
  record.copy.hidden = !finished || speaker === "me" || !text.trim();
  window.chatActions?.updateMessageTools(record, finished);
  const sourceKey = finished ? JSON.stringify([record.searchedWeb, sources]) : "";
  if (sourceKey !== record.sourceKey || (finished && textChanged && sources.length)) {
    renderSources(record, sources);
    record.sourceKey = sourceKey;
  }
  const errorKey = error ? JSON.stringify(error) : "";
  if (record.errorKey !== errorKey) {
    record.errorKey = errorKey;
    record.failure.replaceChildren();
    if (error) {
      record.failure.append(element("p", "", error.message));
      const details = element("details");
      details.append(element("summary", "", "Show stderr"), element("pre", "error-log", error.stderr || "No stderr output."));
      record.failure.append(details);
    }
  }
}

function outcomeText(item) {
  return {
    agreed: item.agreement || "",
    limit: item.detail || "Participants did not endorse the same answer.",
    revised: "A reply in this discussion was retried.",
    stopped: "The discussion stopped before all participants confirmed agreement.",
    error: item.detail || "The discussion ended before all participants confirmed agreement. See the latest replies for details.",
    interrupted: "The discussion ended before all participants confirmed agreement.",
  }[item.status] || "";
}

function markdownLabel(value) {
  return String(value || "").replace(/\s+/g, " ").trim().replace(/[\\`*_#[\]<>]/g, "\\$&");
}

function exportMessage(entry) {
  const author = markdownLabel(names[entry.speaker] || entry.speaker);
  const mode = workflowLabel(entry);
  const parts = ["## " + author + (mode ? " · " + mode : "")];
  const model = catalog[entry.speaker]?.models.find((item) => item.id === entry.model);
  const metadata = [
    entry.timestamp,
    model?.label || entry.model,
    entry.effort && effortLabel(entry.effort) + " reasoning",
    entry.speaker !== "me" && Number.isFinite(entry.duration_ms) && (entry.duration_ms / 1000).toFixed(1) + "s",
    entry.discussion_id && entry.round && "Round " + entry.round,
    entry.searched_web && "Searched the web",
  ].filter(Boolean);
  if (metadata.length) parts.push(metadata.map(markdownLabel).join(" · "));
  if (entry.text) parts.push(entry.text);
  const links = sourceLinks(entry.sources);
  if (links.length) {
    const heading = entry.mode === "synthesis" ? "Conversation sources" : "Search results";
    parts.push("**" + heading + "**\n\n" + links.map(({ href, label }) => "- [" + markdownLabel(label) + "](<" + href + ">)").join("\n"));
  }
  if (entry.error) {
    parts.push("**Reply error**\n\n" + entry.error.message);
  }
  return parts.join("\n\n");
}

function exportMarkdown(saved) {
  const parts = ["# " + markdownLabel(saved.title)];
  const outcomes = new Map();
  for (const item of saved.discussions || []) {
    const label = item.status === "running" ? "Discussion in progress" : outcomeLabels[item.status];
    if (!label) continue;
    const end = Math.max(0, Math.min(saved.messages.length, item.end_index));
    const block = ["## " + label, roundLabel(item), outcomeText(item)].filter(Boolean).join("\n\n");
    if (!outcomes.has(end)) outcomes.set(end, []);
    outcomes.get(end).push(block);
  }
  for (let index = 0; index <= saved.messages.length; index++) {
    if (outcomes.has(index)) parts.push(...outcomes.get(index));
    if (index < saved.messages.length) parts.push(exportMessage(saved.messages[index]));
  }
  return parts.join("\n\n") + "\n";
}

byId("export-chat").addEventListener("click", async () => {
  if (!chat || exporting) return;
  const id = chat.id;
  exporting = true;
  updateControls();
  try {
    const saved = await api("/api/chats/" + id);
    const data = new Blob([exportMarkdown(saved)], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(data);
    const link = document.createElement("a");
    const title = saved.title.replace(/[<>:"/\\|?*\u0000-\u001f]/g, " ").replace(/\s+/g, " ").trim().slice(0, 96);
    link.download = "diff - " + (title || "Chat") + ".md";
    link.href = url;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    byId("announcement").textContent = "Markdown download started.";
  } catch (error) {
    feedback("Could not export this chat. " + error.message);
  } finally {
    exporting = false;
    updateControls();
  }
});

function renderDiscussionOutcomes() {
  const seen = new Set();
  const anchors = new Map();
  for (const item of chat.discussions || []) {
    if (!item?.id || !Object.hasOwn(outcomeLabels, item.status)) continue;
    seen.add(item.id);
    let record = discussionOutcomes.get(item.id);
    if (!record) {
      const node = element("aside", "discussion-outcome");
      node.setAttribute("aria-label", "Discussion outcome");
      const heading = element("div", "outcome-head");
      const label = element("strong");
      const round = element("span", "round-stamp");
      const position = element("p");
      heading.append(label, round);
      node.append(heading, position);
      record = { node, label, round, position };
      discussionOutcomes.set(item.id, record);
    }
    const text = outcomeText(item);
    const labelText = item.status === "limit" ? `No agreement after ${item.round} rounds` : outcomeLabels[item.status];
    if (record.label.textContent !== labelText) record.label.textContent = labelText;
    if (record.round.textContent !== roundLabel(item)) record.round.textContent = roundLabel(item);
    if (record.position.textContent !== text) record.position.textContent = text;
    record.position.hidden = !text;
    const end = Math.max(0, Math.min(item.end_index, visibleRecords.length));
    const anchor = anchors.get(end) || visibleRecords[end - 1]?.article;
    const outer = anchor?.closest(".diff-round") || anchor;
    const next = outer ? outer.nextElementSibling : entries.firstElementChild;
    if (record.node !== next) entries.insertBefore(record.node, next);
    anchors.set(end, record.node);
  }
  for (const [id, record] of discussionOutcomes) {
    if (!seen.has(id)) {
      record.node.remove();
      discussionOutcomes.delete(id);
    }
  }
}

const summaryMarker = element("p", "summary-marker", "Earlier messages summarized.");
const shortNumber = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
function renderContext() {
  const through = chat.context_summary?.through_index;
  const last = Number.isInteger(through) && through > 0 && through <= chat.messages.length ? visibleRecords[through - 1]?.article : null;
  if (!last) summaryMarker.remove();
  else {
    let anchor = last.closest(".diff-round") || last;
    while (anchor.nextElementSibling?.classList.contains("discussion-outcome")) anchor = anchor.nextElementSibling;
    if (anchor.nextElementSibling !== summaryMarker) anchor.after(summaryMarker);
  }
  const stats = byId("chat-stats");
  const traffic = chat.stats;
  const measured = Number.isFinite(traffic?.turns) && Number.isFinite(traffic?.chars_sent);
  stats.hidden = !measured;
  if (measured) {
    const turns = (traffic.legacy ? "≈" : "") + number.format(traffic.turns) + (traffic.turns === 1 ? " turn" : " turns");
    stats.textContent = turns + " · ≈" + shortNumber.format(traffic.chars_sent) + " chars sent" + (traffic.legacy ? " since update" : "");
    stats.title = turns + " · approximately " + number.format(traffic.chars_sent) + " characters sent." +
      (traffic.legacy ? " Earlier turns are estimated. Character tracking began with the update." : "");
  }
  const warning = byId("context-warning");
  warning.hidden = !chat.context_warning;
  warning.textContent = chat.context_warning || "";
}

function renderTranscript() {
  if (byId("chat-title").textContent !== chat.title) byId("chat-title").textContent = chat.title;
  byId("chat-title").title = chat.title;
  document.title = chat.title + " · diff";
  const messages = chat.messages.slice();
  if (retryIndex != null && slots.length) messages[retryIndex] = slots[0];
  else messages.push(...slots);
  byId("empty").hidden = Boolean(messages.length);
  for (let index = 0; index < messages.length; index++) {
    if (!visibleRecords[index]) visibleRecords[index] = createRecord();
    updateRecord(visibleRecords[index], messages[index]);
  }
  while (visibleRecords.length > messages.length) visibleRecords.pop().article.remove();
  window.chatActions?.renderDiffs();
  renderDiscussionOutcomes();
  renderContext();
  byId("history-notice").hidden = chat.chars <= threshold;
  updateIndex();
  updateControls();
  if (followNewText) reader.scrollTop = reader.scrollHeight;
}
reader.addEventListener("scroll", () => {
  followNewText = reader.scrollHeight - reader.clientHeight - reader.scrollTop < 65;
}, { passive: true });
setInterval(() => {
  if (!runId) return;
  for (const record of visibleRecords) if (record.status === "thinking") renderElapsed(record);
}, 450);

const backgroundStreams = new Map();
function watchBackground(stream, id, chatId) {
  backgroundStreams.set(id, stream);
  function finish() {
    stream.close();
    backgroundStreams.delete(id);
  }
  stream.addEventListener("state", event => {
    if (backgroundStreams.get(id) !== stream) return;
    const state = JSON.parse(event.data);
    if (state.done) {
      finish();
      document.dispatchEvent(new CustomEvent("diff:background-finished", {detail:{runId:id, chatId}}));
    }
  });
  stream.addEventListener("error", () => {
    if (stream.readyState === EventSource.CLOSED) finish();
  });
}

function disconnect(keepWatching = false) {
  if (keepWatching && source && runId && window.diffSettings?.notify_background) watchBackground(source, runId, chat.id);
  else source?.close();
  source = null;
  runId = null;
  activeKind = null;
  retryIndex = null;
  activeDiscussion = null;
  stopping = false;
}

function openChat(id, create = false, initialState = null) {
  latestNavigation = loadChat(id, create, initialState);
  return latestNavigation;
}

async function loadChat(id, create, initialState) {
  const version = ++navigationVersion;
  navigating = true;
  feedback();
  updateControls();
  try {
    await preferenceWrites;
    const state = initialState || await api("/api/state");
    configureParticipants(state.participants);
    const savedId = setting("chat", "");
    const readable = state.chats.filter((item) => item.chars >= 0);
    const target = (id && readable.some((item) => item.id === id) && id) ||
      (readable.some((item) => item.id === savedId) && savedId) || readable[0]?.id;
    const next = create || !target ? await api(create ? "/api/chats?fresh=true" : "/api/chats", {}) : await api("/api/chats/" + target);
    if (navigationVersion !== version) return;
    disconnect(chat?.id !== next.id);
    slots = [];
    if (chat?.id !== next.id) {
      entries.replaceChildren();
      visibleRecords = [];
      discussionOutcomes.clear();
    }
    chat = next;
    names.me = state.settings.display_name || "You";
    savedWebSearch = chat.web_search !== false;
    webSearch = savedWebSearch;
    catalog = state.model_options || {};
    loadPreferences(chat.preferences);
    chatList = state.chats;
    threshold = state.settings.summary_threshold;
    remember("chat", chat.id);
    draft.value = drafts.get(chat.id) || "";
    followNewText = true;
    renderChatList();
    renderTranscript();
    resizeDraft();
    document.dispatchEvent(new CustomEvent("transcript:chat-opened", { detail: {
      chatId: chat.id, empty: chat.messages.length === 0, firstRun: !readable.some((item) => item.chars > 0)
    } }));
    if (state.active_runs[chat.id]) listen(state.active_runs[chat.id], chat.id);
  } catch (error) {
    if (version === navigationVersion) feedback(error.message, !chat);
  } finally {
    if (version === navigationVersion) {
      navigating = false;
      updateControls();
    }
  }
}

function listen(id, expectedChatId = chat?.id) {
  backgroundStreams.get(id)?.close();
  backgroundStreams.delete(id);
  disconnect();
  runId = id;
  const stream = new EventSource(window.diffSession.streamURL("/api/runs/" + id + "/events"));
  source = stream;
  let reconnecting = false;
  let saveError = "";
  stream.addEventListener("state", (event) => {
    if (source !== stream) return;
    const state = JSON.parse(event.data);
    if (expectedChatId && (chat?.id !== expectedChatId || (state.chat?.id && state.chat.id !== expectedChatId))) return;
    if (reconnecting || saveError !== (state.save_error || "")) feedback(state.save_error || "");
    saveError = state.save_error || "";
    reconnecting = false;
    chat = state.chat;
    slots = state.slots;
    activeKind = state.kind;
    activeDiscussion = state.kind === "discuss" ? state.discussion : null;
    retryIndex = state.retry_index;
    const detail = { runId: id, chatId: chat.id, kind: state.kind, done: state.done, slots: state.slots,
                     discussion: state.discussion, stopped: state.stopped, messages: chat.messages,
                     finishedSlots: state.finished_slots };
    document.dispatchEvent(new CustomEvent("transcript:run-state", {detail}));
    if (state.done) {
      disconnect();
      usageDirty = true;
      refreshUsage();
      byId("announcement").textContent = state.kind === "discuss" ? "Discussion complete." :
        state.kind === "summary" ? "Summary round complete." : "Replies complete.";
    }
    renderTranscript();
    if (state.done) {
      document.dispatchEvent(new CustomEvent("transcript:turn-finished", { detail }));
      if (state.new_chat_id && !navigating && (!expectedChatId || chat?.id === expectedChatId)) openChat(state.new_chat_id);
    }
  });
  stream.addEventListener("error", () => {
    if (source !== stream) return;
    if (stream.readyState === EventSource.CLOSED) {
      disconnect();
      if (!navigating && (!expectedChatId || chat?.id === expectedChatId)) {
        openChat(chat.id).then(() => {
          if (!runId) feedback("The connection ended. Showing the saved transcript.");
        });
      }
      return;
    }
    if (!navigating) {
      reconnecting = true;
      feedback("Connection interrupted. Reconnecting to this turn…");
    }
  });
  updateControls();
}

async function startTurn(kind, extra = {}) {
  if (!chat || starting || navigating || runId) return;
  const text = extra.text ?? draft.value;
  if (kind === "send" && !text.trim()) return;
  const requirement = followupRequirement(kind);
  if (requirement) {
    feedback(requirement);
    return;
  }
  feedback();
  starting = true;
  updateControls();
  const chatId = chat.id;
  const startNavVersion = navigationVersion;
  const stale = () => chat?.id !== chatId || navigationVersion !== startNavVersion;
  try {
    const selectedModels = models.filter((model) => enabled.has(model));
    const requested = { ...preferences };
    const requestedSearch = webSearch;
    await preferenceWrites;
    if (stale() || requestedSearch !== webSearch || models.some((model) => requested[model] !== preferences[model])) return;
    const participants = selectedModels;
    const target = chat.messages[extra.message_index];
    const configuredRounds = window.diffSettings?.agreement_rounds || 4;
    const replyCap = Math.min(configuredRounds * participants.length, window.diffSettings?.max_replies || 8);
    let expected = participants;
    if (kind === "discuss") expected = Array.from({length: replyCap}, (_, i) => participants[i % participants.length]);
    if (kind === "synthesis") expected = [extra.combiner || participants[0]];
    if (kind === "retry") expected = [target?.speaker];
    if (kind === "challenge") expected = [extra.challenger, target?.speaker];
    if (kind === "send" || kind === "edit") {
      const mention = /^@([a-z][a-z0-9_-]*)/i.exec(text.trim())?.[1].toLowerCase();
      if (models.includes(mention)) {
        if (!enabled.has(mention)) {
          feedback("Turn on " + names[mention] + " to address it.");
          return;
        }
        expected = [mention];
      }
    }
    if (window.checkUsageBudget && !(await window.checkUsageBudget(expected))) return;
    if (stale()) return;
    // Usage checks can outlast a chip click. Never dispatch a stale roster.
    if (participants.length !== enabled.size || participants.some(id => !enabled.has(id))) {
      feedback("Participants changed. Start the turn again with your current selection.");
      return;
    }
    const turn = { ...extra, kind, models: participants, preferences: requested, web_search: requestedSearch };
    if (kind === "send") turn.attachments = window.diffAttachments?.forSend(chatId) || [];
    if (kind === "send") turn.text = text;
    const result = await api("/api/chats/" + chatId + "/runs", turn);
    if (kind === "send") {
      window.diffAttachments?.didSend(chatId);
      drafts.delete(chatId, text);
      if (chat?.id === chatId && draft.value === text) {
        draft.value = "";
        resizeDraft();
      }
    }
    if (stale()) {
      // A switch can fail or take the user back to this chat before the POST returns.
      // Let the latest navigation choose the visible chat, then reconcile with the saved run.
      while (navigating) await latestNavigation;
      if (chat?.id === chatId) {
        if (!runId) await openChat(chatId);
      } else if (window.diffSettings?.notify_background && !backgroundStreams.has(result.run_id)) {
        watchBackground(new EventSource(window.diffSession.streamURL("/api/runs/" + result.run_id + "/events")), result.run_id, chatId);
      }
      return true;
    }
    slots = [];
    followNewText = true;
    listen(result.run_id, chatId);
    if (!mobile.matches && kind === "send") draft.focus();
    return true;
  } catch (error) {
    if (stale()) return;
    if (error.status === 409) await openChat(chatId);
    feedback(error.message);
  } finally {
    starting = false;
    updateControls();
  }
}

byId("compose-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (!window.chatActions?.submitSlash()) startTurn("send");
});
draft.addEventListener("keydown", (event) => {
  if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
  const modOnly = window.diffSettings?.send_shortcut === "mod-enter";
  if (event.key === "Enter" && !event.shiftKey && (!modOnly || event.metaKey || event.ctrlKey)) {
    event.preventDefault();
    if (!window.chatActions?.submitSlash()) startTurn("send");
  }
});
byId("carry").addEventListener("click", () => startTurn("summary"));
byId("new-chat").addEventListener("click", async () => {
  if (mobile.matches) showPanel(false, true);
  await openChat(null, true);
  if (chat && !mobile.matches) draft.focus();
});
byId("stop").addEventListener("click", async () => {
  if (!runId || stopping) return;
  const id = runId;
  stopping = true;
  updateControls();
  try { await api("/api/runs/" + id + "/stop", {}); }
  catch (error) {
    if (runId === id) {
      stopping = false;
      feedback(error.message);
      updateControls();
    }
  }
});

document.addEventListener("DOMContentLoaded", async () => {
  const url = new URL(location.href);
  const id = url.searchParams.get("chat");
  if (id !== null) {
    url.searchParams.delete("chat");
    history.replaceState(history.state, "", url);
  }
  try {
    const state = await api("/api/state");
    catalog = state.model_options || {};
    configureParticipants(state.participants);
    const rechecked = await window.diffFirstRun?.();
    await openChat(/^[0-9a-f]{32}$/.test(id || "") ? id : null, false, rechecked ? null : state);
    if (!byId("inspector").hidden) refreshUsage();
  } catch (error) { feedback(error.message, true); }
}, { once: true });
