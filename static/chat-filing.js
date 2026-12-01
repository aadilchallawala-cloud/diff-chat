"use strict";

(() => {
  const dialog=element("dialog","filing-dialog");
  const title=element("h2"), description=element("p"), field=element("input");
  title.id="filing-heading";dialog.setAttribute("aria-labelledby",title.id);
  const actions=element("div","dialog-actions"), cancel=element("button","","Cancel"), okay=element("button","settings-action");
  cancel.type=okay.type="button";actions.append(cancel,okay);dialog.append(title,description,field,actions);document.body.append(dialog);
  cancel.onclick=()=>dialog.close("cancel");okay.onclick=()=>dialog.close("accept");
  field.onkeydown=e=>{if(e.key==="Enter"&&!e.isComposing&&!okay.disabled){e.preventDefault();okay.click();}};
  function ask(label, text, action, mode, initial="") {
    if(dialog.open)return Promise.resolve(null);
    title.textContent=label;description.textContent=text;description.hidden=!text;okay.textContent=action;
    field.hidden=mode==="none";field.value=mode==="edit"?initial:"";field.setAttribute("aria-label",label);
    const check=()=>{okay.disabled=mode==="confirm"?field.value!==initial:mode==="edit"?!field.value.trim():false;};
    field.oninput=check;check();dialog.returnValue="cancel";dialog.showModal();
    if(field.hidden)cancel.focus();else{field.focus();field.select();}
    return new Promise(resolve=>dialog.addEventListener("close",()=>resolve(dialog.returnValue==="accept"?(mode==="edit"?field.value.trim():true):null),{once:true}));
  }
  window.diffConfirm=(label,text,action,typed)=>ask(label,text,action,typed?"confirm":"none",typed);
  window.checkUsageBudget=async providers=>{
    if(!window.diffSettings?.usage_warning)return true;
    try {
      const data=await api("/api/usage/estimate",{replies:providers.filter(p=>models.includes(p))});
      if(!data.warnings.length)return true;
      const text=data.warnings.map(item=>item.remaining===0?`${names[item.provider]} has no 5-hour plan allowance remaining.`:
        `${names[item.provider]} may use about ${number.format(item.fraction)}% of its remaining 5-hour allowance, based on recent replies.`).join(" ");
      return Boolean(await window.diffConfirm("Continue this action?",text,"Continue"));
    } catch(error) {feedback("Usage estimate unavailable. "+error.message);return true;}
  };

  const menu=element("div","chat-menu"); menu.setAttribute("popover","auto");menu.setAttribute("role","menu");menu.setAttribute("aria-label","Chat actions");document.body.append(menu);
  let previous,toastTimer;
  function report(error){feedback(error.message);}
  async function update(item,change) {
    const updated=await api("/api/chats/"+item.id+"/details",change,"PATCH");
    if(chat?.id===item.id) {chat=updated;renderTranscript();}
    await window.refreshDiffLibrary();
  }
  function notice(item,token) {
    document.querySelector(".filing-toast")?.remove();clearTimeout(toastTimer);
    const toast=element("div","filing-toast");toast.setAttribute("role","status");toast.append("Chat deleted");
    const undo=element("button","quiet-button","Undo");undo.type="button";toast.append(undo);document.body.append(toast);
    toastTimer=setTimeout(()=>toast.remove(),5000);
    undo.onclick=async()=>{
      clearTimeout(toastTimer);toast.remove();
      try{await api("/api/chats/"+item.id+"/restore",{token});await openChat(item.id);}catch(error){report(error);}
    };
  }
  function show(anchor,item,x,y) {
    if(menu.matches(":popover-open"))menu.hidePopover();
    previous=anchor;anchor.setAttribute("aria-expanded","true");menu.replaceChildren();
    const entries=[
      ["Rename",async()=>{const title=await ask("Rename chat","","Rename","edit",item.title);if(title)await update(item,{title});}],
      [item.pinned?"Unpin":"Pin",()=>update(item,{pinned:!item.pinned})],
      ["Delete",async()=>{const result=await api("/api/chats/"+item.id+"/delete",{});notice(item,result.token);if(chat?.id===item.id)await openChat();else await window.refreshDiffLibrary();}],
    ];
    for(const [name,run] of entries) {
      const b=element("button","",name);b.type="button";b.setAttribute("role","menuitem");
      b.onclick=async()=>{menu.hidePopover();try{await run();}catch(error){report(error);}};menu.append(b);
    }
    menu.showPopover();
    const rect=anchor.getBoundingClientRect();
    const left=Math.min(x??rect.left,window.innerWidth-menu.offsetWidth-8);
    const top=Math.max(4,Math.min(y??rect.bottom,window.innerHeight-menu.offsetHeight-8));
    menu.style.left=Math.max(4,left)+"px";menu.style.top=top+"px";menu.firstElementChild.focus();
  }
  menu.addEventListener("toggle",()=>{if(!menu.matches(":popover-open"))previous?.setAttribute("aria-expanded","false");});
  menu.onkeydown=e=>{
    const items=[...menu.children];let i=items.indexOf(document.activeElement);
    if(e.key==="ArrowDown")i=(i+1)%items.length;else if(e.key==="ArrowUp")i=(i-1+items.length)%items.length;
    else if(e.key==="Home")i=0;else if(e.key==="End")i=items.length-1;else if(e.key==="Escape"){menu.hidePopover();previous?.focus();return;}else return;
    e.preventDefault();items[i].focus();
  };
  window.addChatMenu=(row,item)=>{
    if(item.chars<0)return;
    const button=element("button","chat-menu-button");
    button.type="button";button.setAttribute("aria-label","Actions for "+item.title);button.setAttribute("aria-haspopup","menu");button.setAttribute("aria-expanded","false");
    button.innerHTML='<svg class="icon" aria-hidden="true"><use href="#i-more"/></svg>';
    button.onclick=e=>{e.stopPropagation();show(button,item);};
    row.oncontextmenu=e=>{e.preventDefault();show(button,item,e.clientX,e.clientY);};row.append(button);
  };
  renderChatList();
})();
