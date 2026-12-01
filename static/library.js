"use strict";

(() => {
  const trigger = byId("search-chats");
  const dialog = document.createElement("dialog");
  dialog.className = "history-search";
  dialog.setAttribute("aria-labelledby", "history-search-heading");
  dialog.innerHTML = `
    <div class="search-top">
      <h2 id="history-search-heading">Search chats and commands</h2>
      <button type="button" class="quiet-button" data-close>Close</button>
    </div>
    <input type="search" maxlength="160" aria-label="Search chats and commands"
           placeholder="Search chats and commands" autocomplete="off" spellcheck="false">
    <ul class="search-commands search-results" aria-label="Conversation commands"></ul>
    <p class="search-notice" role="status"></p>
    <ul class="search-results" aria-label="Search results"></ul>
    <button type="button" class="search-more" hidden>Show more</button>`;
  document.body.append(dialog);
  const input = dialog.querySelector("input");
  const results = dialog.querySelector(".search-results:not(.search-commands)");
  const commandList = dialog.querySelector(".search-commands");
  const notice = dialog.querySelector("[role=status]");
  const more = dialog.querySelector(".search-more");
  let timer, controller, selection;
  let count = 0;

  function clearJump() {
    selection?.classList.remove("search-jump");
    selection = null;
    window.CSS?.highlights?.delete("transcript-match");
  }

  function focusHit(index, term) {
    const record = visibleRecords[index];
    if (!record) return;
    clearJump();
    followNewText = false;
    selection = record.article;
    selection.classList.add("search-jump");
    selection.tabIndex = -1;
    selection.focus({ preventScroll: true });
    selection.scrollIntoView({ block: "center" });

    // A match may cross an inline emphasis or link boundary.
    const walker = document.createTreeWalker(record.prose, NodeFilter.SHOW_TEXT);
    const parts = [];
    let text = "";
    while (walker.nextNode()) {
      const node = walker.currentNode;
      parts.push({ node, offset: text.length });
      text += node.data;
    }
    const words = term.trim().split(/\s+/).map(word => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    const hit = new RegExp(words.join("\\s+"), "iu").exec(text);
    if (!hit) return;
    const end = hit.index + hit[0].length;
    const first = parts.find(p => p.offset + p.node.length > hit.index);
    const last = parts.find(p => p.offset + p.node.length >= end);
    if (!first || !last) return;
    const range = new Range();
    range.setStart(first.node, hit.index - first.offset);
    range.setEnd(last.node, end - last.offset);
    if (window.CSS?.highlights && window.Highlight) CSS.highlights.set("transcript-match", new Highlight(range));
    reader.scrollTop += range.getBoundingClientRect().top - reader.getBoundingClientRect().top - reader.clientHeight / 3;
  }

  function addHit(hit) {
    const li = element("li");
    const button = element("button", "search-hit");
    button.type = "button";
    const title = element("span", "search-title", hit.title);
    button.append(title);
    if (hit.speaker) {
      const line = element("span", "search-excerpt");
      line.append(element("span", "search-speaker", names[hit.speaker] + " · "), hit.before,
                  element("mark", "", hit.match), hit.after);
      button.append(line);
    }
    button.addEventListener("click", async () => {
      dialog.close();
      clearJump();
      if (mobile.matches) showPanel(false);
      await openChat(hit.chat_id);
      if (chat?.id !== hit.chat_id) return;
      if (hit.message_index != null) focusHit(hit.message_index, hit.match);
      else reader.focus({ preventScroll: true });
    });
    li.append(button);
    results.append(li);
  }

  function recent() {
    notice.textContent = chatList.length ? "Recent chats" : "Your saved chats will appear here.";
    chatList.filter(c => c.chars >= 0).slice(0, 6).forEach(c => addHit({ chat_id: c.id, title: c.title }));
  }

  async function query(append = false) {
    const term = input.value.trim();
    const request = new AbortController();
    controller?.abort();
    controller = request;
    more.disabled = true;
    try {
      const params = new URLSearchParams({ q: term, offset: String(append ? count : 0) });
      const response = await fetch("/api/search?" + params, { signal: request.signal });
      if (!response.ok) throw new Error();
      const page = await response.json();
      if (request.signal.aborted || !dialog.open) return;
      page.items.forEach(addHit);
      count += page.items.length;
      more.hidden = !page.more;
      notice.textContent = count ? count + (page.more ? "+" : "") + (count === 1 ? " match" : " matches") : "No matching chats or messages.";
      if (append && page.items.length) results.children[count - page.items.length].firstElementChild.focus();
    } catch {
      if (!request.signal.aborted) notice.textContent = "Search could not reach the local server. Try again.";
    } finally {
      if (controller === request) more.disabled = false;
    }
  }

  function changed() {
    clearTimeout(timer);
    controller?.abort();
    const term = input.value.trim().toLowerCase().replace(/^\//,"");
    commandList.replaceChildren();
    for (const item of window.chatActions.commands.filter(c => c.name.includes(term) || c.title.toLowerCase().includes(term))) {
      const li = element("li"), control = element("button","search-hit");
      control.type="button";
      control.append(element("span","search-title",item.title),element("span","search-excerpt",item.hint+" · /"+item.name));
      control.addEventListener("click", () => {dialog.close();window.chatActions.runCommand(item.name);});
      li.append(control);commandList.append(li);
    }
    count = 0;
    results.replaceChildren();
    more.hidden = true;
    if (!input.value.trim()) { recent(); return; }
    notice.textContent = "Searching…";
    timer = setTimeout(query, 140);
  }

  function open() {
    if (dialog.open) { input.focus(); input.select(); return; }
    dialog.showModal();
    input.value = "";
    changed();
    input.focus();
  }
  input.addEventListener("input", changed);
  more.addEventListener("click", () => query(true));
  trigger.addEventListener("click", open);
  dialog.querySelector("[data-close]").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => { clearTimeout(timer); controller?.abort(); });
  dialog.addEventListener("click", event => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
  });
  dialog.addEventListener("keydown", event => {
    if (event.isComposing) return;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      dialog.close();
      return;
    }
    const hits = [...commandList.querySelectorAll("button"), ...results.querySelectorAll("button")];
    if (event.target === input && event.key === "Enter" && hits[0]) {
      event.preventDefault(); hits[0].click(); return;
    }
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    const current = hits.indexOf(document.activeElement);
    const next = event.key === "ArrowDown" ? hits[Math.min(current + 1, hits.length - 1)] : hits[current - 1] || input;
    if (next) { event.preventDefault(); next.focus(); }
  });
  document.addEventListener("keydown", event => {
    if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "k") {
      event.preventDefault(); open();
    }
  });
})();
