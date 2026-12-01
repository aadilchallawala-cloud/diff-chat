"use strict";

window.diffIcon = function(name) {
  const ns = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(ns, "svg");
  const use = document.createElementNS(ns, "use");
  icon.setAttribute("class", "icon");
  icon.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "#i-" + name);
  icon.append(use);
  return icon;
};

(() => {
  const triggers = new WeakMap();
  let active = null;
  let sequence = 0;
  let typed = "";
  let lastKey = 0;

  function sync(select) {
    const trigger = triggers.get(select);
    if (!trigger) return;
    const value = select.selectedOptions[0]?.text || "Choose…";
    const explicit = select.getAttribute("aria-label");
    const labelNode = select.labels?.[0];
    const label = explicit || (labelNode?.firstChild?.textContent || "").trim();
    trigger.setAttribute("aria-label", label ? label + ", " + value : value);
    trigger.firstChild.textContent = value;
    trigger.disabled = select.disabled || select.matches(":disabled");
    if (active?.select === select) close(false);
  }

  function close(focus) {
    if (!active) return;
    const {trigger, menu} = active;
    active = null;
    typed = "";
    trigger.setAttribute("aria-expanded", "false");
    trigger.removeAttribute("aria-controls");
    menu.remove();
    if (focus && trigger.isConnected) trigger.focus({preventScroll:true});
  }

  function move(index) {
    if (!active?.items.length) return;
    const count = active.items.length;
    active.index = (index + count) % count;
    const option = active.items[active.index];
    option.focus({preventScroll:true});
    option.scrollIntoView({block:"nearest"});
  }

  function choose(option) {
    const {select, trigger} = active;
    const changed = select.value !== option.value;
    select.value = option.value;
    close(false);
    if (changed) {
      select.dispatchEvent(new Event("input", {bubbles:true}));
      select.dispatchEvent(new Event("change", {bubbles:true}));
    }
    sync(select);
    if (trigger.isConnected) trigger.focus({preventScroll:true});
  }

  function position() {
    if (!active) return;
    const {trigger, menu} = active;
    const rect = trigger.getBoundingClientRect();
    if (!trigger.isConnected || !rect.width) { close(false); return; }
    const gutter = 8;
    menu.style.minWidth = Math.min(rect.width, innerWidth - gutter*2) + "px";
    const below = innerHeight - rect.bottom - gutter;
    const above = rect.top - gutter;
    const up = menu.scrollHeight > below && above > below;
    menu.style.maxHeight = Math.min(320, Math.max(40, up ? above - 4 : below - 4)) + "px";
    menu.style.left = Math.max(gutter, Math.min(rect.right - menu.offsetWidth, innerWidth - menu.offsetWidth - gutter)) + "px";
    menu.style.top = (up ? Math.max(gutter, rect.top - 4 - menu.offsetHeight) : rect.bottom + 4) + "px";
  }

  function open(select, direction = 0) {
    const trigger = triggers.get(select);
    if (trigger.disabled) return;
    if (active?.trigger === trigger) {close(true); return;}
    close(false);
    const menu = document.createElement("div");
    menu.className = "select-popover";
    menu.id = "select-options-" + (++sequence);
    menu.popover = "manual";
    menu.setAttribute("role", "listbox");
    menu.setAttribute("aria-label", trigger.getAttribute("aria-label"));
    const items = [];
    for (const option of select.options) {
      const row = document.createElement("button");
      row.type = "button";
      row.tabIndex = -1;
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", String(option.selected));
      row.disabled = option.disabled || Boolean(option.parentElement?.disabled && option.parentElement.tagName === "OPTGROUP");
      row.append(document.createTextNode(option.text));
      if (option.selected) row.append(window.diffIcon("check"));
      row.addEventListener("click", () => choose(option));
      if (!row.disabled) items.push(row);
      menu.append(row);
    }
    if (!items.length) return;
    trigger.after(menu);
    menu.showPopover();
    trigger.setAttribute("aria-controls", menu.id);
    trigger.setAttribute("aria-expanded", "true");
    active = {select, trigger, menu, items, index:0};
    position();
    const selected = items.findIndex(o => o.getAttribute("aria-selected") === "true");
    move(selected >= 0 ? selected : direction < 0 ? items.length - 1 : 0);
    menu.addEventListener("keydown", event => {
      if (!active) return;
      const {index} = active;
      if (event.key === "ArrowDown") move(index + 1);
      else if (event.key === "ArrowUp") move(index - 1);
      else if (event.key === "Home") move(0);
      else if (event.key === "End") move(items.length - 1);
      else if (event.key === "Escape") close(true);
      else if (event.key === "Tab") {close(true); return;}
      else if (event.key === " " || event.key === "Enter") items[index].click();
      else if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
        const now = performance.now();
        typed = (now - lastKey > 650 ? "" : typed) + event.key.toLowerCase();
        lastKey = now;
        const query = [...typed].every(c => c === typed[0]) ? typed[0] : typed;
        for (let step = 1; step <= items.length; step++) {
          const candidate = (index + step) % items.length;
          if (items[candidate].textContent.toLowerCase().startsWith(query)) {move(candidate); break;}
        }
      } else return;
      event.preventDefault();
      event.stopPropagation();
    });
  }

  function upgrade(select) {
    if (triggers.has(select) || select.multiple || select.size > 1) return;
    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "select-trigger";
    trigger.setAttribute("role", "combobox");
    trigger.setAttribute("aria-haspopup", "listbox");
    trigger.setAttribute("aria-expanded", "false");
    trigger.append(document.createElement("span"), window.diffIcon("chevron"));
    select.hidden = true;
    select.after(trigger);
    triggers.set(select, trigger);
    sync(select);
    trigger.addEventListener("click", () => open(select));
    trigger.addEventListener("keydown", e => {
      if (["ArrowDown","ArrowUp","Home","End"].includes(e.key)) {
        e.preventDefault();
        open(select, e.key === "ArrowUp" ? -1 : 1);
        if (e.key === "Home" || e.key === "End") move(e.key === "Home" ? 0 : -1);
      } else if (e.key.length === 1 && e.key !== " " && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault(); open(select);
        active?.menu.dispatchEvent(new KeyboardEvent("keydown", {key:e.key, bubbles:true}));
      }
    });
    select.addEventListener("change", () => sync(select));
    select.addEventListener("diff-select-sync", () => sync(select));
  }
  const sizes = new ResizeObserver(changes => {
    for (const {target} of changes) target.classList.toggle("fades", target.scrollWidth > target.clientWidth + 1);
  });
  function discover(root) {
    if (!(root instanceof Element)) return;
    if (root.matches("select")) upgrade(root);
    root.querySelectorAll("select").forEach(upgrade);
    if (root.matches(".list-name,#chat-title")) sizes.observe(root);
    root.querySelectorAll(".list-name,#chat-title").forEach(node => sizes.observe(node));
  }
  discover(document.body);
  new MutationObserver(records => {
    for (const record of records) {
      const select = record.target.closest?.("select");
      if (select) sync(select);
      for (const node of record.addedNodes) discover(node);
      if (record.target.id === "chat-title") record.target.classList.toggle("fades", record.target.scrollWidth > record.target.clientWidth + 1);
    }
    if (active && !active.trigger.isConnected) close(false);
  }).observe(document.body, {childList:true, subtree:true, attributes:true, attributeFilter:["disabled","selected","aria-label"]});
  document.addEventListener("pointerdown", e => {
    if (active && !active.menu.contains(e.target) && !active.trigger.contains(e.target)) close(false);
  }, true);
  document.addEventListener("scroll", e => { if (active && !active.menu.contains(e.target)) position(); }, true);
  window.addEventListener("resize", position);
  document.addEventListener("close", () => close(false), true);
})();
