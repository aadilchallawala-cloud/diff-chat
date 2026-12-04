"use strict";
(() => {
  const input = byId("attach-input"), tray = byId("attachment-tray"), form = byId("compose-form");
  const pending = new Map();
  const reading = new Map();
  let dragging = 0;
  const isReading = id => (reading.get(id) || 0) > 0;
  function chip(item, remove) {
    const span = element("span", "attachment-chip");
    span.append(window.diffIcon(item.type?.startsWith("image/") ? "image" : "file"), element("span", "", item.name));
    if (remove) {
      const button = element("button");
      button.type = "button";
      button.setAttribute("aria-label", "Remove " + item.name);
      button.append(window.diffIcon("x"));
      button.addEventListener("click", remove);
      span.append(button);
    }
    return span;
  }
  function renderTray() {
    const id = chat?.id;
    const files = pending.get(id) || [];
    tray.hidden = !files.length;
    tray.replaceChildren(...files.map((file,i) => chip(file, () => {files.splice(i,1); renderTray();})));
  }
  async function add(files) {
    const id = chat?.id;
    if (!id || !files.length || isReading(id) || starting) return;
    const existing = pending.get(id) || [];
    const sizes = [...existing,...files].reduce((sum,f) => sum + f.size, 0);
    if (existing.length + files.length > 6 || sizes > 8 * 1024 * 1024) {
      feedback("Choose up to six attachments totaling 8 MB or less."); return;
    }
    reading.set(id, (reading.get(id) || 0) + 1);
    try {
      const items = await Promise.all(files.map(file => new Promise((resolve,reject) => {
        const reader = new FileReader();
        reader.onerror = () => reject(new Error("Couldn’t read " + file.name + "."));
        reader.onload = () => resolve({name:file.name, type:file.type, size:file.size, data:String(reader.result).split(",")[1] ?? ""});
        reader.readAsDataURL(file);
      })));
      const current = pending.get(id) || [];
      pending.set(id, [...current,...items]);
      if (id === chat?.id) {feedback(); renderTray();}
    } catch (error) {if (id === chat?.id) feedback(error.message);}
    finally {
      const remaining = (reading.get(id) || 1) - 1;
      if (remaining > 0) reading.set(id, remaining);
      else reading.delete(id);
    }
  }
  byId("attach-files").addEventListener("click", () => {if (chat && !starting) input.click();});
  input.addEventListener("change", () => {const files = [...input.files]; input.value = ""; add(files);});
  const area = byId("desk");
  const hasFiles = e => Array.from(e.dataTransfer?.types || []).includes("Files");
  area.addEventListener("dragenter", e => {if (hasFiles(e)) { e.preventDefault(); dragging++; form.classList.add("dragging"); }});
  area.addEventListener("dragover", e => {if (hasFiles(e)) { e.preventDefault(); e.dataTransfer.dropEffect="copy"; }});
  area.addEventListener("dragleave", e => {if (hasFiles(e) && --dragging <= 0) {dragging = 0; form.classList.remove("dragging");}});
  area.addEventListener("drop", e => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragging = 0; form.classList.remove("dragging");
    add([...e.dataTransfer.files]);
  });
  document.addEventListener("transcript:chat-opened", renderTray);
  window.diffAttachments = {
    forSend(id = chat?.id) {
      if (isReading(id)) throw new Error("Files are still loading. Send again in a moment.");
      return (pending.get(id) || []).map(({name,type,data}) => ({name,type,data}));
    },
    didSend(id) {pending.delete(id); if (id === chat?.id) renderTray();},
    render(article, entry) {
      const files = entry.attachments || [];
      const key = JSON.stringify(files.map(f => [f.name,f.type,f.size]));
      if (article.dataset.attachments === key) return;
      article.dataset.attachments = key;
      article.querySelector(":scope > .message-attachments")?.remove();
      if (files.length) {
        const row = element("div","message-attachments");
        row.append(...files.map(f => chip(f)));
        article.querySelector(".prose")?.before(row);
      }
    }
  };
})();
