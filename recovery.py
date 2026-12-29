"""Manual bridge reconciliation. Never call image/video providers or rebuild prompts."""
import copy, json, os, re, threading, time, uuid, zipfile
from pathlib import Path
import bridge_batch as batch
import bridge_event
import bridge_status as status
import desktop_export as export

_guard=threading.Lock()
_busy=set()

def is_busy(batch_id):
    with _guard:return batch_id in _busy
UNKNOWN='Stav nie je jednoznačný. Nič sa neodoslalo.'
BLOCK='Odmietnutý obsah. Dávka sa nebude opakovať.'
STOP=re.compile(r'(?:Zastavené: |Chyba: |Nespustené[.:] )?(?:Pôvodná kontrola účtu zastavila dávku pred generovaním|(?:Technická chyba|Chyba prenosu|HTTP 503|Chyba nahrávania|Časový limit nahrávania)(?: pred odoslaním)?[.:, –-]+(?:Job|Úloha) (?:nebol|nebola) (?:odoslaný|odoslaná)(?: do Higgsfield)?)\.?',re.I)
def require(ok,msg=UNKNOWN):
    if not ok: raise ValueError(msg)

def sheet(bid):
    from google_bridge_transport import _authorized
    auth=_authorized(True)
    import requests
    url='https://sheets.googleapis.com/v4/spreadsheets/'+batch.BOOK+'/values:batchGet'
    r=requests.get(url,params=[('ranges','Reels!T2:W2'),('ranges','Reels!T6:Z'),('valueRenderOption','UNFORMATTED_VALUE')],
       headers={'Authorization':'Bearer '+auth.token},timeout=(6,12),allow_redirects=False)
    if r.status_code!=200: raise OSError('Sheets unavailable')
    cfg,entries=r.json()['valueRanges']
    child=batch.batch_id_for_job({'id':uuid.uuid5(uuid.NAMESPACE_URL,'ReelStudio/resume/'+bid).hex})
    result=parse(cfg['values'][0],entries['values'],bid)
    if any(len(row)==7 and str(row[6]).strip().lower()==child for row in entries['values']):
        return (*result[:-1],False)
    return result

def parse(cfg,entries,bid):
    rows=[(i,r) for i,r in enumerate(entries,6) if len(r)==7 and str(r[6]).strip().lower()==bid]
    require(len(rows)==1 and rows[0][1][6]==bid and rows[0][0]<=105)
    row,(selected,msg,out,hf,jpg,tmp,_)=rows[0]
    free=len(cfg)==4 and cfg[0]=='VÝBER' and cfg[3]=='Iba bezplatné generovanie'
    return row,str(msg),out,hf,tmp,selected is False and free

def denied(text):
    return re.search(r'citliv|odmiet.*obsah|nsfw|moderation|safety policy|sensitive content|content policy',str(text),re.I)

def history(e,j,message):
    j['events'].append(dict(time=time.strftime('%H:%M:%S'),message=message))
    e.save()
    return dict(message=message)

def verify(e,j,bid):
    require(not j.get('archived_at'),'Úloha je v archíve. Najprv ju obnov.')
    require(j['kind']=='video' and j.get('video_backend','bridge')=='bridge')
    require(j['id'] not in e.active and not j.get('sending') and j['state'] in ('bridge_pending','error','partial','uncertain','paused'),'Úloha sa spracúva alebo už skončila.')
    require(status.ID.fullmatch(bid) and j.get('bridge_batch_id')==bid==batch.batch_id_for_job(j))
    require(sum(x.get('bridge_batch_id')==bid for x in e.db['jobs'])==1)

def recover(e,d):
    with e.lock:
        j=e.find(d['id'])
        bid=d.get('batch') or ''
        require(bid,'Chýba overiteľné UUID dávky. Nové generovanie sa nespustilo.')
        verify(e,j,bid)
        with _guard:
            require(bid not in _busy,'Kontrola už prebieha.')
            _busy.add(bid)
    try:
        try: return reconcile(e,j,bid)
        except ValueError: raise
        except Exception as exc: raise ValueError('Kontrola alebo prenos sa nepotvrdili. Ďalší pokus najprv overí stav.') from exc
    finally:
        with _guard: _busy.discard(bid)

