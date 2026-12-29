(() => {
  "use strict";
  const page = document.getElementById("page-todo");
  if (!page) return;
  const models = ["Goth", "MILF", "Korčuliarka"];
  const make = (tag, cls, value) => {
    const el = document.createElement(tag); if (cls) el.className = cls;
    if (value !== undefined) el.textContent = value; return el;
  };
  const button = (label, cls, fn) => {const el=make("button", cls, label);el.type="button";el.addEventListener("click",fn);return el;};
  const heading = make("div", "model-notes-heading");
  heading.append(make("h1", "", "To-do list"), make("p", "", "Vyber modelku a píš si poznámky. Ukladajú sa automaticky."));
  const tabs=make("div","model-note-tabs"); tabs.setAttribute("role","group");tabs.setAttribute("aria-label","Modelka");
  const panel=make("section","model-note-panel");
  const toolbar=make("div","model-note-toolbar");const name=make("label","model-note-name",models[0]);name.htmlFor="model-note-text";
  const indicator=make("span","model-note-status","Načítavam…");indicator.setAttribute("role","status");indicator.setAttribute("aria-live","polite");
  const retry=button("Skúsiť znova","todo-btn",()=>{if(!loaded)void load();else void save(current);});retry.hidden=true;
  toolbar.append(name,indicator,retry);
  const editor=make("textarea","model-note-text");editor.id="model-note-text";editor.maxLength=20000;editor.rows=17;editor.disabled=true;editor.placeholder="Napíš si sem poznámky, nápady alebo zoznam toho, čo chceš spraviť…";
  panel.append(toolbar,editor);
  const legacy=make("details","model-notes-legacy");legacy.hidden=true;
  const legacySummary=make("summary","","Staršie úlohy");const legacyPage=make("div","model-notes-legacy-page");legacyPage.id="todo-legacy-page";
  legacy.append(legacySummary,legacyPage);
  page.append(heading,tabs,panel,legacy);
  const drafts=Object.fromEntries(models.map(m=>[m,{text:"",revision:0,dirty:false,saving:false,error:"",timer:null}]));
  let current=models[0], loaded=false, loading=false;
  const tabButtons={};for(const model of models){const b=button(model,"model-note-tab",()=>switchTo(model));tabButtons[model]=b;tabs.append(b);}
  async function request(payload) {
    const auth=document.querySelector('meta[name="csrf-token"]')?.content?.trim()||"";
    if(!auth||auth.startsWith("__"))throw Error("Obnov stránku ReelStudio.");
    const options={method:payload?"POST":"GET",credentials:"same-origin",cache:"no-store",headers:{Accept:"application/json","X-ReelStudio-Token":auth}};
    if(payload){options.headers["Content-Type"]="application/json";options.body=JSON.stringify(payload);}
    const res=await fetch("/api/todo",options);let data;try{data=await res.json();}catch{throw Error("Poznámky nie sú dostupné. Skús znova.");}
    if(!res.ok)throw Error(data.error||"Poznámky nie sú dostupné. Skús znova.");return data;
  }
  function validNotes(data){return data&&data.notes&&models.every(m=>typeof data.notes[m]?.text==="string"&&Number.isSafeInteger(data.notes[m]?.revision)&&data.notes[m].revision>=0);}
  function syncStatus(){
    const d=drafts[current];name.textContent=current;
    for(const m of models){const b=tabButtons[m],draft=drafts[m];b.classList.toggle("active",m===current);b.setAttribute("aria-pressed",String(m===current));b.textContent=m+(draft.dirty||draft.saving?" •":"");}
    if(!loaded){indicator.textContent=d.error||"Načítavam…";indicator.dataset.state=d.error?"error":"saving";retry.hidden=!d.error;return;}
    const state=d.error?"error":d.saving?"saving":d.dirty?"dirty":"saved";
    indicator.dataset.state=state;indicator.textContent=d.error||(d.saving?"Ukladám…":d.dirty?"Neuložené":"Uložené ✓");retry.hidden=!d.error;
  }
  function switchTo(model){
    if(model===current)return;
    const old=current;current=model;editor.value=drafts[model].text;syncStatus();if(loaded){editor.focus();void save(old);}
  }
  async function load(){
    if(loading||loaded)return;loading=true;for(const m of models)drafts[m].error="";syncStatus();
    try{const data=await request({action:"read-notes"});if(!validNotes(data))throw Error("Neplatné údaje poznámok.");
      for(const m of models)Object.assign(drafts[m],data.notes[m]);loaded=true;editor.disabled=false;editor.value=drafts[current].text;
    }catch(e){for(const m of models)drafts[m].error=e.message||"Poznámky sa nepodarilo načítať.";}finally{loading=false;syncStatus();}
  }
  function schedule(model){const d=drafts[model];clearTimeout(d.timer);d.timer=setTimeout(()=>void save(model),500);}
  async function save(model){
    const d=drafts[model];clearTimeout(d.timer);d.timer=null;if(!loaded||!d.dirty||d.saving)return;
    const text=d.text, revision=d.revision;d.saving=true;d.error="";syncStatus();
    try{const data=await request({action:"save-note",model,text,expected_revision:revision});if(!validNotes(data)||data.notes[model].text!==text)throw Error("Uloženie sa nepodarilo overiť.");
      d.revision=data.notes[model].revision;d.dirty=d.text!==text;
    }catch(e){d.error=e.message||"Poznámku sa nepodarilo uložiť.";d.dirty=true;}
    finally{d.saving=false;syncStatus();if(d.dirty&&!d.error)schedule(model);}
  }
  editor.addEventListener("input",()=>{if(!loaded)return;const d=drafts[current];d.text=editor.value;d.dirty=true;d.error="";syncStatus();schedule(current);});
  editor.addEventListener("blur",()=>void save(current));
  // Prevent a refresh or closing the tab from silently losing text not yet acknowledged by the server.
  window.addEventListener("beforeunload",e=>{if(models.some(m=>drafts[m].dirty||drafts[m].saving)){e.preventDefault();e.returnValue="";}});
  async function checkLegacy(){try{const data=await request();legacy.hidden=!Array.isArray(data.items)||!data.items.length;}catch{legacy.hidden=false;}}
  const activate=()=>{if(location.hash==="#todo"){if(!loaded)void load();void checkLegacy();}else if(loaded){for(const m of models)void save(m);}};
  window.addEventListener("hashchange",activate);syncStatus();activate();
})();

