"use strict";

function createDraftStore() {
  const unsaved = new Map();
  let reported = false;
  function key(id) { return "transcript.draft." + id; }

  return {
    get(id) {
      if (unsaved.has(id)) return unsaved.get(id).value;
      try { return localStorage.getItem(key(id)) || ""; }
      catch { return ""; }
    },
    set(id, value) {
      let previous;
      try {
        previous = localStorage.getItem(key(id));
        if (value) localStorage.setItem(key(id), value);
        else localStorage.removeItem(key(id));
        unsaved.delete(id);
        reported = false;
      } catch {
        unsaved.set(id, { value, previous });
        if (!reported) {
          reported = true;
          feedback("Browser storage is unavailable. This draft is saved in this tab until you reload.");
        }
      }
    },
    delete(id, sentText) {
      const pending = unsaved.get(id);
      if (pending && pending.value === sentText) unsaved.delete(id);
      try {
        const stored = localStorage.getItem(key(id));
        if (stored === sentText || (pending && pending.value === sentText && stored === pending.previous)) {
          localStorage.removeItem(key(id));
        }
      } catch { /* The sent message already belongs to the saved chat. */ }
    },
  };
}
