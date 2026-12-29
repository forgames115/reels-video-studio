import base64, json, mimetypes, time, uuid, urllib.request as web, urllib.error, re
from urllib.parse import urlsplit, parse_qs
import os, shutil, subprocess
from pathlib import Path
from jsonschema import Draft202012Validator
from mcp_client import Higgsfield

class Rejected(ValueError): pass

class NoRedirect(web.HTTPRedirectHandler):
    def redirect_request(self,*args): return None

def request(url, data=None, headers=None, method=None, raw=False, *, timeout=420):
    if urlsplit(url).scheme!='https': raise ValueError('Neplatná adresa média.')
    headers=dict(headers or {})
    if isinstance(data,dict):
        headers['Content-Type']='application/json'
        data=json.dumps(data).encode()
    try:
        with web.build_opener(NoRedirect).open(web.Request(url,data,headers,method=method),timeout=timeout) as res:
            b=res.read()
            return (res.headers,b) if raw else json.loads(b)
    except urllib.error.HTTPError as e:
        msg=f'{urlsplit(url).hostname} – HTTP {e.code}'
        try:
            err=json.loads(e.read(4096))['error']
            msg+=' '+str(err.get('code') or err.get('status') or err.get('type') or '')+' '+str(err.get('param') or '')
        except Exception: pass
        raise (Rejected if 400<=e.code<500 and e.code!=408 else RuntimeError)(msg) from None

def mime(path): return mimetypes.guess_type(str(path))[0] or 'application/octet-stream'

KIE_ANALYSIS_MODEL='Gemini 4 Hydrogen'
KIE_ANALYSIS_URL='https://api.kie.ai/gemini-4-hydrogen-openai/v1/chat/completions'


def analyze(path,prompt,c,key):
    """Analyze one image or video using the existing KIE key; no tools or chat history."""
    import http.client
    from kie_image import _headers, _upload_media, TYPES
    headers=_headers(key)
    stop=c.get('analysis_stop')
    if stop: stop()
    typ=mime(path)
    try:
        if c.get('photo_analysis') and typ in TYPES:
            from io import BytesIO
            from PIL import Image,ImageOps
            with Image.open(path) as original:
                image=ImageOps.exif_transpose(original).convert('RGB')
                image.thumbnail((1280,1280),Image.Resampling.LANCZOS)
                thumbnail=BytesIO()
                image.save(thumbnail,'JPEG',quality=89)
            url=_upload_media(thumbnail.getvalue(),'image/jpeg','.jpg',headers,'images/reelstudio-analysis',60)
        elif typ=='video/mp4':
            if path.stat().st_size>100_000_000:
                from bridge_video import upload_copy
                path=upload_copy(path,c.get('analysis_duration') or 0,c['analysis_cache'])
            url=_upload_media(path.read_bytes(),typ,'.mp4',headers,'videos/reelstudio-analysis',150)
        else:
            raise Rejected('Rozbor KIE.AI potrebuje obr\u00e1zok JPG/PNG/WebP alebo video MP4.')
    except (TimeoutError,urllib.error.URLError):
        raise Rejected('Nahr\u00e1vanie pre rozbor KIE.AI vypr\u0161alo. Rozbor sa nespustil.') from None
    if stop: stop()
    payload={'messages':[{'role':'user','content':[
        {'type':'text','text':prompt},
        {'type':'image_url','image_url':{'url':url}}
    ]}], 'stream':True,'include_thoughts':False,'reasoning_effort':'low'}
    try:
        try:
            endpoint=KIE_ANALYSIS_URL
            if c.get('flash_retry'):
                endpoint='https://api.kie.ai/gemini-3-8-flash-openai/v1/chat/completions'
                payload.pop('reasoning_effort',None)
                payload.pop('include_thoughts',None)
            _,body=request(endpoint,payload,{**headers,'Accept':'text/event-stream, application/json'},raw=True,timeout=240)
        except http.client.IncompleteRead as interrupted:
            body=interrupted.partial
        reply=_kie_chat_reply(body)
    except Rejected as exc:
        match=re.search(r'HTTP (\d{3})',str(exc))
        if match:
            raise Rejected(_kie_analysis_error(int(match.group(1)))) from None
        raise Rejected('KIE.AI odmietlo rozbor.') from None
    except (TimeoutError,urllib.error.URLError,http.client.HTTPException,ConnectionError) as exc:
        reason='vypršal čas čakania' if isinstance(exc,TimeoutError) else 'prerušilo sa spojenie'
        raise Rejected('Rozbor Gemini – '+reason+'. Generovanie sa nespustilo. Opakovanie rozboru môže čerpať kredity.') from None
    except RuntimeError as exc:
        match=re.search(r'HTTP (\d{3})',str(exc))
        status=' (HTTP '+match.group(1)+')' if match else ''
        raise Rejected('Gemini je dočasne nedostupné'+status+'. Generovanie sa nespustilo. Skús neskôr.') from None
    except ValueError:
        raise Rejected('Gemini vrátilo neúplnú alebo nečitateľnú odpoveď. Generovanie sa nespustilo. Opakovanie rozboru môže čerpať kredity.') from None
    if not isinstance(reply,dict):
        raise Rejected('KIE.AI nevr\u00e1tilo platn\u00fa odpove\u010f rozboru.')
    code=str(reply.get('code',200))
    if code!='200':
        raise Rejected(_kie_analysis_error(int(code) if code.isdigit() else 0))
    try:
        choice=reply['choices'][0]
        if choice.get('finish_reason') not in ('stop',None):
            raise ValueError()
        text=choice['message']['content'].strip()
        fenced=re.fullmatch(r'```(?:json)?\s*(.*?)\s*```',text,flags=re.I|re.S)
        result=json.loads(fenced.group(1) if fenced else text)
        if not isinstance(result,dict):
            raise ValueError()
        return result
    except (KeyError,IndexError,TypeError,AttributeError,ValueError):
        raise Rejected('KIE.AI nevr\u00e1tilo \u00fapln\u00fd JSON rozboru. Generovanie sa nespustilo.') from None


