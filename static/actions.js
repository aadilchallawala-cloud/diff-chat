"use strict";

(() => {
  const row = byId("round-actions");
  const commands = [
    { name: "continue", title: "Continue", hint: "Each model replies once", kind: "respond", icon: "rotate-cw" },
    { name: "agree", title: "Find agreement", hint: "Work toward a shared answer", kind: "discuss", icon: "arrow-right-left" },
    {
      name: "combine",
      title: "Combine",
      hint: "Turn replies into one answer",
      icon: "git-merge",
      kind: "synthesis"
    },
    {
      name: "challenge",
      title: "Challenge",
      hint: "Choose a participant to question a reply",
      kind: "challenge"
    }
  ];
  let phase = "",
    lastState = "",
    lastChat = "";
  let diffRecords = new Map();
  let slashIndex = 0,
    slashMatches = [],
    slashDismissed = "";
  const slashMenu = element("div", "command-options");
  slashMenu.id = "slash-options";
  slashMenu.role = "listbox";
  slashMenu.setAttribute("aria-label", "Conversation commands");
  slashMenu.hidden = true;
  byId("compose-form").prepend(slashMenu);
  draft.setAttribute("aria-controls", slashMenu.id);
  draft.setAttribute("aria-autocomplete", "list");

  function button(label, fn, className = "") {
    const node = element("button", className, label);
    node.type = "button";
    node.addEventListener("click", fn);
    return node;
  }

  function icon(action) {
    if (window.diffIcon) return window.diffIcon(action.toLowerCase());
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    const use = document.createElementNS(svg.namespaceURI, "use");
    use.setAttribute("href", "#i-" + action.toLowerCase());
    svg.classList.add("icon");
    svg.setAttribute("aria-hidden", "true");
    svg.append(use);
    return svg;
  }

  function selected(entry) {
    return { message_index: chat.messages.indexOf(entry), message_id: entry.message_id };
  }

  function closePhase() {
    phase = "";
    refresh();
  }

  function cancelAgreement() {
    closePhase();
    row.querySelector(".round-agree")?.focus();
  }

  let openPicker = null;
  function pickParticipant(trigger, caption, candidates, preferred, choose) {
    if (openPicker?.trigger === trigger) { openPicker.pop.hidePopover(); return; }
    openPicker?.pop.hidePopover();
    if (!trigger || !candidates.length) return;
    const pop = element("div", "combine-popover participant-menu");
    pop.popover = "auto";
    pop.role = "menu";
    pop.setAttribute("aria-label", caption);
    pop.append(element("p", "menu-caption", caption));
    const close = () => pop.hidePopover();
    const items = candidates.map(id => {
      const item = participantStyle(button(names[id], () => {close(); choose(id);}), id);
      item.setAttribute("role", "menuitemradio");
      item.setAttribute("aria-checked", String(id === preferred));
      item.setAttribute("aria-label", names[id]);
      if (id === preferred) item.append(icon("check"));
      item.tabIndex = -1;
      pop.append(item);
      return item;
    });
    const position = () => {
      if (!trigger.isConnected) {close(); return;}
      const r = trigger.getBoundingClientRect();
      pop.style.left = Math.max(8, Math.min(r.left, innerWidth - pop.offsetWidth - 8)) + "px";
      pop.style.top = (r.bottom + 4 + pop.offsetHeight > innerHeight && r.top >= pop.offsetHeight + 8
          ? r.top - 4 - pop.offsetHeight : Math.min(r.bottom + 4, innerHeight - pop.offsetHeight - 8)) + "px";
    };
    pop.addEventListener("keydown", event => {
      const i = items.indexOf(document.activeElement);
      const movement = {ArrowDown:(i+1)%items.length, ArrowUp:(i-1+items.length)%items.length, Home:0, End:items.length-1};
      if (event.key === "Escape" || event.key === "Tab") {
        close(); trigger.focus({preventScroll:true});
        if (event.key === "Escape") event.preventDefault();
      } else if (Object.hasOwn(movement, event.key)) {
        event.preventDefault(); items[movement[event.key]].focus();
      } else if (event.key.length === 1 && !event.metaKey && !event.ctrlKey) {
        const match = items.find(item => item.textContent.toLowerCase().startsWith(event.key.toLowerCase()));
        if (match) {event.preventDefault(); match.focus();}
      }
    });
    pop.addEventListener("toggle", () => {
      if (pop.matches(":popover-open")) return;
      window.removeEventListener("resize", position);
      reader.removeEventListener("scroll", position);
      trigger.setAttribute("aria-expanded", "false");
      pop.remove();
      if (openPicker?.pop === pop) openPicker = null;
    });
    document.body.append(pop);
    trigger.setAttribute("aria-expanded", "true");
    openPicker = {pop,trigger};
    pop.showPopover();
    position();
    window.addEventListener("resize", position);
    reader.addEventListener("scroll", position, {passive:true});
    (items[candidates.indexOf(preferred)] || items[0]).focus({preventScroll:true});
  }

  function runCommand(name, entry) {
    if (!chat || runId || starting || navigating) return;
    if (!chat.messages.length) {
      feedback("Send a message to start this chat.");
      return;
    }
    const command = commands.find((c) => c.name === name);
    if (!command) return;
    if (name === "challenge") {
      entry ||= chat.messages.findLast(
        (item) => models.includes(item.speaker) && item.text.trim() && !item.error
      );
      if (!entry) {
        feedback("Choose a completed reply to challenge.");
        return;
      }
    }
    const reason = followupRequirement(command.kind);
    if (reason) {
      feedback(reason);
      return;
    }
    feedback();
    if (name === "continue") {
      closePhase();
      startTurn("respond");
      return;
    }
    if (name === "challenge") {
      if (!enabled.has(entry.speaker)) { feedback("Turn on " + names[entry.speaker] + " to receive the challenge."); return; }
      const candidates = models.filter(id => enabled.has(id) && id !== entry.speaker);
      const after = models.indexOf(entry.speaker) + 1;
      const next = [...models.slice(after), ...models.slice(0, after)].find(id => candidates.includes(id));
      const record = visibleRecords.find(record => record.entry === entry);
      const origin = record?.tools.querySelector('[data-action="Challenge"]');
      if (!origin) return;
      origin.scrollIntoView({block:"nearest"});
      pickParticipant(origin, "Who challenges?", candidates, next, challenger => startTurn("challenge", {...selected(entry), challenger}));
      return;
    }
    if (name === "combine") {
      const candidates = models.filter(id => enabled.has(id));
      const preferred = window.diffSettings?.default_combiner;
      const origin = row.querySelector(".round-combine");
      origin?.scrollIntoView({block:"nearest"});
      pickParticipant(origin, "Who combines?", candidates, candidates.includes(preferred) ? preferred : candidates[0],
        combiner => startTurn("synthesis", {combiner}));
      return;
    }
    phase = name;
    refresh();
    row.scrollIntoView({ block: "nearest" });
    row.querySelector("button")?.focus({preventScroll:true});
  }

  function refresh() {
    for (const r of visibleRecords)
      if (r.tools)
        for (const b of r.tools.children) {
          b.disabled = b.dataset.action !== "Copy" && Boolean(runId || starting || navigating);
        }
    if (lastChat !== chat?.id) {
      phase = "";
      lastChat = chat?.id;
      closeSlash();
    }
    const maxReplies = Math.min(
      (window.diffSettings?.agreement_rounds || 4) * enabled.size,
      window.diffSettings?.max_replies || 8
    );
    const maxRounds = Math.ceil(maxReplies / Math.max(1, enabled.size));
    const chosen = window.diffSettings?.default_combiner || models[0];
    const last = chat?.messages.at(-1);
    let hasReply = false;
    if (last && last.speaker !== "me") {
      for (let i = chat.messages.length - 1; i >= 0; i--) {
        const item = chat.messages[i];
        if (item.speaker === "me" || item.turn_id !== last.turn_id || item.round !== last.round) break;
        if (models.includes(item.speaker) && item.text.trim() && !item.error) {hasReply = true; break;}
      }
    }
    const live = Boolean(runId && activeDiscussion?.status === "running");
    if (starting || runId || navigating) { phase = ""; openPicker?.pop.hidePopover(); }
    const hide = !chat || navigating || (!live && (!hasReply || starting || Boolean(runId)));
    if (hide) phase = "";
    const state = [
      lastChat,
      hide,
      live,
      stopping,
      activeDiscussion?.round,
      enabled.size,
      ...enabled,
      phase,
      maxReplies,
      chosen
    ].join("|");
    if (state === lastState) return;
    lastState = state;
    row.hidden = hide;
    row.replaceChildren();
    if (hide) return;
    if (live) {
      const controls = element("div", "round-confirm");
      const progress = element("span", "round-estimate", roundLabel(activeDiscussion));
      progress.setAttribute("role", "status");
      const stop = button(stopping ? "Stopping…" : "Stop", () => byId("stop").click(), "round-button");
      stop.disabled = stopping;
      controls.append(progress, stop);
      row.append(controls);
      return;
    }
    if (phase === "agree") {
      const controls = element("div", "round-confirm");
      controls.append(
        element("span", "round-estimate", `Up to ${maxRounds} rounds · up to ${maxReplies} replies`),
        button("Start discussion", () => {
          closePhase();
          startTurn("discuss");
        }, "round-button round-primary"),
        button("Cancel", cancelAgreement, "round-button")
      );
      controls.addEventListener("keydown", (event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          cancelAgreement();
        }
      });
      row.append(controls);
      return;
    }
    const choices = element("div", "round-choices");
    row.append(choices);
    commands.slice(0, 3).forEach((item, index) => {
      const wrap = element("div", "round-anchor");
      const control = button("", () => runCommand(item.name), "round-choice round-" + item.name);
      control.setAttribute("aria-label", item.title);
      const modifier = macKeyboard ? "⌘" : "Ctrl+";
      const shortcut = modifier + (index + 1);
      control.setAttribute("aria-keyshortcuts", (macKeyboard ? "Meta+" : "Control+") + (index + 1));
      const reason = followupRequirement(item.kind);
      const tip = element("span", "action-tooltip", [reason || item.hint, shortcut].join(" · "));
      tip.role = "tooltip";
      tip.id = "action-tip-" + item.name;
      control.setAttribute("aria-describedby", tip.id);
      control.disabled = Boolean(reason);
      control.append(icon(item.icon), item.title);
      if (item.name === "combine") {
        control.setAttribute("aria-haspopup", "menu");
        control.setAttribute("aria-expanded", "false");
        control.append(icon("chevron"));
      }
      wrap.append(control, tip);
      choices.append(wrap);
    });
  }

  document.addEventListener("pointerdown", event => {
    if (!slashMenu.contains(event.target) && event.target !== draft) closeSlash();
  });
  draft.addEventListener("keydown", event => {
    const modifier = macKeyboard ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
    if (!modifier || event.altKey || event.shiftKey || event.repeat || event.isComposing ||
        draft.value || row.hidden || phase || !/^[123]$/.test(event.key)) return;
    const item = commands[Number(event.key) - 1];
    event.preventDefault();
    runCommand(item.name);
  });
  document.addEventListener("diff:settings", () => {
    lastState = "";
    refresh();
  });

  function closeSlash() {
    slashMenu.hidden = true;
    draft.removeAttribute("aria-activedescendant");
  }

  function useSlash(command) {
    if (!command) return false;
    draft.value = "";
    drafts.set(chat.id, "");
    closeSlash();
    resizeDraft();
    updateControls();
    runCommand(command.name);
    return true;
  }

  function submitSlash() {
    const value = draft.value.trim().toLowerCase();
    return value.startsWith("/") && useSlash(commands.find((c) => "/" + c.name === value));
  }

  function displaySlash() {
    const value = draft.value;
    if (!/^\/[a-z]*$/i.test(value) || runId || !chat || value === slashDismissed) {
      closeSlash();
      return;
    }
    slashMatches = commands.filter((c) => ("/" + c.name).startsWith(value.toLowerCase()));
    if (!slashMatches.length) {
      closeSlash();
      return;
    }
    slashMenu.replaceChildren();
    slashMenu.hidden = false;
    slashIndex = Math.max(0, Math.min(slashIndex, slashMatches.length - 1));
    slashMatches.forEach((cmd, idx) => {
      const item = button("", () => useSlash(cmd));
      item.id = "slash-" + cmd.name;
      item.role = "option";
      item.tabIndex = -1;
      item.setAttribute("aria-selected", String(idx === slashIndex));
      item.append(element("span", "", "/" + cmd.name), element("span", "command-hint", cmd.hint));
      slashMenu.append(item);
      if (idx === slashIndex) draft.setAttribute("aria-activedescendant", item.id);
    });
  }
  draft.addEventListener("input", () => {
    slashIndex = 0;
    slashDismissed = "";
    displaySlash();
  });
  draft.addEventListener(
    "keydown",
    (e) => {
      if (slashMenu.hidden || e.isComposing) return;
      if (e.key === "Escape") {
        e.preventDefault();
        slashDismissed = draft.value;
        closeSlash();
        return;
      }
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        slashIndex =
          (slashIndex + (e.key === "ArrowDown" ? 1 : -1) + slashMatches.length) % slashMatches.length;
        displaySlash();
      } else if ((e.key === "Enter" || e.key === "Tab") && !e.shiftKey) {
        e.preventDefault();
        useSlash(slashMatches[slashIndex]);
      }
    },
    true
  );

  function edit(record) {
    if (record.editor) return;
    const original = record.entry;
    const form = element("form", "message-edit");
    const input = element("textarea");
    input.setAttribute("aria-label", "Edit message");
    input.value = original.text;
    const save = element("button", "", "Save and rerun");
    save.type = "submit";
    const cancel = button("Cancel", close);
    function close() {
      record.editor = null;
      form.remove();
      record.prose.hidden = false;
      record.tools.querySelector('[data-action="Edit"]')?.focus();
    }
    const explanation = element(
      "p",
      "edit-caption",
      "Saving replaces this message and the conversation after it."
    );
    form.append(input, explanation, save, cancel);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!input.value.trim()) return;
      save.disabled = true;
      const accepted = await startTurn("edit", { ...selected(original), text: input.value });
      if (accepted) close();
      else save.disabled = false;
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        close();
      }
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        form.requestSubmit();
      }
    });
    form.dataset.id = original.message_id || "";
    record.editor = form;
    record.prose.hidden = true;
    record.prose.after(form);
    input.focus();
    input.select();
  }

  function mountMessageTools(record) {
    const tools = element("div", "message-tools");
    tools.role = "group";
    for (const action of ["Copy", "Challenge", "Retry", "Edit", "Branch"]) {
      const control =
        action === "Copy"
          ? record.copy
          : button("", async () => {
              const item = record.entry;
              if (runId || starting || navigating || !chat.messages.includes(item)) return;
              if (action === "Challenge") runCommand("challenge", item);
              else if (action === "Retry") {
                if (!enabled.has(item.speaker)) {
                  feedback("Turn on " + names[item.speaker] + " to retry this reply.");
                  return;
                }
                startTurn("retry", selected(item));
              } else if (action === "Edit") edit(record);
              else {
                try {
                  const result = await api("/api/chats/" + chat.id + "/branch", selected(item));
                  await openChat(result.id);
                } catch (e) {
                  feedback(e.message);
                }
              }
            });
      control.dataset.action = action;
      if (action === "Challenge") control.setAttribute("aria-haspopup", "menu");
      control.title = action;
      control.setAttribute("aria-label", action);
      control.replaceChildren(icon(action));
      tools.append(control);
    }
    record.article.querySelector(".byline").append(tools);
    record.tools = tools;
  }

  function updateMessageTools(record, finished) {
    const own = record.speaker === "me";
    record.article.classList.toggle("combined", record.entry.mode === "synthesis");
    if (record.editor && (!own || record.editor.dataset.id !== (record.entry.message_id || ""))) {
      record.editor.remove();
      record.editor = null;
      record.prose.hidden = false;
    }
    for (const control of record.tools.children) {
      const action = control.dataset.action;
      control.hidden =
        ["Edit", "Branch"].includes(action) !== own ||
        !finished ||
        (!own &&
          ((action === "Copy" && !record.entry.text.trim()) ||
            (action === "Retry" && (record.entry === chat.messages[0] || record.entry.request_kind === "summary")) ||
            (action === "Challenge" && record.entry.error)));
      control.disabled = action !== "Copy" && Boolean(runId || starting || navigating);
    }
  }

  function comparisonGroups() {
    const rounds = [];
    let group = [], seen = new Set(), previous;
    function finish() {
      if (group.length >= 2) rounds.push(group);
      group = []; seen = new Set();
    }
    chat.messages.forEach((item, index) => {
      const key = [item.turn_id || item.discussion_id || "", item.round || 0].join("/");
      if (key !== previous || item.speaker === "me" || seen.has(item.speaker) || item.mode === "synthesis") finish();
      previous = key;
      if (!models.includes(item.speaker) || item.error || !item.text.trim()) return;
      seen.add(item.speaker);
      group.push(index);
    });
    finish();
    return rounds;
  }

  function comparisonBody(view, result) {
    view.summary.replaceChildren();
    for (const [key, title, empty] of [
      ["both", "Both say", "No shared position identified."],
      ["differ", "Where they differ", "No substantive difference identified."]
    ]) {
      const block = element("section", "diff-points");
      block.append(element("h3", "", title));
      if (result[key].length) {
        const list = element("ul");
        result[key].forEach((t) => list.append(element("li", "", t)));
        block.append(list);
      } else block.append(element("p", "", empty));
      view.summary.append(block);
    }
  }

  async function loadComparison(view) {
    if (view.result || view.loading) return;
    view.loading = true;
    view.summary.textContent = "Comparing replies…";
    try {
      view.result = await api("/api/chats/" + view.chatId + "/comparison", {...view.ref, models:models.filter(id => enabled.has(id))});
      comparisonBody(view, view.result);
    } catch (e) {
      view.summary.replaceChildren(
        element("span", "", e.message),
        button("Try again", () => loadComparison(view))
      );
    } finally {
      view.loading = false;
    }
  }

  function unfold(view) {
    view.panel.hidden = !view.open;
    view.toggle.setAttribute("aria-pressed", String(view.open));
    if (!view.open) {
      if (view.columns.firstElementChild) view.shell.after(...view.articles);
      return;
    }
    const selected = view.selection.map(index => view.articles[index]);
    view.unselected.replaceChildren(...view.articles.filter(node => !selected.includes(node)));
    view.columns.replaceChildren(...selected);
    loadComparison(view);
  }

  function installPairPicker(view) {
    const bar = element("div", "diff-picker");
    bar.append(element("span", "", "Compare"));
    const picks = ["First participant", "Second participant"].map((name, side) => {
      const select = element("select");
      select.setAttribute("aria-label", name);
      view.speakers.forEach((id, index) => select.add(new Option(names[id], index)));
      select.value = String(view.selection[side]);
      select.addEventListener("change", () => {
        const next = Number(select.value), prior = view.selection[side], other = 1 - side;
        if (view.selection[other] === next) {
          view.selection[other] = prior;
          picks[other].value = String(prior);
          picks[other].dispatchEvent(new Event("diff-select-sync"));
        }
        view.selection[side] = next;
        unfold(view);
      });
      if (side) bar.append(element("span", "", "and"));
      bar.append(select);
      return select;
    });
    view.panel.insertBefore(bar, view.columns);
  }

  function renderDiffs() {
    const pending = comparisonGroups().map(indices => {
      const key = JSON.stringify([chat.id, ...indices.map(index => [index, chat.messages[index].message_id || chat.messages[index].text])]);
      return {indices, key};
    });
    const valid = new Set(pending.map((p) => p.key));
    for (const [key, view] of diffRecords)
      if (!valid.has(key)) {
        for (const article of view.articles)
          if (view.shell.contains(article) && visibleRecords.some((r) => r.article === article))
            view.shell.before(article);
        view.shell.remove();
        diffRecords.delete(key);
      }
    for (const [round, { indices, key }] of pending.entries()) {
      if (diffRecords.has(key)) continue;
      const i = indices[0], one = chat.messages[i];
      const articles = indices.map(index => visibleRecords[index].article);
      const shell = element("section", "diff-round"),
        head = element("div", "round-metadata");
      const toggle = button(
        "Compare replies",
        () => {
          view.open = !view.open;
          unfold(view);
        },
        "diff-toggle"
      );
      toggle.prepend(icon("columns-2"));
      toggle.setAttribute("aria-pressed", "false");
      toggle.title = "Compare these replies";
      const label = one.discussion_id
        ? "Discussion · Round " + one.round
        : one.mode === "challenge"
          ? "Challenge"
          : "Round " + (round + 1);
      const marker = element("span", "", label);
      head.append(marker, toggle);
      const panel = element("div", "diff-panel"),
        summary = element("div", "diff-summary"),
        columns = element("div", "diff-columns");
      summary.setAttribute("aria-live", "polite");
      panel.hidden = true;
      const unselected = element("div");
      unselected.hidden = true;
      if (indices.length > 2) panel.append(element("p", "comparison-scope", "Summary of all " + indices.length + " replies"));
      panel.append(summary, columns, unselected);
      shell.append(head, panel);
      const view = {
        shell,
        panel,
        summary,
        columns,
        toggle,
        articles, unselected, selection:[0,1], speakers:indices.map(index => chat.messages[index].speaker),
        open: false,
        loading: false,
        result: null,
        chatId: chat.id,
        ref: { message_index: i, message_id: one.message_id }
      };
      if (indices.length > 2) installPairPicker(view);
      articles[0].before(shell);
      diffRecords.set(key, view);
    }
  }

  window.chatActions = {
    commands,
    runCommand,
    refresh,
    mountMessageTools,
    updateMessageTools,
    renderDiffs,
    submitSlash,
    icon
  };
})();
