/* ReelStudio frontend. Provider calls are initiated only by explicit user actions. */
"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const imageModels = new Map([
    ["kie_gpt_image_26","GPT Image 2.6 Sunburst · KIE.AI"],
    ["kie_gpt_image_25","GPT Image 2.5 Sunburst · KIE.AI"],
    ["kie_seedream_55","Seedream 5.5 · KIE.AI"],
    ["kie_nano_banana_3","Nano Banana 3 · KIE.AI"],
    ["kie_ideogram_46_edit","Ideogram 4.6 Dev Edit · KIE.AI"]
  ]);
  const imageOptions = current => Array.from(imageModels,([key,label])=>option(key,label,current)).join("");
  function resolutionsFor(provider,format) {
    if(provider!=="kie_seedream_55")return ["2K","4K"];
    return format==="original"?["2K"]:["2K","3K"];
  }
  function priceLabel(provider,res,count=1,format='story') {
    if(provider==="kie_seedream_55")return ((res==="3K"?0.0854:0.0459)*count).toFixed(4)+" USD";
    if(provider==="kie_ideogram_46_edit")return ((res==="4K"?10:5)*count)+" kreditov · "+((res==="4K"?0.05:0.025)*count).toFixed(3)+" USD";
    const prices = provider==="kie_gpt_image_25" ? [0.05,0.08] : provider==="kie_nano_banana_3" ? [0.03,0.045] : null;
    if(provider==="kie_gpt_image_26" && ["story","post"].includes(format)) {
      const tokens=format==="post"?[3303,4690]:[1413,3336];
      return "≈ "+(tokens[res==="4K"?1:0]*0.000027*count).toFixed(3)+" USD + vstupy";
    }
    return prices ? (prices[res==="4K"?1:0]*count).toFixed(3)+" USD" : "podľa tokenov";
  }
  function kieCost(provider,res,count,format='story') {
    if(!count || !imageModels.has(provider))return "";
    return " "+imageModels.get(provider)+" ("+res+", "+count+"×) · "+priceLabel(provider,res,count,format)+".";
  }
  function updateFirstPrices(){
    const provider=$("first-image-provider").value;
    const field=$("first-kie-resolution");
    const sizes=resolutionsFor(provider,"story");
    const current=field.value || (dirtySettings.has("first_kie_resolution")?"2K":state.config.first_kie_resolution);
    const selected=sizes.includes(current)?current:"2K";
    if(field.dataset.model!==provider){
      field.innerHTML=sizes.map(v=>option(v,v+" · "+priceLabel(provider,v),selected)).join("");
      field.dataset.model=provider;
    }
    if(provider==="kie_ideogram_46_edit"){
      $("first-price-note").textContent="2K: 5 kreditov, 4K: 10 kreditov za obrázok. Prompt max. 5 000 znakov; referencie do 30 MB.";
      return;
    }
    if(provider==="kie_seedream_55"){
      $("first-price-note").textContent="Každá referencia môže mať najviac 10 MB. Pri 9:16 má 3K výstup 2160 × 3840 px. Seedream účtuje aj vstupné referencie; Tanec a pery pridáva zdrojovú snímku.";
      return;
    }
    $("first-price-note").textContent=provider==="kie_gpt_image_26"?"High · 9:16. Odhad za výstup bez vstupov. Za milión tokenov zaplatíš 4,50 USD za text, 7,20 USD za vstupné obrázky a 27 USD za výstup.":"Orientačná cena za jeden obrázok v USD.";
  }
  $("first-image-provider").addEventListener("change",()=>{
    dirtySettings.add("first_kie_resolution");
    updateFirstPrices();
  });
  const icon = (name, extra = "") => `<svg aria-hidden="true"${extra ? ` class="${extra}"` : ""}><use href="#i-${name}"/></svg>`;
  const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const state = { jobs: [], refs: [], config: {}, connection: {}, running: false, paused: false };
  const selected = new Set();
  const archiveSelection=new Set();
  let archiveBusy=false,archiveSignature="";
  const canArchiveJob=j=>j?.archive_eligible===true&&!j.archived_at&&!jobPending.has(String(j.id));
  const finishedSelected=new Set();
  let finishedDetailId="",finishedSignature="",finishedDetailNodes=null;
  const expanded = new Set();
  const jobPending = new Map(), recovering = new Set();
  const rowNodes = new Map();
  const dirtySettings = new Set();
  const localSources = new Map();
  const uploadQueue = [];
  let refNames = {};
  try { refNames = JSON.parse(localStorage.getItem("reelstudio.reference-names.v2") || "{}"); } catch { /* Storage can be unavailable. */ }
  if (!refNames || typeof refNames !== "object" || Array.isArray(refNames)) refNames = {};
  let page = "studio";
  let filter = "all";
  let search = "";
  let videoView = "cards", videoModelFilter="", videoSort="new", videoFocusId="", videoCardsSignature="", videoFilterSignature="", photoModelFilter="", photoFilterSignature="";
  try { if(localStorage.getItem("reelstudio.video-view")==="table")videoView="table"; }catch{}

  let online = false;
  let polling = false;
  let refreshAgain = false;
  let revision = 0;
  let uploading = false;
  let uploadTotal = 0;
  let uploadDone = 0;
  let frameJobId = null;
  let frameBusy = false;
  let frameVersion = 0;
  let frameSeeking = false;
  let confirmResolve = null;
  const frameVideo = $("frame-video");
  const ACTIVE = new Set(["queued", "analyzing", "image", "video"]);
  const FAILURE = new Set(["error", "partial", "uncertain", "bridge_stopped", "bridge_unconfirmed"]);
  const JOB_LABELS = {
    talk_review:["Hovoriace videá","warning"],
    needs_frame: ["Vyber snímku", "warning"], ready: ["Pripravené", "success"],
    queued: ["Vo fronte", "working"], analyzing: ["Analýza videa", "working"],
    image: ["Tvorba obrázka", "working"], video: ["Tvorba videa", "working"],
    bridge_pending: ["Vo fronte ChatGPT", "working"], done: ["Dokončené", "success"], partial: ["Čiastočne hotové", "warning"],
    bridge_stopped: ["Zastavené", "error"], bridge_unconfirmed: ["Neoverený stav", "warning"], bridge_finished: ["Hotové v tabuľke", "success"],
    review:["Čaká na úpravu","warning"], error: ["Chyba", "error"], paused: ["Pozastavené", "warning"], uncertain: ["Over odoslanie", "error"]
  };
  const VARIANT_LABELS = {
    bridge_unconfirmed:["Výsledok nepotvrdený","warning"],
    pending: ["Čaká", ""], bridge_pending: ["Čaká na ChatGPT", "working"], submitting: ["Odosielanie", "working"], running: ["Generuje sa", "working"],
    done: ["Hotové", "success"], error: ["Chyba", "error"], uncertain: ["Neisté odoslanie", "error"]
  };
  const settingFields = {
    first_image_provider:"first-image-provider", first_kie_resolution:"first-kie-resolution", unlimited:"unlimited", output_dir: "output-dir",
    video_profile:"video-profile", parallelism: "parallelism", allow_paid: "allow-paid", max_video_credits: "max-video-credits"
  };

  function csrfToken() {
    const metas = document.querySelectorAll('meta[name="csrf-token"],meta[name="reelstudio-token"],meta[name="reelstudio-csrf"],meta[name="reelstudio-csrf-token"]');
    for (const meta of metas) {
      const token = (meta.content || "").trim();
      if (token && !/^(?:__.*__|\{\{.*\}\}|%.*%)$/.test(token)) return token;
    }
    return "";
  }

  function safeMedia(value) {
    if (!value || typeof value !== "string") return "";
    try {
      const url = new URL(value, location.href);
      return url.origin === location.origin && url.pathname.startsWith("/files/") ? url.href : "";
    } catch { return ""; }
  }

  function errorText(error, fallback = "Požiadavku sa nepodarilo dokončiť.") {
    if (typeof error === "string" && error) return error;
    return error?.message || fallback;
  }

  async function api(path, { method = "GET", body, raw = false, contentType, timeout = 30000 } = {}) {
    if (state.version==="2.9.7" && ["/api/run","/api/retry"].includes(path)) {
      throw new Error("Pred generovaním cez KIE.AI reštartuj ReelStudio na verziu 2.9.9.");
    }
    const headers = { Accept: "application/json" };
    if (method !== "GET") {
      const token = csrfToken();
      if (!token) {
        $("security-banner").hidden = false;
        throw new Error("Chýba bezpečnostný token. Obnov stránku otvorenú cez lokálny server.");
      }
      headers["X-ReelStudio-Token"] = token;
      if (body !== undefined) headers["Content-Type"] = raw ? contentType || "application/octet-stream" : "application/json";
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    try {
      const response = await fetch(path, {
        method, headers, body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
        credentials: "same-origin", cache: "no-store", signal: controller.signal
      });
      const text = await response.text();
      let result;
      try { result = text ? JSON.parse(text) : {}; }
      catch { throw new Error(response.ok ? "Server nevrátil očakávané JSON dáta. Skontroluj verziu lokálneho servera." : `Lokálny server vrátil chybu ${response.status}.`); }
      if (!response.ok) {
        const error = new Error(errorText(result.error, `Požiadavka zlyhala (${response.status}).`));
        error.status = response.status;
        throw error;
      }
      return result;
    } catch (error) {
      if (error.name === "AbortError") throw new Error(method === "GET"
        ? "Lokálny server neodpovedá včas."
        : "Odpoveď neprišla včas. Server mohol zmenu prijať. Pred opakovaním obnov stav.");
      if (error instanceof TypeError) throw new Error("Spojenie s lokálnym serverom sa prerušilo. Over, či je stále spustený.");
      throw error;
    } finally { clearTimeout(timer); }
  }

  function toast(message, isError = false) {
    const element = document.createElement("div");
    element.className = `toast${isError ? " error" : ""}`;
    element.setAttribute("role", isError ? "alert" : "status");
    element.innerHTML = `${icon(isError ? "alert" : "check")}<span>${escape(message)}</span><button class="icon-button" aria-label="Zavrieť oznámenie">${icon("x")}</button>`;
    element.querySelector("button").onclick = () => element.remove();
    $("toast-region").append(element);
    while ($("toast-region").childElementCount > 4) $("toast-region").firstElementChild.remove();
    setTimeout(() => element.remove(), isError ? 16000 : 6500);
  }

  async function busyButton(button, task) {
    if (button?.dataset.busy === "true") return;
    if (button) { button.dataset.busy = "true"; button.classList.add("busy"); button.disabled = true; }
    try { return await task(); }
    catch (error) { toast(errorText(error), true); }
    finally {
      if (button) { delete button.dataset.busy; button.classList.remove("busy"); button.disabled = false; }
      renderControls();
    }
  }

  function disable(element, value) { if (element) element.disabled = !!value || element.dataset.busy === "true"; }
  function getJob(id) { return [...state.jobs,...(state.photos||[])].find((job) => String(job.id) === String(id)); }
  const modelStyles={normal:"Normálna",goth:"Goth",milf:"Milf",skater:"Korčuliarka"};
  const modelStyleOptions=()=>Object.entries(modelStyles).map(([k,label])=>option(k,label,"")).join("");
  function modelLabel(ref,job) {
    const style=job?.model_style || ref.model_style || "normal";
    return (modelStyles[style]||modelStyles.normal)+" · "+refName(ref);
  }
  function refName(ref) { return ref.display_name || refNames[String(ref.id)] || ref.name || "Referencia"; }
  function variants(job) { return Array.isArray(job.variants) ? job.variants : []; }
  function refExists(job) { return state.refs.some((ref) => String(ref.id) === String(job.ref_id)); }
  function started(job) {
    return ACTIVE.has(job.state) || ["done", "partial", "error", "uncertain", "paused"].includes(job.state)
      || !!job.generated_url || variants(job).some((variant) => variant.state !== "pending" || variant.job_id);
  }
  function hasUncertain(job) { return job.state === "uncertain" || variants(job).some((variant) => variant.state === "uncertain" || variant.state === "submitting"); }
  function attention(job) { return job.state==="review" || job.state === "paused" || FAILURE.has(job.state) || variants(job).some((variant) => ["error", "uncertain"].includes(variant.state)); }
  function ready(job) { return job.confirmed && refExists(job) && ["ready", "needs_frame", "queued", "paused"].includes(job.state) && !hasUncertain(job); }
  function editable(job) { return !started(job) && !jobPending.has(String(job.id)); }
  function frameEditable(job) { return !started(job) && !jobPending.has(String(job.id)); }
  function progress(job) { return Math.max(0, Math.min(100, Number(job.progress) || 0)); }
  function option(value, text, current) { return `<option value="${escape(value)}"${String(current) === String(value) ? " selected" : ""}>${escape(text)}</option>`; }
  function pill(stateName, map = JOB_LABELS) {
    const [label, kind] = map[stateName] || ["Neznámy stav", "warning"];
    return `<span class="pill ${kind}"><span class="status-dot"></span>${escape(label)}</span>`;
  }
  function time(seconds) {
    const value = Number.isFinite(Number(seconds)) ? Math.max(0, Number(seconds)) : 0;
    return `${String(Math.floor(value / 60)).padStart(2, "0")}꞉${String(Math.floor(value % 60)).padStart(2, "0")}`;
  }
  function seconds(value) { return `${(Number(value) || 0).toLocaleString("sk-SK", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} s`; }

  async function refresh({ notify = false } = {}) {
    if (polling) { refreshAgain = true; return; }
    polling = true;
    const requestRevision = revision;
    try {
      const data = await api("/api/state");
      if (data.csrf) {
        document.querySelector('meta[name="csrf-token"]').content = data.csrf;
        delete data.csrf;
      }
      if (!Array.isArray(data.jobs) || !Array.isArray(data.refs) || !data.config || typeof data.config !== "object") {
        throw new Error("Server nepodporuje nové dávkové rozhranie ReelStudio. Je potrebná verzia API 2.0.");
      }
      if (requestRevision !== revision) { refreshAgain = true; return; }
      Object.assign(state, data);
      const workspaceJobs=data.jobs.filter(j=>!j.archived_at);
      state.photos = workspaceJobs.filter(j=>j.kind==="image"); state.jobs = workspaceJobs.filter(j=>j.kind!=="image").map((job) => ({ ...job, ...(jobPending.get(String(job.id))?.patch || {}) }));
      if(selectOnRefresh){
        photoSelection.clear();
        for(const j of state.photos)if(j.photo_batch===selectOnRefresh&&batchEligible(j))photoSelection.add(j.id);
        selectOnRefresh="";
      }
      state.connection = data.connection || {};
      online = true;
      $("offline-banner").hidden = true;
      $("security-banner").hidden = !!csrfToken();
      $("server-status").innerHTML = '<span class="status-dot green"></span>Lokálny server beží';
      $("app-version").textContent = String(data.version || "2.0");
      if(data.version==="2.9.7"){
        $("offline-banner").hidden=false;
        $("offline-banner").textContent="ReelStudio 2.9.7 ešte používa staré API. Pred generovaním reštartuj server na verziu 2.9.9.";
      }
      const ids = new Set(state.jobs.map((job) => String(job.id)));
      for (const id of selected) if (!ids.has(id)) selected.delete(id);
      for (const id of expanded) if (!ids.has(id)) expanded.delete(id);
      render();
      if (notify) toast("Stav pracovného priestoru je aktuálny.");
    } catch (error) {
      online = false;
      $("offline-banner").textContent = `${errorText(error)} Stránka skúsi spojenie obnoviť automaticky.`;
      $("offline-banner").hidden = false;
      $("server-status").innerHTML = '<span class="status-dot red"></span>Server nedostupný';
      renderControls();
      if (notify) toast(errorText(error), true);
    } finally {
      polling = false;
      if (refreshAgain) { refreshAgain = false; setTimeout(() => void refresh(), 0); }
    }
  }

  function render() {
    renderPhotos();
    renderSummary();
    renderSetup();
    renderJobs();
    if (page === "library") renderReferences();
    renderSettings();
    showKeyStatus();
    renderControls();
    talk.render();
    renderArchive();
  }

  function renderSummary() {
    const total = state.jobs.reduce((sum, job) => sum + (Number(job.count) || 1), 0);
    const done = state.jobs.reduce((sum, job) => sum + variants(job).filter((variant) => variant.state === "done").length, 0);
    const failed = state.jobs.reduce((sum, job) => sum + variants(job).filter((variant) => variant.state === "error").length, 0);
    const uncertain = state.jobs.reduce((sum, job) => sum + variants(job).filter((variant) => variant.state === "uncertain").length, 0);
    const active=state.jobs.filter(j=>ACTIVE.has(j.state)||j.state==="bridge_pending").length;
    const queued=state.jobs.filter(isPendingVideo), waiting=queued.filter(j=>!j.confirmed).length;
    $("stat-jobs").textContent=queued.length;
    $("stat-jobs-note").textContent=waiting?`${waiting} čaká na snímku`:"Pracovné dávky";
    $("stat-approval").textContent=active;
    $("stat-done").textContent=state.jobs.filter(isFinishedVideo).length;
    $("stat-done-note").textContent=`${done} / ${total} hotových variantov`;
    $("stat-errors").textContent = state.jobs.filter(attention).length;
    $("stat-errors-note").textContent = failed || uncertain ? `Zlyhané varianty ${failed} · neisté ${uncertain}` : state.jobs.some(attention) ? "Otvor detaily označených videí" : "Žiadne chyby v dávke";
    $("nav-job-count").textContent = state.jobs.length;
    $("nav-ref-count").textContent = state.refs.length;
    $("batch-count").textContent = state.jobs.length;
    $("filter-all").textContent = state.jobs.length;
    $("filter-ready").textContent = state.jobs.filter(ready).length;
    $("filter-pending").textContent=queued.length;
    $("filter-active").textContent = active;
    $("filter-attention").textContent = state.jobs.filter((job) => attention(job) || !job.confirmed || !refExists(job)).length;
    $("filter-done").textContent = state.jobs.filter((job) => ["done","bridge_finished"].includes(job.state)).length;
  }

  const museRate=6;
  function backendChoice(){return $("studio-video-backend").value==="muse"?"muse":"bridge";}
  function videoBackend(job){return job?.video_backend || (job?.bridge_batch_id||job?.video_profile||!["ready","needs_frame"].includes(job?.state)?"bridge":backendChoice());}
  function museAuthRetry(job){const bad=variants(job).filter(v=>v.muse_terminal);return videoBackend(job)==="muse"&&bad.length===1&&bad[0].state==="error"&&!bad[0].job_id&&!bad[0].output_url&&["Muse odmietlo požiadavku (401).","api.kie.ai - HTTP 401"].includes(bad[0].error);}
  function museSeconds(job){const n=Number(job.duration);return Number.isFinite(n)&&n>=4&&n<=30?Math.round(n):0;}
  function museCredits(job,all=false){return museRate*museSeconds(job)*(all?Number(job.count)||1:variants(job).filter(v=>v.state!=="done"&&!v.job_id&&!v.muse_terminal&&!['uncertain','submitting'].includes(v.state)).length);}
  function musePrice(job,all=false){const secs=museSeconds(job);return secs?`${museCredits(job,all)} kreditov · $${(museCredits(job,all)*.005).toFixed(2)} (${secs} s/výstup)` : job.duration?"Muse: zdroj 4–30 s":"Muse: čaká na dĺžku";}
  function canRoute(job){if(job.speech)return videoBackend(job)==="bridge"&&job.mode==="standard"&&!!state.voices?.[job.speech.profile+":"+job.speech.lang];return videoBackend(job)==="muse"?!!museSeconds(job)&&!!state.config.kie_set&&!variants(job).some(v=>v.muse_terminal):!!state.bridge_ready&&videoProfileAvailable(job);}
  function videoProfile(job) { return job?.video_profile || state.config.video_profile || "main"; }
  function videoProfileLabel(job) { return videoProfile(job)==="p2"?"Druhý profil":"Hlavný profil"; }
  function videoProfileAvailable(job) { return videoBackend(job)==="muse" || videoProfile(job)!=="p2" || !!state.bridge_profile2_ready; }

  function renderSetup() {
    const config = state.config;
    const connection = state.connection;
    const missing = [];
    if (!config.first_image_provider) missing.push("model úvodného obrázka");
    else if (!config.kie_set) missing.push("KIE.AI API kľúč");
    if (backendChoice()==="bridge"&&!state.bridge_ready) missing.push("mostík do ChatGPT");
    if (backendChoice()==="bridge"&&config.video_profile==="p2" && !state.bridge_profile2_ready) missing.push("overenie druhého profilu ChatGPT");
    if (!config.allow_paid) missing.push("povolenie plateného generovania");
    const complete = !missing.length;
    $("setup-strip").classList.toggle("complete", !!complete);
    $("setup-title").textContent = complete ? "Pripojenia sú pripravené na tvorbu" : missing.length ? "Dokonči prípravu štúdia" : "Higgsfield vyžaduje pozornosť";
    $("setup-description").textContent = missing.length ? `Doplň ${missing.join(", ")}.` : connection.reason || "Pridaj referencie a schváľ snímky. Generovanie sa spustí až na tvoj pokyn.";
    $("setup-link").innerHTML = `${complete ? "Spravovať nastavenia" : "Nastaviť pripojenia"}${icon("arrow")}`;
  }

  function isPendingVideo(job){return !isFinishedVideo(job)&&!ACTIVE.has(job.state)&&job.state!=="bridge_pending"&&!attention(job)}
  function visibleJobs() {
    const ordered=[...state.jobs];
    if(videoSort==="new")ordered.reverse();
    else if(videoSort==="name")ordered.sort((a,b)=>String(a.name).localeCompare(String(b.name),"sk"));
    return ordered.filter((job) => {
      const matches = (!videoModelFilter || String(job.ref_id||"")===videoModelFilter) && (!search || String(job.name).toLocaleLowerCase("sk").includes(search));
      if (!matches) return false;
      if (filter === "ready") return ready(job);
      if(filter==="pending")return isPendingVideo(job);
      if (filter === "active") return ACTIVE.has(job.state) || job.state === "bridge_pending";
      if (filter === "attention") return attention(job) || !job.confirmed || !refExists(job);
      if (filter === "done") return ["done","bridge_finished"].includes(job.state);
      return true;
    });
  }

  function modelFilters(){
    const signature=JSON.stringify(state.refs.map(r=>[String(r.id),refName(r)]));
    if(videoFilterSignature!==signature){
      videoFilterSignature=signature;
      if(videoModelFilter&&!state.refs.some(r=>String(r.id)===videoModelFilter))videoModelFilter="";
      $("video-model-filter").innerHTML=option("","Všetky modelky",videoModelFilter)+state.refs.map(r=>option(String(r.id),refName(r),videoModelFilter)).join("");
    }
    if(photoFilterSignature!==signature){
      photoFilterSignature=signature;
      if(photoModelFilter&&!state.refs.some(r=>String(r.id)===photoModelFilter))photoModelFilter="";
      $("photo-model-filters").innerHTML=[{id:"",name:"Všetky modelky"},...state.refs.map(r=>({id:String(r.id),name:refName(r)}))].map(r=>`<button class="btn ${r.id===photoModelFilter?"active":""}" type="button" data-photo-model="${escape(r.id)}" aria-pressed="${r.id===photoModelFilter}">${escape(r.name)}</button>`).join("");
    }
  }
  function syncModelChips(){
    $("photo-model-filters").querySelectorAll("[data-photo-model]").forEach(b=>{const active=b.dataset.photoModel===photoModelFilter;b.classList.toggle("active",active);b.setAttribute("aria-pressed",String(active));});
  }
  const filteredPhotoJobs=()=> (state.photos||[]).filter(j=>!photoModelFilter||String(j.ref_id||"")===photoModelFilter);
  function renderVideoCards(jobs){
    modelFilters();
    const grid=$("video-card-grid"),layout=$("video-editor-layout");
    layout.classList.toggle("card-mode",videoView==="cards");layout.classList.toggle("table-mode",videoView==="table");
    layout.hidden=!jobs.length;
    $("video-view-cards").setAttribute("aria-pressed",String(videoView==="cards"));$("video-view-table").setAttribute("aria-pressed",String(videoView==="table"));
    grid.hidden=videoView!=="cards";
    if(!jobs.some(j=>String(j.id)===videoFocusId))videoFocusId=String(jobs[0]?.id||"");
    for(const [id,nodes] of rowNodes){nodes.row.classList.toggle("card-focused",id===videoFocusId);nodes.detailRow.classList.toggle("card-focused",id===videoFocusId);}
    $("video-detail-label").textContent=jobs.find(j=>String(j.id)===videoFocusId)?.name||"Vyber video";
    const chosen=filter==="done"?finishedSelected.size:selected.size;
    $("video-card-selection").textContent=chosen+" vybraných";
    $("video-clear-selection").disabled=!(selected.size||finishedSelected.size);
    const chosenJobs=jobs.filter(j=>selected.has(String(j.id)));
    const remove=$("video-remove-selected");
    remove.textContent="Odobrať označené ("+chosenJobs.length+")";
    remove.disabled=archiveBusy||!online||!csrfToken()||!chosenJobs.length||chosenJobs.some(j=>!canArchiveJob(j));
    remove.title=chosenJobs.some(j=>!canArchiveJob(j))?"Niektoré označené úlohy sa spracúvajú alebo čakajú v lokálnom rade.":"Skryť označené videá do obnoviteľného archívu";
    const selectable=filter==="done"?visibleJobs().filter(isFinishedVideo):jobs;
    const selection=filter==="done"?finishedSelected:selected;
    $("video-select-visible").disabled=!selectable.length;
    $("video-select-visible").textContent=selectable.length&&selectable.every(j=>selection.has(String(j.id)))?"Zrušiť zobrazený výber":"Označiť všetky";
    const signature=JSON.stringify([jobs.map(j=>[j.id,j.name,j.ref_id,j.frame_url,j.source_url,j.state,j.progress,j.mode,j.count,j.confirmed,j.stage,j.error,j.bridge_provider_status,variants(j).filter(v=>v.state==="done").length]),state.refs.map(r=>[r.id,refName(r)]),[...selected],videoFocusId]);
    if(signature===videoCardsSignature)return;
    videoCardsSignature=signature;
    const focused=document.activeElement?.closest?.("[data-video-card]");
    const restore=focused&&grid.contains(focused)?[focused.dataset.videoCard,document.activeElement?.dataset.cardRole]:null;
    grid.innerHTML=jobs.map(j=>{
      const id=String(j.id),thumb=safeMedia(j.frame_url),source=safeMedia(j.source_url),preview=thumb||source,ref=state.refs.find(r=>String(r.id)===String(j.ref_id)),done=variants(j).filter(v=>v.state==="done").length;
      const active=videoFocusId===id,chosen=selected.has(id),status= rowNodes.get(id)?.row.querySelector(".job-status .pill")?.outerHTML||pill(j.state);
      return `<article data-video-card="${escape(id)}" class="video-summary-card ${chosen?"selected":""} ${active?"focused":""}"><div class="video-thumb-column"><button type="button" class="video-card-thumb" data-card-role="preview" ${preview?`data-preview-url="${escape(preview)}"`:""} aria-label="Náhľad ${escape(j.name)}" title="Podrž kurzor pre väčší náhľad">${thumb?`<img loading="lazy" src="${escape(thumb)}" alt="">`:icon("film")}<span class="mini-play">▶</span></button><span class="video-duration">${j.duration?seconds(j.duration):"MP4"}</span></div><div class="video-card-copy"><label class="video-card-select"><input data-card-selection data-card-role="select" type="checkbox" ${chosen?"checked":""} aria-label="Vybrať ${escape(j.name)}"><span class="sr-only">Vybrať</span></label><strong title="${escape(j.name)}">${escape(j.name||"Video")}</strong><small>${escape(ref?refName(ref):"Bez modelky")}</small>${status}<small class="video-card-meta">${j.mode==="lip_sync_dance"?"Tanec a pery":"Štandardný"} · ${done}/${Number(j.count)||1} variantov</small><button type="button" class="btn btn-sm" data-card-open data-card-role="open" aria-controls="video-detail" aria-label="Otvoriť detail ${escape(j.name)}" aria-pressed="${active}">Otvoriť detail</button></div></article>`;
    }).join("");
    if(restore){const el=[...grid.querySelectorAll("[data-video-card]")].find(x=>x.dataset.videoCard===restore[0])?.querySelector(`[data-card-role="${restore[1]}"]`);if(el)el.focus({preventScroll:true});}
  }
  function setVideoView(value){videoView=value;try{localStorage.setItem("reelstudio.video-view",value)}catch{};renderJobs();}

  function buildRow(job) {
    const row = document.createElement("tr");
    row.className = "job-row";
    row.dataset.id = String(job.id);
    row.innerHTML = `<td class="check-cell"><input type="checkbox" data-field="selection"></td>
      <td><div class="source-cell"><button class="source-thumb" data-action="frame"></button><div class="source-info"><strong></strong><small></small></div></div></td>
      <td><div class="ref-select-wrap"><img alt="" hidden><select data-field="ref_id" aria-label="Referencia modelky"></select></div></td>
      <td><button type="button" class="studio-wear" aria-haspopup="dialog"><img alt=""><span></span><b aria-hidden="true">⌄</b></button><select hidden data-field="outfit" aria-label="Zdroj oblečenia"></select></td>
      <td><select data-field="mode" aria-label="Režim generovania"><option value="standard">Štandardný</option><option value="lip_sync_dance">Tanec a pery</option></select></td>
      <td><select data-field="count" aria-label="Počet variantov">${[1, 3, 5, 10].map((n) => option(n, `${n}×`, job.count)).join("")}</select></td>
      <td><button class="approval-btn" data-action="frame"></button><label class="grade-choice">Farby úvodu<select data-field="frame_look" aria-label="Farby úvodu"></select></label><button class="btn btn-primary grade-open" data-action="grade" hidden>Upraviť záber</button></td>
      <td class="job-status"></td>
      <td><button class="icon-button row-expand" data-action="expand" aria-expanded="false">${icon("chevron")}</button></td>`;
    const detailRow = document.createElement("tr");
    detailRow.className = "detail-row";
    detailRow.dataset.id = String(job.id);
    detailRow.hidden = true;
    const cell = document.createElement("td");
    cell.colSpan = 9;
    cell.className = "detail-cell";
    detailRow.append(cell);
    const nodes = { row, detailRow, signature: "", refsSignature: "", thumb: "" };
    rowNodes.set(String(job.id), nodes);
    return nodes;
  }

  function isFinishedVideo(job){
    return ["done","bridge_finished"].includes(job.state)&&variants(job).length>0&&variants(job).every(v=>v.state==="done");
  }
  function renderFinishedVideos(jobs){
    const wrapper=$("finished-videos"),grid=$("finished-grid"),panel=$("finished-detail-panel");
    const finishedIds=new Set(state.jobs.filter(isFinishedVideo).map(j=>String(j.id)));
    for(const id of finishedSelected)if(!finishedIds.has(id))finishedSelected.delete(id);
    const ids=new Set(jobs.map(j=>String(j.id)));
    const chosen=jobs.filter(j=>finishedSelected.has(String(j.id)));
    wrapper.hidden=!jobs.length;
    $("finished-count").textContent=jobs.length+" hotových";
    $("finished-select-all").checked=!!jobs.length&&chosen.length===jobs.length;
    $("finished-select-all").indeterminate=chosen.length>0&&chosen.length<jobs.length;
    $("finished-select-all").disabled=!jobs.length;
    $("finished-remove").textContent="Odobrať zo zoznamu ("+chosen.length+")";
    disable($("finished-remove"),!chosen.length||!online||!csrfToken()||archiveBusy||chosen.some(j=>!canArchiveJob(j)));
    const signature=JSON.stringify(jobs.map(j=>[j.id,j.name,j.generated_url,j.frame_url,j.count,j.desktop_files?.length,j.stage,finishedSelected.has(String(j.id)),finishedDetailId===String(j.id)]));
    if(signature!==finishedSignature){
      const x=grid.scrollLeft;finishedSignature=signature;
      grid.innerHTML=jobs.map(j=>{
        const id=String(j.id),thumb=safeMedia(j.generated_url)||safeMedia(j.frame_url),count=variants(j).length;
        return '<article class="finished-card" data-id="'+escape(id)+'"><div class="finished-card-media">'+(thumb?'<img loading="lazy" src="'+escape(thumb)+'" alt="Úvodná snímka">':'<div class="finished-placeholder">MP4</div>')+
         '<label class="finished-check"><input type="checkbox" data-finished-select aria-label="Vybrať '+escape(j.name)+'" '+(finishedSelected.has(id)?'checked':'')+'></label><span class="finished-badge">✓ Hotovo</span></div>'+
         '<div class="finished-card-body"><strong title="'+escape(j.name)+'">'+escape(j.name)+'</strong><small>'+count+' MP4'+(j.desktop_files?.length?' · Uložené':'')+'</small><button type="button" class="btn btn-sm" data-finished-detail>'+ (finishedDetailId===id?'Skryť detaily':'Detaily') +'</button>'+(j.bridge_batch_id?'<button type="button" class="btn btn-sm" data-action="recover-video">Overiť / stiahnuť MP4</button>':'')+'</div></article>';
      }).join("");
      grid.scrollLeft=x;
    }
    const show=ids.has(finishedDetailId)?jobs.find(j=>String(j.id)===finishedDetailId):null;
    panel.hidden=!show;
    if(show){
      if(panel.dataset.job!==finishedDetailId){panel.innerHTML='<div></div>';panel.dataset.job=finishedDetailId;panel.dataset.id=finishedDetailId;finishedDetailNodes={detailRow:panel,signature:""};}
      renderDetails(show,finishedDetailNodes);
    }else if(panel.dataset.job){panel.replaceChildren();delete panel.dataset.job;delete panel.dataset.id;finishedDetailNodes=null;}
  }
  async function archiveSelected(ids,button){
    ids=[...new Set(ids.map(String))];
    if(!ids.length||archiveBusy||!online||!csrfToken())return;
    if(ids.some(id=>!canArchiveJob(getJob(id))))return toast("Niektorá úloha sa spracúva alebo je v lokálnom rade. Nič sa nezmenilo.",true);
    if(!await confirmAction("Odobrať označené úlohy ("+ids.length+")?","Úlohy sa iba presunú do obnoviteľného archívu. Pôvodné médiá, hotové súbory, stav, záznamy aj ID zostanú zachované. Vzdialené úlohy sa nezrušia ani znovu nespustia.","Odobrať do archívu"))return;
    archiveBusy=true;
    await busyButton(button,async()=>{
      await api("/api/archive-jobs",{method:"POST",body:{ids}});
      for(const id of ids){selected.delete(id);finishedSelected.delete(id);photoSelection.delete(id);photoArchiveSelection.delete(id);expanded.delete(id);if(localSources.has(id)){URL.revokeObjectURL(localSources.get(id));localSources.delete(id)}}
      if(ids.includes(finishedDetailId))finishedDetailId="";
      if(ids.includes(videoFocusId))videoFocusId="";
      revision++;lastPhotos="";await refresh();toast("Presunuté do archívu: "+ids.length+". Obnovíš v Archíve.");
    });
    archiveBusy=false;renderJobs();photoBatchControls();renderArchive();
  }
  async function removeFinishedVideos(button){
    return archiveSelected(visibleJobs().filter(j=>isFinishedVideo(j)&&finishedSelected.has(String(j.id))).map(j=>String(j.id)),button);
  }
  function archivedJobs(){return Array.isArray(state.archived_jobs)?state.archived_jobs:[]}
  function renderArchive(){
    const rows=[...archivedJobs()].sort((a,b)=>(Number(b.archived_at)||0)-(Number(a.archived_at)||0));const ids=new Set(rows.map(j=>String(j.id)));
    for(const id of archiveSelection)if(!ids.has(id))archiveSelection.delete(id);
    $("archive-count").textContent=String(rows.length);
    const select=$("archive-select-all"),n=archiveSelection.size;
    select.checked=!!rows.length&&n===rows.length;select.indeterminate=n>0&&n<rows.length;select.disabled=!rows.length||archiveBusy;
    $("archive-dialog-count").textContent=rows.length+" úloh · "+n+" označených";
    const restore=$("archive-restore-selected");restore.textContent="Obnoviť označené ("+n+")";restore.disabled=!n||archiveBusy||!online||!csrfToken();
    const signature=JSON.stringify([rows,Array.from(archiveSelection),archiveBusy,online,!!csrfToken()]);if(signature===archiveSignature)return;archiveSignature=signature;
    $("archive-list").innerHTML=rows.length?rows.map(j=>{const id=String(j.id),ref=state.refs.find(r=>String(r.id)===String(j.ref_id));return `<article class="workspace-archive-row" data-archive-id="${escape(id)}"><label><input type="checkbox" data-archive-select ${archiveSelection.has(id)?"checked":""} ${archiveBusy?"disabled":""} aria-label="Vybrať ${escape(j.name)}"></label><div><strong>${escape(j.name||"Úloha")}</strong><small>${j.kind==="image"?"Fotka":"Video"} · ${escape(ref?refName(ref):"Bez modelky")} · ${escape(new Date(Number(j.archived_at)*1000).toLocaleString("sk-SK"))}</small>${j.stage?`<small>${escape(j.stage)}</small>`:""}</div>${pill(j.state)}<button class="btn btn-sm" type="button" data-archive-restore ${archiveBusy||!online||!csrfToken()?"disabled":""}>Obnoviť</button></article>`}).join(""):'<p class="muted archive-empty">Archív je prázdny.</p>';
  }
  async function restoreArchive(ids,button){
    ids=[...new Set(ids.map(String))];if(!ids.length||archiveBusy||!online||!csrfToken())return;
    archiveBusy=true;
    await busyButton(button,async()=>{await api("/api/restore-jobs",{method:"POST",body:{ids}});for(const id of ids)archiveSelection.delete(id);revision++;lastPhotos="";await refresh();toast("Obnovené úlohy: "+ids.length+". Generovanie sa nespustilo.")});
    archiveBusy=false;renderArchive();renderJobs();photoBatchControls();
  }
  function renderJobs() {
    const allVisible=visibleJobs();
    for(const job of state.jobs)if(isFinishedVideo(job))selected.delete(String(job.id));
    const jobs=allVisible.filter(j=>!isFinishedVideo(j));
    renderFinishedVideos(allVisible.filter(isFinishedVideo));
    const ids = new Set(state.jobs.map((job) => String(job.id)));
    for (const [id, nodes] of rowNodes) {
      if (!ids.has(id)) { nodes.row.remove(); nodes.detailRow.remove(); rowNodes.delete(id); }
      else { nodes.row.hidden = true; nodes.detailRow.hidden = true; }
    }
    let pointer = $("job-rows").firstElementChild;
    for (const job of jobs) {
      const id = String(job.id);
      const nodes = rowNodes.get(id) || buildRow(job);
      const row = nodes.row;
      row.hidden = false;
      if (row !== pointer) $("job-rows").insertBefore(row, pointer);
      pointer = row.nextElementSibling;
      if (nodes.detailRow !== pointer) $("job-rows").insertBefore(nodes.detailRow, pointer);
      pointer = nodes.detailRow.nextElementSibling;
      row.classList.toggle("selected", selected.has(id));
      const check = row.querySelector('[data-field="selection"]');
      check.checked = selected.has(id);
      check.setAttribute("aria-label", `Vybrať ${job.name}`);
      row.querySelector(".source-info strong").textContent = job.name || "Video";
      row.querySelector(".source-info strong").title = job.name || "";
      row.querySelector(".source-info small").textContent = `MP4${job.duration ? ` · ${seconds(job.duration)}` : ""}${job.confirmed ? ` · snímka ${seconds(job.frame_time)}` : ""}${videoBackend(job)==="muse"?` · Muse ${musePrice(job,true)}`:""}`;
      const thumbnail = safeMedia(job.frame_url);
      const source = row.querySelector(".source-thumb");
      if (thumbnail !== nodes.thumb || !source.childElementCount) {
        source.innerHTML = thumbnail ? `<img src="${escape(thumbnail)}" alt="Schválená snímka" loading="lazy">` : icon("film");
        nodes.thumb = thumbnail;
      }
      source.setAttribute("aria-label", `Vybrať úvodnú snímku pre ${job.name}`);
      disable(source, !online || !frameEditable(job));
      const refSelect = row.querySelector('[data-field="ref_id"]');
      const refsSignature = JSON.stringify(state.refs.map((ref) => [ref.id, modelLabel(ref,ref.id===job.ref_id?job:null)])) + String(job.ref_id);
      if (document.activeElement !== refSelect && nodes.refsSignature !== refsSignature) {
        const missing = job.ref_id && !refExists(job);
        refSelect.innerHTML = option("", "Vyber modelku", job.ref_id || "")
          + (missing ? option(job.ref_id, "Referencia chýba", job.ref_id) : "")
          + state.refs.map((ref) => option(ref.id, modelLabel(ref,ref.id===job.ref_id?job:null), job.ref_id)).join("");
        nodes.refsSignature = refsSignature;
      }
      const ref = state.refs.find((item) => String(item.id) === String(job.ref_id));
      const outfitSelect=row.querySelector('[data-field="outfit"]');
      const wear=row.querySelector(".studio-wear");
      const item=job.garment||wardrobeFor(job).find(x=>x.id===job.outfit);
      const thumb=safeMedia(item?.url||(job.outfit==="reference"?(job.reference_url||ref?.url):job.outfit==="random"?"":job.frame_url));
      const pic=wear.querySelector("img");
      if(thumb&&pic.getAttribute("src")!==thumb)pic.src=thumb;
      pic.hidden=!thumb;
      wear.querySelector("span").textContent=outfitName(job);
      wear.title=outfitName(job);
      wear.setAttribute("aria-label","Oblečenie · "+outfitName(job));
      disable(wear,!online||!csrfToken()||!editable(job));
      wear.onclick=()=>chooseOutfit(job,outfitSelect);
      const choices=outfitOptions(job);
      if(document.activeElement!==outfitSelect && nodes.outfits!==choices){outfitSelect.innerHTML=choices;nodes.outfits=choices}
      const refImage = row.querySelector(".ref-select-wrap img");
      const refUrl = safeMedia(ref?.url);
      if (refUrl && refImage.getAttribute("src") !== refUrl) refImage.src = refUrl;
      refImage.hidden = !refUrl;
      for (const select of row.querySelectorAll("select")) {
        const field = select.dataset.field;
        if (field !== "ref_id" && document.activeElement !== select) select.value = String(job[field] ?? (field === "count" ? 1 : ""));
        // A focused picker keeps its options while a server poll arrives.
        if (document.activeElement !== select) disable(select, !online || !csrfToken() || !editable(job));
      }
      const choose=row.querySelector('[data-field="frame_look"]');
      const look=job.frame_look||"";
      const def=ref?.default_grade;
      const menu=option("",def?"Modelka · "+def:"Auto bez úprav",look)+option("manual","Upraviť pred videom",look)+option("original","Bez úprav",look)+Object.keys(state.frame_styles||{}).map(k=>option("style:"+k,"Auto · "+k,look)).join("");
      if(document.activeElement!==choose&&nodes.gradeMenu!==menu){choose.innerHTML=menu;nodes.gradeMenu=menu}
      choose.title=choose.selectedOptions[0]?.textContent||"Farby úvodu";
      choose.parentElement.hidden=!!job.generated_url;
      const edit=row.querySelector(".grade-open");
      edit.hidden=!job.generated_url;
      edit.title=job.auto_grade_name?"Štýl · "+job.auto_grade_name:"";
      edit.textContent=job.state==="review"?"Upraviť záber":"Zväčšiť a upraviť";
      const approval = row.querySelector(".approval-btn");
      talk.row(row,job);
      approval.classList.toggle("approved", !!job.confirmed);
      approval.innerHTML = `${icon(job.confirmed ? "check" : "image")}${job.confirmed ? "Schválená" : "Vybrať snímku"}`;
      approval.title = job.confirmed ? `Schválená snímka v čase ${seconds(job.frame_time)}` : "Ručne vyber a schváľ snímku z videa";
      disable(approval, !online || !csrfToken() || !frameEditable(job));
      const done = variants(job).filter((item) => item.state === "done").length;
      const cloudLabels={pending:"Čaká na Google",queued:"Prijaté Google",sent:"E-mail pre ChatGPT odoslaný",running:"Higgsfield generuje"};
      const cloud = ["bridge_pending","bridge_unconfirmed","bridge_stopped","bridge_finished"].includes(job.state);
      const stageLabel=(job.state==="bridge_pending"&&cloudLabels[job.bridge_provider_status]) || "";
      const labelMap=job.state==="bridge_stopped"?{...JOB_LABELS,bridge_stopped:[job.stage,"error"]}:job.desktop_files?.length ? {...JOB_LABELS,bridge_finished:["Uložené vo výstupoch","success"]} : stageLabel?{...JOB_LABELS,bridge_pending:[stageLabel,"working"]}:JOB_LABELS;
      const status = `${pill(job.state,labelMap)}${cloud?"":`<div class="progress-track"><span style="width:${progress(job)}%"></span></div>`}<div class="progress-caption"><span>${done}/${Number(job.count) || 1} hotových</span>${cloud?"":`<span>${Math.round(progress(job))}%</span>`}</div>`;
      const showRecovery=!job.speech && videoBackend(job)==="bridge" && (FAILURE.has(job.state) || ["paused","bridge_pending","bridge_finished"].includes(job.state));
      const blocked=job.bridge_provider_status==="blocked";
      const pendingRecovery=recovering.has(String(job.id));
      const recoveryButton=showRecovery ? '<button type="button" class="btn btn-sm" style="white-space:normal;line-height:1.25;margin-top:6px;max-width:100%" data-action="recover-video" '+(!online||!csrfToken()||pendingRecovery||blocked?'disabled':'')+'>'+ (blocked?'Odmietnutý obsah · bez opakovania':pendingRecovery?'Overujem stav…':job.state==="bridge_finished"?'Overiť / stiahnuť MP4':job.resume_child?'Overiť pôvodnú dávku':'Obnoviť / poslať znova')+'</button>' : "";
      const inlineStatus = status + (job.state==="talk_review"?'<a class="btn btn-sm" href="#talk">Otvoriť dialóg</a>':"") + recoveryButton + (job.state==="bridge_unconfirmed"&&job.last_cloud_stage?'<div class="progress-caption">Naposledy · '+escape(job.last_cloud_stage)+'</div>':"") + (job.desktop_note && !job.desktop_files?.length ? `<div class="progress-caption">${escape(job.desktop_note)}</div>` : "") + (job.error ? '<p class="job-status-error">'+escape(job.error)+'</p>' : "");
      if (row.querySelector(".job-status").innerHTML !== inlineStatus) row.querySelector(".job-status").innerHTML = inlineStatus;
      row.querySelector(".job-status").title = job.error || job.stage || "";
      const expand = row.querySelector(".row-expand");
      expand.setAttribute("aria-expanded", String(expanded.has(id)));
      expand.setAttribute("aria-label", `${expanded.has(id) ? "Skryť" : "Zobraziť"} detaily ${job.name}`);
      nodes.detailRow.hidden = !expanded.has(id);
      if (expanded.has(id)) renderDetails(job, nodes);
    }
    $("empty-state").hidden = !!state.jobs.length;
    $("no-results").hidden = !state.jobs.length || !!allVisible.length;
    $("job-rows").closest(".table-scroll").hidden=!jobs.length&&allVisible.some(isFinishedVideo);
    $("select-all").checked = !!jobs.length && jobs.every((job) => selected.has(String(job.id)));
    $("select-all").indeterminate = jobs.some((job) => selected.has(String(job.id))) && !$("select-all").checked;
    $("select-all").disabled = !jobs.length;
    $("selection-label").textContent = selected.size ? `Vybrané videá ${selected.size} z ${state.jobs.length}` : "Žiadne vybrané video";
    renderVideoCards(jobs);
  }

  function shotTimeline(job){
    if(job.mode!=="standard")return "";
    let p;
    try{p=JSON.parse(variants(job).find(v=>v.prompt)?.prompt)}catch{return ""}
    const list=a=>Array.isArray(a)?a.filter(x=>x&&typeof x==="object"):[];
    const shots=list(p?.shots),events=list(p?.scene_events);
    if(!shots.length&&!events.length)return "";
    const fmt=v=>escape(typeof v==="object"?JSON.stringify(v):v);
    const line=(k,v)=>v?`<p><b>${k}</b> ${fmt(v)}</p>`:"";
    const event=e=>`<div class="rs-beat"><strong>${fmt(e.timestamp)}${e.end?" – "+fmt(e.end):""} · ${fmt(e.actor||e.speaker||"")}</strong>
      ${line("Replika",e.line&&((e.speaker||"")+" · "+e.line))}${line("Prednes",e.delivery)}${line("Akcia",e.action)}${line("Mimika a pohľad",e.face)}${line("Gestá",e.gesture)}${line("Súhra",e.sync)}${line("Reakcia na",e.response_to)}</div>`;
    const grouped=new Map();
    for(const e of events){
      const key=e.shot_id&&shots.some(s=>s.id===e.shot_id)?e.shot_id:"";
      if(!grouped.has(key))grouped.set(key,[]);
      grouped.get(key).push(e);
    }
    const parts=shots.map((s,i)=>`<article><strong>Záber ${i+1} · ${fmt(s.time)}</strong>
      ${line("Strih",s.cut_in)}${line("Kompozícia",s.setup)}${line("Kamera",s.camera_behavior)}${line("Zaostrenie a svetlo",s.optics)}${line("Rozmiestnenie",s.blocking)}${line("Dej",s.action)}${s.id?(grouped.get(s.id)||[]).map(event).join(""):""}</article>`).join("");
    return `<details class="rs-timeline"><summary>Časová os · zábery (${shots.length}) · udalosti (${events.length})</summary>
      ${line("Scéna",p.spatial_map||p.scene?.environment)}${line("Zvuk",p.audio)}${parts}${(grouped.get("")||[]).map(event).join("")}</details>`;
  }

  function renderDetails(job, nodes) {
    const fixes=(state.photos||[]).filter(p=>p.name==="Úvod "+job.id+".png" && p.state==="done" && p.generated_url && p.count===1);
    const fix=fixes[0];
    const previous=fix && state.jobs.filter(j=>j.correction_id===fix.id).at(-1);
    const used=!!previous;
    const canReissue=state.reissue_frame && previous && ["bridge_pending","error"].includes(previous.state) &&
      !hasUncertain(previous) && !variants(previous).some(v=>v.job_id||v.output_url);
    const signature = JSON.stringify([job, online, !!csrfToken(), jobPending.has(String(job.id)),fix?.id,previous?.id,canReissue,state.corrected_frame]);
    const cell = nodes.detailRow.firstElementChild;
    if (signature === nodes.signature || cell.contains(document.activeElement) || [...cell.querySelectorAll("video")].some((video) => !video.paused)) return;
    const showShots=!!cell.querySelector(".rs-timeline[open]");
    const openLogs = !!cell.querySelector(".event-log[open]");
    const openPrompts = new Set([...cell.querySelectorAll("details[data-variant][open]")].map((element) => element.dataset.variant));
    const oldPositions = new Map([...cell.querySelectorAll("video")].map((video) => [video.dataset.variant, video.currentTime]));
    const uncertain = hasUncertain(job);
    const retryable = !job.bridge_batch_id && ["error","partial"].includes(job.state) && !uncertain && (!(videoBackend(job)==="muse"&&variants(job).some(v=>v.muse_terminal))||museAuthRetry(job));
    const sheet = typeof job.bridge_sheet_url === "string" && /^https:\/\/docs\.google\.com\/spreadsheets\/d\/[A-Za-z0-9_-]+\/edit(?:#gid=[0-9]+(?:&range=[A-Za-z0-9:]+)?)?$/.test(job.bridge_sheet_url) ? job.bridge_sheet_url : "";
    const thumbs = [[job.frame_url, "Schválená snímka"], [job.generated_url, "Nový úvodný obrázok"]].filter(([url]) => safeMedia(url));
    const items = variants(job);
    if(fix && safeMedia(fix.generated_url))thumbs.push([fix.generated_url,"Opravená snímka"]);
    const total = Math.max(Number(job.count) || 1, items.length);
    const cards = Array.from({ length: total }, (_, i) => {
      const variant = items.find((item) => Number(item.index) === i + 1) || items[i] || { index: i + 1, state: "pending" };
      const url = safeMedia(variant.output_url);
      return `<article class="variant-card"><header><span>Variant ${escape(variant.index || i + 1)}</span>${pill(variant.state, VARIANT_LABELS)}</header>
        ${url ? `<video controls playsinline preload="none" src="${escape(url)}" data-variant="${i + 1}"></video><a class="btn btn-sm" href="${escape(url)}" download>${icon("download")}Stiahnuť MP4</a>` : ""}
        ${variant.error && variant.error!==job.error ? `<p class="variant-error">${escape(variant.error)}</p>` : ""}
        ${variant.state === "uncertain" ? '<p class="variant-error">Poskytovateľ mohol úlohu prijať. Automatické opakovanie je zablokované.</p>' : ""}
        ${variant.job_id ? `<div class="variant-path">ID úlohy ${escape(variant.job_id)}</div>` : ""}
        ${variant.path ? `<div class="variant-path">${escape(variant.path)}</div>` : ""}
        ${variant.prompt ? `<details data-variant="${i + 1}"${openPrompts.has(String(i + 1)) ? " open" : ""}><summary>Zobraziť použitý prompt</summary><p>${escape(variant.prompt)}</p></details>` : ""}</article>`;
    }).join("");
    const cloudDetail=job.bridge_batch_id?`<div class="rs-receipt">
      <div><small>Posledný potvrdený krok</small><strong>${escape(job.last_cloud_stage||job.stage||"Čakám na potvrdenie")}</strong></div>
      <div><small>${job.cloud_source==="sheet"?"Overené v tabuľke":"Stav zaznamenaný"}</small><strong>${job.last_cloud_time?escape(new Date(job.last_cloud_time*1000).toLocaleString("sk-SK")):"—"}</strong></div>
      <div><small>Dávka ${job.cloud_row?"· riadok "+escape(job.cloud_row):""}</small><code>${escape(job.bridge_batch_id)}</code></div></div>`:"";
    const events = (Array.isArray(job.events) ? job.events : []).slice(-60).map((event) => {
      const date = new Date(event.time);
      const label = Number.isNaN(date.getTime()) ? String(event.time || "") : date.toLocaleTimeString("sk-SK");
      return `<li><time>${escape(label)}</time>${escape(event.message)}</li>`;
    }).join("");
    cell.innerHTML = `<div class="job-detail"><div class="detail-top"><div><h3>${escape(job.name)}</h3><p>${escape(job.stage || "Priebeh spracovania a výsledné varianty")}</p>${videoBackend(job)==="muse"?`<p>Muse Video 2.0 · odhad ${escape(musePrice(job,true))}</p>`:job.video_profile?`<p>ChatGPT: ${videoProfileLabel(job)}</p>`:""}${job.folder ? `<p>${escape(job.folder)}</p>` : ""}</div><div class="detail-actions"><button class="btn btn-sm" data-action="job-preview">Náhľad promptov</button>
      ${job.generated_url?'<button class="btn btn-primary" data-action="grade">Upraviť farby úvodu</button>':""}
      ${job.state==="review"?'<button class="btn btn-sm" data-action="grade-skip">Pokračovať s aktuálnym záberom</button>':""}
      ${fix && !used && !uncertain && videoBackend(job)!=="muse" ? (state.corrected_frame ? '<button class="btn btn-sm" data-action="use-correction" data-photo-id="'+escape(fix.id)+'">Video z opravy</button>' : '<small>Na spustenie videa z opravy reštartuj ReelStudio na verziu 2.10.8.</small>') : ""}
      ${canReissue && !uncertain && videoBackend(job)!=="muse" ? '<button class="btn btn-sm" data-action="use-correction" data-photo-id="'+escape(fix.id)+'" data-previous="'+escape(previous.id)+'">Opakovať neprevzatú dávku</button>' : ""}
      ${job.state!=="review" && job.generated_url && job.outfit==="reel" && !uncertain ? '<button class="btn btn-sm" data-action="recast">Opraviť tvár</button>' : ""}
      ${retryable ? `<button class="btn btn-sm" data-action="retry"${!online || !csrfToken() ? " disabled" : ""}>${icon("refresh")}Zopakovať zlyhané</button>` : ""}
      ${job.kind === "video" && !job.speech && videoBackend(job)!=="muse" && job.generated_url && job.state === "error" ? `<button class="btn btn-sm" data-action="bridge-dry-run">Pripraviť dávku nanečisto</button>` : ""}
      ${job.kind === "video" && !job.speech && videoBackend(job)!=="muse" && job.generated_url && job.state === "error" && state.bridge_ready ? `<button class="btn btn-sm" data-action="bridge-queue">Odoslať cez ChatGPT · 0 kreditov</button>` : ""}
      ${(job.desktop_files?.length||job.sorted_media) ? `<button class="btn btn-sm" data-action="show-desktop">${icon("folder")}Dokončené videá</button>` : ""}
      ${job.folder ? `<button class="btn btn-sm" data-action="open-job-folder">${icon("folder")}Otvoriť priečinok</button>` : ""}
      ${canArchiveJob(job) ? `<button class="btn btn-sm btn-quiet" data-action="delete-job"${!online || !csrfToken() ? " disabled" : ""}>${icon("trash")}Odobrať</button>` : ""}
      ${sheet ? '<a class="btn btn-sm" href="'+escape(sheet)+'" target="_blank" rel="noopener noreferrer">Otvoriť stav v tabuľke</a>' : ""}
      </div></div>${cloudDetail}${job.error ? `<p class="job-error">${escape(job.error)}</p>` : ""}
      ${uncertain ? '<div class="notice warning">Odoslanie úlohy nemá jednoznačné potvrdenie. Novú úlohu neposielame, aby sa predišlo dvojitému účtovaniu. Over stav vo svojom účte Higgsfield. Známe rozpracované úlohy môže server ďalej sledovať.</div>' : ""}
      ${job.desktop_files?.length ? `<div class="notice">${job.desktop_files.map(path=>escape(path)).join("<br>")}</div>` : ""}
      <div class="detail-grid"${!thumbs.length ? ' style="grid-template-columns:1fr"' : ""}>${thumbs.length ? `<div class="detail-previews">${thumbs.map(([url, label]) => `<div class="detail-preview"><a href="${escape(safeMedia(url))}" target="_blank" rel="noopener"><img src="${escape(safeMedia(url))}" alt="${label}" loading="lazy"></a><span>${label}</span></div>`).join("")}</div>` : ""}<div class="variants-grid">${cards}</div></div>
      ${shotTimeline(job)}<details class="event-log"${openLogs ? " open" : ""}><summary>História spracovania (${Array.isArray(job.events) ? job.events.length : 0})</summary>${events ? `<ol>${events}</ol>` : '<p class="muted">Zatiaľ bez udalostí.</p>'}</details></div>`;
    for (const video of cell.querySelectorAll("video")) {
      const position = oldPositions.get(video.dataset.variant);
      if (position) video.addEventListener("loadedmetadata", () => { video.currentTime = Math.min(position, video.duration || position); }, { once: true });
    }
    if(showShots&&cell.querySelector(".rs-timeline"))cell.querySelector(".rs-timeline").open=true;
    nodes.signature = signature;
  }

  function wardrobeFor(job){
    return state.refs.find(r=>r.id===job.ref_id)?.clothes||[];
  }
  function outfitName(job){
    if(job.garment)return (job.outfit==="random"?"Náhodne · ":"")+job.garment.name;
    return job.outfit==="random"?"Náhodne zo šatníka":job.outfit==="reference"?"Z fotky modelky":wardrobeFor(job).find(x=>x.id===job.outfit)?.name||(job.kind==="video"?"Zo zdrojového videa":"Zo zdrojovej fotky");
  }
  function outfitOptions(job){
    const choices=wardrobeFor(job),selected=job.outfit||"reel";
    const source=job.kind==="video"?"Zo zdrojového videa":"Zo zdrojovej fotky";
    if(job.garment)return option(selected,outfitName(job),selected);
    return option("reel",source,selected)+option("reference","Z fotky modelky",selected)+(choices.length?option("random","Náhodne zo šatníka",selected)+'<optgroup label="Šatník">'+choices.map(x=>option(x.id,x.name,selected)).join("")+'</optgroup>':'<option disabled>Šatník je prázdny</option>');
  }
  function openWardrobe(rid){
    const ref=state.refs.find(r=>r.id===rid);
    if(!ref)return;
    const dialog=document.createElement("dialog");
    dialog.className="closet";
    dialog.setAttribute("aria-label","Profil a šatník");
    dialog.innerHTML=`<header><div><div class="eyebrow">MODELKY</div><h2>Profil a šatník</h2></div><button class="btn" type="button" data-close>Zavrieť</button></header>
    <div class="profile-layout">
    <section class="profile-side"><h3>Profil modelky</h3>
    <img class="profile-photo" alt="Referenčná fotka">
    <input hidden data-portrait type="file" accept="image/png,image/jpeg,image/webp">
    <button class="btn" data-change>Zmeniť referenčnú fotku</button>
    <label class="field">Meno modelky<input type="text" data-name maxlength="80" autocomplete="off"></label>
    <label class="field">Štýl modelky<select data-look>${modelStyleOptions()}</select></label>
    <p data-about></p><button class="btn btn-primary" data-profile-save>Uložiť profil</button>
    <p data-message role="status"></p></section>
    <section class="rack"><div class="closet-bar"><h3>Šatník <small></small></h3><button class="btn btn-primary" type="button" data-add>+ Pridať oblečenie</button></div>
    <input hidden data-outfits type="file" multiple accept="image/png,image/jpeg,image/webp">
    <p>Pretiahni sem viac fotiek alebo ich vyber naraz. Každá fotka vytvorí jeden outfit.</p>
    <p>Vyber viac fotiek naraz alebo ich sem pretiahni. JPG, PNG alebo WebP do 10 MB na fotku.</p><input type="search" data-search placeholder="Hľadať v šatníku" aria-label="Hľadať v šatníku"><div role="status" data-rack-status></div><div class="closet-grid"></div></section></div>`;
    const get=q=>dialog.querySelector(q);
    const look=get("[data-look]"),file=get("[data-outfits]"),add=get("[data-add]"),status=get("[data-rack-status]");
    const portrait=get("[data-portrait]"),nameBox=get("[data-name]"),photo=get(".profile-photo"),msg=get("[data-message]");
    let previewUrl="",dirty=false;
    nameBox.value=refName(ref).replace(/\.(png|jpe?g|webp)$/i,"").slice(0,80);
    look.value=ref.model_style||"normal";
    photo.src=safeMedia(ref.url);
    const explain=()=>get("[data-about]").textContent=look.value==="milf"?"Prirodzený dospelý vzhľad, nenútený výraz a verné tóny pleti.":look.value==="skater"?"Športový prejav a prirodzená momentka zachytená telefónom.":look.value==="goth"?"Výraznejšie dymové líčenie, čierne nechty, prirodzená pleť a výraz bez úsmevu.":"Prirodzený výraz a farby, jemný šum a bežná fotka z iPhonu.";
    explain();
    const changed=()=>{dirty=true;msg.textContent="Neuložené zmeny";explain()};
    look.onchange=nameBox.oninput=changed;
    get("[data-change]").onclick=()=>portrait.click();
    portrait.onchange=()=>{
      const f=portrait.files[0];if(!f)return;
      if(f.size>10485760){msg.textContent="Vyber fotku do 10 MB.";portrait.value="";photo.src=safeMedia(ref.url);return}
      if(previewUrl)URL.revokeObjectURL(previewUrl);
      photo.src=previewUrl=URL.createObjectURL(f);changed();
    };
    get("[data-profile-save]").onclick=()=>run(async()=>{
      const fields={id:rid,name:nameBox.value.trim(),style:look.value};
      if(!fields.name)throw Error("Zadaj meno modelky.");
      const f=portrait.files[0];
      const saved=f?await api("/api/profile-image?"+new URLSearchParams(fields),{method:"POST",raw:true,body:f,contentType:f.type}):await api("/api/profile-save",{method:"POST",body:fields});
      Object.assign(ref,saved);photo.src=safeMedia(saved.url);portrait.value="";dirty=false;
      refNames[rid]=saved.display_name;persistRefNames();
    },msg);
    let items=[...(ref.clothes||[])],busy=false;
    const draw=()=>{
      get("small").textContent=String(items.length);
      add.disabled=false;
      const grid=get(".closet-grid");
      grid.replaceChildren();
      if(!items.length)grid.innerHTML='<button class="rack-empty" type="button"><strong>+ Pridať prvý outfit</strong><span>Vyber fotku oblečenia a pomenuj ju.</span></button>';
      if(!items.length)grid.firstChild.onclick=()=>file.click();
      for(const item of items){
        const card=document.createElement("article");
        card.innerHTML='<img alt=""><input type="text" maxlength="70" aria-label="Názov outfitu"><div><button type="button" class="btn btn-sm" data-save>Uložiť</button><button type="button" class="btn btn-sm" data-remove>Odobrať</button></div>';
        const input=card.querySelector("input");
        input.value=item.name;
        card.querySelector('img').loading='lazy';card.querySelector("img").src=safeMedia(item.url);
        card.querySelector("img").alt=item.name;
        card.querySelector("[data-save]").onclick=()=>run(async()=>{
          const saved=await api("/api/clothes-rename",{method:"POST",body:{id:rid,item:item.id,name:input.value.trim()}});
          item.name=saved.name;
        });
        input.onkeydown=e=>{if(e.key==="Enter")card.querySelector("[data-save]").click()};
        card.querySelector("[data-remove]").onclick=async()=>{
          if(await confirmAction("Odobrať oblečenie?",item.name,"Odobrať"))run(async()=>{
            await api("/api/clothes-remove",{method:"POST",body:{id:rid,item:item.id}});
            items=items.filter(x=>x.id!==item.id);
          });
        };
        grid.append(card);
      }
    };
    async function run(fn,notice=status){
      if(busy)return;
      busy=true;
      notice.textContent="Ukladám…";
      dialog.querySelectorAll("button,input,select").forEach(el=>el.disabled=true);
      try{notice.textContent=(await fn())||"Uložené."}
      catch(e){notice.textContent=errorText(e)}
      finally{
        revision++;
        busy=false;
        dialog.querySelectorAll("button,input,select").forEach(el=>el.disabled=false);
        if(notice===status){draw();filter.oninput()}else add.disabled=false;
        await refresh();
      }
    }
    add.onclick=()=>file.click();
    const uploadBatch=files=>run(async()=>{
      const errors=[];
      let done=0;
      for(const [i,f] of files.entries()){
        status.textContent="Nahrávam "+(i+1)+" / "+files.length+" · "+f.name;
        try{
          if(f.size>10485760)throw Error("viac ako 10 MB");
          const base=f.name.replace(/\.[^.]+$/,"").trim().slice(0,60)||"Outfit";
          let name=base,n=2;
          while(items.some(i=>i.name.toLowerCase()===name.toLowerCase()))name=base+" "+n++;
          const row=await api("/api/clothes-add?id="+encodeURIComponent(rid)+"&name="+encodeURIComponent(name),{method:"POST",raw:true,body:f,contentType:f.type});
          items.push(row);done++;
        }catch(e){errors.push(f.name+" – "+errorText(e))}
      }
      return "Nahrané "+done+" / "+files.length+(errors.length?". Preskočené: "+errors.join(", "):".");
    });
    file.onchange=()=>{const files=Array.from(file.files);file.value="";if(files.length)uploadBatch(files)};
    const drop=get(".rack");
    drop.ondragover=e=>{e.preventDefault();e.stopPropagation();drop.classList.add("drag-here")};
    drop.ondragleave=e=>{if(!drop.contains(e.relatedTarget))drop.classList.remove("drag-here")};
    drop.ondrop=e=>{e.preventDefault();e.stopPropagation();drop.classList.remove("drag-here");if(!busy&&e.dataTransfer.files.length)uploadBatch(Array.from(e.dataTransfer.files))};
    const filter=get("[data-search]");
    filter.oninput=()=>{for(const card of get(".closet-grid").querySelectorAll("article"))card.hidden=!card.querySelector("input").value.toLowerCase().includes(filter.value.trim().toLowerCase())};
    const closeProfile=async()=>{if(!busy&&(!dirty||await confirmAction("Zahodiť zmeny profilu?","Meno, štýl a fotka ostanú bez zmien.","Zahodiť")))dialog.close()};
    get("[data-close]").onclick=closeProfile;
    dialog.oncancel=e=>{e.preventDefault();void closeProfile()};
    dialog.onclose=()=>{if(previewUrl)URL.revokeObjectURL(previewUrl);dialog.remove()};
    document.body.append(dialog);draw();dialog.showModal();
  }

  function renderReferences() {
    $("library-count").textContent = `${state.refs.length} / 10`;
    const grid = $("reference-grid");
    const ids = new Set(state.refs.map((ref) => String(ref.id)));
    for (const card of grid.children) if (!ids.has(card.dataset.ref)) card.remove();
    for (const ref of state.refs) {
      let card = [...grid.children].find((element) => element.dataset.ref === String(ref.id));
      if (!card) {
        card = document.createElement("article");
        card.className = "reference-card";
        card.dataset.ref = String(ref.id);
        card.innerHTML = `<div class="reference-image"><img loading="lazy"><button class="icon-button" data-action="delete-ref" aria-label="Odstrániť referenciu">${icon("trash")}</button></div><div class="model-meta"><h3></h3><span></span></div><small></small><label class="profile-picker goth-lipstick" data-lipstick-control>Rúž pre nové fotky<select data-field="model-lipstick" aria-label="Farba rúžu Goth"><option value="black">Čierny · jemný</option><option value="red">Červený · prirodzený</option></select></label><button type="button" class="btn closet-open" data-action="wardrobe">Upraviť profil a šatník</button><button type="button" class="btn closet-open" data-action="model-output">${icon("folder")} Fotky a videá</button>`;
        grid.append(card);
      }
      const image = card.querySelector("img");
      const url = safeMedia(ref.url);
      if (url && image.getAttribute("src") !== url) image.src = url;
      image.alt = refName(ref);
      card.querySelector("h3").textContent=refName(ref).replace(/\.(png|jpe?g|webp)$/i,"");
      card.dataset.style=ref.model_style||"normal";
      card.querySelector(".model-meta span").textContent=modelStyles[ref.model_style]||modelStyles.normal;
      image.style.cursor="pointer";
      image.onclick=()=>openWardrobe(ref.id);
      const lipControl=card.querySelector("[data-lipstick-control]");
      const lipPicker=lipControl.querySelector("select");
      lipControl.hidden=ref.model_style!=="goth";
      lipControl.style.display=lipControl.hidden?"none":"grid";
      if(!lipPicker.dataset.saving){
        lipPicker.value=ref.goth_lipstick==="red"?"red":"black";
        lipPicker.disabled=!online||!csrfToken();
      }
      card.querySelector("small").textContent="Šatník · "+(ref.clothes||[]).length;
      disable(card.querySelector("button"), !online || !csrfToken() || state.jobs.some((job) => String(job.ref_id) === String(ref.id) && (ACTIVE.has(job.state) || job.state === "paused")));
    }
    disable($("add-ref-button"), !online || !csrfToken() || state.refs.length >= 10);
    disable($("ref-drop"), !online || !csrfToken() || state.refs.length >= 10);
    $("ref-drop").hidden = state.refs.length >= 10;
  }

  const keyNames = {kie:"KIE.AI"};
  const keyPanel = document.createElement("div");
  keyPanel.className="settings-save";
  keyPanel.innerHTML='<span id="keys-feedback" role="status">Prázdne polia ponechajú uložené kľúče.</span><button type="button" class="btn btn-primary" id="save-keys">Uložiť API kľúče</button>';
  $("kie-key").closest("label").after(keyPanel);
  const pendingKeys = () => Object.keys(keyNames).filter(p => $(p+"-key").value.trim());
  function showKeyStatus() {
    for (const p of Object.keys(keyNames)) {
      const saved = !!state.config[p+"_set"];
      const pending = !!$(p+"-key").value.trim();
      $(p+"-key-state").textContent = pending ? "Neuložená zmena" : saved ? "✓ Kľúč uložený" : "Kľúč chýba";
      $(p+"-key-state").classList.toggle("set", saved && !pending);
    }
  }
  window.addEventListener("beforeunload",event=>{
    if(pendingKeys().length){event.preventDefault();event.returnValue=true;}
  });
  let savingSettings=false;
  async function persistSettings(payload) {
    if(savingSettings) throw new Error("Ukladanie už prebieha.");
    savingSettings=true;
    const feedback=$("keys-feedback");
    const submitted=Object.keys(keyNames).filter(p=>payload[p+"_key"]);
    feedback.classList.remove("error");
    feedback.textContent="Ukladám…";
    try {
      const current=await api("/api/state");
      if(current.csrf) document.querySelector('meta[name="csrf-token"]').content=current.csrf;
      await api("/api/settings",{method:"POST",body:payload});
      revision++;
      const check=await api("/api/state");
      if(submitted.some(p=>!check.config[p+"_set"])) throw new Error("Server nepotvrdil uloženie kľúčov. Skús to znova.");
      state.config=check.config;
      for(const p of submitted) {
        const field=$(p+"-key");
        if(field.value.trim()===payload[p+"_key"])field.value="";
      }
      showKeyStatus();
      feedback.textContent=submitted.length ? "Uložené vo Windows · "+submitted.map(p=>keyNames[p]).join(", ")+". Polia sú z bezpečnostných dôvodov prázdne." : "Uložené kľúče zostali zachované.";
    } catch(e) {
      feedback.textContent=errorText(e);
      feedback.classList.add("error");
      throw e;
    } finally { savingSettings=false; }
  }
  $("save-keys").onclick=()=>busyButton($("save-keys"),async()=>{
    const names=pendingKeys();
    if(!names.length) return toast("Najprv vlož API kľúč.",true);
    await persistSettings(Object.fromEntries(names.map(p=>[p+"_key",$(p+"-key").value.trim()])));
    $("settings-feedback").textContent=dirtySettings.size?"Ostatné zmeny ešte nie sú uložené.":"Kľúče sú uložené.";
    toast("API kľúče sú uložené.");
    await refresh();
  });
  function renderSettings() {
    if(state.launcher_available && !$("install-launcher")){
      const launch=document.createElement("button");
      launch.type="button";
      launch.id="install-launcher";
      launch.className="btn btn-sm";
      launch.dataset.action="install-launcher";
      launch.textContent="Vytvoriť ReelStudio.exe na ploche";
      $("settings-form").prepend(launch);
    }
    for (const [key, id] of Object.entries(settingFields)) {
      const field = $(id);
      if (dirtySettings.has(key) || document.activeElement === field || state.config[key] === undefined) continue;
      if (field.type === "checkbox") field.checked = !!state.config[key];
      else field.value = String(state.config[key]);
    }
    const otherOption=$("video-profile").querySelector('option[value="p2"]');
    otherOption.disabled=!state.bridge_profile2_ready;
    otherOption.textContent=state.bridge_profile2_ready?"Druhý profil":"Druhý profil · neoverený";
    $("video-profile-proof").textContent=state.bridge_profile2_ready
      ?"Druhý profil je overený pre lokálne odosielanie cez samostatnú úlohu Gmail."
      :"Druhý profil potrebuje potvrdený samostatný Gmail spúšťač. Stav neoveruje, kto je práve prihlásený v ChatGPT.";
    updateFirstPrices();
    for (const provider of ["kie"]) {
      const isSet = !!state.config[`${provider}_set`];
      $(`${provider}-key-state`).textContent = isSet ? "Kľúč uložený" : "Kľúč chýba";
      $(`${provider}-key-state`).classList.toggle("set", isSet);
      $(`${provider}-key`).placeholder = isSet ? "Uložený · prázdne pole ho ponechá" : "Vlož API kľúč";
    }
    const connection = state.connection;
    $("connection-account").textContent = connection.account || (connection.connected ? "Pripojený účet Higgsfield" : "Účet zatiaľ nie je pripojený");
    $("connection-state").className = `pill ${connection.ready ? "success" : connection.connected ? "warning" : ""}`;
    $("connection-state").textContent = connection.ready ? "Pripravené" : connection.connected ? "Pripojené · over možnosti" : "Nepripojené";
    $("connection-reason").textContent = connection.reason || (connection.ready ? `Integrácia pripravená. Dostupné nástroje ${connection.tools_count || 0}.` : "Pripoj účet a over, či dostupné nástroje podporujú požadované generovanie.");
    $("connect-button").innerHTML = `${icon("link")}${connection.connected ? "Znovu pripojiť" : "Pripojiť Higgsfield"}`;
    disable($("disconnect-button"), !online || !csrfToken() || !connection.connected || state.running);
    disable($("connect-button"), !online || !csrfToken() || state.running);
    if (connection.connected) $("oauth-fallback").hidden = true;
  }

  function renderControls() {
    const allowed = online && !!csrfToken();
    const scope = selected.size ? state.jobs.filter((job) => selected.has(String(job.id))) : state.jobs;
    const candidates = scope.filter(job=>ready(job)&&canRoute(job));
    const canGenerate = state.config.allow_paid && imageModels.has(state.config.first_image_provider) && state.config.kie_set;
    const quotes=scope.filter(j=>["ready","needs_frame","paused"].includes(j.state)&&videoBackend(j)==="muse"&&museSeconds(j));
    const totalPrice=quotes.reduce((sum,j)=>sum+museCredits(j),0);
    $("muse-price-summary").textContent=backendChoice()==="muse"?`Muse · 6 kreditov/s · ${totalPrice} kreditov / $${(totalPrice*.005).toFixed(2)} odhad vybranej dávky (bez prípravy)`:candidates.some(j=>j.speech)?"Zmena jazyka · Seedance 2.5 po samostatnom potvrdení":"Higgsfield · iba 0 kreditov za video";
    const pending = jobPending.size > 0;
    disable($("run-button"), !allowed || !canGenerate || !candidates.length || pending);
    const runLabel=candidates.some(j=>videoBackend(j)==="muse")?"Spustiť video (Muse/KIE.AI)":"Spustiť cez ChatGPT";
    $("run-button").querySelector("span").textContent=selected.size?`${runLabel} (${candidates.length})`:`${runLabel} · všetky (${candidates.length})`;
    disable($("pause-button"), !allowed || !state.running || state.paused);
    $("pause-button").title = "Pozastaví pred ďalším volaním poskytovateľa. Odoslané úlohy môžu pokračovať.";
    $("run-indicator").classList.toggle("running", !!state.running && !state.paused);
    $("queue-title").textContent = state.paused ? "Dávka je pozastavená" : state.running ? "Tvoje príbehy práve vznikajú" : candidates.length ? "Pripravené na nový príbeh" : state.jobs.length ? "Dokonči prípravu videí" : "Všetko má svoje miesto";
    const noFrames = scope.filter((job) => !job.confirmed).length;
    $("queue-description").textContent = pending ? "Ukladám zmeny pred spustením…" : state.paused ? "Rozpracované úlohy sa môžu dokončiť. Pokračuj, keď budeš pripravený." : state.running ? "Lokálny server musí zostať spustený. Výsledky sa ukladajú automaticky." : !state.jobs.length ? "Pridaj videá a priprav svoju prvú dávku." : !canGenerate ? "Najskôr doplň pripojenia a povoľ platené generovanie v nastaveniach." : `Pripravené videá ${candidates.length}${noFrames ? ` · čakajú na schválenie ${noFrames}` : ""}. Neschválené videá sa nespustia.`;
    $("save-status").innerHTML = pending ? '<span class="status-dot"></span>Ukladám zmeny…' : '<span class="status-dot green"></span>Priebežne ukladané';
    document.querySelectorAll('[data-action="pick-video"], [data-action="pick-ref"], [data-action="probe"], [data-action="open-folder"]').forEach((button) => disable(button, !allowed || (button.dataset.action === "pick-ref" && state.refs.length >= 10)));
    disable($("save-settings"), !allowed || savingSettings);
    disable($("save-keys"), !allowed || savingSettings);
    if (frameJobId) updateFrameControls();
  }

  function setPage() {
    const previous=page;
    const requested = location.hash.slice(1);
    page = ["talk", "studio", "photos", "prompts", "library", "todo", "settings", "guide"].includes(requested) ? requested : "studio";
    const titles = { talk:"Hovoriace videá", photos:"Fotky", prompts:"Prompty", studio: "Videá", library: "Modelky", todo: "To-do list", settings: "Nastavenia", guide: "Ako to funguje" };
    for (const section of document.querySelectorAll(".page")) section.hidden = section.id !== `page-${page}`;
    for (const link of document.querySelectorAll("[data-page]")) {
      const active = link.dataset.page === page;
      link.classList.toggle("active", active);
      if (active) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
    }
    $("breadcrumb-current").textContent = titles[page];
    document.title = `${titles[page]} · ReelStudio`;
    if (page === "library") renderReferences();
    if(page==="prompts"&&$("pr-type"))void updatePreview();
    if(page==="photos"&&previous!==page)requestAnimationFrame(photoGoTop);
    if(page==="studio"&&previous!==page)requestAnimationFrame(()=>window.scrollTo(0,0));
  }

  function queueJobUpdate(id, patch) {
    id = String(id);
    const job = getJob(id);
    if (!job || started(job)) { toast("Nastavenia už spusteného videa sa nedajú meniť.", true); renderJobs(); return; }
    const entry = jobPending.get(id) || { patch: {}, saving: false, version: 0 };
    if("ref_id" in patch && patch.ref_id!==job.ref_id && !["reference","reel"].includes(job.outfit))patch.outfit="reel";
    Object.assign(entry.patch, patch);
    entry.version++;
    jobPending.set(id, entry);
    Object.assign(job, patch);
    revision++;
    renderJobs();
    renderControls();
    void saveJob(id, entry);
  }

  async function saveJob(id, entry) {
    if (entry.saving) return;
    entry.saving = true;
    try {
      while (jobPending.get(id) === entry) {
        const version = entry.version;
        const job = getJob(id);
        if (!job) break;
        await api("/api/job", { method: "POST", body: {
          id: job.id, ref_id: job.ref_id || "", outfit: job.outfit || "reel", mode: job.mode || "standard", count: Number(job.count) || 1,
          ...entry.patch
        } });
        revision++;
        if (entry.version === version) break;
      }
    } catch (error) { toast(`Zmeny videa sa neuložili. ${errorText(error)}`, true); }
    finally {
      jobPending.delete(id);
      entry.saving = false;
      renderControls();
      await refresh();
    }
  }

  function enqueueUploads(files, kind) {
    if (!online || !csrfToken()) { toast("Nahrávanie vyžaduje spojenie s lokálnym serverom.", true); return; }
    let slots = 10 - state.refs.length - uploadQueue.filter((item) => item.kind === "ref").length - (uploading && currentUploadKind === "ref" ? 1 : 0);
    const group=kind==="scene"?crypto.randomUUID().replaceAll("-",""):"";
    const chosen=kind==="scene"?photoModelFilter:kind==="video"?videoModelFilter:"";
    const uploadRef=chosen&&state.refs.some(r=>String(r.id)===String(chosen))?String(chosen):"";
    let accepted = 0;
    for (const file of files) {
      const supported = kind === "video" ? /\.mp4$/i.test(file.name) : /\.(?:jpe?g|png|webp)$/i.test(file.name);
      if (!supported || !file.size) { toast(`Súbor ${file.name} preskočený. ${kind === "video" ? "Vyber neprázdne MP4 video." : "Vyber neprázdny JPG, PNG alebo WebP obrázok."}`, true); continue; }
      if (kind === "ref" && slots-- <= 0) { toast("Knižnica môže obsahovať najviac 10 referencií.", true); break; }
      uploadQueue.push({ file, kind, group, uploadRef });
      accepted++;
    }
    if (!accepted) return;
    if(group){
      incomingGroup=group;selectOnRefresh="";
      photoSelection.clear();resetBatch();photoBatchControls();
    }
    if (!uploading) { uploadDone = 0; uploadTotal = 0; }
    uploadTotal += accepted;
    void processUploads();
  }

  let currentUploadKind = "";
  async function processUploads() {
    if (uploading) return;
    uploading = true;
    $("upload-status").hidden = false;
    while (uploadQueue.length) {
      const { file, kind, group, uploadRef } = uploadQueue.shift();
      currentUploadKind = kind;
      $("upload-status").textContent = `Nahrávam ${uploadDone + 1} / ${uploadTotal} · ${file.name} · ${(file.size / 1048576).toLocaleString("sk-SK", { maximumFractionDigits: 1 })} MB`;
      try {
        const result = await api(`/api/upload?kind=${kind}&name=${encodeURIComponent(file.name)}${group?"&photo_batch="+group:""}${uploadRef?"&ref_id="+encodeURIComponent(uploadRef):""}`, {
          method: "POST", body: file, raw: true, contentType: file.type || (kind === "video" ? "video/mp4" : /\.png$/i.test(file.name) ? "image/png" : /\.webp$/i.test(file.name) ? "image/webp" : "image/jpeg"), timeout: 600000
        });

        if (kind === "video" && result.id !== undefined) {
          const oldUrl = localSources.get(String(result.id));
          if (oldUrl) URL.revokeObjectURL(oldUrl);
          localSources.set(String(result.id), URL.createObjectURL(file));
        }
        revision++;
        await refresh();
      } catch (error) {
        toast(`Súbor ${file.name} sa nepodarilo nahrať. ${errorText(error)} Pred opakovaním skontroluj zoznam.`, true);
        await refresh();
      }
      uploadDone++;
    }
    uploading = false;
    if(incomingGroup){
      selectOnRefresh=incomingGroup;
      incomingGroup="";
      revision++;
      if(page==="photos")photoGoTop();
    }
    currentUploadKind = "";
    $("upload-status").textContent = `Nahrávanie ukončené. Spracované súbory ${uploadDone} / ${uploadTotal}.`;
    setTimeout(() => { if (!uploading) $("upload-status").hidden = true; }, 8000);
    await refresh();
  }

  function initDrop(element, kind) {
    let depth = 0;
    element.addEventListener("dragenter", (event) => { event.preventDefault(); depth++; element.classList.add("dragover"); });
    element.addEventListener("dragover", (event) => { event.preventDefault(); event.dataTransfer.dropEffect = "copy"; });
    element.addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; element.classList.remove("dragover"); } });
    element.addEventListener("drop", (event) => { event.preventDefault(); depth = 0; element.classList.remove("dragover"); enqueueUploads([...event.dataTransfer.files], kind); });
  }

  async function saveSettings(event) {
    event.preventDefault();
    const values = {};
    for (const [key, id] of Object.entries(settingFields)) {
      const element = $(id);
      values[key] = element.type === "checkbox" ? element.checked : element.type === "number" ? Number(element.value) : element.value.trim();
    }
    if (!Number.isInteger(values.parallelism) || values.parallelism < 1 || !Number.isFinite(values.max_video_credits) || values.max_video_credits < 0) {
      toast("Skontroluj súbežnosť a limit kreditov. Súbežnosť musí byť celé kladné číslo.", true); return;
    }
    const keys = { kie_key:$("kie-key").value.trim() };
    const payload = { ...values };
    for (const [key, value] of Object.entries(keys)) if (value) payload[key] = value;
    $("settings-feedback").textContent = "Ukladám nastavenia…";
    $("settings-feedback").classList.remove("error");
    await busyButton($("save-settings"), async () => {
      try {
        await persistSettings(payload);
        for (const [key, id] of Object.entries(settingFields)) {
          const element = $(id);
          const current = element.type === "checkbox" ? element.checked : element.type === "number" ? Number(element.value) : element.value.trim();
          if (current === values[key]) dirtySettings.delete(key);
        }
        $("settings-feedback").textContent = "Nastavenia sú uložené. Generovanie sa nespustilo.";
        toast("Nastavenia sú uložené.");
        await refresh();
      } catch (error) {
        $("settings-feedback").textContent = errorText(error);
        $("settings-feedback").classList.add("error");
        throw error;
      }
    });
  }

  function confirmAction(title, description, accept = "Potvrdiť") {
    if (confirmResolve) return Promise.resolve(false);
    $("confirm-title").textContent = title;
    $("confirm-description").textContent = description;
    $("confirm-accept").textContent = accept;
    $("confirm-dialog").showModal();
    return new Promise((resolve) => { confirmResolve = resolve; });
  }
  function resolveConfirmation(value) {
    const resolve = confirmResolve;
    confirmResolve = null;
    $("confirm-dialog").close();
    resolve?.(value);
  }

  async function runBatch(button) {
    const scope = selected.size ? state.jobs.filter((job) => selected.has(String(job.id))) : state.jobs;
    const jobs = scope.filter(job=>ready(job)&&canRoute(job));
    if (!jobs.length || jobPending.size) return;
    const total = jobs.reduce((sum, job) => sum + (Number(job.count) || 1) - variants(job).filter((variant) => variant.state === "done").length, 0);
    const bridgeJobs=jobs.filter(j=>!j.speech&&videoBackend(j)==="bridge"), museJobs=jobs.filter(j=>videoBackend(j)==="muse");
    const secondary=bridgeJobs.filter(j=>videoProfile(j)==="p2").length;
    const speechNote=jobs.some(j=>j.speech)?" Preklad dialógu cez Gemini je spoplatnený. Video so zmenou jazyka čaká na samostatné potvrdenie ceny v Hovoriacich videách.":"";
    const profileNote=bridgeJobs.length?" Higgsfield: 0 kreditov, profily hlavný "+(bridgeJobs.length-secondary)+", druhý "+secondary+".":"";
    const chosenBackend=backendChoice();
    const museQuotes=Object.fromEntries(museJobs.map(j=>[j.id,museCredits(j,true)]));
    const museTotal=museJobs.reduce((sum,j)=>sum+museCredits(j),0);
    const museNote=museJobs.length?` Muse Video 2.0 (720p, 9:16): odhad ${museTotal} kreditov ($${(museTotal*.005).toFixed(2)}) za výstupné videá, 6 kreditov/s. Skutočná dĺžka a cena sa môžu líšiť; príprava je účtovaná zvlášť. Pri režime Tanec a pery sa KIE.AI nahráva aj celé zdrojové video so zvukom.`:"";
    const firstKie = jobs.filter(j=>!j.generated_url&&!j.first_image_task).length;
    const firstKieNote = firstKie ? kieCost(state.config.first_image_provider,state.config.first_kie_resolution,firstKie)+" KIE.AI dostane fotku modelky a pri výbere zo šatníka aj outfit." : "";
    const gradeText=jobs.map(j=>j.auto_grade_name??(j.frame_look?.startsWith("style:")?j.frame_look.slice(6):j.frame_look?"":state.refs.find(r=>r.id===j.ref_id)?.default_grade)).filter(Boolean);
    const approved = await confirmAction("Spustiť generovanie?", `Vybrané zdrojové videá ${jobs.length}, zostávajúce varianty najviac ${total}. Príprava môže používať platený rozbor aj vybraný model obrázkov cez KIE.AI. Neschválené videá zostanú čakať.${profileNote}${speechNote}${museNote}${firstKieNote}${gradeText.length?" Automatické farby · "+gradeText.join(", "):""}${jobs.some(j=>j.review_frame)?" Videá s úpravou úvodu počkajú na potvrdenie.":""}`, state.paused ? "Pokračovať v dávke" : "Spustiť generovanie");
    if (!approved) return;
    await busyButton(button, async () => {
      await api("/api/run", { method: "POST", body: { ids: jobs.map((job) => job.id),video_backend:chosenBackend,muse_quotes:museQuotes } });
      revision++;
      toast("Dávka bola odovzdaná lokálnemu serveru.");
      await refresh();
    });
  }

  async function openFrame(id) {
    const job = getJob(id);
    if (!job || !frameEditable(job)) { toast("Úvodnú snímku už spusteného videa nemožno meniť.", true); return; }
    const source = localSources.get(String(id)) || safeMedia(job.source_url);
    if (!source) { toast("Zdrojové video nie je dostupné. Obnov stav alebo video nahraj znova.", true); return; }
    frameJobId = String(id);
    frameVersion++;
    frameSeeking = false;
    frameBusy = false;
    $("frame-filename").textContent = job.name || "Video";
    $("frame-error").hidden = true;
    $("frame-loading").textContent = "Načítavam video…";
    $("frame-loading").hidden = false;
    $("frame-seek").disabled = true;
    $("frame-seek").value = 0;
    $("frame-time").value = "0.00";
    $("frame-duration").textContent = "00꞉00";
    frameVideo.src = source;
    frameVideo.load();
    $("frame-dialog").showModal();
    updateFrameControls();
  }

  function closeFrame() {
    if (frameBusy) return;
    $("frame-dialog").close();
  }

  function updateFrameControls() {
    const duration = Number.isFinite(frameVideo.duration) ? frameVideo.duration : 0;
    const loaded = duration > 0 && frameVideo.readyState >= 2 && frameVideo.videoWidth > 0;
    const stable = loaded && frameVideo.paused && !frameVideo.seeking && !frameSeeking;
    const job = getJob(frameJobId);
    disable($("capture-button"), !stable || frameBusy || !online || !csrfToken() || !job || !frameEditable(job));
    disable($("frame-back"), !loaded || frameBusy);
    disable($("frame-forward"), !loaded || frameBusy);
    disable($("frame-time"), !duration || frameBusy);
    disable($("frame-seek"), !duration || frameBusy);
    $("frame-capture-status").textContent = frameBusy ? "Ukladám snímku v plnom rozlíšení…" : !loaded ? "Načítavam snímky videa…" : frameVideo.seeking || frameSeeking ? "Čakám na stabilnú snímku…" : !frameVideo.paused ? "Pred schválením pozastav video." : `${frameVideo.videoWidth} × ${frameVideo.videoHeight} px · ${seconds(frameVideo.currentTime)} · pripravené na schválenie`;
  }

  function seekFrame(target) {
    if (frameBusy || !Number.isFinite(frameVideo.duration) || frameVideo.duration <= 0) return;
    frameVideo.pause();
    const value = Math.max(0, Math.min(Number(target) || 0, Math.max(0, frameVideo.duration - .001)));
    if (Math.abs(value - frameVideo.currentTime) > .0001) {
      frameSeeking = true;
      frameVersion++;
      frameVideo.currentTime = value;
    }
    $("frame-seek").value = String(value);
    updateFrameControls();
  }

  async function captureFrame() {
    const id = frameJobId;
    const job = getJob(id);
    if (!job || frameBusy || !frameEditable(job) || !frameVideo.paused || frameVideo.seeking || frameSeeking || frameVideo.readyState < 2 || !frameVideo.videoWidth) return;
    frameBusy = true;
    const version = frameVersion;
    const capturedTime = frameVideo.currentTime;
    frameVideo.controls = false;
    $("frame-error").hidden = true;
    updateFrameControls();
    try {
      // Two paint cycles let the decoded, paused frame reach the video element.
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      if (frameVersion !== version || frameVideo.seeking || !frameVideo.paused || Math.abs(frameVideo.currentTime - capturedTime) > .001) throw new Error("Snímka sa medzitým zmenila. Vyber ju a potvrď znova.");
      const canvas = document.createElement("canvas");
      canvas.width = frameVideo.videoWidth;
      canvas.height = frameVideo.videoHeight;
      const context = canvas.getContext("2d", { alpha: false });
      if (!context) throw new Error("Prehliadač nedokáže pripraviť obrázok snímky.");
      context.drawImage(frameVideo, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", .98));
      if (!blob) throw new Error("Snímku sa nepodarilo vytvoriť.");
      await api(`/api/frame?id=${encodeURIComponent(job.id)}&duration=${frameVideo.duration}&time=${encodeURIComponent(capturedTime.toFixed(6))}`, {
        method: "POST", body: blob, raw: true, contentType: "image/jpeg", timeout: 60000
      });
      revision++;
      toast(`Úvodná snímka bola schválená v čase ${seconds(capturedTime)}.`);
      frameBusy = false;
      closeFrame();
      await refresh();
    } catch (error) {
      $("frame-error").textContent = errorText(error);
      $("frame-error").hidden = false;
    } finally { frameBusy = false; frameVideo.controls = true; updateFrameControls(); }
  }

  function cleanDiagnostics(value) {
    if (Array.isArray(value)) return value.map(cleanDiagnostics);
    if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([key, item]) => [/token|secret|api.?key|authorization|credentials/i.test(key) ? key : key, /token|secret|api.?key|authorization|credentials/i.test(key) ? "[skryté]" : cleanDiagnostics(item)]));
    if (typeof value === "string") return value.replace(/Bearer\s+[^\s"']+/gi, "Bearer [skryté]").replace(/\bsk-[A-Za-z0-9_-]{12,}/g, "[skryté]");
    return value;
  }

  async function action(event) {
    const button = event.target.closest("[data-action]");
    if (!button || button.disabled || button.dataset.busy === "true") return;
    const name = button.dataset.action;
    const row = button.closest("[data-id]");
    const id = row?.dataset.id;
    if(name==="recover-video"){
      if(recovering.has(id)||jobPending.has(id))return;
      const batch=getJob(id)?.bridge_batch_id||"";
      recovering.add(id);
      return busyButton(button,async()=>{
        try {
          const result=await api("/api/recover-video",{method:"POST",body:{id,batch},timeout:90000});
          toast(result.message);
        } finally {
          recovering.delete(id);revision++;await refresh();
        }
      });
    }
    if(name==="grade-skip"){
      const job=getJob(id);
      if(await confirmAction("Pokračovať vo videu?","Použije sa aktuálne uložená úvodná snímka.","Pokračovať")){
        await busyButton(button,async()=>{await api("/api/grade-continue",{method:"POST",body:{id,current:job.generated_url}});revision++;await refresh()});
      }
      return;
    }
    if(name==="grade"){await editOpening(getJob(id));return}
    if(name==="wardrobe"){openWardrobe(button.closest("[data-ref]").dataset.ref);return}
    if (name === "pick-video" || name === "pick-ref") { $(name === "pick-video" ? "video-input" : "ref-input").click(); return; }
    if (name === "refresh") { await busyButton(button, () => refresh({ notify: true })); return; }
    if (name === "frame") { await openFrame(id); return; }
    if (name === "close-frame") { closeFrame(); return; }
    if (name === "frame-back" || name === "frame-forward") { seekFrame(frameVideo.currentTime + (name === "frame-back" ? -.04 : .04)); return; }
    if (name === "capture-frame") { await captureFrame(); return; }
    if (name === "expand") {
      if (expanded.has(id)) expanded.delete(id); else expanded.add(id);
      renderJobs(); return;
    }
    if(name==="job-preview"){
      const job=getJob(id);
      if(jobPending.has(id))return toast("Počkaj na uloženie zmeny.",true);
      return busyButton(button,async()=>{
        const data=await api("/api/preview",{method:"POST",body:{id,video_backend:videoBackend(job)}});
        const dialog=document.createElement("dialog");
        dialog.className="prompt-dialog";
        dialog.innerHTML='<form method="dialog"><button class="btn">Zavrieť</button></form><h2>'+(job.kind==="image"?escape(job.name):escape(job.mode==="standard"?"Štandardný":"Tanec a pery")+' · '+outfitName(job))+'</h2><p>Náhľad pred analýzou. Po spustení nájdeš presné zadanie pri každom variante.</p>'+Object.entries(data).map(([k,v])=>promptBlock(templateNames[k],v,k==="video")).join("");
        document.body.append(dialog);dialog.onclose=()=>dialog.remove();dialog.showModal();
      });
    }
    if (name === "bridge-queue") {
      const job=getJob(id);
      if (!videoProfileAvailable(job)) return toast("Druhý profil nie je overený. Dávka sa neprepla na hlavný profil.",true);
      if (!await confirmAction("Odoslať cez ChatGPT?", "Zdrojové video a obrázky sa nahrajú do tvojho súkromného Google Drive. Existujúca úloha v ChatGPT môže video spracovať iba za 0 kreditov. Ak Unlimited nie je dostupný, neprepne sa na platený režim. Profil: "+videoProfileLabel(job)+".", "Odoslať dávku")) return;
      await busyButton(button, async () => {
        const result = await api("/api/bridge-queue", { method:"POST", body:{id} });
        toast(result.already_queued ? "Táto dávka už je vo fronte." : "Dávka uložená na synchronizáciu. Čaká na Google Drive a ChatGPT."); await refresh();
      }); return;
    }
    if (name === "bridge-dry-run") {
      await busyButton(button, async () => {
        const result = await api("/api/bridge-dry-run", { method:"POST", body:{id} });
        toast("Testovacia dávka uložená v ReelStudio-outbox: " + result.file + ". Nič nebolo odoslané.");
      }); return;
    }
    if (name === "run") { await runBatch(button); return; }
    if (name === "pause") {
      await busyButton(button, async () => { await api("/api/pause", { method: "POST", body: {} }); revision++; toast("Pozastavenie bolo vyžiadané. Už odoslané úlohy môžu pokračovať."); await refresh(); }); return;
    }
    if(name==="install-launcher"){
      await busyButton(button,async()=>{
        const result=await api("/api/desktop-launcher",{method:"POST",body:{},timeout:35000});
        toast("Spúšťač je pripravený. "+result.path);
      });
      return;
    }
    if(name==="model-output"){
      return busyButton(button,()=>api("/api/open-desktop",{method:"POST",body:{ref_id:button.closest("[data-ref]").dataset.ref}}));
    }
    if(name==="show-desktop"){
      await busyButton(button,()=>api("/api/open-desktop",{method:"POST",body:{id}}));
      return;
    }
    if(name==="use-correction"){
      const previous=button.dataset.previous;
      if(!await confirmAction(previous?"Zopakovať neprevzatú dávku?":"Použiť opravenú snímku?", "Vznikne samostatná dávka pre jedno video cez ChatGPT Unlimited. Najprv over, že pôvodná dávka je vypnutá a nemá rozbehnuté video. Rozbor ani obrázok sa znova neplatia.", previous?"Potvrdzujem, že nezačala. Spustiť novú":"Spustiť video"))return;
      await busyButton(button,async()=>{
        await api("/api/corrected-frame",{method:"POST",body:{id,photo:button.dataset.photoId,retry_of:previous,confirmed_not_started:!!previous}});
        revision++;await refresh();
      });
      return;
    }
    if (name === "recast") {
      const job=getJob(id), model=state.config.first_image_provider, res=state.config.first_kie_resolution;
      const ref=state.refs.find(r=>r.id===job.ref_id);
      if (!ref || !safeMedia(ref.url) || !safeMedia(job.frame_url)) return toast("Chýba referencia alebo snímka.",true);
      await busyButton(button,async()=>{
        const img=new Image(); img.src=safeMedia(job.frame_url); await img.decode();
        const canvas=document.createElement("canvas");
        canvas.width=img.naturalWidth; canvas.height=img.naturalHeight;
        canvas.style.cssText="max-height:60vh;max-width:70vw;display:block;cursor:crosshair;touch-action:none";
        const ctx=canvas.getContext("2d");
        ctx.drawImage(img,0,0);
        const dialog=document.createElement("dialog");
        dialog.style.cssText="border:none;border-radius:12px;padding:20px;margin:auto";
        dialog.innerHTML='<p>Potiahni cez tvár a vlasy. Ruky a predmety nechaj viditeľné.</p><form method="dialog"><button class="btn" value="cancel">Zrušiť</button> <button class="btn" disabled value="ok">Použiť výber</button></form>';
        dialog.insertBefore(canvas,dialog.lastChild);
        const point=e=>{const r=canvas.getBoundingClientRect();return [(e.clientX-r.left)*canvas.width/r.width,(e.clientY-r.top)*canvas.height/r.height]};
        let start;
        canvas.onpointerdown=e=>{start=point(e);canvas.setPointerCapture(e.pointerId)};
        canvas.onpointermove=e=>{
          if(!start)return;
          const [x,y]=point(e),[a,b]=start;
          ctx.drawImage(img,0,0);
          ctx.fillStyle="#aaa"; ctx.beginPath();
          ctx.ellipse((a+x)/2,(b+y)/2,Math.abs(a-x)/2,Math.abs(b-y)/2,0,0,Math.PI*2);ctx.fill();
          dialog.querySelector("[value=ok]").disabled=Math.min(Math.abs(a-x),Math.abs(b-y))<30;
        };
        canvas.onpointerup=()=>{start=null};
        document.body.append(dialog);
        const fields=document.createElement("section");
        fields.innerHTML='<label>Oblasť v % (ľavý okraj, vrch, pravý okraj, spodok) <input aria-label="Oblasť v percentách" placeholder="25,20,75,55"></label><br><label>Modelka a výraz <textarea aria-label="Modelka a výraz" maxlength="800" rows="3" cols="44"></textarea></label><br><label><input type="checkbox"> Použiť ľavý detail tváre zo štúdiovej tabule</label>';
        dialog.insertBefore(fields,dialog.lastChild);
        fields.querySelector("input").oninput=e=>{
          const v=e.target.value.split(",").map(Number);
          const ok=v.length===4 && v.every(n=>n>=0&&n<=100) && v[2]>v[0]+3 && v[3]>v[1]+3;
          dialog.querySelector("[value=ok]").disabled=!ok;
          if(!ok)return;
          const r=canvas.getBoundingClientRect();
          start=[canvas.width*v[0]/100,canvas.height*v[1]/100];
          canvas.onpointermove({clientX:r.left+r.width*v[2]/100,clientY:r.top+r.height*v[3]/100});
          start=null;
        };
        const result=await new Promise(resolve=>{dialog.onclose=()=>resolve(dialog.returnValue);dialog.showModal()});
        dialog.remove();
        if(result!=="ok")return;
        const crop=fields.querySelector("[type=checkbox]").checked, note=fields.querySelector("textarea").value;
        if(!await confirmAction("Opraviť úvodný obrázok?", "Vytvorí sa 1 platený obrázok cez KIE.AI v záložke Obrázky. Video sa zatiaľ neodošle."+kieCost(model,res,1), "Generovať snímku"))return;
        const upload=async(kind,c,name)=>{
          const blob=await new Promise(resolve=>c.toBlob(resolve,"image/png"));
          if(!blob)throw Error("Snímku sa nepodarilo pripraviť.");
          return (await api("/api/upload?kind="+kind+"&name="+encodeURIComponent(name),{method:"POST",raw:true,body:blob,contentType:"image/png"})).id;
        };
        let rid=ref.id;
        if(crop){
          const portrait=new Image();portrait.src=safeMedia(ref.url);await portrait.decode();
          const c=document.createElement("canvas");c.width=Math.round(portrait.naturalWidth*.285);c.height=Math.round(portrait.naturalHeight*.64);
          c.getContext("2d").drawImage(portrait,0,0);
          const title="Detail "+ref.id+".png";
          rid=state.refs.find(r=>r.name===title)?.id || await upload("ref",c,title);
        }
        const scene=await upload("scene",canvas,"Úvod "+job.id+".png");
        const modifiers="Fill the gray oval completely with the head and hair of the adult model from Image 1. Image 1 alone defines facial anatomy and hair. Replace all remaining original hair including lengths on shoulders. No mask or gray patch left. Preserve the pose, clothes, hands, props and room in Image 2. "+note;
        await api("/api/job",{method:"POST",body:{id:scene,ref_id:rid,provider:model,kie_resolution:res,face_repair:true,photo_preparation:"fast",photo_format:"story",count:1,modifiers}});
        await api("/api/run",{method:"POST",body:{ids:[scene]}});
        revision++;location.hash="photos";await refresh();
      });
      return;
    }
    if (name === "retry") {
      const job = getJob(id);
      if (!job || hasUncertain(job)) { toast("Neisté odoslanie sa automaticky neopakuje.", true); return; }
      const model=job.kind==="image"?job.provider:state.config.first_image_provider;
      const isKie=imageModels.has(model);
      const pendingKie=isKie?(job.kind==="image"?variants(job).filter(v=>v.state!=="done"&&!v.job_id).length:!job.generated_url&&!job.first_image_task?1:0):0;
      const res=job.kind==="image"?job.kie_resolution:state.config.first_kie_resolution;
      const paidNote=pendingKie?" Platené generovanie cez KIE.AI."+kieCost(model,res,pendingKie,job.kind==='image'?job.photo_format||'original':'story'):"";
      const retryNote=job.kind==="video"&&videoBackend(job)==="muse"?(museAuthRetry(job)?`Muse: predchádzajúca požiadavka bola odmietnutá 401 bez ID. Obnov iba po oprave API kľúča; odhad ${museCredits(job,true)} kreditov.`:`Muse: známe ID sa iba kontrolujú; neodoslané varianty odhad ${museCredits(job)} kreditov. Neisté/odmietnuté úlohy sa neopakujú.`):job.kind==="image"?"Hotové obrázky sa zachovajú. Už odoslané varianty sa neposielajú znova.":"Hotové varianty sa zachovajú. Video sa odošle iba cez ChatGPT pri 0 kreditoch Higgsfield. Automaty neobnovia neisté odoslanie.";
      if (!await confirmAction("Zopakovať zlyhané kroky?", retryNote+paidNote, "Zopakovať zlyhané")) return;
      await busyButton(button, async () => { await api("/api/retry", { method: "POST", body: { id: job.id,muse_auth_retry:museAuthRetry(job) } }); revision++; toast("Opakovanie zlyhaných krokov bolo vyžiadané."); await refresh(); }); return;
    }
    if (name === "open-folder" || name === "open-job-folder") {
      await busyButton(button, () => api("/api/open-folder", { method: "POST", body: id ? { id: getJob(id)?.id || id } : {} })); return;
    }
    if (name === "connect") {
      // Create a blank tab during the user's click, before the async OAuth request.
      const popup = window.open("about:blank", "_blank");
      if (popup) popup.opener = null;
      await busyButton(button, async () => {
        try {
          const data = await api("/api/connect", { method: "POST", body: {} });
          const url = new URL(data.url);
          if (url.protocol !== "https:" && !(url.protocol === "http:" && ["127.0.0.1", "localhost", "[::1]"].includes(url.hostname))) throw new Error("Server nevrátil bezpečnú prihlasovaciu adresu.");
          $("oauth-fallback").href = url.href;
          $("oauth-fallback").hidden = false;
          if (popup && !popup.closed) popup.location.replace(url.href);
          else toast("Prehliadač zablokoval nové okno. Pokračuj odkazom na prihlásenie v nastaveniach.");
        } catch (error) { popup?.close(); throw error; }
      }); return;
    }
    if (name === "probe") {
      await busyButton(button, async () => { await api("/api/probe", { method: "POST", body: {}, timeout: 120000 }); revision++; await refresh(); toast(state.connection.reason || "Možnosti pripojenia boli overené. Generovanie sa nespustilo.", !state.connection.ready); }); return;
    }
    if (name === "disconnect") {
      if (!await confirmAction("Odpojiť Higgsfield účet?", "Lokálny prihlasovací token sa odstráni. Potom môžeš pripojiť iný Higgsfield účet. Účet ChatGPT zostane nezmenený.", "Odpojiť účet")) return;
      await busyButton(button, async () => { await api("/api/disconnect", { method: "POST", body: {} }); revision++; $("oauth-fallback").hidden = true; await refresh(); toast("Higgsfield účet bol odpojený."); }); return;
    }
    if (name === "delete-ref") {
      const refId = button.closest("[data-ref]").dataset.ref;
      const ref = state.refs.find((item) => String(item.id) === refId);
      if (!ref || !await confirmAction("Odstrániť referenciu?", `Referencia „${refName(ref)}“ sa odstráni z knižnice. Videám s touto referenciou bude treba vybrať inú.`, "Odstrániť referenciu")) return;
      await busyButton(button, async () => { await api(`/api/ref?id=${encodeURIComponent(refId)}`, { method: "DELETE" }); revision++; delete refNames[refId]; persistRefNames(); await refresh(); }); return;
    }
    if (name === "delete-job") {
      const job=getJob(id);if(job)await archiveSelected([job.id],button);return;
    }
    if (name === "diagnostics") {
      await busyButton(button, async () => { const data = await api("/api/diagnostics"); $("diagnostics-output").textContent = JSON.stringify(cleanDiagnostics(data), null, 2); });
    }
  }

  function persistRefNames() {
    try { localStorage.setItem("reelstudio.reference-names.v2", JSON.stringify(refNames)); }
    catch { toast("Prehliadač nepovolil uložiť názvy referencií. Názvy zostanú len do obnovenia stránky.", true); }
  }

  document.addEventListener("click", (event) => { void action(event).catch((error) => toast(errorText(error), true)); });
  document.addEventListener("change", (event) => {
    const field = event.target.dataset.field;
    const id = event.target.closest("[data-id]")?.dataset.id;
    if(field==="frame_look"&&id){queueJobUpdate(id,{frame_look:event.target.value});return}
    if (field === "selection") {
      if (event.target.checked) selected.add(id); else selected.delete(id);
      renderJobs(); renderControls();
    } else if (["ref_id", "outfit", "mode", "count"].includes(field) && id) {
      queueJobUpdate(id, { [field]: field === "count" ? Number(event.target.value) : event.target.value });
    } else if (field === "model-lipstick") {
      const picker=event.target;
      const refId=picker.closest("[data-ref]").dataset.ref;
      picker.dataset.saving="1";
      picker.disabled=true;
      void api("/api/model-lipstick",{method:"POST",body:{id:refId,lipstick:picker.value}}).then(saved=>{
        revision++;
        const current=state.refs.find(r=>String(r.id)===refId);
        if(current)current.goth_lipstick=saved.goth_lipstick;
        toast("Farba rúžu je uložená pre nové Goth fotky.");
      }).catch(e=>toast(errorText(e),true)).finally(()=>{
        delete picker.dataset.saving;
        renderReferences();
        void refresh();
      });
    } else if (field === "model-style") {
      const picker=event.target;
      const refId=picker.closest("[data-ref]").dataset.ref;
      const ref=state.refs.find(r=>String(r.id)===refId);
      if(!ref)return;
      picker.dataset.saving="1";
      picker.disabled=true;
      void api("/api/model-style",{method:"POST",body:{id:refId,style:picker.value}}).then(saved=>{
        revision++;
        const current=state.refs.find(r=>String(r.id)===refId);
        if(current)current.model_style=saved.model_style;
        toast("Štýl modelky je uložený.");
      }).catch(e=>toast(errorText(e),true)).finally(()=>{
        delete picker.dataset.saving;
        renderReferences();
        void refresh();
      });
    } else if (field === "ref-name") {
      const refId = event.target.closest("[data-ref]").dataset.ref;
      const ref = state.refs.find((item) => String(item.id) === refId);
      const name = event.target.value.trim();
      if (name) refNames[refId] = name; else delete refNames[refId];
      persistRefNames();
      if(ref){
        ref.display_name=name;
        event.target.value=refName(ref);
        void api("/api/model-name",{method:"POST",body:{id:refId,name}}).then(()=>{revision++;return refresh()}).catch(e=>toast(errorText(e),true));
      }
      renderJobs();
    }
  });
  $("archive-open").onclick=()=>{renderArchive();$("archive-dialog").showModal()};
  $("archive-close").onclick=()=>$("archive-dialog").close();
  $("archive-select-all").onchange=e=>{archiveSelection.clear();if(e.target.checked)for(const j of archivedJobs())archiveSelection.add(String(j.id));renderArchive()};
  $("archive-restore-selected").onclick=()=>restoreArchive([...archiveSelection],$("archive-restore-selected"));
  $("archive-list").onchange=e=>{if(!e.target.hasAttribute("data-archive-select"))return;const id=e.target.closest("[data-archive-id]").dataset.archiveId;if(e.target.checked)archiveSelection.add(id);else archiveSelection.delete(id);renderArchive()};
  $("archive-list").onclick=e=>{const b=e.target.closest("[data-archive-restore]");if(b)restoreArchive([b.closest("[data-archive-id]").dataset.archiveId],b)};
  $("video-remove-selected").onclick=()=>archiveSelected(visibleJobs().filter(j=>!isFinishedVideo(j)&&selected.has(String(j.id))).map(j=>String(j.id)),$("video-remove-selected"));
  $("video-view-cards").onclick=()=>setVideoView("cards");
  $("video-view-table").onclick=()=>setVideoView("table");
  $("video-model-filter").onchange=e=>{videoModelFilter=e.target.value;renderJobs();renderControls()};
  $("video-sort").onchange=e=>{videoSort=e.target.value;renderJobs()};
  $("video-clear-selection").onclick=()=>{selected.clear();finishedSelected.clear();renderJobs();renderControls()};
  $("video-select-visible").onclick=()=>{const finished=filter==="done",jobs=visibleJobs().filter(j=>finished===isFinishedVideo(j)),sel=finished?finishedSelected:selected;const all=jobs.every(j=>sel.has(String(j.id)));for(const j of jobs){if(all)sel.delete(String(j.id));else sel.add(String(j.id));}renderJobs();renderControls()};
  $("video-card-grid").addEventListener("change",e=>{if(!e.target.hasAttribute("data-card-selection"))return;const id=e.target.closest("[data-video-card]").dataset.videoCard;if(e.target.checked)selected.add(id);else selected.delete(id);renderJobs();renderControls()});
  $("video-card-grid").addEventListener("click",e=>{const b=e.target.closest("[data-card-open]");if(!b)return;videoFocusId=b.closest("[data-video-card]").dataset.videoCard;expanded.add(videoFocusId);renderJobs();if(window.innerWidth<900)$("video-detail").scrollIntoView({block:"start",behavior:"smooth"});});
  $("select-all").addEventListener("change", (event) => { for (const job of visibleJobs().filter(j=>!isFinishedVideo(j))) { if (event.target.checked) selected.add(String(job.id)); else selected.delete(String(job.id)); } renderJobs(); renderControls(); });
  $("finished-select-all").addEventListener("change",e=>{for(const j of visibleJobs().filter(isFinishedVideo)){if(e.target.checked)finishedSelected.add(String(j.id));else finishedSelected.delete(String(j.id))}renderJobs()});
  $("finished-remove").onclick=()=>removeFinishedVideos($("finished-remove"));
  $("finished-grid").addEventListener("change",e=>{if(!e.target.hasAttribute("data-finished-select"))return;const id=e.target.closest("[data-id]").dataset.id;if(e.target.checked)finishedSelected.add(id);else finishedSelected.delete(id);renderJobs()});
  $("finished-grid").addEventListener("click",e=>{const b=e.target.closest("[data-finished-detail]");if(!b)return;const id=b.closest("[data-id]").dataset.id;finishedDetailId=finishedDetailId===id?"":id;renderJobs()});
  $("job-search").addEventListener("input", (event) => { search = event.target.value.trim().toLocaleLowerCase("sk"); renderJobs(); });
  document.querySelectorAll("[data-filter]").forEach((button) => button.addEventListener("click", () => {
    filter = button.dataset.filter;
    document.querySelectorAll("[data-filter]").forEach((item) => { item.classList.toggle("active", item === button); item.setAttribute("aria-pressed", String(item === button)); });
    renderJobs();
  }));
  for (const [key, id] of Object.entries(settingFields)) $(id).addEventListener("input", () => { dirtySettings.add(key); $("settings-feedback").textContent = "Máš neuložené zmeny."; });
  for (const id of ["kie-key"]) $(id).addEventListener("input", () => { showKeyStatus(); $("keys-feedback").textContent=pendingKeys().length?"Klikni na Uložiť API kľúče.":"Prázdne polia ponechajú uložené kľúče."; $("settings-feedback").textContent = "Nový kľúč sa odošle až po uložení nastavení."; });
  $("settings-form").addEventListener("submit", (event) => { void saveSettings(event).catch((error) => toast(errorText(error), true)); });
  try {$("studio-video-backend").value=localStorage.getItem("reelstudio-video-backend")==="muse"?"muse":"bridge";}catch{}
  $("studio-video-backend").addEventListener("change",()=>{try{localStorage.setItem("reelstudio-video-backend",backendChoice())}catch{};renderSetup();renderJobs();renderControls();});
  $("video-input").addEventListener("change", (event) => { enqueueUploads([...event.target.files], "video"); event.target.value = ""; });
  $("ref-input").addEventListener("change", (event) => { enqueueUploads([...event.target.files], "ref"); event.target.value = ""; });
  initDrop($("video-drop"), "video");
  initDrop($("ref-drop"), "ref");
  document.addEventListener("dragover", (event) => { if ([...(event.dataTransfer?.types || [])].includes("Files")) event.preventDefault(); });
  document.addEventListener("drop", (event) => { if (event.dataTransfer?.files.length) event.preventDefault(); });
  window.addEventListener("hashchange", setPage);
  document.querySelectorAll('[data-page="photos"]').forEach(link=>link.addEventListener("click",()=>requestAnimationFrame(photoGoTop)));
  window.addEventListener("focus", () => void refresh());
  document.addEventListener("visibilitychange", () => { if (!document.hidden) void refresh(); });
  $("confirm-cancel").addEventListener("click", () => resolveConfirmation(false));
  $("confirm-accept").addEventListener("click", () => resolveConfirmation(true));
  $("confirm-dialog").addEventListener("cancel", (event) => { event.preventDefault(); resolveConfirmation(false); });
  $("frame-dialog").addEventListener("cancel", (event) => { if (frameBusy) event.preventDefault(); });
  $("frame-dialog").addEventListener("close", () => {
    frameVideo.pause(); frameVideo.removeAttribute("src"); frameVideo.load(); frameJobId = null; frameVersion++;
  });
  frameVideo.addEventListener("loadedmetadata", () => {
    if (!frameJobId) return;
    if (!Number.isFinite(frameVideo.duration) || frameVideo.duration <= 0) {
      $("frame-error").textContent = "Video nemá čitateľnú dĺžku. Použi platné MP4 video s podporovaným kodekom.";
      $("frame-error").hidden = false; return;
    }
    $("frame-seek").max = String(Math.max(0, frameVideo.duration - .001));
    $("frame-time").max = String(Math.max(0, frameVideo.duration - .001));
    $("frame-duration").textContent = time(frameVideo.duration);
    seekFrame(Number(getJob(frameJobId)?.frame_time) || 0);
    updateFrameControls();
  });
  frameVideo.addEventListener("loadeddata", () => { $("frame-loading").hidden = true; updateFrameControls(); });
  frameVideo.addEventListener("canplay", () => { $("frame-loading").hidden = true; updateFrameControls(); });
  frameVideo.addEventListener("seeking", () => { frameSeeking = true; frameVersion++; updateFrameControls(); });
  frameVideo.addEventListener("seeked", () => {
    const version = frameVersion;
    requestAnimationFrame(() => requestAnimationFrame(() => { if (version === frameVersion && !frameVideo.seeking) { frameSeeking = false; updateFrameControls(); } }));
  });
  for (const name of ["play", "pause", "waiting", "ended"]) frameVideo.addEventListener(name, updateFrameControls);
  frameVideo.addEventListener("timeupdate", () => {
    $("frame-seek").value = String(frameVideo.currentTime || 0);
    if (document.activeElement !== $("frame-time")) $("frame-time").value = (frameVideo.currentTime || 0).toFixed(2);
    updateFrameControls();
  });
  frameVideo.addEventListener("error", () => {
    if (!frameJobId) return;
    $("frame-loading").hidden = true;
    $("frame-error").textContent = "Video sa nepodarilo prehrať. MP4 môže používať nepodporovaný kodek. Použi video H.264 v kontajneri MP4.";
    $("frame-error").hidden = false;
    updateFrameControls();
  });
  $("frame-seek").addEventListener("input", (event) => seekFrame(event.target.value));
  $("frame-time").addEventListener("change", (event) => seekFrame(event.target.value));
  $("frame-time").addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); seekFrame(event.target.value); event.target.blur(); } });
  window.addEventListener("beforeunload", () => { for (const url of localSources.values()) URL.revokeObjectURL(url); });

