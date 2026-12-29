"""Direct, zero-credit-only speech route using ReelStudio's authenticated MCP client."""
from pathlib import Path
import math,re,time
from urllib.parse import urlsplit
from urllib.request import build_opener,Request
from providers import Rejected,NoRedirect,put_higgsfield_media,mime
from talk_seedance import require_prompt,validate_audio,duration,MAX_RESULT,TerminalFailure

MODEL='seedance_2_5'

def require(ok,msg):
    if not ok: raise Rejected(msg)

def upload(hf,path,kind):
    path=Path(path)
    typ='audio/mpeg' if kind=='audio' else mime(path)
    require(typ in ('image/png','image/jpeg','image/webp','audio/mpeg') and typ.split('/')[0]==kind,'Neplatný typ média.')
    item,=hf.invoke('media_upload',filename=path.name,content_type=typ)['uploads']
    require(item['content_type']==typ and item['media_id'],'Higgsfield nepotvrdil typ nahrávky.')
    put_higgsfield_media(path,item)
    result,=hf.invoke('media_confirm',type=kind,media_id=item['media_id'])['results']
    require(result.get('media_id')==item['media_id'] and str(result.get('status','')).lower() not in ('','failed','rejected','error','invalid'),'Higgsfield nepotvrdil nahratie súboru.')
    return item['media_id']

def prepare(hf,image,audio,prompt,seconds):
    require_prompt(prompt)
    seconds=duration(seconds)
    validate_audio(audio)
    info=hf.invoke('models_explore',action='get',model_id=MODEL)
    roles={role for media in info.get('medias',[]) for role in media.get('roles',[])}
    role=next((x for x in ('audio_references','audio_reference','reference_audio') if x in roles),None)
    require(info.get('id')==MODEL and role and 'image_references' in roles,
            'Higgsfield pre Seedance 2.5 nepotvrdil zvukovú a obrazovú referenciu. Video sa neodoslalo.')
    first=upload(hf,image,'image')
    voice=upload(hf,audio,'audio')
    require(first!=voice,'Higgsfield vrátil rovnaké ID pre fotku a MP3.')
    params=dict(model=MODEL,count=1,aspect_ratio='9:16',mode='omni_reference',duration=seconds,
                resolution='720p',generate_audio=True,use_unlim=True,prompt=prompt,
                medias=[dict(role='image_references',value=first),dict(role=role,value=voice)])
    answer=hf.invoke('estimate_video_cost',params=params)
    require(all(answer.get(k,True) is True for k in ('use_unlim','unlim_available','unlimited_available')),'Higgsfield odmietol režim Unlimited.')
    require(answer.get('input_check',{}).get('required_media_present') is not False and not answer.get('unlim_choice'),
            'Higgsfield nepotvrdil médiá alebo režim Unlimited.')
    cost=answer.get('cost') or {}
    for field in ('credits','credits_exact'):
        x=cost.get(field)
        require(type(x) in (float,int) and math.isfinite(x) and x==0,
                'Higgsfield nepotvrdil presne 0 kreditov. Video sa neodoslalo.')
    return params

def submit(hf,params):
    require(params['model']==MODEL and params['use_unlim'] is True and params['generate_audio'] is True and len(params['medias'])==2,'Neplatný plán.')
    return hf.submit_one(('generate_video',params))

def download(url):
    u=urlsplit(url)
    require(u.scheme=='https' and u.hostname and not u.username and not u.password and u.port in (None,443)
        and any(u.hostname==host or u.hostname.endswith('.'+host) for host in ('higgsfield.ai',)),
        'Neoverená adresa výsledku. Skontroluj hotové video v Higgsfielde.')
    with build_opener(NoRedirect).open(Request(url),timeout=120) as res:
        data=res.read(MAX_RESULT+1)
        size=res.headers.get('Content-Length')
    require(32<=len(data)<=MAX_RESULT and data[4:8]==b'ftyp' and (not size or size==str(len(data))),'Výsledok nie je kompletné MP4.')
    return data

def wait(hf,task):
    require(isinstance(task,str) and re.fullmatch(r'[\w-]{1,160}',task),'Neplatné ID Higgsfield.')
    for _ in range(120):
        row,=hf.invoke('jobs_wait',jobs=[{'index':0,'job_id':task}],timeout_seconds=15)['jobs']
        require(row.get('job_id')==task,'Higgsfield vrátil iné ID videa.')
        if row.get('status')=='completed':return download(row['result_url'])
        if row.get('status') in ('failed','canceled','nsfw','ip_detected'):
            raise TerminalFailure('Higgsfield · '+row['status']+' · '+task)
        if row.get('status')=='lookup_failed':break
        time.sleep(2)
    raise TimeoutError('Higgsfield zatiaľ nepotvrdil výsledok. Skontroluj stav rovnakého ID.')
