"use strict";

(() => {
  const panel = preferenceDialog("about-you-import", "About you", `
    <p id="profile-step" class="settings-kicker"></p>
    <section data-stage="1">
      <label for="profile-prompt">Paste this into ChatGPT, Claude, or whichever AI knows you best.</label>
      <textarea id="profile-prompt" rows="7" readonly></textarea>
      <button id="profile-copy" type="button" class="settings-action">Copy</button>
    </section>
    <section data-stage="2" hidden>
      <label for="profile-reply">Paste its reply here.</label>
      <textarea id="profile-reply" rows="8" autocomplete="off" spellcheck="false" placeholder="Paste a list of facts, grouped under headings."></textarea>
    </section>
    <section data-stage="3" hidden>
      <p class="preference-description">These are sent to every participant on every message. Untick anything you'd rather keep private.</p>
      <div id="profile-checklist"></div>
    </section>
    <section data-stage="4" hidden><p>Saved to shared memory for all chats.</p></section>
    <div id="profile-size" hidden>
      <label for="profile-meter">Shared memory</label><span id="profile-count"></span>
      <meter id="profile-meter" min="0" max="4000"></meter>
    </div>
    <div class="preference-footer">
      <button id="profile-back" type="button" class="quiet-button">Back</button>
      <button id="profile-next" type="button" class="preference-save">Next</button>
    </div>`);
  const prompt = byId("profile-prompt"), reply = byId("profile-reply");
  const list = byId("profile-checklist"), next = byId("profile-next"), back = byId("profile-back");
  const size = byId("profile-size"), meter = byId("profile-meter"), copy = byId("profile-copy");
  const endpoint = "/api/settings/memory/import";
  const count = value => Array.from(value).length;
  let stage, meta, saved, previousReply, busy, session = 0;

  function selected() {
    return [...list.children].map(section => ({
      heading: section.dataset.heading,
      facts: [...section.querySelectorAll(".profile-fact")].filter(row => row.firstChild.checked)
        .map(row => row.lastChild.value.trim())
    })).filter(group => group.facts.length);
  }

  function setMeter(total) {
    meter.max = meta.limit; meter.value = Math.min(total, meta.limit);
    byId("profile-count").textContent = total.toLocaleString() + " / " + meta.limit.toLocaleString() + " characters";
  }

  function reviewSize() {
    const groups = selected();
    const markdown = groups.map(({heading, facts}) => [
      ...(heading ? ["### " + heading] : []), ...facts.map(fact => "- " + fact)
    ].join("\n")).join("\n\n");
    const total = meta.fixed_chars + 1 + count(markdown);
    setMeter(total);
    let warning = "";
    if (!groups.length) warning = "Select at least one fact to save.";
    else if (groups.some(group => group.facts.includes(""))) warning = "Edit or untick each empty fact.";
    else if (total > meta.limit) warning = "Trim " + (total - meta.limit).toLocaleString() + " characters before saving.";
    panel.status.textContent = warning;
    next.disabled = busy || Boolean(warning);
  }

  function checklist(groups) {
    list.replaceChildren();
    for (const {heading, facts} of groups) {
      const section = element("fieldset");
      section.dataset.heading = heading;
      section.append(element("legend", "", heading || "Facts"));
      for (const fact of facts) {
        const row = element("div", "profile-fact"), check = element("input"), edit = element("textarea");
        check.type = "checkbox"; check.checked = true;
        edit.rows = 1; edit.value = fact; edit.spellcheck = false; edit.autocomplete = "off";
        edit.setAttribute("aria-label", "Edit fact");
        check.setAttribute("aria-label", "Include " + fact);
        check.onchange = () => { edit.disabled = !check.checked; reviewSize(); };
        edit.oninput = () => {
          edit.value = edit.value.replace(/[\r\n]+/g, " ");
          check.setAttribute("aria-label", "Include " + edit.value); reviewSize();
        };
        row.append(check, edit); section.append(row);
      }
      list.append(section);
    }
  }

  function show(number) {
    stage = number;
    for (const section of panel.body.querySelectorAll("[data-stage]")) section.hidden = Number(section.dataset.stage) !== stage;
    const labels = ["", "1 of 3 · Get your profile", "2 of 3 · Paste reply", "3 of 3 · Review facts", "Import complete"];
    byId("profile-step").textContent = labels[stage];
    size.hidden = stage < 3;
    back.hidden = stage === 1 || stage === 4;
    next.textContent = ["", "Next", "Review facts", "Save", "Done"][stage];
    next.disabled = !meta || (stage === 2 && !reply.value.trim());
    panel.status.textContent = "";
    if (stage === 3) reviewSize();
    if (stage === 4) setMeter(count(saved.value));
    if (number === 2) reply.focus();
    else if (number === 3) list.querySelector("input")?.focus();
    else if (number === 4) next.focus();
  }

  window.openDiffAboutYou = () => {
    if (panel.dialog.open) return Promise.resolve(null);
    const id = ++session;
    meta = saved = previousReply = null; busy = false;
    prompt.value = reply.value = ""; list.replaceChildren(); copy.disabled = true;
    panel.show(); show(1); panel.status.textContent = "Loading export prompt…";
    api(endpoint).then(details => {
      if (id !== session || !panel.dialog.open) return;
      meta = details; prompt.value = meta.prompt; copy.disabled = false; show(1);
    }).catch(error => { if (id === session) panel.status.textContent = error.message; });
    return new Promise(resolve => panel.dialog.addEventListener("close", () => {
      ++session; prompt.value = reply.value = ""; previousReply = null; list.replaceChildren();
      resolve(saved); saved = meta = null;
    }, {once:true}));
  };
  copy.onclick = async () => {
    try { await navigator.clipboard.writeText(prompt.value); panel.status.textContent = "Prompt copied."; }
    catch { prompt.focus(); prompt.select(); panel.status.textContent = "Prompt selected. Use your copy shortcut."; }
  };
  reply.oninput = () => { next.disabled = !reply.value.trim(); panel.status.textContent = ""; };
  back.onclick = () => show(stage - 1);
  next.onclick = async () => {
    if (stage === 1) return show(2);
    if (stage === 2) {
      if (reply.value !== previousReply) {
        const groups = parseAboutYou(reply.value);
        if (!groups.length) { panel.status.textContent = "No bullets found. Start each fact with a dash and a space."; return; }
        checklist(groups); previousReply = reply.value;
      }
      return show(3);
    }
    if (stage === 4) return panel.dialog.close();
    if (busy || next.disabled) return;
    if (meta.replace && !await window.diffConfirm("Replace the previous import?", "Your selected facts will replace the last imported profile. Other shared notes are kept.", "Replace import")) return;
    busy = true; next.disabled = back.disabled = true;
    const close = panel.dialog.querySelector(".preference-head button");
    close.disabled = true; list.inert = true;
    try {
      saved = await api(endpoint, {revision:meta.revision, replace:meta.replace, groups:selected()});
      show(4);
    } catch (error) {
      if (error.status === 409) {
        try { meta = await api(endpoint); } catch { /* Keep the original error visible. */ }
      }
      panel.status.textContent = error.message;
    } finally {
      busy = false; back.disabled = close.disabled = list.inert = false;
      if (stage === 3) {
        const message = panel.status.textContent;
        reviewSize();
        panel.status.textContent = [message, panel.status.textContent].filter(Boolean).join(" ");
      }
    }
  };
  panel.dialog.addEventListener("cancel", event => { if (busy) event.preventDefault(); });

  const offer = preferenceDialog("profile-setup", "Bring your preferences", `
    <p class="preference-description">Import a profile from another AI to share across your chats. You can also do this later in Settings → Memory.</p>
    <div class="preference-footer"><button type="button" class="quiet-button">Skip for now</button>
    <button type="button" class="preference-save">Import from another AI</button></div>`);
  offer.body.querySelector(".quiet-button").onclick = () => offer.dialog.close();
  offer.body.querySelector(".preference-save").onclick = async () => {
    if (await window.openDiffAboutYou()) offer.dialog.close();
  };
  window.diffOfferMemoryImport = () => {
    offer.show();
    return new Promise(resolve => offer.dialog.addEventListener("close", resolve, {once:true}));
  };
})();