def _kie_chat_reply(body):
    """Normalize documented SSE chat chunks; also accept a JSON result/error."""
    if len(body)>2*1024*1024:
        raise ValueError('Analysis reply too large')
    raw=body.decode('utf-8-sig').strip()
    if raw.startswith('{'):
        return json.loads(raw)
    fragments=[]
    reason=None
    for line in raw.splitlines():
        if not line.startswith('data:'):
            continue
        chunk=line[5:].strip()
        if chunk=='[DONE]':
            break
        item=json.loads(chunk)
        if not isinstance(item,dict):
            raise ValueError('Unexpected analysis event')
        if str(item.get('code',200))!='200':
            return item
        if item.get('error'):
            error=item['error']
            return {'code':error.get('code',0) if isinstance(error,dict) else 0}
        for choice in item.get('choices') or ():
            if choice.get('index',0)!=0:
                continue
            fragment=(choice.get('delta') or choice.get('message') or {}).get('content')
            if isinstance(fragment,str):
                fragments.append(fragment)
            if choice.get('finish_reason'):
                reason=choice['finish_reason']
    # A provider may close after the final choice before sending its trailing SSE sentinel.
    if reason!='stop' or not fragments:
        raise ValueError('Incomplete analysis stream')
    return {'choices':[{'finish_reason':reason,'message':{'content':''.join(fragments)}}]}


def _kie_analysis_error(code):
    if code==503:
        return 'Rozbor Gemini je dočasne nedostupný (503). Generovanie sa nespustilo.'
    if code in (401,403):
        return f'KIE.AI neprijalo API k\u013e\u00fa\u010d ({code}).'
    if code==402:
        return 'KIE.AI odmietlo rozbor pre platbu alebo kredit (402).'
    if code==429:
        return 'KIE.AI dosiahlo limit po\u017eiadaviek na rozbor (429).'
    return f'KIE.AI odmietlo rozbor ({code}).' if code else 'KIE.AI odmietlo rozbor.'