def reconcile(e,j,bid):
    try:
        result=sheet(bid)
    except ValueError:
        raise
    except Exception:
        # A dispatch receipt may refresh status, never authorize a resubmission.
        import bridge_status_sync
        key=bridge_event.deployment(e.data,j.get('video_profile','main'))
        require(key)
        receipt=bridge_status_sync.invoke(key,bid)
        with e.lock:
            verify(e,j,bid)
            status.record_response(e.data,bid,receipt)
            return dict(message='Tabuľka neodpovedala. Skontroloval som iba stav mostíka. Nič sa neodoslalo.')
    row,msg,out,hf,tmp,free=result
    with e.lock:
        verify(e,j,bid)
        rec=status.read(e.data,bid)
        require(rec.get('row') in (None,row))
        old=rec.get('status')
        if old=='blocked' or denied(msg) or denied(j.get('error')) or any(denied(v.get('error')) for v in j['variants']):
            j['recovery_seen']=True
            status._record(e.data,bid,'blocked',row,time.time(),'manual')
            return history(e,j,BLOCK)
        known=j.get('recovery_hf')
        if known and hf: require(known==hf)
        local_ids=[v.get('job_id') for v in j['variants'] if v.get('job_id')]
        if local_ids and hf and len(j['variants'])==1: require(local_ids==[hf])
        if hf: j['recovery_hf']=hf
        if not hf and not out and not tmp and not known and not j.get('recovery_seen') and old not in ('running','finished'):
            require(not (e.data/'bridge-status'/(bid+'.json')).exists() or rec)
        if hf or out or tmp or known or j.get('recovery_seen') or old in ('running','finished'):
            j['recovery_seen']=True
            if msg=='Hotovo' and out:
                phase='finished'
            elif hf and msg=='Video sa generuje': phase='running'
            else: phase=None
            if phase:
                status._record(e.data,bid,phase,row,time.time(),'manual',time.time())
            history(e,j,'Riadok %d · %s · bez opakovania'%(row,msg[:180] or 'Existuje záznam úlohy'))
            if phase!='finished' or not isinstance(hf,str) or not status.ID.fullmatch(hf) or j['count']!=1:
                return dict(message='Existuje úloha alebo výstup. Skontroloval som stav bez nového odoslania.')
        else:
            require(free and STOP.fullmatch(msg) and old in (None,'failed','sent','held','review_required'))
            hf=None
    if hf:
        name=f'Reels-{row}-{hf}.mp4'
        folder=export.finished_destination()
        source=export.DRIVE/name
        if not source.is_file(): source=folder/name
        require(source.is_file() and not source.is_symlink(),'Hotovo. Čakám na synchronizáciu presného MP4 z Disku.')
        folder.mkdir(parents=True,exist_ok=True)
        path=export.copy_mp4(source,folder)
        with e.lock:
            verify(e,j,bid)
            j['recovered_file']=str(path)
            return history(e,j,'Overené v Dokončené videá · '+path.name)
    return resume(e,j,bid,result)

def eligible(j):
    require(not j.get('stop') and j.get('confirmed') is True and j.get('generated_url') and not j.get('recovery_seen') and not j.get('recovery_hf'))
    require(j.get('count')==len(j['variants']) in (1,3,5,10) and not j.get('desktop_files') and not j.get('recovered_file'))
    require(not j.get('resume_of') and not j.get('resume_child') and j.get('state')=='bridge_pending')
    for v in j['variants']:
        require(v.get('prompt') and not any(v.get(k) for k in ('job_id','output_url','path','original_output_url')) and v.get('state') in ('bridge_pending','error','pending'))

def archive(j,bid,profile):
    require(batch.marker_profile(bid)==profile and batch.existing_batch(j,profile)==bid)
    with zipfile.ZipFile(batch.DRIVE/(bid+batch.SUFFIXES[profile])) as z:
        require(sorted(z.namelist())==['manifest.json','reference.jpg','source.mp4','start.jpg'])
        m=json.loads(z.read('manifest.json'))
        require(m['format']=='reelstudio-batch/v1' and m['job_id']==j['id'] and m['batch_id']==bid and m['dry_run'] is False)
        require(type(m['max_higgsfield_credits']) is int and m['max_higgsfield_credits']==0 and m['unlimited_only'] is True,'Limit musí byť presne 0 kreditov.')
        require(m['model']=='seedance_2_5' and m['resolution']=='720p' and m['aspect_ratio']=='9:16')
        require(m['prompts']==[v['prompt'] for v in j['variants']] and m.get('creative_mode',m['mode'])==j['mode'] and m['mode'] in (j['mode'],'lip_sync_dance') and m['duration_seconds']==float(j['duration']) and m['outfit']==batch.bridge_outfit(j.get('outfit')))
        require(all(isinstance(v,str) and v.strip() for v in m['prompts']))
        require((m['reference'],m['start_image'],m['source_video'])==('reference.jpg','start.jpg','source.mp4'))
        files={k:z.read(k) for k in z.namelist() if k!='manifest.json'}
        require(files['source.mp4']==(batch.DRIVE/(bid+'.source.mp4')).read_bytes() and files['source.mp4'][4:8]==b'ftyp')
        require(all(files[k].startswith(b'\xff\xd8') for k in ('reference.jpg','start.jpg')))
        require(files['reference.jpg']==files['start.jpg'],'Staršia dávka obsahuje inú referenciu modelky. Opätovné odoslanie je zablokované.')
        require(m.get('generation_inputs',{'@Image 1':'start.jpg','@Video 1':'source.mp4'})=={'@Image 1':'start.jpg','@Video 1':'source.mp4'})
        batch.validate_media(j,m['prompts'])
        return m,files

