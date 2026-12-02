"use strict";

(() => {
  const panel = preferenceDialog("connections-panel", "Connect models", `
    <p class="preference-description"></p>
    <div id="connection-list"></div><div class="setup-controls">
    <button id="recheck-connections" class="settings-action" type="button">Check again</button>
    <button id="setup-settings" class="quiet-button" type="button">Settings</button>
    <button id="setup-continue" class="preference-save" type="button" disabled>Continue</button></div>`);
  const list = byId("connection-list"), refresh = byId("recheck-connections");
  const proceed = byId("setup-continue"), settingsButton = byId("setup-settings");
  const close = panel.dialog.querySelector(".preference-head button");
  const pending = new Set(), launching = new Set();
  const rendered = new Map();
  let ready = [], finish, required = false, checking, previous = {};

  function describe(firstRun) {
    required = firstRun;
    close.hidden = firstRun;
    settingsButton.hidden = proceed.hidden = !firstRun;
    panel.body.querySelector(".preference-description").textContent = firstRun
      ? "Connect one participant to start. You can add others here later."
      : "Connect or disconnect participants for all your chats in diff. Current replies can finish.";
  }

  function commandLine(provider, command) {
    const line = element("div", "connection-command"), code = element("code", "", command);
    const copy = element("button", "quiet-button", "Copy");
    copy.type = "button";
    copy.setAttribute("aria-label", "Copy " + names[provider] + " setup command");
    copy.onclick = async () => {
      pending.add(provider);
      try { await navigator.clipboard.writeText(command); copy.textContent = "Copied"; }
      catch {
        const range = new Range();
        range.selectNodeContents(code);
        const selection = getSelection();
        selection.removeAllRanges(); selection.addRange(range);
        panel.status.textContent = "Command selected. Use your copy shortcut.";
      }
    };
    line.append(code, copy);
    return line;
  }

  function available(provider, item) {
    return item?.status === "ready" || (item?.status !== "disconnected" && window.diffSettings?.[provider]?.api_fallback);
  }

  function connectionButton(provider, disconnect) {
    const label = disconnect ? "Disconnect" : "Reconnect";
    const button = element("button", "connection-action", label);
    button.type = "button";
    button.setAttribute("aria-label", label + " " + names[provider]);
    button.title = disconnect ? "Disconnect from diff on this computer" : "Use this participant in diff again";
    button.onclick = async () => {
      button.disabled = true;
      button.textContent = disconnect ? "Disconnecting…" : "Reconnecting…";
      try {
        await api("/api/setup/" + provider + "/actions/" + label.toLowerCase(), {});
        pending.delete(provider);
        await checking;
        await check(true);
        if (panel.dialog.open && (document.activeElement === document.body || panel.dialog === document.activeElement)) {
          list.querySelector('[data-participant="' + provider + '"] .connection-action')?.focus({preventScroll:true});
        }
      } catch (error) {
        panel.status.textContent = error.message;
      } finally { button.disabled = false; button.textContent = label; }
    };
    return button;
  }

  function draw(rows) {
    for (const provider of models) {
      const item = rows[provider] || {hint: "Connection status unavailable."};
      const signature = JSON.stringify([item, Boolean(available(provider, item))]);
      if (rendered.get(provider) === signature) continue;
      const old = list.querySelector('[data-participant="' + provider + '"]');
      const row = participantStyle(element("section", "connection-row"), provider);
      const head = element("div", "connection-title");
      head.append(element("h3", "", names[provider]));
      row.append(head, element("p", "", item.hint));
      if (item.edit_path) {
        if (item.path) {
          const detail = element("p", "connection-path");
          const detected = item.version ? "Found " + item.version + " at " : "Checked ";
          detail.append(detected, element("code", "", item.path));
          row.append(detail);
        }
        const choose = element("button", "connection-action", "Set CLI path");
        choose.type = "button";
        choose.onclick = async () => {
          await window.openDiffSettings("Models");
          byId("settings-window").querySelector('[data-participant="' + provider + '"] input[aria-label="CLI path"]')?.focus();
        };
        head.append(choose);
      }
      if (item.status === "ready") {
        head.append(element("span", "connection-ready", "Connected"));
        pending.delete(provider);
      } else if (item.status === "disconnected") {
        head.append(connectionButton(provider, false));
      } else if (item.action) {
        const action = element("button", "connection-action", item.action.label);
        const notice = element("p", "connection-notice");
        notice.setAttribute("role", "status");
        row.append(notice);
        action.type = "button";
        action.disabled = launching.has(provider);
        head.append(action);
        action.onclick = async () => {
          if (launching.has(provider)) return;
          launching.add(provider); pending.add(provider); action.disabled = true;
          try {
            await api("/api/setup/" + provider + "/actions/" + item.action.id, {});
            notice.textContent = "Finish setup in the terminal, then return to diff.";
          } catch (error) {
            pending.delete(provider);
            notice.textContent = error.message;
            const details = row.querySelector("details");
            if (details) details.open = true;
          } finally {
            launching.delete(provider);
            const current = list.querySelector('[data-participant="' + provider + '"] .connection-action');
            if (current) current.disabled = false;
          }
        };
      }
      if (available(provider, item)) head.append(connectionButton(provider, true));
      if (item.install_url && !item.action) {
        const url = new URL(item.install_url);
        if (url.protocol === "https:") {
          const link = element("a", "connection-action", "Installation guide");
          link.href = url.href; link.target = "_blank"; link.rel = "noopener noreferrer";
          link.onclick = () => pending.add(provider);
          head.append(link);
        }
      }
      const commands = item.commands?.length ? item.commands :
        [item.command, item.suggestion].filter(Boolean).map(command => ({command}));
      if (commands.length) {
        const instructions = item.action ? element("details", "connection-manual") : row;
        if (item.action) {
          instructions.append(element("summary", "", "Show setup command"));
          row.append(instructions);
        }
        for (const {label, command} of commands) {
          if (label) instructions.append(element("p", "", label));
          instructions.append(commandLine(provider, command));
        }
      }
      if (old) old.replaceWith(row);
      else list.append(row);
      rendered.set(provider, signature);
    }
    ready = models.filter(p => available(p, rows[p]));
    proceed.disabled = !ready.length;
    proceed.textContent = ready.length === 1 ? "Continue with " + names[ready[0]] : "Continue";
  }

  async function load(force) {
    refresh.disabled = true; panel.status.textContent = "Checking connections…";
    try {
      const rows = await api("/api/setup" + (force ? "?refresh=1" : ""));
      const newlyReady = models.filter(p => rows[p]?.status === "ready" && previous[p]?.status !== "ready");
      const completed = newlyReady.filter(p => pending.has(p));
      const availabilityChanged = models.some(p => (previous[p]?.status === "ready") !== (rows[p]?.status === "ready") ||
        Boolean(catalog[p]?.disconnected) !== (rows[p]?.status === "disconnected"));
      draw(rows);
      if (chat && availabilityChanged) {
        const state = await api("/api/state");
        await preferenceWrites;
        catalog = state.model_options;
        loadPreferences({...chat.preferences, ...preferences});
        for (const p of models) renderUsage(p);
        refreshUsage();
      }
      previous = rows;
      document.dispatchEvent(new CustomEvent("diff:connections", {detail: rows}));
      panel.status.textContent = completed.length ? completed.map(p => names[p]).join(", ") + " connected. Select the chip beside your message to include it." : "";
      return rows;
    } catch (e) { panel.status.textContent = e.message; return null; }
    finally { refresh.disabled = false; }
  }

  function check(force) {
    if (!checking) checking = load(force).finally(() => { checking = null; });
    return checking;
  }
  window.openDiffConnections = async (provider) => {
    if (!chat && !panel.dialog.open) return;
    if (!panel.dialog.open) {
      describe(false);
      panel.show();
    } else if (byId("settings-window")?.open && required) {
      byId("settings-window").close();
    }
    await check(true);
    if (models.includes(provider) && panel.dialog.open) {
      list.querySelector('[data-participant="' + provider + '"] :is(.connection-action, button)')?.focus();
    }
  };
  byId("connect-models").onclick = () => window.openDiffConnections();
  window.diffNeedsConnection = provider => catalog[provider]?.disconnected ||
    (previous[provider] && !available(provider, previous[provider]));
  proceed.onclick = () => {
    if (!required) return;
    for (const p of models) {
      if (ready.includes(p)) enabled.add(p); else enabled.delete(p);
      remember("enable." + p, ready.includes(p) ? "yes" : "no");
      fields.get(p).section.open = ready.includes(p);
    }
    required = false;
    panel.dialog.close(); finish?.(); finish = null;
  };
  panel.dialog.addEventListener("cancel", e => { if (required) e.preventDefault(); });
  refresh.onclick = () => check(true);
  const onReturn = async () => {
    if (document.hidden) return;
    if (panel.dialog.open || pending.size) { check(true); return; }
    if (!chat || checking) return;
    try {
      const off = await api("/api/setup/disconnected");
      if (models.some(p => off.includes(p) !== Boolean(catalog[p]?.disconnected) ||
        (previous[p] && off.includes(p) !== (previous[p].status === "disconnected")))) await check(true);
    } catch { /* The next foreground check retries. */ }
  };
  window.addEventListener("focus", onReturn);
  window.addEventListener("diff:active", onReturn);
  document.addEventListener("visibilitychange", onReturn);
  settingsButton.onclick = () => window.openDiffSettings?.("Models");
  window.diffFirstRun = async () => {
    if (setting("setup-complete", "") === "yes") {
      api("/api/setup").then(rows => { if (!Object.keys(previous).length) previous = rows; }).catch(() => {});
      return;
    }
    const desk = byId("desk"); desk.inert = true;
    try {
      describe(true);
      const rows = await check(false);
      const needsSetup = !rows || !models.every(p => rows[p]?.status === "ready");
      if (needsSetup) {
        panel.dialog.showModal();
        await new Promise(resolve => { finish = resolve; });
      }
      required = false;
      await window.diffOfferMemoryImport();
      remember("setup-complete", "yes");
      return needsSetup;
    } finally { desk.inert = false; }
  };
})();
