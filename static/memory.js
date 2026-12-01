(() => {
  const panel = preferenceDialog('shared-memory', 'Shared memory', `
    <p class="preference-description">Participants receive these notes on their next turn.</p>
    <form><label for="memory-scope">Use these notes in</label>
      <select id="memory-scope"><option value="chat">This chat</option><option value="all">All chats</option></select>
      <label for="memory-note">Shared notes</label><textarea id="memory-note" rows="5" maxlength="4000" placeholder="Preferences, facts, or decisions to remember"></textarea>
      <details id="memory-summary" hidden><summary>Earlier conversation summary</summary><small></small><p></p></details>
      <div><button type="button" class="settings-action" id="memory-import" aria-haspopup="dialog">Import from another AI</button></div>
      <div class="preference-footer"><small id="memory-length"></small><button class="preference-save" type="submit">Save notes</button></div>
    </form>`);
  const scope = byId('memory-scope'), note = byId('memory-note');
  const form = panel.body.querySelector('form'), summary = byId('memory-summary');
  let id, generation = 0, values, drafts, current;
  function count() { byId('memory-length').textContent = `${Array.from(note.value).length.toLocaleString()} / 4,000`; }
  note.addEventListener('input', count);
  scope.addEventListener('change', () => {
    drafts[current] = note.value;
    current = scope.value;
    note.value = drafts[current];
    count();
  });
  byId('memory-import').onclick = async () => {
    const button = byId('memory-import');
    button.disabled = true;
    try {
      drafts[current] = note.value;
      if (drafts.all !== values.all.value) {
        if (!await window.diffConfirm('Save your shared notes first?', 'The import will be added to these all-chat notes.', 'Save and continue')) return;
        values.all = await api('/api/settings/memory', {text:drafts.all, revision:values.all.revision}, 'PATCH');
        drafts.all = values.all.value;
      }
      const saved = await window.openDiffAboutYou();
      if (saved) {
        values.all = saved; drafts.all = saved.value;
        current = scope.value = 'all'; scope.dispatchEvent(new Event('diff-select-sync'));
        note.value = saved.value; count(); panel.status.textContent = 'Profile saved to all chats.';
      }
    } catch (error) { panel.status.textContent = error.message; }
    finally { button.disabled = false; }
  };
  byId('open-memory').addEventListener('click', async () => {
    if (!chat) return;
    const sequence = ++generation;
    id = chat.id;
    form.hidden = true;
    panel.show(); panel.status.textContent = 'Loading notes…';
    try {
      const result = await api(`/api/chats/${id}/memory`);
      if (sequence !== generation) return;
      values = result;
      drafts = {chat: values.chat.value, all: values.all.value};
      current = scope.value = 'chat'; scope.dispatchEvent(new Event('diff-select-sync'));
      note.value = drafts.chat; count();
      const item = result.summary;
      summary.hidden = !item?.text; summary.open = false;
      if (item?.text) {
        summary.querySelector('p').textContent = item.text;
        const label = catalog[item.provider || item.speaker]?.models.find(m => m.id === item.model)?.label || item.model;
        summary.querySelector('small').textContent = label ? `Summarized by ${label}` : '';
      }
      form.hidden = false; panel.status.textContent = ''; note.focus();
    } catch (error) { if (sequence === generation) panel.status.textContent = error.message; }
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const target = id, sequence = generation;
    const button = form.querySelector('[type=submit]');
    drafts[current] = note.value; button.disabled = scope.disabled = note.disabled = true;
    try {
      for (const key of ['chat', 'all']) {
        if (values[key].value !== drafts[key]) {
          const saved = await api(`/api/chats/${target}/memory`, {scope:key, text:drafts[key], revision:values[key].revision}, 'PATCH');
          if (sequence !== generation) return;
          values[key] = saved; drafts[key] = saved.value;
        }
      }
      panel.dialog.close(); feedback('Shared notes saved.');
    } catch (error) { if (sequence === generation) panel.status.textContent = error.message; }
    finally {button.disabled = scope.disabled = note.disabled = false;}
  });
})();