(() => {
  "use strict";
  const page = document.getElementById("todo-legacy-page");
  if (!page) return;
  const models = ["Goth", "MILF", "Korčuliarka"], types = ["Post", "Story", "Reel", "Hovoriace"];
  const priorities = ["Nízka", "Normálna", "Vysoká"], statuses = ["Plánované", "Rozpracované", "Hotové"];
  const fields = ["model", "type", "title", "notes", "priority", "status", "due"];
  const make = (tag, cls, value) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (value !== undefined) node.textContent = value;
    return node;
  };
  const button = (label, cls, fn) => {
    const b = make("button", cls, label); b.type = "button"; b.addEventListener("click", fn); return b;
  };
  const select = (name, choices, first) => {
    const s = make("select", "todo-select"); s.name = name;
    if (first) { const opt = make("option", "", first); opt.value = ""; s.append(opt); }
    for (const value of choices) { const opt = make("option", "", value); opt.value = value; s.append(opt); }
    return s;
  };
  const labeled = (label, input) => { const n = make("label", "todo-field"); n.append(make("span", "", label), input); return n; };
  const title = make("div", "todo-heading");
  const heading = make("div");
  heading.append(make("h1", "", "To-do list"), make("p", "", "Nápady na obsah pre modelky, poznámky a priority. Všetko sa ukladá lokálne."));
  title.append(heading);
  const openButton = button("+ Pridať úlohu", "todo-btn todo-primary", () => edit(null));
  title.append(openButton); page.append(title);
  const ideas = make("details","todo-ideas");
  const ideaSummary=make("summary","","Vzorové nápady");
  const ideaButtons=make("div","todo-idea-buttons");
  const examples=[
    {model:"Goth",type:"Post",title:"Goth – detail outfitu",notes:"Vyskúšať tmavé vrstvy a nenápadný detail doplnku."},
    {model:"Goth",type:"Story",title:"Goth – večerná ulica",notes:"Námet: mestské svetlá, kontrast a jesenná atmosféra."},
    {model:"MILF",type:"Post",title:"MILF – lifestyle portrét",notes:"Prirodzené denné svetlo, útulné prostredie."},
    {model:"MILF",type:"Story",title:"MILF – ranný moment",notes:"Káva, bežný outfit, prirodzená nálada."},
    {model:"Korčuliarka",type:"Post",title:"Korčuliarka – portrét pri ľade",notes:"Športový outfit, detail korčúľ."},
    {model:"Korčuliarka",type:"Reel",title:"Korčuliarka – tréningový zostrih",notes:"Krátky záber z rozjazdu, otočky a zakončenia."}
  ];
  for (const example of examples) ideaButtons.append(button(example.title,"todo-btn",()=>edit(null,example)));
  ideas.append(ideaSummary,make("p","","Kliknutím otvoríš nápad na úpravu. Do zoznamu sa pridá až po uložení."),ideaButtons);
  page.append(ideas);

  const filters = make("div", "todo-filters");
  const modelFilter = select("filter-model", models, "Všetky modelky");
  const typeFilter = select("filter-type", types, "Všetky typy");
  const priorityFilter = select("filter-priority", priorities, "Všetky priority");
  const statusFilter = select("filter-status", statuses, "Všetky stavy");
  const search = make("input", "todo-search"); search.type = "search"; search.placeholder = "Hľadať nápad alebo poznámku"; search.setAttribute("aria-label", "Hľadať úlohy");
  for (const [label, element] of [["Modelka", modelFilter], ["Typ", typeFilter], ["Priorita", priorityFilter], ["Stav", statusFilter]]) {
    element.setAttribute("aria-label", label);
    element.addEventListener("change", render);
  }
  search.addEventListener("input", render);
  filters.append(modelFilter, typeFilter, statusFilter, priorityFilter, search, button("Obnoviť", "todo-btn", refresh));
  page.append(filters);
  const summary = make("div", "todo-summary"); summary.setAttribute("aria-live", "polite"); page.append(summary);
  const error = make("p", "todo-error"); error.hidden = true; error.setAttribute("role", "alert"); page.append(error);
  const list = make("div", "todo-list"); page.append(list);

  let items = [], editing = null, busy = false, loaded = false;
  function showError(err) { error.textContent = err || ""; error.hidden = !err; }
  function token() {
    return document.querySelector('meta[name="csrf-token"]')?.content?.trim() || "";
  }
  async function request(payload) {
    const auth = token();
    if (!auth || auth.startsWith("__")) throw new Error("Obnov stránku ReelStudio.");
    const headers = { Accept: "application/json", "X-ReelStudio-Token": auth };
    const options = { method: payload ? "POST" : "GET", headers, credentials: "same-origin", cache: "no-store" };
    if (payload) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(payload);
    }
    const response = await fetch("/api/todo", options);
    let data;
    try { data = await response.json(); } catch (_) { throw new Error("To-do list nie je dostupný. Skús obnoviť."); }
    if (!response.ok || !Array.isArray(data.items)) throw new Error(data.error || "To-do list nie je dostupný.");
    items = data.items; loaded = true;
  }
  async function refresh() {
    if (busy) return;
    busy = true; showError("");
    try { await request(); render(); }
    catch (e) { showError(e.message); if (!loaded) summary.textContent = "Nepodarilo sa načítať úlohy."; }
    finally { busy = false; }
  }
  async function change(payload) {
    if (busy) return false;
    busy = true; showError("");
    try { await request(payload); render(); return true; }
    catch (e) { showError(e.message); return false; }
    finally { busy = false; }
  }
  function itemFields(row) { return Object.fromEntries(fields.map(key => [key, row[key]])); }
  function editPayload(row, item) {
    return {action:"update", id:row.id, expected_updated_at:row.updated_at, item};
  }
  function badge(text, variant) { return make("span", "todo-badge " + variant, text); }
  function render() {
    const query = search.value.toLocaleLowerCase("sk").trim();
    const priority = {"Vysoká": 0, "Normálna": 1, "Nízka": 2};
    const shown = items.filter(row =>
      (!modelFilter.value || row.model === modelFilter.value) &&
      (!typeFilter.value || row.type === typeFilter.value) &&
      (!priorityFilter.value || row.priority === priorityFilter.value) &&
      (!statusFilter.value || row.status === statusFilter.value) &&
      (!query || [row.title,row.notes,row.model,row.type].some(v => String(v).toLocaleLowerCase("sk").includes(query)))
    ).sort((a,b) => (a.status==="Hotové")-(b.status==="Hotové") ||
      (priority[a.priority]??3)-(priority[b.priority]??3) ||
      (a.due||"9999").localeCompare(b.due||"9999") || b.updated_at.localeCompare(a.updated_at));
    const remaining = items.filter(x => x.status !== "Hotové").length;
    summary.textContent = "Otvorené: " + remaining + "   •   Hotové: " + (items.length-remaining) + "   •   Zobrazené: " + shown.length;
    list.replaceChildren();
    if (!shown.length) {
      list.append(make("p","todo-empty",items.length ? "Žiadne úlohy nezodpovedajú filtru." : "Zatiaľ žiadne úlohy. Pridaj prvý nápad."));
      return;
    }
    for (const row of shown) {
      const card = make("article", "todo-card" + (row.status==="Hotové" ? " todo-done-card" : ""));
      const left = make("div", "todo-content");
      const labels = make("div", "todo-badges");
      labels.append(badge(row.model, "todo-model-" + Math.max(0,models.indexOf(row.model))),
        badge(row.type, "todo-neutral"),
        badge(row.priority, "todo-priority-" + Math.max(0,priorities.indexOf(row.priority))),
        badge(row.status, "todo-state-" + Math.max(0,statuses.indexOf(row.status))));
      if (row.due) labels.append(badge("Termín: " + row.due.split("-").reverse().join("."), "todo-neutral"));
      left.append(labels, make("h3", "", row.title));
      if (row.notes) left.append(make("p", "todo-notes", row.notes));
      const actions = make("div", "todo-actions");
      actions.append(button("Upraviť", "todo-btn", () => edit(row)),
        button(row.status==="Hotové" ? "Znovu otvoriť" : "Označiť hotové", "todo-btn todo-success", async () => {
          const status = row.status==="Hotové" ? "Plánované" : "Hotové";
          if (window.confirm("Zmeniť stav úlohy na „" + status + "“?")) await change(editPayload(row,{...itemFields(row),status}));
        }),
        button("Odstrániť", "todo-btn todo-danger", async () => {
          if (window.confirm("Odstrániť túto úlohu zo zoznamu? Žiadne fotky ani videá sa nevymažú.")) {
            await change({action:"delete",id:row.id,expected_updated_at:row.updated_at});
          }
        }));
      card.append(left, actions); list.append(card);
    }
  }

  const editor = make("dialog", "todo-dialog");
  const form = make("form","todo-form");
  const editorTitle = make("h2", "", "Nová úloha");
  form.append(editorTitle);
  const titleInput = make("input"); titleInput.name="title"; titleInput.required=true; titleInput.maxLength=180; titleInput.placeholder="Napr. Goth – ranné selfie";
  const notes = make("textarea"); notes.name="notes"; notes.maxLength=3000; notes.rows=4; notes.placeholder="Čo vytvoriť, odkazy či nápady...";
  const modalModel=select("model",models), modalType=select("type",types);
  const modalPriority=select("priority",priorities), modalStatus=select("status",statuses);
  const due = make("input"); due.type="date"; due.name="due";
  const grid=make("div","todo-form-grid");
  grid.append(labeled("Modelka",modalModel), labeled("Typ obsahu",modalType), labeled("Priorita",modalPriority), labeled("Stav",modalStatus), labeled("Termín (voliteľné)",due));
  form.append(labeled("Názov / nápad",titleInput), grid, labeled("Poznámky",notes));
  const editorError=make("p","todo-error"); editorError.hidden=true; editorError.setAttribute("role","alert"); form.append(editorError);
  const controls=make("div","todo-editor-actions");
  const save=make("button","todo-btn todo-primary","Uložiť úlohu"); save.type="submit";
  controls.append(button("Zrušiť","todo-btn",()=>editor.close()),save);
  form.append(controls); editor.append(form); page.append(editor);
  function edit(row, example=null) {
    if (busy) return;
    editing=row;
    editorTitle.textContent=row ? "Upraviť úlohu":"Nová úloha";
    const source=row || { model:modelFilter.value||models[0], type:typeFilter.value||types[0], title:"",notes:"",priority:"Normálna",status:"Plánované",due:"",...(example||{}) };
    for (const key of fields) form.elements[key].value=source[key]||"";
    editorError.hidden=true;
    editor.showModal();
    titleInput.focus();
  }
  form.addEventListener("submit",async event=>{
    event.preventDefault();
    if (busy) return;
    const values=Object.fromEntries(fields.map(key=>[key,form.elements[key].value]));
    if (!window.confirm(editing ? "Uložiť zmeny tejto úlohy?" : "Pridať túto úlohu do zoznamu?")) return;
    save.disabled=true;
    const ok=await change(editing ? editPayload(editing,values) : {action:"add",item:values});
    save.disabled=false;
    if (ok) { editor.close(); editing=null; }
    else { editorError.textContent=error.textContent||"Úlohu sa nepodarilo uložiť."; editorError.hidden=false; }
  });
  const activate=()=>{ if (location.hash==="#todo") { render(); void refresh(); } };
  window.addEventListener("hashchange",activate);
  activate();
})();
