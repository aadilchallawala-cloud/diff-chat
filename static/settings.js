"use strict";

(() => {
  const sections = ["General", "Models", "Conversation", "Memory", "Usage", "Data", "Shortcuts", "About"];
  const dialog = element("dialog");
  dialog.id = "settings-window";
  dialog.setAttribute("aria-labelledby", "settings-heading");
  dialog.innerHTML = `<div class="settings-shell"><nav class="settings-nav" aria-label="Settings sections"><h2>Settings</h2></nav>
    <div class="settings-right"><div><div class="settings-title"><h3 id="settings-heading"></h3>
    <span class="settings-saved" role="status"></span><button type="button" aria-label="Close settings" id="settings-close"><svg aria-hidden="true" class="icon"><use href="#i-x"/></svg></button></div>
    <p id="settings-error" role="alert"></p></div><div class="settings-pane"></div></div></div>`;
  document.body.append(dialog);
  const nav = dialog.querySelector("nav"), pane = dialog.querySelector(".settings-pane");
  const saved = dialog.querySelector(".settings-saved"), errorNode = byId("settings-error");
  const sectionPicker = element("select");
  sectionPicker.setAttribute("aria-label", "Settings section");
  sectionPicker.replaceChildren(...sections.map(name => new Option(name, name)));
  const mobileNavigation = element("div", "settings-mobile-nav");
  mobileNavigation.append(sectionPicker);
  byId("settings-heading").after(mobileNavigation);
  sectionPicker.addEventListener("change", () => { currentSection = sectionPicker.value; render(); });
  let info, currentSection = "General", sectionVersion = 0, saveTimer;
  let writes = Promise.resolve();
  let snapshot = {};

  function showError(error) {
    errorNode.textContent = error?.message || String(error);
    saved.textContent = "";
  }
  function success() {
    errorNode.textContent = "";
    saved.textContent = "Saved";
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {saved.textContent = "";}, 1800);
  }
  function apply(data) {
    info = data;
    window.diffSettings = data.value;
    if (chat && data.value.display_name && names.me !== data.value.display_name) {
      names.me = data.value.display_name;
      renderTranscript();
    }
    for (const key of ["theme", "font", "accent"]) {
      const chosen = data.customized.includes(key) ? data.value[key] : setting(key, data.value[key]);
      window.diffSettings[key] = chosen;
      if (key === "theme") applyTheme(chosen);
      else document.documentElement.dataset[key] = chosen;
      remember(key, chosen);
    }
    window.DiffCharacters?.setEnabled(data.value.characters);
    const hint = document.querySelector(".key-hint");
    if (hint) hint.textContent = data.value.send_shortcut === "enter" ? "Shift+Enter for a new line" : (macKeyboard ? "⌘" : "Ctrl+") + "Enter to send";
    document.dispatchEvent(new CustomEvent("diff:settings", {detail: data.value}));
  }
  async function fetchSettings() {apply(await api("/api/settings"));}
  const initial = fetchSettings().catch(error => feedback(error.message));
  function save(change) {
    const request = writes.then(async () => {apply(await api("/api/settings", change, "PATCH")); success();});
    writes = request.catch(showError);
    return request;
  }
  function action(label, callback, className = "settings-action") {
    const button = element("button", className, label); button.type = "button";
    button.onclick = async () => {
      button.disabled = true;
      try {await callback(button);} catch (error) {showError(error);} finally {button.disabled = false;}
    };
    return button;
  }
  function group(title) {
    const section = element("section", "settings-group");
    if (title) section.append(element("h4", "", title));
    pane.append(section); return section;
  }
  function hint(parent, text) {const p = element("p", "settings-hint", text); parent.append(p); return p;}
  function row(parent, label, control, description) {
    const div = element("div", "settings-row");
    const caption = element("div", "row-caption");
    const name = element("label", "", label);
    if (!control.id) control.id = "settings-" + crypto.randomUUID();
    name.htmlFor = control.id; control.setAttribute("aria-label", label);
    caption.append(name);
    if (description) caption.append(element("small", "", description));
    div.append(caption, control); parent.append(div); return div;
  }
  function choose(parent, label, options, value, change, description) {
    const select = element("select");
    for (const item of options) {
      const [key, name] = Array.isArray(item) ? item : [item, item];
      select.add(new Option(name, key));
    }
    select.value = value;
    select.onchange = async () => {
      const next = select.value;
      try {await change(next); value = next;}
      catch (error) {
        select.value = value; select.setAttribute("aria-label", label);
        if (dialog.open) showError(error); else feedback(error.message);
      }
    };
    row(parent, label, select, description); return select;
  }
  function input(parent, label, type, value, change, options={}) {
    const control = element("input"); control.type = type; control.value = value;
    Object.assign(control, options);
    control.onchange = async () => {
      if (!control.reportValidity()) return;
      const next = type === "number" ? control.valueAsNumber : control.value.trim();
      try {await change(next); value = next;} catch (error) {control.value = value; showError(error);}
    };
    row(parent, label, control); return control;
  }
  function toggle(parent, label, value, change, description) {
    const button = element("button", "participant-switch");
    button.type = "button"; button.setAttribute("role", "switch");
    button.setAttribute("aria-checked", String(value));
    const track = element("span", "track"); track.setAttribute("aria-hidden", "true"); button.append(track);
    button.onclick = async () => {
      button.disabled = true;
      const next = button.getAttribute("aria-checked") !== "true";
      try {await change(next); button.setAttribute("aria-checked", String(next));} catch (error) {showError(error);}
      finally {button.disabled = false;}
    };
    row(parent, label, button, description); return button;
  }
  function actions(parent, ...buttons) {
    const wrap = element("div", "settings-actions"); wrap.append(...buttons); parent.append(wrap); return wrap;
  }
  const providerOptions = () => models.map(id => [id, names[id]]);
  const roleOptions = [["none","None"],["for","Argue for"],["against","Argue against"],["custom","Custom"]];
  function roles(parent, label, value, change) {
    let current = value || {mode:"none",text:""};
    let custom;
    const select = choose(parent, label, roleOptions, current.mode, async mode => {
      const next = {...current, mode};
      await change(next); current = next; custom.hidden = mode !== "custom";
      if (!custom.hidden) custom.focus();
    });
    custom = element("input", "role-custom"); custom.type="text"; custom.maxLength=1200;
    custom.placeholder="Describe this participant’s role"; custom.value=current.text || "";
    custom.setAttribute("aria-label", label + " instructions"); custom.hidden=current.mode !== "custom";
    custom.onchange=async () => {
      try {await change({...current,text:custom.value}); current={...current,text:custom.value};}
      catch (error) {custom.value=current.text; (dialog.open ? showError : feedback)(error.message);}
    };
    parent.append(custom); return select;
  }

  function general() {
    const s = window.diffSettings;
    const app = group("Appearance");
    choose(app,"Theme",[["system","Follow system"],["light","Light"],["dark","Dark"],["codex","Codex dark"]],s.theme,theme=>save({theme}));
    choose(app,"Conversation font",[["theme","Theme default"],["system","System sans"],["mono","System mono"],["serif","Book serif"],["plex","IBM Plex Sans"]],s.font,font=>save({font}));
    choose(app,"Accent",[["neutral","Graphite"],["blue","Blue"],["teal","Teal"],["violet","Violet"],["amber","Amber"]],s.accent,accent=>save({accent}));
    toggle(app,"Characters",s.characters,characters=>save({characters}),"Show character portraits beside replies.");
    const behavior = group("Behavior");
    input(behavior, "Your name", "text", s.display_name || "you", display_name => save({display_name:display_name || "you"}), {maxLength:60, placeholder:"you"});
    choose(behavior,"Send messages with",[["enter","Enter"],["mod-enter",macKeyboard?"⌘ Enter":"Ctrl Enter"]],s.send_shortcut,send_shortcut=>save({send_shortcut}));
    const startup = toggle(behavior,"Open at login",s.open_at_login,async open_at_login=>{
      await window.diffNative.setOpenAtLogin(open_at_login); await save({open_at_login});
    },window.diffNative ? undefined : "Available in the Mac app.");
    startup.disabled=!window.diffNative?.setOpenAtLogin;
    if (window.diffNative?.getOpenAtLogin) window.diffNative.getOpenAtLogin().then(value=>{
      if (typeof value === "boolean") startup.setAttribute("aria-checked",String(value));
    }).catch(()=>{});
    toggle(behavior,"Background notifications",s.notify_background,async notify_background=>{
      if (notify_background) {
        if (window.diffNative?.requestNotifications) {
          if (await window.diffNative.requestNotifications() === false) throw Error("Allow notifications for diff in System Settings.");
        } else if (!window.Notification || await Notification.requestPermission() !== "granted") {
          throw Error("Allow notifications for this site in your browser.");
        }
      }
      await save({notify_background});
    },"Notify when a run finishes while diff is in the background.");
  }

  function defaultsFor(provider, section, pref) {
    const available = catalog[provider]?.models || [];
    const choices = [["","App default"],...available.filter(m=>m.id!=="default").map(m=>[m.id,m.label])];
    const native = id => available.find(m=>m.id === (id || catalog[provider]?.default_model));
    let activeId = pref.model;
    const model = choose(section,"Default model",choices,activeId,async id=>{
      const item = native(id), level = id ? item?.default_effort || "" : "";
      await save({[provider]:{model:id,effort:level}}); activeId=id;
      if (registry.get(provider).capabilities.reasoning_levels) levels(level);
    });
    if (!registry.get(provider).capabilities.reasoning_levels) { model.disabled = !available.length; return; }
    const effort = choose(section,"Default reasoning",[],"",async value=>{
      const id = activeId || native(activeId)?.id;
      if (id) {
        await save({[provider]:{model:id,effort:value}});
        activeId=id; model.value=id;
      }
    });
    function levels(level) {
      const item=native(activeId);
      effort.replaceChildren(...(item?.efforts || ["default"]).map(e=>new Option(effortLabel(e),e)));
      effort.value=level || item?.default_effort || "default"; effort.disabled=effort.options.length<2;
    }
    levels(pref.effort);
  }
  function modelSection(provider, status) {
    const pref = window.diffSettings[provider];
    const section = participantStyle(group(names[provider]), provider);
    const participant = registry.get(provider);
    const statusLine = hint(section, status?.hint || "Checking connection…");
    if (status?.version) statusLine.append(" · ", status.version);
    if (participant.kind === "cli") input(section,"CLI path","text",pref.cli_path,path=>save({[provider]:{cli_path:path}}),
      {placeholder:status?.path || "Auto-detect",spellcheck:false});
    actions(section,action("Test connection",async () => {
      statusLine.textContent="Checking…";
      const result=await api("/api/settings/test/"+provider, {});
      snapshot[provider] = result;
      statusLine.textContent=[result.hint,result.version].filter(Boolean).join(" · ");
      if (result.status === "ready") {
        const state = await api("/api/state");
        catalog = state.model_options;
        if (chat) loadPreferences(preferences);
        await render();
      }
    }));
    if (participant.kind === "http" && Number.isFinite(pref.context_length)) {
      input(section,"Context length (tokens)","number",pref.context_length,context_length=>save({[provider]:{context_length}}),{min:512,max:131072});
      hint(section,"Small local models can have short context windows. A larger context uses more memory.");
    }
    defaultsFor(provider,section,pref);
    input(section,"Timeout (seconds)","number",pref.timeout,timeout=>save({[provider]:{timeout}}),{min:1,max:3600});
    if (!participant.capabilities.api_fallback) return;
    const fallback = element("details");
    const summary = element("summary"); summary.append(window.diffIcon("chevron"),"API fallback"); fallback.append(summary); section.append(fallback);
    hint(fallback,"Use a separately billed provider API key if the subscription is unavailable.");
    const key = element("input"); key.type="password"; key.autocomplete="new-password"; key.spellcheck=false;
    key.placeholder="Enter a key"; row(fallback,"API key",key);
    actions(fallback,action("Save to keychain",async ()=>{
      try {await api("/api/settings/keys/"+provider,{key:key.value}); success();} finally {key.value="";}
    }),action("Remove key",async ()=>{
      await api("/api/settings/keys/"+provider+"/remove",{}); key.value="";
      await fetchSettings(); success(); render();
    }));
    toggle(fallback,"Use API fallback",pref.api_fallback,api_fallback=>save({[provider]:{api_fallback}}));
    input(fallback,"API model ID","text",pref.api_model,api_model=>save({[provider]:{api_model}}),
      {placeholder:"Use the selected model",spellcheck:false});
  }
  async function modelSettings(version) {
    const connect = action("Connect models", () => window.openDiffConnections());
    connect.setAttribute("aria-haspopup", "dialog");
    actions(group(), connect);
    providerOptions().forEach(([p])=>modelSection(p,snapshot[p]));
    try {
      const rows=await api("/api/setup");
      snapshot=rows; if (version!==sectionVersion) return;
      for (const section of pane.querySelectorAll("[data-participant]")) {
        const data = rows[section.dataset.participant];
        if (!data) continue;
        section.querySelector(".settings-hint").textContent = [data.hint,data.version].filter(Boolean).join(" · ");
        const path = section.querySelector('input[aria-label="CLI path"]');
        if (path) path.placeholder = data.path || "Auto-detect";
      }
    } catch (error) {if(version===sectionVersion) showError(error);}
  }
  async function conversation(version) {
    const s=window.diffSettings;
    const rounds=group("Find agreement");
    input(rounds,"Rounds","number",s.agreement_rounds,agreement_rounds=>save({agreement_rounds}),{min:2,max:6});
    input(rounds,"Maximum replies","number",s.max_replies,max_replies=>save({max_replies}),{min:2,max:Math.max(2, 6 * models.length)});
    const defaults=group("New conversations");
    choose(defaults,"Combine with",providerOptions(),s.default_combiner,default_combiner=>save({default_combiner}));
    toggle(defaults,"Web search",s.web_search,web_search=>save({web_search}));
    providerOptions().forEach(([p,n])=>roles(defaults,n+"’s role",s[p].role,role=>save({[p]:{role}})));
    const summaries=group("Summaries and comparisons");
    input(summaries,"Summarize after (characters)","number",s.summary_threshold,summary_threshold=>save({summary_threshold}),{min:1,max:2000000});
    let utility=await api("/api/utility-model"); if(version!==sectionVersion) return;
    const items=[["auto","Automatic · lightweight"]];
    for(const [p] of providerOptions()) for(const m of catalog[p]?.models || []) items.push([p+"/"+m.id,m.label]);
    const key=utility.value.provider === "auto" ? "auto" : utility.value.provider+"/"+utility.value.model;
    choose(summaries,"Summary model",items,key,async id=>{
      const [provider, ...rest]=id.split("/"), model=rest.join("/"), m=catalog[provider]?.models.find(item=>item.id===model);
      const effort=m?.efforts.includes("low") ? "low" : m?.default_effort;
      utility=await api("/api/utility-model",{provider,model:model || "",effort:effort || "",revision:utility.revision},"PATCH");
      byId("utility-choice").textContent=m?.label || "Automatic"; success();
    });
  }
  async function memory(version) {
    const section=group("Shared memory");
    hint(section,"Participants receive these notes at the start of their turns.");
    let note=await api("/api/settings/memory"); if(version!==sectionVersion) return;
    const field=element("textarea"); field.maxLength=4000;field.setAttribute("aria-label","memory.md");field.value=note.value;
    section.append(field);
    const meter=element("p","settings-kicker"); section.append(meter);
    const updateMeter=()=>{meter.textContent=number.format(Array.from(field.value).length)+" / 4,000 characters";};
    let chain=Promise.resolve(), timer;
    function persist() {
      clearTimeout(timer);
      const value=field.value;
      chain=chain.then(async ()=>{
        if (value===note.value) return;
        note=await api("/api/settings/memory",{text:value,revision:note.revision},"PATCH");success();
      }).catch(showError);
      return chain;
    }
    field.oninput=()=>{updateMeter();clearTimeout(timer);timer=setTimeout(persist,400);};
    field.onblur=persist;updateMeter();
    actions(section,action("Import from another AI",async ()=>{
      await persist();
      if (field.value!==note.value || version!==sectionVersion) return;
      const saved=await window.openDiffAboutYou();
      if (saved && version===sectionVersion) {
        note=saved; field.value=saved.value; updateMeter(); success();
      }
    }),action("Clear all memory",async ()=>{
      if (!await window.diffConfirm("Clear all memory?","Remove memory.md and the shared notes saved for every chat.","Clear memory")) return;
      clearTimeout(timer); await chain; note=await api("/api/settings/memory/clear",{confirmation:"CLEAR MEMORY"});
      field.value="";updateMeter();success();
    }));
  }
  async function usageSettings(version) {
    const s=window.diffSettings;
    const controls=group("Limits");
    input(controls,"Warn above (% of remaining 5-hour limit)","number",s.usage_warning,usage_warning=>save({usage_warning}),{min:0,max:100});
    hint(controls,"Estimates use observed changes in plan usage per reply. A threshold of 0 turns warnings off.");
    choose(controls,"Refresh usage",[[30,"Every 30 seconds"],[60,"Every minute"],[120,"Every 2 minutes"],[300,"Every 5 minutes"],[900,"Every 15 minutes"]],s.usage_refresh,v=>save({usage_refresh:Number(v)}));
    const plans=group("Plan remaining");
    const refresh=action("Refresh now",()=>load(true)); actions(plans,refresh);
    const list=element("div");plans.append(list);
    async function load(force) {
      const data=await api("/api/usage"+(force?"?refresh=true":""));
      if(version!==sectionVersion)return;
      usage=data;list.replaceChildren();
      for (const [p,n] of providerOptions()) {
        renderUsage(p);
        const section=participantStyle(element("section","settings-group "+p),p);section.append(element("h4","",n),fields.get(p).readings.cloneNode(true));list.append(section);
      }
    }
    await load(false);
  }
  function dataSettings() {
    const location=group("Chats folder");
    location.append(element("p","settings-inset settings-path",info.folder_label || info.folder));
    actions(location,action(info.platform==="darwin" ? "Reveal in Finder" : "Open chats folder",()=>api("/api/data/reveal",{})));
    const transfer=group("Transfer");
    hint(transfer,"JSON preserves chat structure and attachments for importing. Markdown exports a readable file for each chat.");
    function download(label, format) {
      return action(label, () => window.diffSession.download("/api/data/export?format=" + format,
        format === "json" ? "diff-chats.json" : "diff-markdown.zip"));
    }
    const file=element("input");file.type="file";file.accept=".json,application/json";file.hidden=true;
    file.onchange=async ()=>{
      if(!file.files.length)return;
      try {
        const result=await api("/api/data/import",JSON.parse(await file.files[0].text()));
        await refreshLibrary(); saved.textContent="Imported "+result.count;
      } catch(error){showError(error);} finally{file.value="";}
    };
    actions(transfer,download("Export JSON","json"),download("Export Markdown","markdown"),action("Import JSON",()=>file.click()));transfer.append(file);
    const erase=group("Delete library");
    hint(erase,"Remove all chats, attachments, private sessions and chat-specific notes from this library.");
    actions(erase,action("Delete all chats…",async ()=>{
      if(!await window.diffConfirm("Delete all chats?","Type DELETE ALL CHATS to permanently remove this library.","Delete all","DELETE ALL CHATS"))return;
      await api("/api/data/delete-all",{confirmation:"DELETE ALL CHATS"});
      for (const item of chatList) drafts.delete(item.id,drafts.get(item.id));
      await openChat();saved.textContent="Deleted";
    }));
  }
  function shortcuts() {
    const s=window.diffSettings,mod=macKeyboard?"⌘":"Ctrl + ";
    const section=group("Keyboard");
    for(const [key,label] of [[mod+"K","Commands and chat search"],[mod+",","Settings"],[s.send_shortcut==="enter"?"Enter":mod+"Enter","Send message"],["Shift + Enter","New line"],[mod+"Enter","Save an edited message"],[mod+"1","Continue (empty composer)"],[mod+"2","Find agreement (empty composer)"],[mod+"3","Combine (empty composer)"],["/","Show conversation commands"],["↑  ↓","Navigate options"],["Enter","Choose selected option"],["Esc","Dismiss a menu or window"]]) {
      const line=element("div","settings-rule");line.append(element("span","",label),element("kbd","",key));section.append(line);
    }
    const desktop = group("Mac app");
    for (const [key, label] of [["⌘N", "New chat"], ["⇧⌘B", "Open in browser"], ["⌘R", "Reload chat"], ["⌘W", "Close window"], ["⌘M", "Minimize window"], ["⌘H", "Hide diff"], ["⌥⌘H", "Hide other apps"], ["⌘Q", "Quit diff"]]) {
      const line=element("div","settings-rule");line.append(element("span","",label),element("kbd","",key));desktop.append(line);
    }
  }
  async function about(sectionVersionAtOpen) {
    const section=group("diff");
    const version=element("div","settings-rule"), installed=element("span","",info.version);
    version.append(element("span","","Version"),installed);section.append(version);
    const license=element("div","settings-rule");license.append(element("span","","License"),element("span","","MIT"));section.append(license);
    const releases=group("Updates");
    const desktop=window.diffNative;
    if (desktop?.checkForUpdates) {
      actions(releases,action("Check for updates…",()=>desktop.checkForUpdates()));
      const prefs=await desktop.updateSettings();
      if (sectionVersionAtOpen!==sectionVersion) return;
      installed.textContent=prefs.version;
      toggle(releases,"Check automatically",prefs.checks,async enabled=>{
        await desktop.setUpdateChecks(enabled); downloads.disabled=!enabled; success();
      },"Check GitHub once a day while diff is open.");
      const downloads=toggle(releases,"Download updates automatically",prefs.downloads,async enabled=>{
        await desktop.setUpdateDownloads(enabled); success();
      },"Downloaded updates can install when you quit diff.");
      downloads.disabled=!prefs.checks;
    } else {
      const repo=input(releases,"GitHub repository","text",window.diffSettings.repository,async repository=>{await save({repository});render();},{placeholder:"owner/repository",spellcheck:false});
      const status=hint(releases,repo.value?"":"Enter the published repository to check its releases.");
      const check=action("Check for updates",async ()=>{
        status.textContent="Checking GitHub…";
        try {
          const update=await api("/api/settings/update");
          status.replaceChildren(document.createTextNode(update.message));
          if (update.url) {
            const a=element("a",""," View release");a.href=update.url;a.target="_blank";a.rel="noopener";status.append(a);
            if (repo.value==="aadilchallawala-cloud/diff-chat") status.append(" For a pipx install, run ",element("code","","pipx upgrade diff-chat"),".");
          }
        } catch (error) {status.textContent="";throw error;}
      });
      check.disabled=!repo.value;
      actions(releases,check);
    }
    const slug=desktop?.checkForUpdates ? "aadilchallawala-cloud/diff-chat" : window.diffSettings.repository;
    if (slug) {
      const link=element("a","settings-action","View on GitHub");
      link.href="https://github.com/"+slug;link.target="_blank";link.rel="noopener";actions(group("Project"),link);
    }
    const credits=group("Credits");hint(credits,"Icons by Lucide. Type by IBM Plex. The characters are original art for diff.");
  }
  const renderers={General:general,Models:modelSettings,Conversation:conversation,Memory:memory,Usage:usageSettings,Data:dataSettings,Shortcuts:shortcuts,About:about};
  async function render() {
    const version=++sectionVersion;
    if(sectionPicker.value!==currentSection){sectionPicker.value=currentSection;sectionPicker.setAttribute("aria-label","Settings section");}
    byId("settings-heading").textContent=currentSection; pane.replaceChildren();pane.scrollTop=0;errorNode.textContent="";
    for (const button of nav.querySelectorAll("button"))button.setAttribute("aria-current",String(button.textContent===currentSection));
    try {await renderers[currentSection](version);}catch(error){if(version===sectionVersion)showError(error);}
  }
  async function open(section="General") {
    currentSection=sections.includes(section)?section:"General";
    if(!dialog.open)dialog.showModal();
    try {await initial;await writes;await fetchSettings();await render();}catch(error){showError(error);}
  }
  for(const section of sections)nav.append(action(section,()=>{currentSection=section;return render();},"settings-tab"));
  window.openDiffSettings=open;byId("open-settings").onclick=()=>open();
  document.addEventListener("diff:connections", event => {
    snapshot = event.detail;
    if (dialog.open && currentSection === "Models") {
      for (const section of pane.querySelectorAll("[data-participant]")) {
        const item = snapshot[section.dataset.participant];
        if (item) section.querySelector(".settings-hint").textContent = [item.hint, item.version].filter(Boolean).join(" · ");
      }
    }
  });
  byId("connections-panel").addEventListener("close", async () => {
    if (!dialog.open || currentSection !== "Models") return;
    await render();
    pane.querySelector('[aria-haspopup="dialog"]')?.focus({preventScroll:true});
  });
  byId("settings-close").onclick=()=>dialog.close();
  dialog.addEventListener("click",event=>{
    if(event.target!==dialog)return;
    const r=dialog.getBoundingClientRect();
    if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)dialog.close();
  });
  document.addEventListener("keydown",event=>{
    if((event.metaKey||event.ctrlKey)&&event.key===","&&!event.isComposing){event.preventDefault();open();}
  });
  function notifyFinished(event) {
    if(!window.diffSettings?.notify_background || (document.hasFocus()&&!document.hidden))return;
    if(window.diffNative?.notifyFinished)window.diffNative.notifyFinished().catch(()=>{});
    else if(window.Notification && Notification.permission==="granted") {
      try {new Notification("diff",{body:"Your conversation has a new reply.",tag:"diff-"+event.detail.chatId});} catch {}
    }
  }
  document.addEventListener("transcript:turn-finished", notifyFinished);
  document.addEventListener("diff:background-finished", notifyFinished);
  function installRoles() {
    const here=chat?.id;
    if(!here)return;
    for (const [p,n] of providerOptions()) {
      const section=document.querySelector(".model-section."+p);
      if (!section) continue;
      section.querySelector(".chat-role")?.remove();
      const wrap=element("div","chat-role");
      const choice=roles(wrap,"Role",chat.roles?.[p],async role=>{
        if(chat?.id!==here)throw Error("This chat is no longer open.");
        const updated=await api("/api/chats/"+here+"/details",{roles:{[p]:role}},"PATCH");
        if(chat?.id===here)chat.roles=updated.roles;
      });
      choice.setAttribute("aria-label",n+" role");
      section.querySelector(".account-usage")?.before(wrap);
    }
  }
  document.addEventListener("transcript:chat-opened", installRoles);
  document.addEventListener("transcript:turn-finished", installRoles);
  async function refreshLibrary() {
    const state=await api("/api/state");chatList=state.chats;renderChatList();
  }
  window.refreshDiffLibrary=refreshLibrary;
})();
