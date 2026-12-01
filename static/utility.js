(() => {
  const panel = preferenceDialog('utility-panel', 'Summary model', `
    <p class="preference-description">Choose who summarizes long conversations and prepares summaries for new chats.</p>
    <form><label for="utility-model">Model</label><select id="utility-model"></select>
      <label for="utility-effort">Reasoning level</label><select id="utility-effort"></select>
      <p class="preference-hint" id="utility-hint"></p>
      <div class="preference-footer"><button type="submit" class="preference-save">Save setting</button></div>
    </form>`);
  const select = byId('utility-model'), effort = byId('utility-effort');
  const form = panel.body.querySelector('form');
  let setting, choices, automatic;
  function label(value) {
    return catalog[value.provider]?.models.find(model => model.id === value.model)?.label || value.model || 'Automatic';
  }
  function display(value) {byId('utility-choice').textContent = label(value);}
  function efforts(selected) {
    const item = choices.get(select.value)?.item;
    const levels = item?.efforts || ['automatic'];
    effort.replaceChildren(...levels.map(level => new Option(({xhigh:'Extra high',default:'Model default'})[level] || effortLabel(level), level)));
    effort.value = levels.includes(selected) ? selected : (levels.includes('low') ? 'low' : levels[0]);
    effort.disabled = levels.length < 2;
    const provider = choices.get(select.value)?.provider;
    let hint = 'Automatic chooses a lightweight model from your enabled participants.';
    if (!enabled.size) hint = 'Turn on a participant in the composer to run a summary.';
    else if (provider && !enabled.has(provider)) hint = `${names[provider]} is off. Summaries will use ${label(automatic)} until you turn it on.`;
    else if (provider) hint = `If you turn off ${names[provider]}, summaries use a lightweight model from the remaining participants.`;
    byId('utility-hint').textContent = hint;
  }
  select.addEventListener('change', () => efforts());
  document.addEventListener('transcript:chat-opened', () => api('/api/utility-model').then(data => display(data.value)).catch(() => {}));
  byId('open-utility').addEventListener('click', async () => {
    form.hidden = true; panel.show(); panel.status.textContent = 'Loading models…';
    try {
      const query = new URLSearchParams({models:models.filter(id => enabled.has(id)).join(','), chat_id:chat.id});
      [setting, automatic] = await Promise.all([api('/api/utility-model'), api('/api/utility-model/automatic?' + query)]);
      choices = new Map();
      select.replaceChildren(new Option(automatic.model ? `Automatic · ${label(automatic)}` : 'Automatic · lightweight', 'auto'));
      for (const provider of models) {
        const group = document.createElement('optgroup'); group.label = names[provider];
        for (const item of catalog[provider]?.models || []) {
          const key = provider + '/' + item.id;
          choices.set(key, {provider, item}); group.append(new Option(item.label, key));
        }
        if (group.children.length) select.append(group);
      }
      const current = setting.value.provider + '/' + setting.value.model;
      select.value = choices.has(current) ? current : 'auto'; efforts(setting.value.effort);
      form.hidden = false;
      panel.status.textContent = setting.value.provider !== 'auto' && !choices.has(current) ? 'Your previous choice is unavailable. Automatic is in use.' : '';
      select.focus();
    } catch (error) { panel.status.textContent = error.message; }
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const choice = choices.get(select.value);
    const payload = choice ? {provider:choice.provider, model:choice.item.id, effort:effort.value} : {provider:'auto'};
    const button = form.querySelector('button'); button.disabled = true;
    try {
      setting = await api('/api/utility-model', {...payload, revision:setting.revision}, 'PATCH');
      display(setting.value); panel.dialog.close(); feedback('Summary model saved.');
    } catch (error) {panel.status.textContent = error.message;}
    finally {button.disabled = false;}
  });
})();
