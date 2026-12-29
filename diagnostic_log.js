/* Self-contained diagnostics panel. No API payloads/credentials are displayed. */
(() => {
  'use strict';
  const types = Object.freeze({lifecycle:'Aplikácia',api:'Akcia',job:'Úloha',variant:'Variant'});
  const levels = Object.freeze({info:'Info',success:'Úspech',warning:'Upozornenie',error:'Chyba'});
  const kinds = Object.freeze({video:'Video',image:'Foto',talk:'Hovorené video',other:'Úloha'});
  const states = Object.freeze({ready:'Pripravené',needs_frame:'Čaká na snímku',queued:'Vo fronte',analyzing:'Analýza',image:'Generovanie fotky',video:'Generovanie videa',running:'Prebieha',preparing:'Príprava',submitting:'Odosielanie',pending:'Čaká',paused:'Pozastavené',uncertain:'Neisté odoslanie',error:'Chyba',failed:'Zlyhanie',partial:'Čiastočne hotové',done:'Hotovo',review:'Kontrola',talk_review:'Kontrola prekladu',bridge_pending:'Čaká na tabuľku',bridge_stopped:'Zastavené v cloude',bridge_finished:'Hotovo v tabuľke',bridge_unconfirmed:'Neoverené v cloude',bridge_queued:'Prijaté v tabuľke',bridge_sent:'Odoslané',bridge_running:'Generuje sa v cloude',bridge_review_required:'Vyžaduje kontrolu',bridge_failed:'Chyba v cloude',bridge_blocked:'Odmietnuté',bridge_held:'Pozastavené v cloude',removed:'Odstránené zo zoznamu',unknown:'Neznámy stav'});
  const actions = Object.freeze({started:'Server spustený',stopped:'Server zastavený',denied:'Zamietnutý prístup',unknown:'Iná akcia',state:'Zmena stavu',removed:'Odstránenie zo zoznamu','photo-batch':'Úprava dávky fotiek','photo-delete':'Odstránenie fotiek','delete-completed':'Odstránenie hotových videí','grade-default':'Predvolený vzhľad','grade-preset':'Predvoľba vzhľadu','grade-save':'Uloženie vzhľadu','grade-continue':'Potvrdenie vzhľadu','profile-image':'Pridanie referencie','profile-save':'Uloženie profilu','clothes-add':'Pridanie oblečenia','clothes-rename':'Premenovanie oblečenia','clothes-remove':'Odstránenie oblečenia','model-name':'Názov modelky','model-style':'Štýl modelky','desktop-launcher':'Inštalácia spúšťača','corrected-frame':'Oprava snímky','talk-create':'Príprava hovoreného videa','talk-send':'Odoslanie hovoreného videa','talk-check':'Kontrola hovoreného videa','voice-delete':'Odstránenie hlasu','bridge-dry-run':'Kontrola tabuľky','bridge-queue':'Odovzdanie do tabuľky',preview:'Náhľad promptu','photo-copy':'Kópia fotky',carousel:'Karusel','photo-top':'Výber fotky','photo-cover':'Výber obálky',upload:'Pridanie média',job:'Úprava úlohy',frame:'Výber snímky','delete-job':'Odstránenie úlohy','delete-ref':'Odstránenie referencie',settings:'Uloženie nastavení',templates:'Uloženie promptov','open-desktop':'Otvorenie výstupov','open-folder':'Otvorenie priečinka',pause:'Pozastavenie',run:'Spustenie',retry:'Opakovanie',connect:'Pripojenie',disconnect:'Odpojenie',probe:'Kontrola pripojenia',voice:'Pridanie hlasu','recover-video':'Obnova videa'});
  const reasons = Object.freeze({validation:'Neplatné údaje alebo požiadavka',provider:'Chyba pripojenia k poskytovateľovi',timeout:'Čas vypršal',io:'Chyba súboru alebo spojenia',internal:'Vnútorná chyba aplikácie','not-found':'Akcia nebola nájdená',auth:'Prístup zamietnutý',waiting:'Čaká',interrupted:'Prerušené',uncertain:'Neisté odoslanie — najprv overiť poskytovateľa',capability:'Poskytovateľ nepodporuje operáciu','provider-rejected':'Poskytovateľ požiadavku odmietol'});
  const known = (obj,key) => typeof key === 'string' && Object.hasOwn(obj,key) ? obj[key] : '';
  const make = (tag,className,text) => {const e=document.createElement(tag); if(className)e.className=className; if(text!==undefined)e.textContent=text; return e;};
  function localTime(s) {
    if(typeof s!=='string'||!/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(s))return '';
    const t=new Date(s);return Number.isNaN(t.getTime())?'':t.toLocaleString('sk-SK');
  }
  function format(entry) {
    if(!entry||typeof entry!=='object')return null;
    const level=known(levels,entry.level),type=known(types,entry.type),action=known(actions,entry.action),time=localTime(entry.time);
    if(!time||!level||!type||!action)return null;
    const job=typeof entry.job==='string'&&/^[a-f0-9]{12}$/.test(entry.job)?'#'+entry.job:'';
    const status=known(states,entry.state),reason=known(reasons,entry.reason),kind=known(kinds,entry.kind);
    const variant=Number.isInteger(entry.variant)&&entry.variant>0&&entry.variant<=1000?'Variant '+entry.variant:'';
    const http=Number.isInteger(entry.http)&&entry.http>=100&&entry.http<=599?'HTTP '+entry.http:'';
    return {level:entry.level,type:entry.type,time,values:[time,level,type,action,[kind,job,variant,status,http,reason].filter(Boolean).join(' · ')]};
  }
  function init() {
    if(document.getElementById('rs-diagnostic-dialog'))return;
    const anchor=document.querySelector('.topbar-actions')||document.querySelector('.sidebar-bottom');
    if(!anchor)return;
    const trigger=make('button','btn btn-quiet btn-sm rs-dl-trigger','Log');trigger.type='button';trigger.title='Lokálny diagnostický log';trigger.setAttribute('aria-haspopup','dialog');trigger.setAttribute('aria-controls','rs-diagnostic-dialog');
    anchor.append(trigger);
    const dialog=make('dialog','rs-dl-dialog');dialog.id='rs-diagnostic-dialog';dialog.setAttribute('aria-labelledby','rs-diagnostic-title');
    const head=make('div','rs-dl-head');const headings=make('div');const title=make('h2',null,'Log aplikácie');title.id='rs-diagnostic-title';headings.append(title,make('p',null,'Lokálna história akcií a stavov. Bez promptov, kľúčov, názvov súborov a osobných údajov.'));
    const close=make('button','rs-dl-close','Zavrieť');close.type='button';head.append(headings,close);
    const toolbar=make('div','rs-dl-toolbar');
    const level=make('select');level.setAttribute('aria-label','Filtrovať úroveň');for(const [v,t] of [['','Všetky úrovne'],['error','Chyby'],['warning','Upozornenia'],['success','Úspechy'],['info','Informácie']]){const opt=make('option',null,t);opt.value=v;level.append(opt);}
    const category=make('select');category.setAttribute('aria-label','Filtrovať typ');for(const [v,t] of [['','Všetky typy'],...Object.entries(types)]){const opt=make('option',null,t);opt.value=v;category.append(opt);}
    const search=make('input');search.type='search';search.placeholder='Hľadať v logu…';search.setAttribute('aria-label','Hľadať v logu');
    const refresh=make('button','rs-dl-btn','Obnoviť');refresh.type='button';const copy=make('button','rs-dl-btn','Kopírovať výber');copy.type='button';toolbar.append(level,category,search,refresh,copy);
    const status=make('div','rs-dl-status','Načítavam…');status.setAttribute('role','status');const scroll=make('div','rs-dl-scroll');
    const table=make('table');const thead=make('thead');const hdr=make('tr');for(const v of ['Čas','Úroveň','Typ','Akcia','Podrobnosti'])hdr.append(make('th',null,v));thead.append(hdr);const tbody=make('tbody');table.append(thead,tbody);scroll.append(table);
    const footer=make('p','rs-dl-footer','Najnovšie záznamy, automatická obnova každých 5 sekúnd počas otvorenia. Log je len na čítanie a priebežne rotuje.');dialog.append(head,toolbar,status,scroll,footer);document.body.append(dialog);
    let rows=[],visible=[],timer=0,controller=null;
    function render(message='') {
      const needle=search.value.trim().toLocaleLowerCase('sk-SK');
      visible=rows.filter(r=>(!level.value||r.level===level.value)&&(!category.value||r.type===category.value)&&(!needle||r.values.join(' ').toLocaleLowerCase('sk-SK').includes(needle)));
      tbody.replaceChildren();for(const row of visible){const tr=make('tr','rs-dl-level-'+row.level);row.values.forEach((v,i)=>{const td=make('td');if(i===1)td.append(make('span','rs-dl-badge',v));else td.textContent=v||'–';tr.append(td);});tbody.append(tr);}
      if(!visible.length){const tr=make('tr');const td=make('td',null,'Žiadne záznamy pre tento filter.');td.colSpan=5;tr.append(td);tbody.append(tr);}
      status.textContent=message||`${visible.length} z ${rows.length} záznamov`;copy.disabled=!visible.length;
    }
    async function load() {
      if(controller||!dialog.open)return;
      const token=document.querySelector('meta[name="csrf-token"]')?.content;
      if(!token||token.startsWith('__')){render('Chýba bezpečnostný token. Obnov stránku cez lokálny ReelStudio.');return;}
      controller=new AbortController();const timeout=setTimeout(()=>controller?.abort(),6000);refresh.disabled=true;
      try {
        const resp=await fetch('/api/diagnostic-log',{cache:'no-store',headers:{Accept:'application/json','X-ReelStudio-Token':token},signal:controller.signal});
        if(!resp.ok)throw new Error('unavailable');
        const payload=await resp.json();rows=(Array.isArray(payload.entries)?payload.entries:[]).slice(0,500).map(format).filter(Boolean);render();
      } catch(_) {if(dialog.open)render('Log je momentálne nedostupný. Skontroluj lokálny server alebo klikni Obnoviť.');}
      finally {clearTimeout(timeout);controller=null;refresh.disabled=false;}
    }
    async function copyVisible(){
      if(!visible.length)return;const value=['Čas\tÚroveň\tTyp\tAkcia\tPodrobnosti',...visible.map(r=>r.values.join('\t'))].join('\n');
      try{await navigator.clipboard.writeText(value);}catch(_){const box=make('textarea');box.value=value;box.setAttribute('readonly','');box.className='rs-dl-copy';dialog.append(box);box.select();let ok=false;try{ok=document.execCommand('copy');}catch(_){}box.remove();if(!ok){status.textContent='Kopírovanie sa nepodarilo.';return;}}
      status.textContent=`Skopírovaných ${visible.length} záznamov bez citlivých údajov.`;
    }
    trigger.addEventListener('click',()=>{if(!dialog.open){dialog.showModal();load();timer=setInterval(load,5000);}});
    close.addEventListener('click',()=>dialog.close());dialog.addEventListener('close',()=>{clearInterval(timer);controller?.abort();trigger.focus();});
    refresh.addEventListener('click',load);copy.addEventListener('click',copyVisible);level.addEventListener('change',()=>render());category.addEventListener('change',()=>render());search.addEventListener('input',()=>render());
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init,{once:true});else init();
})();
