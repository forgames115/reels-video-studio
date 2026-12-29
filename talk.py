"""Persistent voice library, translation drafts and explicitly approved KIE tasks."""
import uuid, threading, time, math, hashlib
from pathlib import Path
import desktop_export
import talk_prompts as prompts
import talk_seedance as seed
import talk_higgsfield as hf

PROFILES=('goth','milf','skater','normal')
LANGS=desktop_export.SPEECH_LANGS

def require(ok,msg='Neplatné nastavenie hovoriaceho videa.'):
    if not ok: raise ValueError(msg)

def slot(d):
    require(d.get('profile') in PROFILES and d.get('lang') in LANGS)
    return d['profile']+':'+d['lang']

def voice(e,d,b):
    name=str(d.get('name') or 'hlas.mp3').replace('\\','/').split('/')[-1][:160]
    tag=slot(d)
    require(name.lower().endswith('.mp3') and 0<len(b)<=15_000_000,'Vyber MP3 do 15 MB.')
    path=e.data/'voices'/tag.replace(':','-')/(uuid.uuid4().hex+'.mp3')
    path.parent.mkdir(exist_ok=True,parents=True)
    path.write_bytes(b)
    try: seconds=seed.validate_audio(path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    url='/files/'+path.name
    with e.lock:
        e.db['assets'][url]=str(path)
        e.db.setdefault('voices',{})[tag]=dict(name=name,seconds=round(seconds,2),url=url)
        e.save()
    return dict(url=url)

def settings(d):
    slot(d)
    g=d.get('gesture','auto')
    instructions=d.get('instructions','')
    require(g in ('auto','none','custom') and isinstance(instructions,str) and len(instructions)<=1000)
    require(g!='custom' or instructions.strip(),'Doplň vlastné gesto.')
    require(d.get('provider') in ('higgsfield','kie'),'Vyber poskytovateľa videa.')
    return dict(provider=d['provider'],profile=d['profile'],lang=d['lang'],gesture=g,instructions=instructions.strip() if g=='custom' else '')

def audio(e,d):
    item=e.db.get('voices',{}).get(slot(d))
    require(item and e.path(item['url']).is_file(),'Chýba hlas MP3 pre '+slot(d)+'.')
    return item['url']

def key(e):
    require(e.db['config'].get('allow_paid') and e.keys.get('kie'),'Povoľ platenú prípravu v nastaveniach a skontroluj poskytovateľa kľúč.')
    return e.keys.get('kie')

def init(e):
    e.talk_poll=set()
    for j in e.db.get('talk_jobs',[]):
        if j['state']=='submitting':
            j.update(state='running' if j.get('task_id') else 'uncertain',stage='Over stav u poskytovateľa. Úloha sa neodošle znovu.')
        if j['state']=='preparing':
            j.update(state='error',stage='Príprava prerušená',error='Priprav nový preklad. Video nebolo odoslané.')

def start(fn,*args):
    threading.Thread(target=fn,args=args,daemon=True,name='ReelStudio-speech').start()

def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def draft(e,ref,selection,photo,seconds,script,voice_url,request_id,parent=None,index=1):
    require(type(seconds)==int and 4<=seconds<=30)
    require(photo in e.db['assets'] and e.path(photo).suffix.lower() in ('.jpg','.jpeg','.png','.webp') and e.path(photo).is_file(),'Fotka nie je dostupná.')
    require(isinstance(script,str) and len(script)<=1800 and (parent or script.strip()),'Doplň text do 1 800 znakov.')
    j=dict(**selection,id=uuid.uuid4().hex,ref_id=ref['id'],model_dir=desktop_export.model_name(ref,e.db['refs']),
           name=(parent['name']+' · '+str(index)) if parent else ref.get('display_name') or ref['name'],
           lang_label=selection['lang'],photo_url=photo,voice_url=voice_url,script=script.strip(),mode='standard',
           seconds=seconds,credits=0 if selection['provider']=='higgsfield' else seed.quote(seconds),request_id=request_id,index=index,parent_id=parent['id'] if parent else '',
           state='preparing',stage='Gemini pripravuje dialóg a mimiku',error='',prompt='',translation='',task_id='',output_url='')
    j['hashes']=[digest(e.path(url)) for url in (photo,voice_url)]
    return j

def record(e,j,**updates):
    with e.lock:
        j.update(updates)
        if j.get('parent_id'):
            p=next((x for x in e.db['jobs'] if x['id']==j['parent_id']),None)
            if p:
                v=p['variants'][j['index']-1]
                v.update(prompt=j['prompt'],job_id=j['task_id'],output_url=j['output_url'],error=j['error'],
                         state={'running':'running','submitting':'submitting','done':'done','error':'error','uncertain':'uncertain'}.get(j['state'],'pending'))
                done=sum(t['state']=='done' for t in p['variants'])
                p.update(state='done' if done==p['count'] else 'talk_review',stage='Hotovo' if done==p['count'] else 'Pokračuj v Hovoriacich videách',progress=40+int(60*done/p['count']))
        e.save()

def explain(exc):
    return str(exc)[:280] if isinstance(exc,(ValueError,RuntimeError,TimeoutError)) else 'Spracovanie sa nepodarilo. Skontroluj pripojenie a podklady.'

def prepare(e,items,token,video=None):
    try:
        with e.slots:
            plan=prompts.plan(items[0],token,video=video,cache=e.data,stop=lambda:None)
            texts=[prompts.build(j,plan,index=j['index']) for j in items]
        for j,text in zip(items,texts):
            record(e,j,prompt=text,translation=plan['translation'],state='ready',stage='Skontroluj preklad a potvrď cenu')
    except Exception as exc:
        for j in items:
            if j['state']=='preparing':record(e,j,state='error',stage='Príprava zlyhala',error=explain(exc))

def skit(e,p):
    # Called after grading under engine lock. No bridge, Muse or direct video submission.
    require(p['mode']=='standard' and p['video_backend']=='bridge' and not p.get('bridge_batch_id'))
    token=key(e)
    ref=e.find(p['ref_id'],'refs')
    require(not any(j.get('parent_id')==p['id'] for j in e.db.get('talk_jobs',[])))
    jobs=[draft(e,ref,settings(p['speech']),p['generated_url'],math.ceil(p['duration']),'',p['speech_voice'],p['id'],p,v['index']) for v in p['variants']]
    e.db.setdefault('talk_jobs',[]).extend(jobs)
    p.update(state='talk_review',stage='Preklad do '+p['speech']['lang']+' · Hovoriace videá',progress=40)
    e.save()
    start(prepare,e,jobs,token,e.path(p['source_url']))

def create(e,d):
    req=str(uuid.UUID(d['request_id']))
    jobs=e.db.setdefault('talk_jobs',[])
    if any(x['request_id']==req for x in jobs):return {'duplicate':True}
    token=key(e)
    ref=e.find(d['ref_id'],'refs')
    photo=d['photo_url']
    require(any(not p.get('archived_at') and p['kind']=='image' and p.get('ref_id')==ref['id'] and
                (photo==p.get('generated_url') or any(photo in (v.get('output_url'),v.get('original_output_url')) for v in p['variants'] if v.get('state')=='done'))
                for p in e.db['jobs']),'Vyber hotovú fotku tejto modelky.')
    langs=d['langs']
    require(isinstance(langs,list) and 1<=len(langs)==len(set(langs))<=4)
    items=[]
    for lang in langs:
        opt=settings(dict(d,lang=lang))
        items.append(draft(e,ref,opt,photo,d['seconds'],d['script'],audio(e,opt),req))
    jobs.extend(items)
    e.save()
    for j in items:start(prepare,e,[j],token)
    return dict(ids=[j['id'] for j in items])

def output(e,j,blob):
    with e.lock:
        ref=next((x for x in e.db['refs'] if x['id']==j['ref_id']),None)
        if ref:j['model_dir']=desktop_export.model_name(ref,e.db['refs'])
        model=j['model_dir']
        require(model and model not in ('.','..') and Path(model).name==model)
        directory=desktop_export.language_folder(Path(e.db['config']['output_dir'])/model,j['lang'])/j['id'][:12]
        name='Hlas-'+j['lang']+'-'+j['id'][:12]
        url=e.asset(directory/name,blob,True)
        record(e,j,output_url=url,state='done',stage='Ukladám do výstupov',error='')
    try:
        (directory/'Prompt.txt').write_text(j['prompt'],encoding='utf8')
    except OSError:
        record(e,j,error='Prompt je uložený iba v aplikácii.')
    try:
        desktop_export.export_speech(e,j)
    except (OSError,ValueError):
        record(e,j,stage='Hotovo · kópiu do výstupov skúsim uložiť znova')

def run(e,j,token,send):
    direct=j['provider']=='higgsfield'
    attempted=False
    try:
        if send:
            with e.slots:
                paths=[e.path(j[k]) for k in ('photo_url','voice_url')]
                require([digest(p) for p in paths]==j['hashes'],'Fotka alebo hlas sa zmenili. Vytvor nový návrh.')
                body=(hf.prepare(e.hf,*paths,j['prompt'],j['seconds']) if direct
                      else seed.prepare(*paths,j['prompt'],j['seconds'],token))
                attempted=True
                task=hf.submit(e.hf,body) if direct else seed.submit(body,token)
                require(isinstance(task,str) and task.strip(),'Chýba ID úlohy.')
                record(e,j,task_id=task,state='running',stage='Seedance generuje video')
        blob=hf.wait(e.hf,j['task_id']) if direct else seed.wait(j['task_id'],token)
        output(e,j,blob)
    except seed.TerminalFailure as exc:
        record(e,j,state='error',error=explain(exc),stage='Poskytovateľ zastavil úlohu')
    except Exception as exc:
        state='running' if j.get('task_id') else 'uncertain' if attempted else 'ready'
        record(e,j,state=state,error=explain(exc),stage={'running':'Over stav existujúcej úlohy','uncertain':'Neisté odoslanie · skontroluj poskytovateľa','ready':'Nepodarilo sa pripraviť súbory'}[state])
    finally:
        with e.lock:e.talk_poll.discard(j['id'])

def change(e,op,d):
    if op=='voice-delete':
        e.db.setdefault('voices',{}).pop(slot(d),None)
        e.save()
        return {}
    if op=='talk-create':return create(e,d)
    j=e.find(d['id'],'talk_jobs')
    send=op=='talk-send'
    if j['id'] in e.talk_poll:return dict(busy=True)
    direct=j.get('provider')=='higgsfield'
    require(direct or j.get('provider')=='kie')
    if direct:
        require(e.connection.get('connected'),'Pripoj Higgsfield v Nastaveniach.')
    if send:
        token=True if direct else key(e)
        require(d.get('confirmed') is True and j['state']=='ready' and not j['task_id'] and type(j['credits']) is int and j['credits']==(0 if direct else seed.quote(j['seconds'])),'Chýba potvrdenie alebo úloha už bola odoslaná.')
        record(e,j,state='submitting',stage='Prenášam fotografiu a MP3',error='')
    else:
        token=True if direct else e.keys.get('kie')
        require(op=='talk-check' and j['state']=='running' and j['task_id'] and token)
    e.talk_poll.add(j['id'])
    start(run,e,j,token,send)
    return {}