def edit(paths,prompt,c,key):
    sep=uuid.uuid4().hex
    b=bytearray()
    for k,v in dict(model=c['image_model'],size=c['image_size'],quality=c['image_quality'],prompt=prompt).items():
        b.extend(f'--{sep}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    for path in paths:
        b.extend(f'--{sep}\r\nContent-Disposition: form-data; name="image[]"; filename="{path.name}"\r\nContent-Type: {mime(path)}\r\n\r\n'.encode())
        b.extend(path.read_bytes()+b'\r\n')
    b.extend(f'--{sep}--\r\n'.encode())
    result=request('https://api.openai.com/v1/images/edits',bytes(b),{'Authorization':'Bearer '+key,'Content-Type':'multipart/form-data; boundary='+sep})
    return base64.b64decode(result['data'][0]['b64_json'],validate=True)


def put_higgsfield_media(path, item):
    url=item['upload_url']
    uri=urlsplit(url)
    content_type=item['content_type']
    if (item['method'].upper()!='PUT' or uri.scheme!='https' or uri.netloc!='upload.higgsfield.ai'
            or any(c in url for c in ('"', '\\', '\r', '\n'))
            or not re.fullmatch(r'[A-Za-z0-9.+_-]+/[A-Za-z0-9.+_-]+',content_type)):
        raise Rejected('Higgsfield vrátil neplatnú požiadavku na nahratie súboru.')
    exe=str(Path(os.environ.get('SystemRoot', r'C:\Windows'))/'System32'/'curl.exe') if os.name=='nt' else shutil.which('curl')
    if not exe or not Path(exe).is_file():
        raise Rejected('Chýba curl potrebný na nahrávanie do Higgsfieldu.')
    args=[exe,'--disable','--config','-','--silent','--max-time','420','--proto','=https',
          '--request','PUT','--header','Content-Type: '+content_type]
    signed=parse_qs(uri.query).get('X-Amz-SignedHeaders',[''])[0].split(';')
    if 'if-none-match' in signed: args.extend(['--header','If-None-Match: *'])
    args.extend(['--data-binary','@'+str(path.resolve()),'--write-out','\n%{http_code}'])
    # Keep the temporary upload URL out of command arguments and diagnostics.
    try:
        proc=subprocess.run(args,input=('url = "'+url+'"\n').encode('ascii'),
                            capture_output=True,timeout=430,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except subprocess.TimeoutExpired:
        raise TimeoutError('Higgsfield: vypršal čas na nahratie súboru.') from None
    body,_,status=proc.stdout.rpartition(b'\n')
    if proc.returncode:
        raise Rejected(f'Higgsfield: prenos súboru zlyhal (curl {proc.returncode}).')
    if status not in (b'200',b'201',b'204'):
        code=re.search(rb'(?:error code:\s*(\d{3,5})|<Code>([A-Za-z]{1,40})</Code>)',body[:4096],re.I)
        detail=(' / '+(code.group(1) or code.group(2)).decode('ascii')) if code else ''
        number=status.decode('ascii') if re.fullmatch(rb'\d{3}',status) else '?'
        raise Rejected(f'upload.higgsfield.ai – HTTP {number}{detail} ({path.suffix.lower()})')


class StudioHF(Higgsfield):
    def invoke(self,name,**args):
        with self._lock:
            if not self._tools: self.list_tools()
            if name not in self._tools: raise Rejected('Chýba nástroj '+name)
            schema=self._tools[name]['inputSchema']
            if not Draft202012Validator(schema).is_valid(args): raise Rejected('Parametre nezodpovedajú schéme '+name)
            result=self._rpc('tools/call',{'name':name,'arguments':args})
            data=self._data(result)
            if data.get('error') or result.get('isError'):
                raise Rejected(name+' – poskytovateľ odmietol požiadavku. '+str(data.get('request_id','')))
            return data

    def model_info(self,model):
        info=self.invoke('models_explore',action='get',model_id=model)
        roles={r for x in info.get('medias',[]) for r in x.get('roles',[])}
        need={'image_references'}
        if model.startswith('seedance'): need.update(['start_image','video_references'])
        if info.get('id')!=model or not need<=roles: raise Rejected('Model alebo roly médií nie sú dostupné pre '+model)
        return info

    def probe(self):
        names={x['name'] for x in self.list_tools(refresh=True)}
        need={'media_upload','media_confirm','jobs_wait','estimate_video_cost','generate_video','models_explore'}
        if need-names: raise Rejected('Chýbajú nástroje '+', '.join(need-names))
        self._model=self.model_info('seedance_2_5')
        self._last_error=''
        self._capabilities={'submit':{'verified':True}}
        return self.get_status()

    def send_file(self,path):
        item=self.invoke('media_upload',filename=path.name,content_type=mime(path))['uploads'][0]
        put_higgsfield_media(path,item)
        ack=self.invoke('media_confirm',type=mime(path).split('/')[0],media_id=item['media_id'])['results'][0]
        if ack['media_id']!=item['media_id'] or ack['status'].lower() in ('error','failed','rejected'): raise Rejected('Médium nepotvrdené.')
        return ack['media_id']

    def quote(self,job,prompt,files,c):
        video=job['kind']=='video'
        kind='video' if video else 'image'
        params=dict(model='seedance_2_5' if video else 'seedream_v4_5',count=1,aspect_ratio='9:16',prompt=prompt,use_unlim=c['unlimited'],
            medias=[dict(role=r,value=self.send_file(p)) for r,p in files])
        if video: params.update(mode='omni_reference',duration=max(4,min(30,round(job['duration']))),resolution='1080p',generate_audio=True)
        else: params.update(quality='high')
        q=self.invoke('estimate_'+kind+'_cost',params=params)
        if q.get('input_check',{}).get('required_media_present') is False: raise Rejected('Chýba vstupné médium.')
        amounts=[(q.get('cost') or {}).get(k) for k in ('credits','credits_exact')]
        if any(type(x) not in (int,float) or not 0<=x<float('inf') for x in amounts):
            raise Rejected('Higgsfield nepotvrdil odhad kreditov. Generovanie sa neodoslalo.')
        cost=max(amounts)
        if c['unlimited'] and cost>0:
            raise Rejected(f'Higgsfield odhaduje {cost:g} kreditov. Je zapnutý iba nulový odhad. Generovanie sa neodoslalo.')
        if c['max_video_credits'] and cost>c['max_video_credits']: raise Rejected('Odhad prekračuje limit kreditov.')
        return 'generate_'+kind,params

    def submit_one(self,plan):
        data=self.invoke(plan[0],params=plan[1])
        if data.get('unlim_choice') and not data.get('results'): raise Rejected('Higgsfield vyžaduje potvrdenie platby.')
        return data['results'][0]['id']

    def download(self,task):
        for _ in range(360):
            row=self.invoke('jobs_wait',jobs=[{'index':0,'job_id':task}],timeout_seconds=15)['jobs'][0]
            if row.get('job_id')!=task: raise ValueError('Nesúhlasí ID úlohy.')
            if row['status']=='completed': return request(row['result_url'],raw=True)[1]
            if row['status'] in ['failed','canceled','nsfw','ip_detected','lookup_failed']: raise Rejected('Higgsfield – '+row['status']+' · '+task)
            time.sleep(2)
        raise TimeoutError('Úloha ešte beží. Opakovaním obnovíš kontrolu rovnakého ID.')
FRAME_MODELS={
    'openai':('ChatGPT Images API',None,{}),
    'nano_banana':('Nano Banana 3','google/nano-banana-3',{'aspect_ratio':'9:16','resolution':'1K'}),
    'seedream':('Seedream 4.5','bytedance/seedream-4.5',{'width':1440,'height':2560}),
    'krea':('Krea 3','krea/krea-3',{'width':1080,'height':1920,'resolution':'1K','thinking_mode':'fast'}),
}
FRAME_DIRECTIONS={
    'nano_banana':('Edit using both inputs. Replace the subject in image 2 with the person from image 1, returning one '
                   'seamless image. Keep the shot, exact moment, camera angle and background from image 2. '
                   'Do not copy the arrangement of a contact sheet.'),
    'seedream':('Make a single photorealistic 9:16 phone frame with a clear hierarchy: image 2 sets framing, '
                'lighting and pose; image 1 sets subject identity. Integrate accurate contact shadows and scale. '
                'Do not produce a grid, alternate frame or text overlay.'),
    'krea':('Create one candid vertical phone photo. Use image 1 for subject identity and image 2 as the precise '
            'composition reference. Match the exact gesture, ambient lighting, skin texture and perspective, '
            'without a studio finish, poster treatment or collage.')
}

def frame_prompt(structured,provider):
    if provider=='openai':return structured
    obj=json.loads(structured)
    def render(x):
        if isinstance(x,dict):return '; '.join(f'{str(k).replace("_"," ")}: {render(v)}' for k,v in x.items() if v is not None)
        if isinstance(x,list):return '; '.join(render(v) for v in x)
        return str(x)
    return FRAME_DIRECTIONS[provider]+'\n\n'+render(obj)

def krea_frame_submit(paths,prompt,provider,key):
    _,model,params=FRAME_MODELS[provider]
    return krea_multi_submit(paths,prompt,model,params,key)

def krea_photo_submit(paths,prompt,preset,key):
    from photo_formats import RATIOS
    params={'resolution':'1K','thinking_mode':'fast'}
    if preset in RATIOS:
        params['aspect_ratio']=RATIOS[preset]
    prefix="Use reference image @1 for the adult subject's identity and @2 for the photographic scene. Follow the frame direction for the requested variation. Output one photo."
    return krea_multi_submit(paths,prefix+'\n\n'+prompt,'krea/krea-3',params,key)

def krea_multi_submit(paths,prompt,model,params,key):
    if not model or len(paths)!=2:raise ValueError('Potrebné sú dva obrázky a platný model.')
    def uri(path):
        size=path.stat().st_size
        typ=mime(path)
        if typ not in ('image/png','image/jpeg','image/webp') or size>16000000:
            raise ValueError('Krea potrebuje PNG, JPG alebo WebP do 16 MB na obrázok.')
        return 'data:'+typ+';base64,'+base64.b64encode(path.read_bytes()).decode('ascii')
    headers={'Authorization':'Bearer '+key,'X-Api-Private-Outputs':'1'}
    body={**params,'prompt':prompt,'image_urls':[uri(p) for p in paths]}
    data=request('https://api.krea.ai/generate/image/'+model,body,headers)
    task=data.get('job_id','')
    if not isinstance(task,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',task):
        raise RuntimeError('Krea nepotvrdila ID úlohy. Skontroluj Krea pred opakovaním.')
    return task

def krea_frame_wait(task,key):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',task):raise ValueError('Neplatné ID Krea.')
    headers={'Authorization':'Bearer '+key}
    for _ in range(120):
        r=request('https://api.krea.ai/jobs/'+task,headers=headers)
        state=r.get('status')
        if state=='completed':
            results=(r.get('result') or {}).get('urls') or []
            value=results[0] if results else ''
            url=value.get('url','') if isinstance(value,dict) else value
            u=urlsplit(url)
            if u.scheme!='https' or u.netloc not in ('api.krea.ai','gen.krea.ai'):
                raise ValueError('Krea nevrátila odkaz na dôveryhodnom hostiteľovi.')
            return request(url,headers=headers if u.netloc=='api.krea.ai' else {},raw=True)[1]
        if state in ('failed','cancelled','canceled','error'):
            raise Rejected('Krea nedokončila obrázok: '+state+'.')
        time.sleep(2)
    raise TimeoutError('Úvodný obrázok stále čaká. Opakovanie len skontroluje existujúcu úlohu Krea.')

def krea_submit(ref,prompt,key):
    image='data:'+mime(ref)+';base64,'+base64.b64encode(ref.read_bytes()).decode()
    return request('https://api.krea.ai/generate/image/bfl/flux-1-kontext-dev',{'prompt':prompt,'image_url':image},{'Authorization':'Bearer '+key})['job_id']

def krea_download(task,key):
    if not re.fullmatch(r'[A-Za-z0-9_-]+',task): raise ValueError('Neplatné ID Krea.')
    for _ in range(300):
        r=request('https://api.krea.ai/jobs/'+task,headers={'Authorization':'Bearer '+key})
        if r['status']=='completed': return request(r['result']['urls'][0],raw=True)[1]
        if r['status'] in ['failed','cancelled','canceled','error']: raise Rejected('Krea – '+r['status'])
        time.sleep(4)
    raise TimeoutError('Obnov kontrolu úlohy Krea.')