let lastPhotos="", previewTicket=0;
  const templateNames={nano_banana_base:"Z\u00e1kladn\u00fd prompt \u00b7 Nano Banana (Gemini)",video_analysis:"Rozbor videa · Gemini",first_frame:"Úvodná snímka",video:"Video · Seedance 2.5",video_standard:"Štandardný",video_lip_sync_dance:"Tanec a pery",outfit_reel:"Oblečenie z videa",outfit_reference:"Oblečenie z referencie",image_analysis:"Rozbor fotografie · Gemini",photo:"Fotografia s modelkou",carousel:"Carousel z hotovej fotky"};
  const templateValues=()=>Object.fromEntries(Object.keys(templateNames).map(k=>[k,$("tpl-"+k).value]));
  function promptBlock(label,value,open=false){
    try{value=JSON.stringify(JSON.parse(value),null,2)}catch{}
    return '<details class="prompt-json" '+(open?'open':'')+'><summary>'+escape(label)+'</summary><pre>'+escape(value)+'</pre></details>';
  }
  async function updatePreview(){
    const ticket=++previewTicket;
    const type=$("pr-type").value, video=type==="video";
    const imageProvider=$("pr-image-provider").value;
    const imageLabel=$("pr-image-provider").selectedOptions[0].textContent;
    $("pr-format").parentElement.hidden=video;
    $("pr-mode").parentElement.hidden=!video;
    const keys=video?["video_analysis","first_frame","video","video_"+$("pr-mode").value,"outfit_"+$("pr-outfit").value]:["image_analysis","photo",...(type==="carousel"?["carousel"]:[])];
    for(const k in templateNames)$("tpl-"+k).closest(".prompt-edit").hidden=!keys.includes(k);
    $("preview-data").textContent="Pripravujem náhľad…";
    try{
      const data=await api("/api/preview",{method:"POST",body:{kind:video?"video":"image",video_backend:backendChoice(),mode:$("pr-mode").value,outfit:$("pr-outfit").value,model_style:$("pr-style").value,photo_format:$("pr-format").value,image_provider:imageProvider,carousel:type==="carousel",templates:templateValues()}});
      if(ticket!==previewTicket)return;
      $("preview-data").innerHTML=Object.entries(data).map(([k,v])=>{
        const image=k==="photo"||k==="first_frame";
        const name=k==="photo"&&type==="carousel"?"Carousel":templateNames[k];
        return promptBlock(image?name+" · "+imageLabel:name,v,image);
      }).join("");
    }catch(e){if(ticket===previewTicket)$("preview-data").textContent=errorText(e)}
  }
  function initTemplates(){
    if($("template-list").children.length)return;
    if(!state.templates.carousel){$("template-list").textContent="Pre nové prompty spusti aktualizovanú verziu ReelStudio.";return}
    $("template-list").innerHTML=`<div class="prompt-bar">
      <label class="field">Typ úlohy<select id="pr-type"><option value="image">Fotografia</option><option value="carousel">Carousel</option><option value="video">Video</option></select></label>
      <label class="field">Model obrázka<select id="pr-image-provider">${imageOptions(state.config.first_image_provider)}</select></label>
      <label class="field">Režim<select id="pr-mode"><option value="standard">Štandardný</option><option value="lip_sync_dance">Tanec a pery</option></select></label>
      <label class="field">Oblečenie<select id="pr-outfit"><option value="reel">Zo zdroja</option><option value="reference">Z fotky modelky</option><option value="wardrobe">Zo šatníka</option></select></label>
      <label class="field">Štýl modelky<select id="pr-style">${modelStyleOptions()}</select></label>
      <label class="field">Formát<select id="pr-format"><option value="post">Príspevok 4:5</option><option value="story">Story 9:16</option></select></label>
      <button class="btn" id="preview-refresh">Aktualizovať náhľad</button></div>
      <div class="prompt-columns"><div>${Object.entries(templateNames).map(([k,label])=>`<section class="photo-card prompt-edit"><div class="prompt-label"><label for="tpl-${k}">${label}</label><button class="btn btn-sm" data-reset="${k}">Obnoviť</button></div><textarea maxlength="10000" rows="5" spellcheck="false" id="tpl-${k}">${escape(state.templates[k])}</textarea></section>`).join("")}</div>
      <section class="photo-card prompt-side"><strong>Náhľad promptu</strong><small>Ukážka bez volania AI. Výber modelu tu mení len náhľad. Skutočný model a prípravu volíš pri úlohe alebo v Nastaveniach.</small><div id="preview-data"></div></section></div>`;
    let timer;
    $("template-list").oninput=e=>{if(e.target.tagName==="TEXTAREA"){clearTimeout(timer);timer=setTimeout(updatePreview,450)}};
    $("template-list").onchange=e=>{if(e.target.tagName==="SELECT")updatePreview()};
    $("template-list").onclick=e=>{const k=e.target.dataset.reset;if(k){$("tpl-"+k).value=state.template_defaults[k];updatePreview()}};
    $("preview-refresh").onclick=updatePreview;
    if(page==="prompts")updatePreview();
  }
  const photoFormats = [["original","Pôvodný formát"],["post","IG príspevok · 1080 × 1350 (4:5)"],["story","IG Story · 1080 × 1920 (9:16)"]];
  function photoResults(j){
    const results=j.variants.filter(v=>v.output_url);
    if(j.carousel&&results.length&&j.source_url)results.unshift({index:0,output_url:j.carousel_base_url||j.source_url});
    if(!results.length)return "";
    const lead=results.some(v=>v.index===j.photo_cover)?j.photo_cover:results[0].index;
    const ordered=results.filter(v=>v.index===lead).concat(results.filter(v=>v.index!==lead));
    return '<div class="result-grid">'+ordered.map((v,i)=>
      '<div class="result-item '+(i===0?'is-cover':'')+'"><a href="'+safeMedia(v.output_url)+'" target="_blank"><img src="'+safeMedia(v.output_url)+'" alt="'+(v.index===0?'Základná fotka':'Variant '+v.index)+'" loading="'+(i===0?'eager':'lazy')+'"></a>'+
      '<p class="photo-cover-label">'+(i+1)+'. '+(i===0?'Prvá fotka':(v.index===0?'Základná fotka':'Variant '+v.index))+'</p>'+
      '<div class="button-row">'+(i>0?'<button type="button" class="btn btn-sm" data-cover="'+v.index+'">Dať na prvé miesto</button>':'')+
      (v.index>0?'<button type="button" class="btn btn-sm" data-remix="'+v.index+'">Použiť ako scénu</button>':'')+
      (v.index>0?'<button type="button" class="btn btn-primary" data-carousel="'+v.index+'">+ Carousel</button>':'')+
      '<a class="btn btn-sm" download href="'+safeMedia(v.output_url)+'">Stiahnuť</a>'+
      (safeMedia(v.original_output_url)?'<a class="btn btn-sm" download href="'+safeMedia(v.original_output_url)+'">Originál '+escape(j.kie_resolution||"2K")+'</a>':'')+'</div>'+
      (v.prompt?promptBlock("Prompt · "+v.index,v.prompt):"")+'</div>').join("")+'</div>';
  }
  function chooseOutfit(job,studioSelect){
    const dialog=document.createElement("dialog");
    dialog.className="closet dress-browser";
    dialog.innerHTML='<header><div><div class="eyebrow">OBLEČENIE</div><h2>Vybrať outfit</h2></div><button class="btn">Zavrieť</button></header><div class="dress-body"><input type="search" placeholder="Hľadať podľa názvu" aria-label="Hľadať podľa názvu"><div class="dress-options"></div></div>';
    const search=dialog.querySelector("input"),grid=dialog.querySelector(".dress-options");
    const ref=state.refs.find(r=>r.id===job.ref_id);
    const all=[{id:"reel",url:studioSelect?job.frame_url:job.source_url,name:studioSelect?"Zo zdrojového videa":"Zo zdrojovej fotky"},{id:"reference",url:ref?.url,name:"Z fotky modelky"},...wardrobeFor(job)];
    if(all.length>2)all.splice(2,0,{id:"random",name:"Náhodne zo šatníka",url:""});
    const draw=()=>{
      const rows=all.filter(x=>x.name.toLowerCase().includes(search.value.trim().toLowerCase()));
      grid.innerHTML=rows.map(x=>`<button type="button" class="wear-option" data-garment="${escape(x.id)}" aria-pressed="${job.outfit===x.id}">${safeMedia(x.url)?'<img loading="lazy" src="'+escape(safeMedia(x.url))+'" alt="">':'<strong class="wear-symbol">'+(x.id==="random"?"⚄":"▧")+'</strong>'}<span>${escape(x.name)}</span></button>`).join("");
      if(!rows.length)grid.textContent="Nenašlo sa žiadne oblečenie.";
    };
    search.oninput=draw;
    grid.onclick=e=>{
      const pick=e.target.closest("[data-garment]");
      if(!pick)return;
      dialog.close();
      const sel=studioSelect||$("photo-list").querySelector('[data-id="'+job.id+'"] [data-photo="outfit"]');
      if(sel&&!sel.disabled){sel.value=pick.dataset.garment;sel.dispatchEvent(new Event("change",{bubbles:true}))}
    };
    dialog.querySelector("header button").onclick=()=>dialog.close();
    dialog.onclose=()=>dialog.remove();
    document.body.append(dialog);draw();dialog.showModal();search.focus();
  }

  function outfitPreview(j,disabled){
    if(j.carousel)return '<div class="wear-panel"><div class="wear-pick"><span class="wear-thumb"><img src="'+escape(safeMedia(j.source_url))+'" alt="Pôvodný outfit"></span><span>Oblečenie a šperky z hotovej fotky (uzamknuté)</span></div></div>';
    const ref=state.refs.find(r=>r.id===j.ref_id);
    const rack=wardrobeFor(j);
    const choice=j.outfit||"reel";
    const item=j.garment||rack.find(x=>x.id===choice);
    const url=safeMedia(item?.url||(choice==="reference"?(j.reference_url||ref?.url):choice==="reel"?j.source_url:""));
    const name=outfitName(j);
    const view=url? `<a class="wear-thumb" href="${escape(url)}" target="_blank" rel="noopener" aria-label="Otvoriť náhľad oblečenia"><img src="${escape(url)}" alt="${escape(name)}" loading="lazy"></a>`:'<span class="wear-random" aria-label="Náhodný výber">?</span>';
    const quick=item?[item,...rack.filter(x=>x.id!==item.id)]:rack;
    const tiles=!disabled && rack.length?quick.slice(0,5).map(x=>`<button type="button" class="wear-option" data-garment="${escape(x.id)}" aria-label="${escape(x.name)}" aria-pressed="${choice===x.id}"><img loading="lazy" src="${escape(safeMedia(x.url))}" alt=""><span>${escape(x.name)}</span></button>`).join(""):"";
    return `<div class="wear-panel"><div class="wear-pick">${view}<label class="field">Oblečenie<select data-photo="outfit" ${disabled}>${outfitOptions(j)}</select></label></div>
        ${tiles?'<div class="wear-strip" role="group" aria-label="Outfity modelky">'+tiles+'<button type="button" class="btn all-dresses" data-all-clothes>Celý šatník ('+rack.length+')</button></div>':""}
        ${!disabled&&ref?'<button type="button" class="btn btn-sm" data-manage-rack>+ Pridať alebo upraviť oblečenie</button>':""}
        <small>${j.face_repair?"Oprava tváre s maskou.":choice==="random"&&!item?"Pri spustení sa vyberie jeden outfit pre celú sériu.":item?"Modelka a vybraný outfit · 2 referencie":"Modelka a opis scény z Gemini · 1 referencia"}</small></div>`;
  }

  // Multi-selection is restricted to regular drafts, independent of Studio selection.
  const photoSelection=new Set();
  const photoArchiveSelection=new Set();
  let incomingGroup="",selectOnRefresh="",defaultGroupApplied="";
  const lastDrafts=photos=>photos.filter(j=>batchEligible(j)&&!!state.last_photo_batch&&j.photo_batch===state.last_photo_batch);
  const batchEligible=j=>j.kind==="image"&&j.state==="ready"&&!started(j)&&!j.carousel&&!j.face_repair&&!j.first_image_task&&!j.sending;
  const batchTargets=photos=>photos.filter(j=>batchEligible(j)&&photoSelection.has(j.id));
  const batchField=id=>$("photo-batch-"+id);
  const batchPanel=document.createElement("section");
  batchPanel.id="photo-batch";batchPanel.hidden=true;
  const keepBatch=option("","Ponechať pôvodné","");
  const batchFields=["ref_id","provider","count","photo_format","outfit","kie_resolution"];
  const batchLabels=["Modelka","Generovanie","Počet na scénu","Formát fotky","Oblečenie","Rozlíšenie"];
  batchPanel.innerHTML=`
    <div class="batch-head">
      <label><input id="photo-batch-all" type="checkbox"> <span id="photo-batch-label">Posledné nahrávanie</span></label>
      <span class="photo-count" id="photo-batch-total" aria-live="polite"></span>
      <button type="button" class="btn btn-sm" id="photo-batch-clear">Zrušiť výber</button>
      <button type="button" class="btn btn-sm" id="photo-batch-delete">Odstrániť vybrané</button>
    </div>

    <fieldset id="photo-batch-settings" hidden>
      <legend>Spoločné nastavenia</legend>
      <div class="batch-fields">
        ${batchFields.map((f,i)=>`<label class="field">${batchLabels[i]}<select id="photo-batch-${f}">${keepBatch}</select></label>`).join("")}
      </div>
      <div class="batch-notes">
        <p>Príprava · podrobný rozbor Gemini</p>
        <p id="photo-batch-note"></p>
        <img alt="Vybrané oblečenie" id="photo-batch-outfit-preview" hidden>
      </div>
      <label class="batch-note-check"><input id="photo-batch-modify" type="checkbox"> Nahradiť vlastné pokyny vybraných scén</label>
      <textarea id="photo-batch-modifiers" rows="2" maxlength="1500" aria-label="Spoločné pokyny" placeholder="Napríklad prirodzené denné svetlo pri okne" hidden></textarea>
      <div class="batch-foot">
        <span id="photo-batch-info" role="status"></span>
        <button type="button" class="btn btn-sm" id="photo-batch-reset">Resetovať formulár</button>
        <button type="button" class="btn btn-primary" id="photo-batch-apply">Použiť na výber</button>
      </div>
    </fieldset>`;
  $("photo-compose").append(batchPanel);
  $("photo-add-more").onclick=()=>$("scene-input").click();
  $("photo-model-filters").onclick=e=>{const b=e.target.closest("[data-photo-model]");if(!b||b.dataset.photoModel===photoModelFilter||batchBusy)return;photoModelFilter=b.dataset.photoModel;photoSelection.clear();photoArchiveSelection.clear();resetBatch();syncModelChips();lastPhotos="";renderPhotos()};
  batchPanel.querySelector(".batch-foot").append($("photo-run"));
  initDrop($("page-photos"),"scene");
  batchField("provider").innerHTML=keepBatch+imageOptions("");
  batchField("count").innerHTML=keepBatch+[1,3,5,10].map(n=>option(n,n+"×","")).join("");
  batchField("photo_format").innerHTML=keepBatch+photoFormats.map(([key,label])=>option(key,label,"")).join("");
  let batchBusy=false;
  function batchOptions(field,html){
    const select=batchField(field);
    if(select._options===html)return;
    const prev=select.value;
    select.innerHTML=keepBatch+html;
    select._options=html;
    if(Array.from(select.options).some(o=>o.value===prev&&!o.disabled))select.value=prev;
  }
  function batchPatch(){
    const patch={},jobs=batchTargets(filteredPhotoJobs());
    for(const f of batchFields){
      const value=batchField(f).value;
      if(value&&jobs.some(j=>String(j[f]??"")!==String(value)))patch[f]=f==="count"?Number(value):value;
    }
    if(batchField("modify").checked)patch.modifiers=batchField("modifiers").value.trim();
    return patch;
  }
  function resetBatch(){
    for(const f of batchFields)batchField(f).value="";
    batchField("modify").checked=false;
    batchField("modifiers").value="";
  }
  function photoArchiveControls(){
    const jobs=filteredPhotoJobs();const available=new Set(jobs.filter(j=>!batchEligible(j)&&canArchiveJob(j)).map(j=>String(j.id)));
    for(const id of photoArchiveSelection)if(!available.has(id))photoArchiveSelection.delete(id);
    const boxes=[...$("photo-list").querySelectorAll("[data-photo-archive-pick]")];
    const visible=new Set(boxes.map(el=>el.dataset.photoArchivePick).filter(id=>available.has(id)));
    for(const id of photoArchiveSelection)if(!visible.has(id))photoArchiveSelection.delete(id);
    for(const el of boxes){el.checked=photoArchiveSelection.has(el.dataset.photoArchivePick);el.disabled=archiveBusy||batchBusy||!online||!csrfToken()||!visible.has(el.dataset.photoArchivePick);el.closest(".photo-card").classList.toggle("archive-picked",el.checked);}
    const ids=[...new Set([...photoSelection,...photoArchiveSelection])];
    const blocked=ids.some(id=>!canArchiveJob(getJob(id)));
    $("photo-archive-selection-count").textContent=ids.length+" označených";
    const remove=$("photo-remove-selected");remove.textContent="Odobrať označené ("+ids.length+")";remove.disabled=!ids.length||archiveBusy||batchBusy||!online||!csrfToken()||blocked;
    const all=$("photo-select-other");all.disabled=!visible.size||archiveBusy||batchBusy||!online||!csrfToken();all.textContent=visible.size&&[...visible].every(id=>photoArchiveSelection.has(id))?"Zrušiť ostatné":"Označiť ostatné";
    $("photo-archive-clear").disabled=!ids.length||archiveBusy||batchBusy;
  }
  function photoBatchControls(){
    const all=filteredPhotoJobs().filter(batchEligible),ids=new Set(all.map(j=>j.id));
    for(const id of photoSelection)if(!ids.has(id))photoSelection.delete(id);
    const jobs=batchTargets(all),n=jobs.length;
    const usable=online&&!!csrfToken()&&!batchBusy&&!incomingGroup;
    const latest=lastDrafts(all),matched=batchTargets(latest).length;
    batchPanel.hidden=!all.length;
    $("photo-compose-help").hidden=!!n;
    batchField("all").checked=!!matched&&matched===latest.length&&n===matched;
    batchField("all").indeterminate=!!matched&&!batchField("all").checked;
    batchField("all").disabled=!usable||!latest.length;
    batchField("label").textContent=incomingGroup?"Nahrávam fotky…":latest.length?"Posledné nahrávanie ("+latest.length+")":"Vyber fotky jednotlivo";
    batchField("delete").disabled=!usable||!n||archiveBusy||jobs.some(j=>!canArchiveJob(j));
    batchField("delete").textContent="Odobrať označené ("+n+")";
    batchField("clear").disabled=!usable||!n;
    batchField("total").textContent="Označené "+n+(n>matched?" · z toho staršie "+(n-matched):"");
    batchField("settings").hidden=!n;
    batchField("settings").disabled=!usable;
    if(!n)resetBatch();
    for(const el of $("photo-list").querySelectorAll("[data-batch-pick]")){
      el.checked=photoSelection.has(el.dataset.batchPick);
      el.disabled=!usable||!ids.has(el.dataset.batchPick);
      el.closest(".photo-card").classList.toggle("batch-picked",el.checked);
    }
    batchOptions("ref_id",state.refs.map(r=>option(r.id,modelLabel(r),"")).join(""));
    const newest=String(state.last_photo_batch||"");
    const prefill=!!n&&!!newest&&defaultGroupApplied!==newest&&jobs.every(j=>j.photo_batch===newest);
    if(prefill){
      const sameModel=new Set(jobs.map(j=>String(j.ref_id||"")));
      batchField("ref_id").value=photoModelFilter||(sameModel.size===1?[...sameModel][0]:"");
      batchField("provider").value="kie_seedream_55";
      batchField("count").value="3";
      batchField("photo_format").value="post";
    }
    const rid=batchField("ref_id").value;
    const shared=rid||((new Set(jobs.map(j=>j.ref_id))).size===1?jobs[0]?.ref_id:"");
    const clothes=shared?wardrobeFor({ref_id:shared}):[];
    const mixed=!shared&&n>1;
    const randomAvailable=shared?clothes.length:mixed&&jobs.every(j=>wardrobeFor(j).length);
    batchOptions("outfit",option("reel","Zo zdrojovej fotky","")+option("reference","Z fotky modelky","")+
      (randomAvailable?option("random","Náhodne zo šatníka",""):"")+clothes.map(x=>option(x.id,x.name,"")).join(""));
    const outfit=batchField("outfit").value;
    const pic=batchField("outfit-preview"),url=safeMedia(clothes.find(c=>c.id===outfit)?.url);
    pic.hidden=!url;
    if(url&&pic.src!==url)pic.src=url;
    const provider=batchField("provider").value,format=batchField("photo_format").value;
    const sizes=["2K","3K","4K"].filter(size=>jobs.every(j=>resolutionsFor(provider||j.provider,format||j.photo_format||"original").includes(size)));
    batchOptions("kie_resolution",sizes.map(size=>option(size,size,"")).join(""));
    if(prefill){batchField("kie_resolution").value=sizes.includes("3K")?"3K":"";defaultGroupApplied=newest;}
    const notes=[];
    if(mixed)notes.push("Pre konkrétny outfit zvoľ jednu modelku.");
    if(rid&&!outfit&&jobs.some(j=>j.ref_id!==rid&&j.outfit&&!["reel","reference"].includes(j.outfit)))notes.push("Pri zmene modelky sa pôvodný šatník nahradí oblečením zo zdroja.");
    if((provider||format)&&!batchField("kie_resolution").value&&jobs.some(j=>!resolutionsFor(provider||j.provider,format||j.photo_format||"original").includes(j.kie_resolution||"2K")))notes.push("Nepodporované rozlíšenie sa zmení na 2K.");
    batchField("note").textContent=notes.join(" ");
    batchField("modifiers").hidden=!batchField("modify").checked;
    const patch=batchPatch(),changed=Object.keys(patch).length>0;
    const clearNotes=patch.modifiers==="";
    batchField("apply").disabled=!changed||clearNotes||!n||!usable;
    batchField("apply").textContent="Použiť na výber ("+n+")";
    batchField("info").textContent=clearNotes?"Doplň vlastné pokyny alebo zruš ich nahradenie.":changed?"Pred spustením ulož zmeny. Uloženie nespotrebuje kredity.":"Menia sa len nastavenia, ktoré zvolíš.";
    const runnable=jobs.every(j=>ready(j)&&imageModels.has(j.provider));
    $("photo-run").textContent="Spustiť vybrané ("+n+")";
    disable($("photo-run"),!usable||!n||changed||!runnable);
    $("photo-run").title=!n?"Vyber aspoň jednu scénu.":changed?"Použi alebo resetuj spoločné nastavenia.":!runnable?"Doplň modelku a generovanie pre všetky vybrané scény.":"Spustiť iba označené scény";
    photoArchiveControls();
  }
  batchField("all").onchange=e=>{
    photoSelection.clear();
    if(e.target.checked)for(const j of lastDrafts(filteredPhotoJobs()))photoSelection.add(j.id);
  };
  batchField("clear").onclick=()=>{photoSelection.clear();photoBatchControls()};
  batchField("reset").onclick=()=>{resetBatch();photoBatchControls()};
  batchPanel.addEventListener("change",photoBatchControls);
  batchField("modifiers").oninput=photoBatchControls;
  async function withPhotoSelection(task){
    if(batchBusy||!online||!csrfToken()||!photoSelection.size)return;
    const ids=[...photoSelection];
    batchBusy=true;photoBatchControls();
    try{
      if(!await photoSave)return;
      if(ids.length!==photoSelection.size||!ids.every(id=>photoSelection.has(id)))return toast("Výber sa zmenil. Skontroluj scény.",true);
      await task(ids);
    }catch(err){toast(errorText(err),true)}
    finally{batchBusy=false;photoBatchControls()}
  }
  batchField("delete").onclick=async()=>{if(!await photoSave)return;return archiveSelected([...photoSelection],batchField("delete"));};
  $("photo-remove-selected").onclick=async()=>{if(!await photoSave)return;return archiveSelected([...photoSelection,...photoArchiveSelection],$("photo-remove-selected"));};
  $("photo-select-other").onclick=()=>{const ids=[...$("photo-list").querySelectorAll("[data-photo-archive-pick]:not([disabled])")].map(e=>e.dataset.photoArchivePick),all=ids.every(id=>photoArchiveSelection.has(id));for(const id of ids){if(all)photoArchiveSelection.delete(id);else photoArchiveSelection.add(id)}photoArchiveControls()};
  $("photo-archive-clear").onclick=()=>{photoSelection.clear();photoArchiveSelection.clear();resetBatch();photoBatchControls()};
  batchField("apply").onclick=()=>withPhotoSelection(async ids=>{
    const patch=batchPatch();
    if(!Object.keys(patch).length||patch.modifiers==="")return;
    if("modifiers" in patch&&!await confirmAction("Nahradiť pokyny?","Vlastné pokyny sa nahradia pri "+ids.length+" vybraných scénach.","Použiť zmeny"))return;
    await api("/api/photo-batch",{method:"POST",body:{ids,patch}});
    revision++;lastPhotos="";resetBatch();await refresh();
    toast("Spoločné nastavenia uložené · "+ids.length+" scén.");
  });
  let archiveDetails=false;
  function photoGoTop(){if(page==="photos")window.scrollTo(0,0)}
  function splitPhotoGallery(photos){
    const ordered=[...photos].sort((a,b)=>(b.photo_order||0)-(a.photo_order||0)||Number(!!b.photo_pinned)-Number(!!a.photo_pinned));
    const recent=[],archive=[];
    for(const job of ordered){
      if(job.state==="done"&&job.variants?.some(v=>v.state==="done"&&safeMedia(v.output_url)))archive.push(job);
      else recent.push(job);
    }
    return {recent,archive};
  }
  function archivedPhotoTiles(jobs){
    return jobs.flatMap(j=>j.variants.filter(v=>v.state==="done"&&v.index>0&&safeMedia(v.output_url)).map(v=>{
      const src=safeMedia(v.output_url);
      return '<article class="archive-photo" data-id="'+escape(j.id)+'"><a class="archive-image" href="'+escape(src)+'" target="_blank" rel="noopener" title="'+escape(j.name)+'"><img loading="lazy" src="'+escape(src)+'" alt="'+escape(j.name)+'"></a>'+
        '<div class="archive-meta"><strong title="'+escape(j.name)+'">'+escape(j.name)+'</strong><span>'+escape(j.photo_format==="post"?"Post 4:5":j.photo_format==="story"?"Story 9:16":"Originál")+'</span><span class="pill success">Hotová</span></div><div class="archive-actions">'+(!j.face_repair?'<button type="button" class="btn btn-sm" data-remix="'+v.index+'">Upraviť</button>':'')+'<button type="button" class="btn btn-primary btn-sm" data-carousel="'+v.index+'">Carousel</button><a class="btn btn-sm" href="'+escape(src)+'" download>Stiahnuť</a></div></article>';
    })).join("");
  }
  function renderPhotos(){
    if(!state.templates)return;
    initTemplates();
    const list=$("photo-list");
    photoBatchControls();
    modelFilters();syncModelChips();
    const gallery=filteredPhotoJobs();
    $("photo-gallery-count").textContent=gallery.reduce((n,j)=>n+variants(j).filter(v=>v.state==="done"&&safeMedia(v.output_url)).length,0)+" hotových";
    const sig=JSON.stringify([gallery,state.refs,refNames,archiveDetails,state.last_photo_batch,photoModelFilter]);
    if(sig===lastPhotos||photoPress||list.contains(document.activeElement)&&!document.activeElement.hasAttribute("data-batch-pick")&&["SELECT","TEXTAREA","INPUT"].includes(document.activeElement.tagName))return;
    lastPhotos=sig;
    const visible=page==="photos",oldY=window.scrollY,oldX=list.querySelector(".photo-archive-track")?.scrollTop||0;
    const anchor=visible&&oldY>120?[...list.querySelectorAll(".photo-card[data-id],.photo-archive")].find(el=>el.getBoundingClientRect().bottom>90):null;
    const anchorKey=anchor?.dataset.id||anchor?.id||"",anchorTop=anchor?.getBoundingClientRect().top||0;
    const previousOpen=list.querySelector(".previous-drafts")?.open;
    const opened=new Set([...list.querySelectorAll("details[open]")].map(el=>(el.closest("[data-id]")?.dataset.id||"")+el.querySelector("summary").textContent));
    const {recent,archive}=splitPhotoGallery(gallery);
    const renderCard=j=>{
      const disabled=started(j)?"disabled":"";
      const fastAllowed=imageModels.has(j.provider);

      const photoDone=j.variants.filter(v=>v.state==="done").length;
      const photoUrl=safeMedia(j.generated_url)||safeMedia(j.variants.find(v=>safeMedia(v.output_url))?.output_url);
      return `<article class="photo-card ${disabled?"frozen-job":"draft-job"}" data-id="${j.id}"><div class="photo-line">
        <a target="_blank" href="${safeMedia(j.source_url)}"><img src="${safeMedia(j.source_url)}" alt="Scéna"></a>
        <div>${batchEligible(j)?`<label class="batch-pick"><input type="checkbox" data-batch-pick="${escape(j.id)}" aria-label="Vybrať scénu ${escape(j.name)}"> Vybrať</label>`:canArchiveJob(j)?`<label class="batch-pick"><input type="checkbox" data-photo-archive-pick="${escape(j.id)}" aria-label="Vybrať na odobratie ${escape(j.name)}"> Vybrať</label>`:""}<strong>${escape(j.name)}</strong><p>${pill(j.state,{...JOB_LABELS,analyzing:["Analýza obrázka","working"]})} · ${photoDone}/${j.count} hotových</p><p>${escape(j.stage)}</p></div>
        <div class="button-row">${["done","partial","error"].includes(j.state)&&!j.face_repair?'<button type="button" class="btn btn-primary" data-copy-job>Znova s úpravami</button>':""}${j.carousel&&!j.photo_pinned?'<button type="button" class="btn btn-sm" data-photo-top>Presunúť karusel hore</button>':""}${fastAllowed?'<button class="btn btn-sm" data-action="job-preview">Náhľad promptu</button>':""}${photoUrl?'<a class="btn btn-sm" target="_blank" rel="noopener" href="'+photoUrl+'">Otvoriť výsledok</a>':""}${j.folder?'<button class="btn btn-sm" data-action="open-job-folder">Úloha</button>'+(j.sorted_media?'<button class="btn btn-sm" data-action="show-desktop">Fotky modelky</button>':"")+'':""}
        ${fastAllowed&&["error","partial"].includes(j.state)?'<button class="btn" data-action="retry">Zopakovať</button>':""}
        ${canArchiveJob(j)?'<button class="btn btn-sm" data-action="delete-job">Odobrať</button>':""}</div></div>
        <details class="photo-editor-fold"><summary>Nastavenia série</summary>
        ${disabled?'<details class="settings-fold"><summary>Nastavenia · '+escape(imageModels.get(j.provider)||j.provider||"")+' · '+escape(j.kie_resolution||"")+' · '+escape(outfitName(j))+'</summary>':""}
        <div class="photo-fields">
        <label class="field">Modelka<select data-photo="ref_id" ${j.carousel?"disabled":disabled}>${option("","Vybrať modelku",j.ref_id)}${state.refs.map(r=>option(r.id,modelLabel(r,r.id===j.ref_id?j:null),j.ref_id)).join("")}</select></label>
        <label class="field">Generovanie<select data-photo="provider" ${disabled}>${!fastAllowed?option(j.provider||"",j.provider==="openai"?"OpenAI · história":"Vyber poskytovateľa",j.provider||""):""}${imageOptions(j.provider)}</select></label>
        <label class="field">${j.carousel?"Ďalšie":"Počet"}<select data-photo="count" ${disabled}>${[1,3,5,10].map(n=>option(n,n,j.count)).join("")}</select></label>
        <label class="field">Formát fotky<select data-photo="photo_format" ${disabled}>${photoFormats.map(([key,label])=>option(key,label,j.photo_format||"original")).join("")}</select></label>
        ${fastAllowed?`<label class="field">Rozlíšenie<select data-photo="kie_resolution" ${disabled}>${resolutionsFor(j.provider,j.photo_format||"original").map(v=>option(v,v+" · "+priceLabel(j.provider,v,1,j.photo_format||"original"),j.kie_resolution||"2K")).join("")}</select></label>`:""}</div>
        ${outfitPreview(j,disabled)}
        ${j.carousel?'<p>Hotová fotka je jediná predloha. Pozadie, oblečenie, šperky, identita, kamera a svetlo zostávajú rovnaké. Mení sa len jemná póza.</p>':""}
        ${fastAllowed&&!disabled?'<p>Generovanie čerpá kredity KIE.AI. Pri formáte IG sa uloží aj originál.</p>':""}
        ${j.provider==="kie_seedream_55"?'<p>Seedream 5.5 · Každá referencia môže mať najviac 10 MB. Pre 3K vyber IG príspevok alebo Story. Pri 4:5 sa výstup 3:4 oreže.</p>':""}
        ${!disabled?`<label class="field">Vlastné pokyny pre túto sériu (voliteľné)<textarea rows="2" maxlength="1500" data-photo="modifiers" placeholder="Napr. pohľad mimo objektívu alebo záber mierne zhora">${escape(j.modifiers||"")}</textarea></label>`:escape(j.modifiers||"")}
        ${disabled?"</details>":""}</details>
        ${j.state==="error"&&j.error?.includes("503")&&j.analysis_prompt&&!j.analysis&&j.variants.every(v=>v.state==="pending"&&!v.job_id&&!v.output_url)?'<div><button type="button" class="btn btn-primary" data-flash-retry>Skúsiť cez Gemini 3.8 Flash</button></div>':""}
        ${j.error?'<p class="variant-error">'+escape(j.error)+'</p>':""}
        ${fastAllowed&&ready(j)&&j.state!=="queued"?'<div><button class="btn btn-dark" data-single="'+j.id+'">'+(j.carousel?"Spustiť tento carousel":"Spustiť túto sériu")+'</button></div>':""}
        ${j.analysis_prompt?promptBlock("Zadanie pre Gemini",j.analysis_prompt):""}
        ${photoResults(j)}</article>`
    };
    const latest=lastDrafts(recent);
    const older=recent.filter(j=>batchEligible(j)&&!latest.includes(j));
    const rest=recent.filter(j=>!batchEligible(j));
    const cards=rows=>'<div class="photo-recent">'+rows.map(renderCard).join("")+'</div>';
    const heading=(label,n)=>'<div class="photo-section-title"><h2>'+label+'</h2><span class="photo-count">'+n+'</span></div>';
    const recentHtml=(latest.length?heading("Posledné nahrávanie",latest.length)+cards(latest):"")+
      (older.length?'<details class="previous-drafts"><summary>Staršie nespustené fotky ('+older.length+')</summary>'+cards(older)+'</details>':"")+
      (rest.length?heading("Ostatné úlohy",rest.length)+cards(rest):"");
    const archiveHtml=archivedPhotoTiles(archive);
    const archiveCount=archive.reduce((n,j)=>n+j.variants.filter(v=>v.state==="done"&&v.index>0&&safeMedia(v.output_url)).length,0);
    list.innerHTML=recentHtml||(!archiveHtml?'<div class="photo-empty">Pridaj fotky alebo zmeň filter modelky.</div>':"");
    if(archiveHtml){
      list.insertAdjacentHTML("afterbegin",'<section class="photo-archive" id="photo-archive"><div class="photo-section-title"><div><h2>Hotové fotografie</h2><p class="muted">'+archiveCount+' fotografií · najnovšie navrchu</p></div><div class="archive-nav"><button type="button" class="btn btn-sm" data-archive-scroll="-1" aria-label="Predchádzajúce fotografie">‹</button><button type="button" class="btn btn-sm" data-archive-scroll="1" aria-label="Nasledujúce fotografie">›</button></div></div><div class="photo-archive-track" tabindex="0" aria-label="Hotové fotografie">'+archiveHtml+'</div><button type="button" class="btn btn-quiet btn-sm" data-archive-details aria-expanded="'+archiveDetails+'">'+(archiveDetails?'Skryť podrobnosti hotových úloh':'Zobraziť podrobnosti hotových úloh')+'</button>'+(archiveDetails?'<div class="photo-archive-expanded">'+archive.map(renderCard).join("")+'</div>':'')+'</section>');
    }
    for(const el of list.querySelectorAll("details"))el.open=opened.has((el.closest("[data-id]")?.dataset.id||"")+el.querySelector("summary").textContent);
    const oldDrafts=list.querySelector(".previous-drafts");
    if(oldDrafts)oldDrafts.open=previousOpen??(!latest.length&&!incomingGroup);
    photoBatchControls();
    const track=list.querySelector(".photo-archive-track");
    if(track)track.scrollTop=oldX;
    if(visible&&anchorKey){
      const target=[...list.querySelectorAll(".photo-card[data-id],.photo-archive")].find(el=>(el.dataset.id||el.id)===anchorKey);
      if(target)window.scrollTo(0,Math.max(0,window.scrollY+target.getBoundingClientRect().top-anchorTop));
      else window.scrollTo(0,oldY);
    }
  }
  $("scene-input").onchange=e=>{enqueueUploads(e.target.files,"scene");e.target.value=""};
  let photoPress=false;
  $("photo-list").addEventListener("pointerdown",e=>{photoPress=!!e.target.closest("button")});
  window.addEventListener("pointerup",()=>{photoPress=false});
  window.addEventListener("pointercancel",()=>{photoPress=false});
  let photoSave=Promise.resolve(true);
  $("photo-list").onchange=e=>{
    if(e.target.hasAttribute("data-photo-archive-pick")){
      const id=e.target.dataset.photoArchivePick;if(!batchBusy&&!archiveBusy&&e.target.checked&&canArchiveJob(getJob(id)))photoArchiveSelection.add(id);else photoArchiveSelection.delete(id);photoArchiveControls();return;
    }
    if(e.target.hasAttribute("data-batch-pick")){
      const id=e.target.dataset.batchPick;
      if(!batchBusy&&e.target.checked&&state.photos.some(j=>j.id===id&&batchEligible(j)))photoSelection.add(id);
      else if(!batchBusy)photoSelection.delete(id);
      photoBatchControls();return;
    }
    const f=e.target.dataset.photo;
    if(!f)return;
    const id=e.target.closest("[data-id]").dataset.id,value=e.target.value;
    if(e.target.tagName==="SELECT")e.target.blur();
    photoSave=photoSave.then(async()=>{
      try{await api("/api/job",{method:"POST",body:{id,[f]:f==="count"?Number(value):value}});revision++;lastPhotos="";await refresh();return true}
      catch(err){toast(errorText(err),true);return false}
    });
  };
  async function runPhotos(id,ids=null){
    if(!await photoSave)return;
    const data=await api("/api/state");
    const jobs=data.jobs.filter(j=>!j.archived_at&&j.kind==="image"&&(ids?ids.includes(j.id)&&batchEligible(j):id&&j.id===id)&&ready(j)&&j.state!=="queued"&&imageModels.has(j.provider));
    if(ids&&(!ids.length||jobs.length!==ids.length))return toast("Niektorá označená scéna už nie je pripravená. Skontroluj výber.",true);
    if(!jobs.length)return toast("Pridaj scénu a vyber modelku.",true);
    const kieNote=jobs.map(j=>kieCost(j.provider,j.kie_resolution||"2K",variants(j).filter(v=>v.state!=="done"&&!v.job_id).length,j.photo_format||"original")).join("")+" Carousel posiela iba pôvodnú hotovú fotku ako pevnú predlohu. Ostatné fotky používajú nastavené referencie.";
    const geminiCount=jobs.filter(j=>!j.face_repair).length;
    const prepNote=geminiCount?" Rozbor Gemini cez KIE.AI: "+geminiCount+" scén; môže byť spoplatnený.":" Bez volania Gemini.";
    if(await confirmAction("Spustiť fotografovanie?",`Počet scén ${jobs.length} · nové obrázky ${jobs.reduce((s,j)=>s+j.count,0)}. Generovanie obrázkov môže byť spoplatnené.${prepNote}${kieNote}`,"Spustiť")){
      await api("/api/run",{method:"POST",body:{ids:jobs.map(j=>j.id)}});
      for(const j of jobs)photoSelection.delete(j.id);
      revision++;await refresh()
    }
  }
  $("photo-run").disabled=true;
  $("photo-run").textContent="Spustiť vybrané (0)";
  $("photo-run").onclick=()=>withPhotoSelection(ids=>runPhotos(null,ids));
  $("photo-list").onclick=async e=>{
    const pick=e.target.closest("[data-garment]");
    if(pick){
      const sel=pick.closest(".wear-panel").querySelector("select");
      if(!sel.disabled && sel.value!==pick.dataset.garment){
        sel.value=pick.dataset.garment;
        sel.dispatchEvent(new Event("change",{bubbles:true}));
      }
      return;
    }
    const b=e.target.closest("button");if(!b)return;
    if(b.hasAttribute("data-archive-scroll")){
      const track=$("photo-list").querySelector(".photo-archive-track");
      if(track)track.scrollBy({top:Number(b.dataset.archiveScroll)*Math.max(180,track.clientHeight*.8),behavior:"smooth"});
      return;
    }
    if(b.hasAttribute("data-archive-details")){
      archiveDetails=!archiveDetails;lastPhotos="";renderPhotos();return;
    }
    if(b.hasAttribute("data-flash-retry")){
      const id=b.closest("[data-id]").dataset.id;
      const job=getJob(id);
      if(await confirmAction("Zopakovať rozbor cez Gemini 3.8 Flash?","Rozbor cez KIE.AI môže čerpať kredity. Po úspechu sa automaticky spustí generovanie s pôvodnými nastaveniami."+kieCost(job.provider,job.kie_resolution,job.count,job.photo_format),"Spustiť")){
        return busyButton(b,async()=>{await api("/api/retry",{method:"POST",body:{id,flash_retry:true}});revision++;await refresh()});
      }
      return;
    }
    if(b.hasAttribute("data-manage-rack")){openWardrobe(getJob(b.closest("[data-id]").dataset.id).ref_id);return}
    if(b.hasAttribute("data-all-clothes")){
      const job=state.photos.find(j=>j.id===b.closest("[data-id]").dataset.id);
      if(job)chooseOutfit(job);
      return;
    }
    if(b.hasAttribute("data-copy-job")||b.dataset.remix){
      const id=b.closest("[data-id]").dataset.id;
      return busyButton(b,async()=>{
        const body={id};
        if(b.dataset.remix)body.index=Number(b.dataset.remix);
        const result=await api("/api/photo-copy",{method:"POST",body});
        revision++;lastPhotos="";await refresh();
        photoGoTop();
        toast("Kópia je pripravená hore. Uprav nastavenia a spusti generovanie.");
      });
    }
    if(b.dataset.single)return busyButton(b,()=>runPhotos(b.dataset.single));
    if(b.hasAttribute("data-cover")||b.hasAttribute("data-photo-top")){
      const id=b.closest("[data-id]").dataset.id;
      const top=b.hasAttribute("data-photo-top");
      return busyButton(b,async()=>{
        await api(top?"/api/photo-top":"/api/photo-cover",{method:"POST",body:{id,index:Number(b.dataset.cover||0)}});
        revision++;lastPhotos="";await refresh();
        toast(top?"Karusel je hore.":"Poradie fotiek je uložené.");
        if(top)photoGoTop();
      });
    }
    if(!b.dataset.carousel)return;
    const id=b.closest("[data-id]").dataset.id;
    await busyButton(b,async()=>{
      const result=await api("/api/carousel",{method:"POST",body:{id,index:Number(b.dataset.carousel)}});
      revision++;await refresh();
      photoGoTop();
      toast("Carousel je pripravený. Vyber počet ďalších záberov a spusti sériu.");
    });
  };
  $("template-save").onclick=()=>busyButton($("template-save"),async()=>{
    await api("/api/templates",{method:"POST",body:{templates:templateValues()}});revision++;
    const updated=await api("/api/state");state.templates=updated.templates;
    for(const k of Object.keys(templateNames))if(!$("tpl-"+k).value.trim())$("tpl-"+k).value=updated.templates[k];
    await updatePreview();toast("Prompty sú uložené.")
  });
  function gradeRenderer(canvas,img){
    const gl=canvas.getContext("webgl2",{alpha:false,antialias:false,preserveDrawingBuffer:true});
    const W=img.naturalWidth,H=img.naturalHeight;
    if(!gl || Math.max(W,H)>gl.getParameter(gl.MAX_TEXTURE_SIZE))throw Error("Pre editor zapni hardvérovú akceleráciu v prehliadači s WebGL 2.");
    const program=gl.createProgram();
    function shader(type,text){
      const sh=gl.createShader(type);
      gl.shaderSource(sh,text);gl.compileShader(sh);
      if(!gl.getShaderParameter(sh,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(sh));
      gl.attachShader(program,sh);gl.deleteShader(sh);
    }
    shader(gl.VERTEX_SHADER,`#version 300 es
    out vec2 uv;
    void main(){
      vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);
      uv=vec2(p.x,1.-p.y);
      gl_Position=vec4(p*2.-1.,0.,1.);
    }`);
    shader(gl.FRAGMENT_SHADER,`#version 300 es
    precision highp float;
    uniform sampler2D photo;
    uniform vec4 a,b,c;
    in vec2 uv;
    out vec4 color;
    float lum(vec3 v){return dot(v,vec3(.2126,.7152,.0722));}
    vec3 blur4(vec2 r){
      return .25*(texture(photo,uv+r).rgb+texture(photo,uv-r).rgb+texture(photo,uv+vec2(r.x,-r.y)).rgb+texture(photo,uv+vec2(-r.x,r.y)).rgb);
    }
    void main(){
      vec3 v=texture(photo,uv).rgb;
      vec2 res=vec2(textureSize(photo,0));
      vec2 d=1./res;
      if(c.x>0.)v+=c.x*(v-blur4(d))*.95;
      if(c.y>0.||c.z>0.){
        vec3 soft=.5*blur4(d*3.)+.5*blur4(d*7.);
        v+=c.y*.6*(lum(v)-lum(soft));
        v+=c.z*.32*soft*soft*(1.-v);
      }
      float l=clamp(lum(v),0.,1.);
      v+=a.z*.48*(1.-smoothstep(.0,.68,l))*sqrt(l);
      v+=a.w*.45*smoothstep(.32,1.,l)*sqrt(1.-l);
      v=v*exp2(b.w*1.35);
      v+=(a.x*.32);
      v=(v-.45)*exp2(a.y)+.45;
      v+=vec3(.136*b.x,-.075*b.y,-.136*b.x)+.035*b.y;

      v=mix(vec3(lum(v)),v,max(0.,1.+b.z));
      if(c.w>0.){
        highp uvec2 xy=uvec2(floor(uv*res));
        highp uint n=xy.x*1664525u+xy.y*1013904223u;
        n=(n^(n>>16u))*2246822519u;
        v+=(float(n&65535u)/65535.-.5)*c.w*.19;
      }
      color=vec4(clamp(v,0.,1.),1.);
    }`);
    gl.linkProgram(program);
    if(!gl.getProgramParameter(program,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(program));
    gl.useProgram(program);
    const tex=gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D,tex);
    for(const key of [gl.TEXTURE_WRAP_S,gl.TEXTURE_WRAP_T])gl.texParameteri(gl.TEXTURE_2D,key,gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR_MIPMAP_LINEAR);
    gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,img);
    gl.generateMipmap(gl.TEXTURE_2D);
    const uniforms=["a","b","c"].map(k=>gl.getUniformLocation(program,k));
    return {draw(values,maxSide){
      const scale=Math.min(1,maxSide/Math.max(W,H));
      const w=Math.max(1,Math.round(W*scale)),h=Math.max(1,Math.round(H*scale));
      if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h}
      gl.viewport(0,0,w,h);
      uniforms.forEach((u,i)=>gl.uniform4fv(u,values.slice(i*4,i*4+4).map(n=>n/100)));
      gl.drawArrays(gl.TRIANGLES,0,3);
      if(gl.isContextLost()||gl.drawingBufferWidth!==w||gl.drawingBufferHeight!==h||(maxSide===Infinity&&gl.getError()!==gl.NO_ERROR))throw Error("Záber sa nepodarilo spracovať. Skús ho otvoriť znova.");
    },dispose(){gl.deleteTexture(tex);gl.deleteProgram(program);gl.getExtension("WEBGL_lose_context")?.loseContext()}};
  }

  async function editOpening(job){
    const live=job.state==="review",img=new Image();
    img.src=safeMedia(job.grade_source||job.generated_url);
    await img.decode();
    const W=img.naturalWidth,H=img.naturalHeight;
    const dialog=document.createElement("dialog");
    dialog.className="grade-space";
    dialog.setAttribute("aria-label","Farby úvodnej snímky");
    dialog.innerHTML=`<header><div><strong>Úvodná snímka</strong><small>${W} × ${H} px</small></div>
      <div><button data-back title="Späť">↶</button><button data-next title="Znova">↷</button><button data-close aria-label="Zavrieť">✕</button></div></header>
      <main><section><div class="grade-view"><canvas></canvas></div>
      <nav><button data-less aria-label="Oddialiť">−</button><button data-fit title="Prispôsobiť">100 %</button><button data-more aria-label="Priblížiť">+</button>
      <button data-before aria-pressed="false">Pred / po</button></nav></section>
      <aside><div class="grade-style"><select aria-label="Použiť štýl"></select><button data-add title="Uložiť štýl">＋ Štýl</button><button data-remove title="Odstrániť vlastný štýl">×</button></div>
      <div class="grade-name" hidden><input type="text" maxlength="48" placeholder="Názov štýlu" aria-label="Názov štýlu"><button data-store>Uložiť</button></div>
      <button data-default></button><div class="grade-controls"></div><button data-clear>Vynulovať všetko</button></aside></main>
      <footer><span role="status">${live?"Video čaká na potvrdenie.":"Úpravu si môžeš stiahnuť. Už odoslané video sa nezmení."}</span>
      <button data-download>Stiahnuť PNG</button>${live?'<button data-save>Uložiť úpravu</button><button class="grade-go" data-go>Použiť vo videu →</button>':""}</footer>`;
    const q=s=>dialog.querySelector(s),btn=k=>q("[data-"+k+"]"),view=q(".grade-view"),canvas=q("canvas"),status=q("[role=status]");
    const render=gradeRenderer(canvas,img);
    const zero=Array(12).fill(0);
    let current=job.generated_url,values=[...(job.grade_values||zero)],saved=values.join(),zoom=1,compare=false,raf=0,timer=0,locked=false;
    const stack=[values.slice()],redo=[];
    const fields=["Jas","Kontrast","Tiene","Svetlá","Teplota","Odtieň","Sýtosť","Expozícia","Ostrosť","Štruktúra","Žiara","Zrno"];
    const controls=q(".grade-controls");
    controls.innerHTML=fields.map((label,i)=>`<div><label for="grade${i}">${label}</label><button title="Vynulovať"></button><input id="grade${i}" type="range" min="${i<8?-100:0}" max="100" step="1" value="0"></div>`).join("");
    const rows=[...controls.children];
    function paint(limit=1440){
      if(locked||!dialog.open)return;
      try{render.draw(compare?zero:values,limit)}catch(e){status.textContent=e.message}
    }
    function preview(){
      if(!raf)raf=requestAnimationFrame(()=>{raf=0;paint(1080)});
      clearTimeout(timer);
      timer=setTimeout(()=>paint(zoom>1?Infinity:2048),125);
    }
    function sync(i){
      const slider=rows[i].querySelector("input"),n=values[i];
      slider.value=n;
      rows[i].querySelector("button").textContent=(n>0?"+":"")+n;
      const pos=i<8?(n+100)/2:n;
      slider.style.setProperty("--from",Math.min(i<8?50:0,pos)+"%");
      slider.style.setProperty("--to",Math.max(i<8?50:0,pos)+"%");
    }
    function history(){
      if(stack.at(-1).join()!==values.join()){stack.push(values.slice());redo.length=0}
      btn("back").disabled=stack.length<2;btn("next").disabled=!redo.length;
    }
    function set(v){
      values=v.slice();compare=false;btn("before").setAttribute("aria-pressed","false");
      rows.forEach((_,i)=>sync(i));history();preview();
    }
    rows.forEach((row,i)=>{
      const slider=row.querySelector("input");
      slider.oninput=()=>{
        values[i]=Number(slider.value);compare=false;btn("before").setAttribute("aria-pressed","false");
        sync(i);preview();
      };
      slider.onchange=history;
      slider.onwheel=e=>{
        if(document.activeElement!==slider)return;
        e.preventDefault();
        slider.value=Number(slider.value)+(e.deltaY<0?1:-1);
        slider.oninput();history();
      };
      slider.title="Presne po 1 pomocou šípok alebo kolieska po kliknutí.";
      row.querySelector("button").onclick=()=>{values[i]=0;set(values)};
    });
    btn("back").onclick=()=>{if(stack.length>1){redo.push(stack.pop());set(stack.at(-1))}};
    btn("next").onclick=()=>{if(redo.length){stack.push(redo.pop());set(stack.at(-1))}};
    btn("clear").onclick=()=>set(zero);
    btn("before").onclick=()=>{compare=!compare;btn("before").setAttribute("aria-pressed",String(compare));paint(zoom>1?Infinity:2048)};
    const presets={"Prirodzené svetlo":[2,4,14,-16,3,0,-3,0,12,4,0,6],"Chladný Goth":[-3,9,5,-12,-12,3,-14,0,13,9,0,8],"Zlatá hodina":[2,-5,10,-16,20,3,4,2,6,0,16,5],"Jemný film":[1,-10,18,-20,5,2,-9,0,5,3,7,18],"Čiernobiela":[0,15,12,-16,0,0,-100,0,10,8,0,12]};
    const select=q("select"),nameBox=q(".grade-name"),nameInput=nameBox.querySelector("input");
    let styles=state.frame_styles||{};
    const profile=state.refs?.find(r=>r.id===job.ref_id);
    let preferred=profile?.default_grade||"";
    function showDefault(){
      const selected=select.value.startsWith("u")?select.value.slice(1):"";
      btn("default").hidden=!profile||(!selected&&!preferred);
      btn("default").textContent=selected&&selected!==preferred?"Používať automaticky pre túto modelku":"Zrušiť automatický štýl · "+preferred;
    }
    btn("default").onclick=async()=>{
      const k=select.value.startsWith("u")?select.value.slice(1):"";
      const name=k===preferred?"":k;
      try{
        await api("/api/grade-default",{method:"POST",body:{id:job.ref_id,name}});
        profile.default_grade=preferred=name;revision++;showDefault();void refresh();
        status.textContent=name?"Ďalšie videá tejto modelky použijú štýl "+name+".":"Automatický štýl vypnutý.";
      }catch(e){status.textContent=errorText(e)}
    };
    function list(chosen=""){
      select.replaceChildren(new Option("Vybrať štýl",""));
      for(const [group,dict,prefix] of [["Moje štýly",styles,"u"],["Predvoľby",presets,"p"]]){
        const g=document.createElement("optgroup");g.label=group;
        for(const key of Object.keys(dict))g.append(new Option(key,prefix+key));
        if(g.children.length)select.append(g);
      }
      select.value=chosen;showDefault();btn("remove").disabled=!chosen.startsWith("u");
    }
    select.onchange=()=>{showDefault();const k=select.value;btn("remove").disabled=!k.startsWith("u");if(k)set((k[0]==="u"?styles:presets)[k.slice(1)])};
    btn("add").onclick=()=>{nameBox.hidden=!nameBox.hidden;nameInput.value=select.value.startsWith("u")?select.value.slice(1):"";if(!nameBox.hidden)nameInput.focus()};
    async function store(remove){
      const name=remove?select.value.slice(1):nameInput.value.trim();
      if(!name){status.textContent="Zadaj názov štýlu.";return}
      if((remove||Object.hasOwn(styles,name))&&!confirm((remove?"Odstrániť":"Prepísať")+" štýl „"+name+"“?"))return;
      try{
        styles=await api("/api/grade-preset",{method:"POST",body:{name,values,remove}});
        state.frame_styles=styles;if(remove&&preferred===name)preferred="";revision++;list(remove?"":"u"+name);nameBox.hidden=true;
        status.textContent=remove?"Štýl odstránený.":"Štýl uložený pre ďalšie zábery.";
      }catch(e){status.textContent=errorText(e)}
    }
    btn("store").onclick=()=>store(false);btn("remove").onclick=()=>store(true);
    function size(n){
      const cx=canvas.offsetWidth<=view.clientWidth?.5:(view.scrollLeft+view.clientWidth/2)/canvas.offsetWidth,cy=canvas.offsetHeight<=view.clientHeight?.5:(view.scrollTop+view.clientHeight/2)/canvas.offsetHeight;
      zoom=Math.min(5,Math.max(1,n));
      const f=zoom*Math.min(view.clientWidth/W,view.clientHeight/H);
      canvas.style.width=W*f+"px";canvas.style.height=H*f+"px";
      view.scrollLeft=(zoom===1?.5:cx)*W*f-view.clientWidth/2;
      view.scrollTop=(zoom===1?.5:cy)*H*f-view.clientHeight/2;
      btn("fit").textContent=Math.round(zoom*100)+" %";preview();
    }
    btn("less").onclick=()=>size(zoom-.5);btn("more").onclick=()=>size(zoom+.5);btn("fit").onclick=()=>size(1);
    view.ondblclick=()=>size(zoom===1?2:1);
    view.onwheel=e=>{e.preventDefault();size(zoom+(e.deltaY<0?.25:-.25))};
    let drag;
    view.onpointerdown=e=>{view.setPointerCapture(e.pointerId);drag=[e.clientX+view.scrollLeft,e.clientY+view.scrollTop]};
    view.onpointermove=e=>{if(drag){view.scrollLeft=drag[0]-e.clientX;view.scrollTop=drag[1]-e.clientY}};
    view.onlostpointercapture=()=>drag=null;
    async function apply(action){
      if(locked)return;
      if(action==="go"&&!confirm("Odoslať tento záber a pokračovať vo vytvorení videa cez ChatGPT?"))return;
      locked=true;dialog.inert=true;status.textContent="Pripravujem plné rozlíšenie…";
      try{
        const changed=saved!==values.join();
        let blob;
        if(action==="download"||(changed&&values.some(Boolean))){
          render.draw(values,Infinity);
          blob=await new Promise(resolve=>canvas.toBlob(resolve,"image/png"));
          if(!blob)throw Error("Nepodarilo sa uložiť PNG.");
        }
        if(action==="download"){
          const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download="Uvod-"+job.id.slice(0,10)+".png";a.click();
          setTimeout(()=>URL.revokeObjectURL(a.href),30000);status.textContent="PNG je pripravené.";return;
        }
        if(changed){
          const args=new URLSearchParams({id:job.id,current,values:JSON.stringify(values)});
          current=(await api("/api/grade-save?"+args,{method:"POST",raw:true,body:blob||new Blob(),contentType:"image/png",timeout:90000})).url;
          saved=values.join();revision++;
        }
        status.textContent="Uložené. Video čaká na potvrdenie.";
        if(action==="go"){
          await api("/api/grade-continue",{method:"POST",body:{id:job.id,current}});
          revision++;dialog.close();toast("Video pokračuje s vybraným záberom.");
        }
      }catch(e){status.textContent=errorText(e)}
      finally{locked=false;dialog.inert=false;preview();if(live)void refresh()}
    }
    for(const k of ["save","go","download"])if(btn(k))btn(k).onclick=()=>apply(k);
    const close=()=>{if(!locked&&(values.join()===saved||confirm("Zavrieť bez uloženia posledných úprav?")))dialog.close()};
    btn("close").onclick=close;dialog.oncancel=e=>{e.preventDefault();close()};
    const observer=new ResizeObserver(()=>size(zoom));
    dialog.onclose=()=>{observer.disconnect();cancelAnimationFrame(raf);clearTimeout(timer);render.dispose();dialog.remove()};
    document.body.append(dialog);dialog.showModal();list();size(1);set(values);observer.observe(view);
  }

  // Inside the ReelStudio closure, before the initial setPage().
  const talk = (() => {
    const profiles={goth:"Goth",milf:"Milf",skater:"Korčuliarka",normal:"Normal"};
    const languages={ENG:"Angličtina",SK:"Slovenčina",GER:"Nemčina",ITA:"Taliančina"};
    const providers={higgsfield:"Higgsfield · iba 0 kreditov",kie:"KIE.AI · platené video"};
    const viaHiggsfield=j=>j.provider==="higgsfield";
    const viaKie=j=>j.provider==="kie"||(!j.provider&&j.credits>0);
    const connected=()=>state.connection?.connected===true;
    const codes=Object.keys(languages);
    const voice=(profile,lang)=>state.voices?.[profile+":"+lang];
    const menu=(obj,current)=>Object.entries(obj).map(([k,v])=>option(k,v,current)).join("");
    const guessed=ref=>{
      if(ref?.model_style && profiles[ref.model_style])return ref.model_style;
      const name=ref?refName(ref).toLowerCase():"";
      if(/korčul|korcul|skater/.test(name))return "skater";
      if(/milf/.test(name))return "milf";
      if(/goth/.test(name))return "goth";
      return profiles[ref?.model_style]?ref.model_style:"normal";
    };
    const mic='<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3M9 22h6"/></svg>';
    document.querySelector('[data-page="photos"]').insertAdjacentHTML("afterend",'<a class="nav-item" href="#talk" data-page="talk" title="Hovoriace videá" aria-label="Hovoriace videá">'+mic+'Hovoriace videá</a>');
    const section=document.createElement("section");
    section.className="page";section.id="page-talk";section.hidden=true;
    section.setAttribute("aria-labelledby","talk-heading");
    $("page-photos").after(section);
    section.innerHTML=`
      <div class="page-heading"><div><div class="eyebrow">SEEDANCE 2.5 · HIGGSFIELD / KIE.AI</div>
      <h1 id="talk-heading">Hovoriace videá<span class="accent">.</span></h1>
      <p>Vyber fotku, napíš repliku a označ jazyky. Pred spustením každej verzie uvidíš preklad, prompt aj cenu videa.</p></div>
      <button class="btn btn-dark" id="talk-to-bank">${mic} Moje hlasy</button></div>
      <div class="talk-compose">
        <article class="talk-card">
          <div class="talk-head"><h2>Úvodná fotka</h2><button class="btn btn-sm" id="talk-new-photo">+ Vytvoriť fotku</button></div>
          <label class="field">Modelka<select id="talk-ref"></select></label>
          <a id="talk-preview" target="_blank" rel="noopener" aria-label="Zväčšiť vybranú fotku"><img alt="Vybraná fotka" hidden><span>Vyber hotovú fotku alebo vytvor novú v časti Obrázky.</span></a>
          <div id="talk-photos" aria-label="Hotové fotky vybranej modelky"></div>
          <p>Novú scénu vygeneruj v časti <a class="accent" href="#photos">Obrázky</a> cez Seedream, GPT Image alebo iný model. Potom sa sem vráť. Fotka určí vzhľad a kompozíciu, prvý záber sa môže mierne líšiť.</p>
        </article>
        <article class="talk-card">
          <div class="talk-head"><h2>Text a prednes</h2><span class="talk-muted" id="talk-meter"></span></div>
          <div class="talk-provider">
            <label class="field">Generovanie videa<select id="talk-provider">${menu(providers,"higgsfield")}</select></label>
            <p id="talk-provider-note"></p>
            <a href="#settings" data-hf-settings class="accent" hidden>Pripojiť Higgsfield v Nastaveniach ↗</a>
          </div>
          <label class="field">Čo má modelka povedať?
            <textarea id="talk-script" maxlength="1800" rows="4" placeholder="Napríklad „Včera som sa prvýkrát postavila na ľad. Vieš, čo ma prekvapilo najviac?“"></textarea>
          </label>
          <div class="talk-pair">
            <label class="field">Hlasový profil<select id="talk-profile">${menu(profiles,"normal")}</select></label>
            <label class="field">Dĺžka videa<select id="talk-duration">${Array.from({length:27},(_,i)=>option(i+4,(i+4)+" s",10)).join("")}</select></label>
          </div>
          <fieldset id="talk-langs"><legend>Jazyky videa</legend><div class="talk-languages">${codes.map(k=>`<label><input type="checkbox" value="${k}" ${k==="SK"?"checked":""}><strong>${k}</strong><span>${languages[k]}</span><small></small></label>`).join("")}</div></fieldset>
          <label class="field">Gestikulácia rúk<select id="talk-gesture">
            <option value="auto">Automaticky podľa významu slov</option><option value="none">Pokojné ruky bez gest</option><option value="custom">Vlastné pokyny</option>
          </select></label>
          <label class="field" id="talk-custom" hidden>Čo má urobiť a kedy?
            <textarea rows="2" id="talk-instructions" maxlength="500" placeholder="Pri otázke mierne otočí pravú dlaň nahor a potom ruku uvoľní."></textarea>
          </label>
          <p>Mimika, očný kontakt, nádychy a pauzy sa prispôsobia významu textu. MP3 slúži ako vzorka hlasu. Presná zhoda farby hlasu nie je zaručená.</p>
          <div class="talk-footer"><div><strong id="talk-summary"></strong><p id="talk-hint" role="status"></p></div>
          <button class="btn btn-primary" id="talk-create" disabled>Pripraviť preklady</button></div>
        </article>
      </div>
      <article class="talk-card" id="talk-bank">
        <div class="talk-head"><h2>Moje hlasy</h2><span class="talk-muted" id="talk-total"></span></div>
        <div class="talk-tabs">${Object.entries(profiles).map(([k,v])=>`<button data-bank="${k}">${v} <small></small></button>`).join("")}</div>
        <p>Každý profil má vlastné štyri nahrávky. Nahraj čistú reč jednej osoby bez hudby v príslušnom jazyku. Použi hlas, na ktorý máš súhlas. Odporúčam 10–15 s čistej reči. MP3 musí mať 2 až 30 s a najviac 15 MB. Dĺžka vzorky nemusí zodpovedať dĺžke videa.</p>
        <div class="talk-voices" id="talk-voices"></div>
        <input type="file" id="talk-file" accept=".mp3,audio/mpeg" hidden>
      </article>
      <article class="talk-card" id="talk-results">
        <div class="talk-head"><h2>Preklady a videá</h2><button class="btn btn-sm" data-action="refresh">${icon("refresh")} Obnoviť</button></div>
        <p>Tu nájdeš aj preklady zo Štúdia. Každé video spúšťaš samostatne po kontrole promptu a poskytovateľa.</p>
        <div id="talk-jobs"></div>
      </article>`;
    section.addEventListener("click",ev=>{
      if(!ev.target.closest("[data-hf-settings]"))return;
      ev.preventDefault();
      location.hash="settings";
      setPage();
      requestAnimationFrame(()=>{
        const btn=$("connect-button");
        btn.closest(".settings-card").scrollIntoView({block:"center"});
        if(!btn.disabled)btn.focus({preventScroll:true});
      });
    });
    const profile=()=>$("talk-profile").value;
    const picked=()=>Array.from($("talk-langs").querySelectorAll(":checked"),el=>el.value);
    const ref=()=>state.refs.find(r=>String(r.id)===$("talk-ref").value);
    let photo="",refSig="",photoSig="",voiceSig="",bank="normal",activeUpload=null;
    let submitId="",submitKey="",preparing=false,uploading=false;
    const busyIds=new Set();
    function selectPhoto(url){
      photo=url;
      const link=$("talk-preview"),img=link.querySelector("img");
      img.hidden=!url;link.querySelector("span").hidden=!!url;
      if(url){link.href=safeMedia(url);img.src=safeMedia(url)}
      else {link.removeAttribute("href");img.removeAttribute("src")}
      for(const b of $("talk-photos").children)b.setAttribute("aria-pressed",String(b.dataset.photoUrl===url));
      update();
    }
    function photos(){
      const urls=new Set();
      for(const j of (state.photos||[]).filter(j=>String(j.ref_id)===$("talk-ref").value).sort((a,b)=>(b.photo_order||0)-(a.photo_order||0))){
        for(const v of variants(j))if(v.state==="done"&&safeMedia(v.output_url))urls.add(v.output_url);
        if(safeMedia(j.generated_url))urls.add(j.generated_url);
      }
      const sig=JSON.stringify([...urls]);
      if(photoSig!==sig){
        photoSig=sig;
        $("talk-photos").innerHTML=Array.from(urls,(url,i)=>`<button data-photo-url="${escape(url)}" aria-label="Fotka ${i+1}"><img src="${escape(safeMedia(url))}" loading="lazy" alt=""></button>`).join("");
        selectPhoto(urls.has(photo)?photo:[...urls][0]||"");
      }
    }
    function voices(){
      const sig=JSON.stringify([bank,state.voices,uploading]);
      if(voiceSig===sig)return;
      voiceSig=sig;
      let total=0;
      for(const b of section.querySelectorAll("[data-bank]")){
        const n=codes.filter(k=>voice(b.dataset.bank,k)).length;
        b.setAttribute("aria-pressed",String(b.dataset.bank===bank));
        b.querySelector("small").textContent=n+"/4";total+=n;
      }
      $("talk-total").textContent=total+" / 16 nahrávok";
      $("talk-voices").innerHTML=codes.map(k=>{
        const v=voice(bank,k),src=safeMedia(v?.url);
        return `<div class="talk-slot"><div class="talk-head"><strong>${k} · ${languages[k]}</strong><small>${v?Number(v.seconds).toFixed(1)+" s":""}</small></div>
          <span title="${escape(v?.name)}">${escape(v?.name||"Chýba nahrávka")}</span>
          ${src?`<audio controls preload="none" src="${escape(src)}" aria-label="Prehrať ${profiles[bank]} ${k}"></audio>`:""}
          <div class="talk-actions"><button class="btn btn-sm" data-upload="${k}" ${uploading?"disabled":""}>${v?"Vymeniť":"+ Nahrať MP3"}</button>
          ${v?`<button class="btn btn-sm" data-delete="${k}" ${uploading?"disabled":""}>Odobrať</button>`:""}</div></div>`;
      }).join("");
    }
    function update(){
      const script=$("talk-script").value.trim(),langs=picked(),p=profile(),secs=Number($("talk-duration").value);
      const n=script?script.split(/\s+/).length:0;
      $("talk-meter").textContent=n+" slov · "+script.length+" / 1 800";
      for(const el of $("talk-langs").querySelectorAll("input")){
        const v=voice(p,el.value);
        el.parentNode.querySelector("small").textContent=v?"MP3 pripravená":"Chýba MP3";
        el.parentNode.classList.toggle("missing",!v);
      }
      const custom=$("talk-gesture").value==="custom";
      $("talk-custom").hidden=!custom;
      const hf=$("talk-provider").value==="higgsfield";
      $("talk-provider-note").textContent=hf?"Priame pripojenie cez MCP. Video sa odošle len pri potvrdenom Unlimited a odhade presne 0 kreditov. Video sa automaticky neprepne na KIE.AI.":"Platené generovanie cez KIE.AI. Pred odoslaním potvrdíš cenu každého videa.";
      section.querySelector(".talk-provider [data-hf-settings]").hidden=!hf||connected();
      const missing=langs.filter(k=>!voice(p,k));
      const reason=!online||!csrfToken()?"Čakám na spojenie so serverom.":!state.config.kie_set?"Doplň kľúč KIE.AI v Nastaveniach.":!state.config.allow_paid?"V Nastaveniach povoľ platenú prípravu.":!ref()?"Vyber modelku.":!photo?"Najprv vyber fotku.":!script?"Napíš text pre modelku.":!langs.length?"Označ aspoň jeden jazyk.":missing.length?"Doplň MP3 v časti Moje hlasy · "+profiles[p]+" / "+missing.join(", "):custom&&!$("talk-instructions").value.trim()?"Doplň pokyn pre ruky.":"";
      $("talk-summary").textContent=langs.length+" × "+secs+" s · príprava cez Gemini môže byť spoplatnená";
      $("talk-hint").textContent=reason||(n>secs*2.7?"Na prirodzený prednes skráť text alebo predĺž video.":"Video sa spustí až po samostatnom potvrdení.");
      $("talk-create").disabled=!!reason||preparing||uploading;
    }

    const displayText=x=>typeof x==="string"?x:JSON.stringify(x,null,2)||"";
    const amount=j=>viaHiggsfield(j)?j.credits===0:viaKie(j)&&Number.isFinite(j.credits)&&j.credits>0;
    function results(){
      const host=$("talk-jobs"),jobs=[...(state.talk_jobs||[])].reverse();
      const ids=new Set(jobs.map(j=>String(j.id)));
      for(const node of [...host.children])if(!ids.has(node.dataset.talkId))node.remove();
      for(const [i,j] of jobs.entries()){
        const id=String(j.id);
        let node=Array.from(host.children).find(el=>el.dataset.talkId===id);
        if(!node){node=document.createElement("article");node.className="talk-result";node.dataset.talkId=id}
        if(host.children[i]!==node)host.insertBefore(node,host.children[i]||null);
        const sig=JSON.stringify([j,state.config.allow_paid,state.config.kie_set,connected()]);
        if(node._talkSig===sig)continue;
        node._talkSig=sig;
        const open=node.querySelector("details")?.open;
        const mp4=safeMedia(j.output_url),image=safeMedia(j.photo_url);
        const ready=j.state==="ready"&&!j.task_id&&amount(j),check=j.state==="running"&&j.task_id;
        const spoken=displayText(j.translation||j.script),pinned=safeMedia(j.voice_url);
        const hf=viaHiggsfield(j);
        const launch=hf&&!connected()?'<a href="#settings" data-hf-settings class="btn">Pripojiť Higgsfield ↗</a>':
          hf?'<button class="btn btn-primary" data-request="send">Vytvoriť video · iba 0 kreditov</button>':
          (!state.config.allow_paid||!state.config.kie_set)?'<a href="#settings" class="btn">Nastaviť KIE.AI a platené generovanie</a>':
          `<button class="btn btn-primary" data-request="send">Vytvoriť video · odhad ${escape(j.credits)} kreditov</button>`;
        node.innerHTML=`
          ${mp4?`<video controls preload="metadata" src="${escape(mp4)}"></video>`:image?`<img alt="Fotka modelky" loading="lazy" src="${escape(image)}">`:""}
          <div class="talk-copy">
            <h3>${escape(j.lang)} · ${escape(profiles[j.profile])} · ${escape(j.seconds)} s · ${hf?"Higgsfield MCP":viaKie(j)?"KIE.AI":"Neznámy poskytovateľ"}</h3>
            <p>${escape(j.name)} · ${escape(j.stage||j.state)}</p>
            ${j.desktop_path?`<p>Uložené vo výstupoch · ${escape(j.model_dir)} / Videá • ${escape(j.lang)}</p>`:""}
            ${spoken?`<div class="talk-spoken">${escape(spoken)}</div>`:""}
            ${j.state==="ready"&&pinned?`<p>Vzorka hlasu uložená pri príprave</p><audio controls preload="none" style="height:36px;width:min(100%,310px)" src="${escape(pinned)}" aria-label="Vzorka hlasu ${escape(j.lang)}"></audio>`:""}
            ${j.error?`<p class="talk-error">${escape(j.error)}</p>`:""}
            ${j.prompt?`<details ${open?"open":""}><summary>Celý prompt pre Seedance</summary><pre>${escape(displayText(j.prompt))}</pre></details>`:""}
          </div>
          <div class="talk-ops">
           ${ready?launch:""}
           ${check?'<button class="btn" data-request="check">Skontrolovať stav</button>':""}
           ${mp4?`<a class="btn" href="${escape(mp4)}" download="Hlas-${escape(j.lang)}-${escape(id.slice(0,12))}.mp4">Stiahnuť MP4</a>`:""}
          </div>`;
      }
    }
    function render(){
      const sig=JSON.stringify(state.refs.map(r=>[r.id,refName(r)]));
      if(sig!==refSig){
        refSig=sig;
        const before=$("talk-ref").value;
        $("talk-ref").innerHTML=state.refs.length?state.refs.map(r=>option(r.id,refName(r),before)).join(""):option("","Pridaj modelku v časti Modelky","");
        if(before!==$("talk-ref").value)bank=$("talk-profile").value=guessed(ref());
      }
      photos();voices();update();results();
    }
    async function post(name,body){
      await api("/api/"+name,{method:"POST",body,timeout:120000});
      revision++;await refresh();
    }
    $("talk-create").onclick=async()=>{
      if(preparing||$("talk-create").disabled)return;
      const gesture=$("talk-gesture").value;
      const data={provider:$("talk-provider").value,ref_id:$("talk-ref").value,photo_url:photo,profile:profile(),langs:picked(),script:$("talk-script").value.trim(),seconds:Number($("talk-duration").value),gesture,instructions:gesture==="custom"?$("talk-instructions").value.trim():""};
      const key=JSON.stringify([data,data.langs.map(k=>voice(data.profile,k)?.url)]);
      preparing=true;update();
      try{
        if(!await confirmAction("Pripraviť preklady a prompty?",profiles[data.profile]+" · "+data.langs.join(", ")+" · "+providers[data.provider]+". Preklad a príprava cez Gemini v KIE.AI môžu čerpať kredity. Každé video ešte potvrdíš zvlášť.","Pripraviť"))return;
        if(submitKey!==key){submitKey=key;submitId=crypto.randomUUID()}
        await post("talk-create",{...data,request_id:submitId});
        submitKey="";
        $("talk-results").scrollIntoView({block:"start"});
        toast("Skontroluj preklady a prompty pred spustením videa.");
      }catch(e){toast(errorText(e),true)}
      finally{preparing=false;update()}
    };
    $("talk-jobs").onclick=async e=>{
      const b=e.target.closest("[data-request]");if(!b)return;
      const id=b.closest("[data-talk-id]").dataset.talkId;
      if(busyIds.has(id))return;
      const job=state.talk_jobs?.find(j=>String(j.id)===id);
      if(!job)return;
      const send=b.dataset.request==="send";
      busyIds.add(id);b.disabled=true;
      try{
        if(send){
          if(job.state!=="ready"||job.task_id||!amount(job))return;
          if(viaHiggsfield(job)){
            if(!connected())return toast("Pripoj Higgsfield v Nastaveniach.",true);
            if(!await confirmAction("Spustiť cez Higgsfield MCP?",`${profiles[job.profile]} · ${job.lang} · ${job.seconds} s. Seedance 2.5 dostane fotku, MP3 a prompt. Priame pripojenie MCP musí potvrdiť Unlimited aj odhad presne 0 kreditov. Inak sa video zastaví bez prechodu na KIE.AI. Príprava cez Gemini sa účtuje zvlášť.`,"Potvrdiť iba 0 kreditov"))return;
            if(!connected())return toast("Pripojenie k Higgsfieldu sa prerušilo.",true);
          }else{
            if(!state.config.allow_paid||!state.config.kie_set)return;
            if(!await confirmAction("Spustiť platené video?",`${profiles[job.profile]} · ${job.lang} · ${job.seconds} s. Seedance 2.5 cez KIE.AI dostane fotku, vzorku hlasu MP3 a prompt. Odhad ceny videa je ${job.credits} kreditov. Konečnú cenu určuje KIE.AI.`,"Potvrdiť "+job.credits+" kreditov"))return;
          }
          await post("talk-send",{id,confirmed:true});
        }else if(job.state==="running"&&job.task_id)await post("talk-check",{id});
      }catch(err){toast(errorText(err),true);void refresh()}
      finally{busyIds.delete(id);b.disabled=false}
    };
    $("talk-new-photo").onclick=()=>{location.hash="photos";$("scene-input").click()};
    $("talk-ref").onchange=()=>{bank=$("talk-profile").value=guessed(ref());photo="";photoSig="";render()};
    $("talk-profile").onchange=()=>{bank=profile();voices();update()};
    $("talk-photos").onclick=e=>{const el=e.target.closest("[data-photo-url]");if(el)selectPhoto(el.dataset.photoUrl)};
    $("talk-to-bank").onclick=()=>{bank=profile();voices();$("talk-bank").scrollIntoView({block:"start"})};
    section.addEventListener("input",update);
    $("talk-bank").onclick=async e=>{
      const button=e.target.closest("button");if(!button||uploading)return;
      if(button.dataset.bank){bank=button.dataset.bank;voices();return}
      if(button.dataset.upload){
        activeUpload={profile:bank,lang:button.dataset.upload};
        $("talk-file").value="";$("talk-file").click();return;
      }
      if(button.dataset.delete){
        const lang=button.dataset.delete,p=bank;
        if(!await confirmAction("Odobrať hlas?",profiles[p]+" · "+lang+". Pre nové videá bude potrebná ďalšia nahrávka.","Odobrať"))return;
        uploading=true;voices();update();
        try{await post("voice-delete",{profile:p,lang})}
        catch(err){toast(errorText(err),true)}
        finally{uploading=false;voices();update()}
      }
    };
    $("talk-file").onchange=async e=>{
      const file=e.target.files[0],slot=activeUpload;
      if(!file||!slot||uploading)return;
      if(!/\.mp3$/i.test(file.name)||!file.size||file.size>15000000)return toast("Vyber platnú MP3 do 15 MB.",true);
      const title=profiles[slot.profile]+" · "+slot.lang;
      if(voice(slot.profile,slot.lang)&&!await confirmAction("Vymeniť nahrávku?",title+" · "+file.name,"Vymeniť"))return;
      uploading=true;voices();update();
      try{
        await api("/api/voice?"+new URLSearchParams({...slot,name:file.name}),{method:"POST",raw:true,contentType:"audio/mpeg",body:file,timeout:90000});
        revision++;await refresh();toast("Hlas uložený · "+title);
      }catch(err){toast(errorText(err),true)}
      finally{uploading=false;voices();update()}
    };
    function row(tr,job){
      const mode=tr.querySelector('[data-field="mode"]');
      let box=tr.querySelector(".speech-box");
      if(job.mode!=="standard"||(!job.speech&&(videoBackend(job)==="muse"||started(job)))){
        box?.remove();return;
      }
      const person=state.refs.find(r=>String(r.id)===String(job.ref_id));
      const p=job.speech?.profile||guessed(person),lang=job.speech?.lang||codes.find(k=>voice(p,k))||"SK";
      if(!box){
        box=document.createElement("div");box.className="speech-box";
        box.innerHTML=`<label><input type="checkbox"> Zmeniť jazyk</label>
          <div><select aria-label="Hlasový profil">${menu(profiles,p)}</select>
          <select aria-label="Jazyk reči">${menu(languages,lang)}</select>
          <select aria-label="Poskytovateľ hovoreného videa">${menu(providers,"higgsfield")}</select>
          <small></small><a class="accent" href="#talk">Hovoriace videá ↗</a></div>`;
        mode.after(box);
        box.onchange=e=>{
          e.stopPropagation();
          const [profileSelect,languageSelect,providerSelect]=box.querySelectorAll("select");
          const profile=profileSelect.value;
          if(e.target===profileSelect&&!voice(profile,languageSelect.value))languageSelect.value=codes.find(k=>voice(profile,k))||languageSelect.value;
          const speech=box.querySelector("input").checked?{provider:providerSelect.value,profile,lang:languageSelect.value,gesture:"auto",instructions:""}:null;
          e.target.blur();queueJobUpdate(job.id,{speech});
        };
      }
      const [a,b,c]=box.querySelectorAll("select");
      a.value=p;b.value=lang;c.value=job.speech?.provider||"higgsfield";c.title=providers[c.value];
      box.querySelector("input").checked=!!job.speech;
      box.querySelector("div").hidden=!job.speech;
      for(const el of box.querySelectorAll("input,select"))el.disabled=!editable(job)||!online||!csrfToken();
      box.querySelector("small").textContent=voice(p,lang)?"MP3 · "+lang+" · "+providers[c.value]+". Príprava cez Gemini sa účtuje zvlášť.":"Chýba MP3 · "+profiles[p]+" / "+lang;
    }
    return {render,row};
  })();


  const mediaHover=document.createElement("div");mediaHover.className="media-hover-preview";mediaHover.hidden=true;mediaHover.setAttribute("aria-hidden","true");document.body.append(mediaHover);
  let previewOrigin=null,previewPinned=false;
  const previewSelector='[data-preview-url],#page-photos .photo-line>a img,#page-photos .result-item img,#page-photos .archive-image img,#page-photos .wear-thumb img,.finished-card-media img,.jobs-table .source-thumb img';
  function previewTarget(e){return e?.closest?.(previewSelector)||(e?.matches?.('a,button')?e.querySelector(previewSelector):null);}
  function closeMediaPreview(){mediaHover.hidden=true;mediaHover.replaceChildren();previewOrigin=null;previewPinned=false;}
  function positionMediaPreview(target){const r=target.getBoundingClientRect(),width=Math.min(300,window.innerWidth-24),height=Math.min(380,window.innerHeight-24);let x=r.right+12;if(x+width>innerWidth-12)x=r.left-width-12;if(x<12)x=Math.max(12,(innerWidth-width)/2);const y=Math.max(12,Math.min(innerHeight-height-12,r.top));Object.assign(mediaHover.style,{left:x+"px",top:y+"px",width:width+"px",height:height+"px"});}
  function openMediaPreview(target,pinned=false){const url=safeMedia(target?.dataset?.previewUrl||target?.currentSrc||target?.src);if(!url)return;const video=/\.(mp4|mov|m4v|webm)(?:$|[?#])/i.test(url);if(previewOrigin===target&&!mediaHover.hidden){positionMediaPreview(target);return;}closeMediaPreview();previewOrigin=target;previewPinned=pinned;const media=document.createElement(video?"video":"img");if(video){media.preload="metadata";media.muted=true;media.playsInline=true;media.addEventListener("loadedmetadata",()=>{try{if(media.duration>.1)media.currentTime=.1}catch{}})}else media.alt="Zväčšený náhľad";media.src=url;media.addEventListener("error",closeMediaPreview,{once:true});mediaHover.append(media);positionMediaPreview(target);mediaHover.hidden=false;}
  document.addEventListener("pointerover",e=>{if(e.pointerType==="touch"||previewPinned)return;const target=previewTarget(e.target);if(target&&!target.contains(e.relatedTarget))openMediaPreview(target)});
  document.addEventListener("pointerout",e=>{if(!previewPinned&&previewOrigin&&previewOrigin.contains(e.target)&&!previewOrigin.contains(e.relatedTarget))closeMediaPreview()});
  document.addEventListener("focusin",e=>{const target=previewTarget(e.target);if(target&&e.target.matches(":focus-visible"))openMediaPreview(target)});
  document.addEventListener("focusout",e=>{if(!previewPinned&&previewOrigin&&!previewOrigin.contains(e.relatedTarget))closeMediaPreview()});
  document.addEventListener("pointerdown",e=>{if(e.pointerType!=="touch")return;const target=previewTarget(e.target);if(target?.hasAttribute("data-preview-url")){if(previewOrigin===target&&previewPinned)closeMediaPreview();else openMediaPreview(target,true)}else closeMediaPreview()});
  document.addEventListener("keydown",e=>{if(e.key==="Escape"&&!mediaHover.hidden)closeMediaPreview()});
  window.addEventListener("scroll",()=>{if(previewOrigin)closeMediaPreview()},{passive:true,capture:true});
  window.addEventListener("hashchange",closeMediaPreview);window.addEventListener("resize",closeMediaPreview);
  setPage();
  renderControls();
  void refresh();
  setInterval(() => { if (!document.hidden) void refresh(); }, 2000);
})();