def variants_clear(bid,row,prompts):
    from google_bridge_transport import _authorized
    auth=_authorized(True)
    import requests
    r=requests.get('https://sheets.googleapis.com/v4/spreadsheets/'+batch.BOOK+'/values/Verzie!A2:I',
        headers={'Authorization':'Bearer '+auth.token},timeout=(6,12),allow_redirects=False)
    if r.status_code!=200: raise OSError('Sheets unavailable')
    entries=[v+['']*(9-len(v)) for v in r.json()['values'] if v and v[0]==bid]
    return len(entries)==len(prompts) and all(str(v[1])==str(row) and str(v[2])==str(i+1) and v[3]==prompts[i]
        and not any(v[k] for k in (4,5,6,8)) for i,v in enumerate(entries))

def resume(e,j,bid,result):
    with e.lock:
        verify(e,j,bid)
        eligible(j)
        snapshot=copy.deepcopy(j)
    profile=j.get('video_profile','main')
    require(batch.bridge_ready() and bridge_event.deployment(e.data,profile) and batch.staged_profile(e,j)==profile)
    m,files=archive(snapshot,bid,profile)
    require(not any(denied(evt.get('message')) or 'Higgsfield potvrdil generovanie' in evt.get('message','') for evt in j['events']))
    if j['count']>1:
        require(variants_clear(bid,result[0],m['prompts']))
    child=copy.deepcopy(snapshot)
    child['id']=uuid.uuid5(uuid.NAMESPACE_URL,'ReelStudio/resume/'+bid).hex
    new=batch.batch_id_for_job(child)
    child.update(name='Obnova · '+j['name'],resume_of=bid,events=[],folder=str(Path(j['folder']).parent/child['id'][:12]) if j.get('folder') else '',bridge_queued_at=time.time(),stop=False)
    for k in ('bridge_event_state','sync_issue','desktop_note','bridge_batch_id'):child.pop(k,None)
    m.update(job_id=child['id'],batch_id=new)
    claims=e.data/'manual-recovery'
    claims.mkdir(exist_ok=True)
    ready=batch.DRIVE/(new+batch.SUFFIXES[profile])
    source=batch.DRIVE/(new+'.source.mp4')
    require(not batch.staged_profile(e,child) and not source.exists() and not status.read(e.data,new))
    tmp=batch.DRIVE/(new+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with zipfile.ZipFile(tmp,'x') as z:
            z.writestr('manifest.json',json.dumps(m,ensure_ascii=False).encode())
            for k,v in files.items():z.writestr(k,v)
        if j['count']>1: require(variants_clear(bid,result[0],m['prompts']))
        require(sheet(bid)==result)
        with e.lock:
            verify(e,j,bid)
            eligible(j)
            require(j==snapshot and not any(x['id']==child['id'] or x.get('resume_of')==bid for x in e.db['jobs']))
            require(status.read(e.data,bid).get('status') in (None,'failed','sent','held','review_required'))
            require(not (claims/bid).exists(),'Obnova už bola zaznamenaná. Bez ďalšieho odoslania.')
            prefix=f'Reels-{result[0]}-'.casefold()
            require(export.DRIVE.is_dir() and not any(p.name.casefold().startswith(prefix) for p in export.DRIVE.iterdir()))
            desktop=export.finished_destination()
            require(not desktop.exists() or not any(p.name.casefold().startswith(prefix) for p in desktop.iterdir()))
            if j.get('folder'):
                folder=Path(j['folder'])
                require(folder.is_dir() and not any(p.suffix.lower()=='.mp4' for p in folder.iterdir()))
            with (claims/bid).open('x') as f:
                f.write(new)
                f.flush()
                os.fsync(f.fileno())
            with source.open('xb') as f:f.write(files['source.mp4'])
            e.mark_bridge_pending(child,new,profile)
            j['resume_child']=new
            e.db['jobs'].insert(0,child)
            history(e,j,'Ručná obnova · '+new+' · limit 0 kreditov')
            tmp.rename(ready) # Windows refuses replacement
            batch.record_route(e.data,new,profile)
            e.start_bridge_event(child,dict(batch_id=new,profile=profile,created=True,dry_run=False))
            return dict(message='Obnova vo fronte · pôvodné podklady · limit 0 kreditov')
    finally:
        tmp.unlink(missing_ok=True)

