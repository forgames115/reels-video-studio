"""KIE.AI Market image edits with two ordered references and one tracked paid job."""
import json
import re
import time
import uuid
from urllib.parse import urlsplit, urlencode
from urllib.request import build_opener, Request

from providers import NoRedirect, Rejected, mime, request
from photo_formats import RATIOS

PROVIDER='kie_nano_banana_3'
MODEL='nano-banana-3'
LABEL='Nano Banana 3 \u00b7 KIE.AI'
GPT26='kie_gpt_image_26'
GPT25='kie_gpt_image_25'
SEEDREAM='kie_seedream_55'
IDEOGRAM='kie_ideogram_46_edit'
MODELS={PROVIDER:MODEL, SEEDREAM:'seedream/5-5-image-to-image', GPT26:'gpt-image-2-6/sunburst-image-to-image',
        GPT25:'gpt-image-2-5-sunburst-image-to-image', IDEOGRAM:'ideogram/v4-6-dev-edit'}
LABELS={PROVIDER:LABEL, SEEDREAM:'Seedream 5.5 · KIE.AI', GPT26:'GPT Image 2.6 · KIE.AI', GPT25:'GPT Image 2.5 · KIE.AI', IDEOGRAM:'Ideogram 4.6 Dev Edit · KIE.AI'}
RESOLUTIONS={'2K','4K'}


def resolutions(provider,ratio):
    if provider==SEEDREAM:
        return {'2K'} if ratio=='auto' else {'2K','3K'}
    return RESOLUTIONS
API='https://api.kie.ai/api/v1/jobs/'
UPLOAD='https://kieai.redpandaai.co/api/file-stream-upload'
UPLOAD_HOSTS={'tempfile.redpandaai.co'}
# Both upload/temporary result hosts are documented by KIE.AI. Never forward the key to them.
DOWNLOAD_HOSTS=UPLOAD_HOSTS|{'tempfile.aiquickdraw.com'}
TASK_ID=re.compile(r'[A-Za-z0-9_-]{1,160}')
TYPES={'image/jpeg':'.jpg','image/png':'.png','image/webp':'.webp'}
LIMIT=32*1024*1024


def _url(value, hosts):
    if not isinstance(value,str) or len(value)>4096 or any(ord(c)<33 for c in value) or '\\' in value:
        raise Rejected('KIE.AI nevr\u00e1til d\u00f4veryhodn\u00fd odkaz na obr\u00e1zok.')
    parsed=urlsplit(value)
    if parsed.scheme!='https' or parsed.netloc not in hosts or not parsed.path.startswith('/') or parsed.fragment:
        raise Rejected('KIE.AI nevr\u00e1til d\u00f4veryhodn\u00fd odkaz na obr\u00e1zok.')
    return value


def _headers(key):
    if not isinstance(key,str) or not key or any(c in '\r\n' for c in key):
        raise Rejected('Ch\u00fdba platn\u00fd KIE.AI API k\u013e\u00fa\u010d.')
    return {'Authorization':'Bearer '+key}


def _upload(path,headers):
    typ=mime(path)
    if typ not in TYPES or path.stat().st_size>LIMIT:
        raise Rejected('KIE.AI potrebuje referenciu PNG, JPG alebo WebP do 32 MB.')
    return _upload_media(path.read_bytes(),typ,TYPES[typ],headers,'images/reelstudio',45)


def _upload_media(blob,typ,suffix,headers,folder,timeout):
    name=uuid.uuid4().hex+suffix
    sep=uuid.uuid4().hex
    start=(f'--{sep}\r\nContent-Disposition: form-data; name="uploadPath"\r\n\r\n{folder}\r\n'
           f'--{sep}\r\nContent-Disposition: form-data; name="fileName"\r\n\r\n{name}\r\n'
           f'--{sep}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
           f'Content-Type: {typ}\r\n\r\n').encode('ascii')
    payload=start+blob+f'\r\n--{sep}--\r\n'.encode('ascii')
    reply=request(UPLOAD,payload,{**headers,'Content-Type':'multipart/form-data; boundary='+sep},timeout=timeout)
    if not isinstance(reply,dict) or reply.get('success') is not True or reply.get('code')!=200:
        raise Rejected('Nahratie m\u00e9dia do KIE.AI sa nepodarilo.')
    return _url((reply.get('data') or {}).get('downloadUrl'),UPLOAD_HOSTS)


def ideogram_size(resolution,ratio,source_size=None):
    """Custom dimensions: 32px multiples; explicitly lock the billed tier."""
    if resolution not in RESOLUTIONS:
        raise Rejected('Unsupported Ideogram resolution.')
    if ratio=='4:5':
        w,h=(1536,1920) if resolution=='2K' else (3072,3840)
    elif ratio=='9:16':
        w,h=(1152,2048) if resolution=='2K' else (2304,4096)
    else:
        if not source_size or min(source_size)<=0:
            raise Rejected('Original format requires the source image dimensions.')
        sw,sh=source_size
        if max(sw,sh)/min(sw,sh)>6:
            raise Rejected('Ideogram accepts image ratios up to 6:1.')
        long=2048 if resolution=='2K' else 4096
        if sw>=sh:
            w,h=long,max(256,round(long*sh/sw/32)*32)
        else:
            w,h=max(256,round(long*sw/sh/32)*32),long
    if not (256<=min(w,h)<=max(w,h)<=4096 and max(w,h)<=6*min(w,h) and w%32==0 and h%32==0):
        raise Rejected('Unsupported Ideogram output dimensions.')
    if (w*h>2048*2048)!=(resolution=='4K'):
        raise Rejected('This original aspect ratio does not fit the selected Ideogram billing tier. Select IG Post or Story.')
    return {'width':w,'height':h}


def task_payload(provider,urls,prompt,resolution,ratio,source_size=None):
    if provider==IDEOGRAM:
        if not 1<=len(urls)<=5:
            raise Rejected('Ideogram requires one primary image and up to four references.')
        data={'prompt':prompt,'image_url':urls[0],'image_size':ideogram_size(resolution,ratio,source_size)}
        if len(urls)>1: data['reference_image_urls']=urls[1:]
        return {'model':MODELS[provider],'input':data}
    if provider==SEEDREAM:
        return {'model':MODELS[provider],'input':{
            'prompt':prompt,'image_urls':urls,'size':resolution,'output_format':'png',
            'aspect_ratio':'3:4' if ratio=='4:5' else ratio}}
    data={'prompt':prompt,'aspect_ratio':ratio,'resolution':resolution}
    if provider==PROVIDER:
        data.update(image_input=urls,output_format='png')
    else:
        data.update(input_urls=urls,background='opaque')
        if provider==GPT26:
            data.update(output_format='png',quality='high')
        elif provider==GPT25 and ratio=='4:5':
            # 3:4 is in the documented enum. export_photo does the final 4:5 crop.
            data['aspect_ratio']='3:4'
    return {'model':MODELS[provider],'input':data}


# Kie.ai image-to-image schemas: Nano Banana 3, Seedream 5.5 and GPT Image
# 2.6. Keep the existing conservative 2.5 limit until independently verified.
PROMPT_LIMITS={PROVIDER:20000, SEEDREAM:5000, GPT25:16000, GPT26:32000, IDEOGRAM:5000}


def require_prompt(provider,prompt):
    if not isinstance(prompt,str) or not prompt.strip() or (provider==SEEDREAM and len(prompt)<5):
        raise Rejected('Prázdne alebo príliš krátke zadanie KIE.AI.')
    limit=PROMPT_LIMITS[provider]
    if len(prompt)>limit:
        raise Rejected(f'{LABELS[provider]}: prompt má {len(prompt):,} znakov, povolených je {limit:,}. '
                       'Celý prompt zostal uložený a nič sa neodoslalo. Vyber model s vyšším limitom alebo uprav zadanie.')


def verify_images(paths,prompt):
    import re
    for kind,n in re.findall(r'(?<![a-zA-Z])@?(image|audio|video)[ _]*(\d+)\b',prompt,re.I):
        if kind.lower()!='image' or not 1<=int(n)<=len(paths):
            raise Rejected('Prompt odkazuje na neexistujúce médium '+kind+' '+n+'. Skontroluj vlastné pokyny.')
    if len(set(map(str,paths)))!=len(paths):
        raise Rejected('Rovnaká fotografia je priradená viacerým úlohám v jednom vstupe.')

def submit(paths,prompt,resolution,ratio,key,should_stop=None,*,provider=PROVIDER,source_size=None):
    if provider not in MODELS or resolution not in resolutions(provider,ratio) or ratio not in {'auto','4:5','9:16'} or len(paths) not in (range(1,6) if provider==IDEOGRAM else (1,2,3)):
        raise Rejected('Neplatn\u00e1 ve\u013ekos\u0165 alebo nespr\u00e1vny po\u010det referenci\u00ed KIE.AI.')
    require_prompt(provider,prompt)
    verify_images(paths,prompt)
    headers=_headers(key)
    if provider==IDEOGRAM:
        from PIL import Image, ImageOps
        for path in paths:
            if mime(path) not in TYPES or path.stat().st_size>30*1024*1024:
                raise Rejected('Ideogram requires JPG, PNG or WebP up to 30 MB per input.')
            try:
                with Image.open(path) as im:
                    w,h=ImageOps.exif_transpose(im).size
                if max(w,h)>6*min(w,h):
                    raise Rejected('Ideogram input ratio must not exceed 6:1.')
            except (OSError,ValueError) as err:
                raise Rejected('Invalid Ideogram input image.') from err
        ideogram_size(resolution,ratio,source_size)
    try:
        if provider==SEEDREAM and any(path.stat().st_size>10*1024*1024 for path in paths):
            raise Rejected('Seedream 5.5 potrebuje každú referenciu do 10 MB.')
        urls=[]
        for path in paths:
            if should_stop: should_stop()
            urls.append(_upload(path,headers))
    except (OSError,ValueError,RuntimeError) as err:
        if isinstance(err,Rejected): raise
        # The paid createTask endpoint has not been called.
        raise Rejected('Nahratie referencie do KIE.AI sa nepodarilo. Generovanie neza\u010dalo.') from None
    if should_stop: should_stop()
    payload=task_payload(provider,urls,prompt,resolution,ratio,source_size)
    try:
        response=request(API+'createTask',payload,headers,timeout=40)
    except Rejected as exc:
        http=re.search(r'HTTP (\d{3})',str(exc))
        if http and int(http.group(1)) in (400,401,402,403,422,429):
            raise Rejected('KIE.AI odmietlo generovanie (HTTP '+http.group(1)+').') from None
        raise RuntimeError('KIE.AI nepotvrdilo odoslanie. Pred opakovan\u00edm over stav v KIE.AI.') from None
    except Exception:
        raise RuntimeError('KIE.AI nepotvrdilo odoslanie. Pred opakovan\u00edm over stav v KIE.AI.') from None
    detail=response.get('data') or {}
    task=detail.get('taskId') if isinstance(detail,dict) else None
    code=response.get('code')
    if not task and code in (400,401,402,403,422,429):
        message={401:'API k\u013e\u00fa\u010d odmietnut\u00fd',402:'nedostatok kreditov',429:'limit po\u017eiadaviek'}.get(code,'po\u017eiadavka odmietnut\u00e1')
        raise Rejected('KIE.AI: '+message+f' ({code}).')
    if code!=200 or not isinstance(task,str) or not TASK_ID.fullmatch(task):
        # A paid request may already have arrived. Do not retry automatically.
        raise RuntimeError('KIE.AI nepotvrdilo ID generovania. Over stav v KIE.AI.')
    return task


def ratio_for_photo(preset):
    return RATIOS.get(preset,'auto')


def _download(url):
    _url(url,DOWNLOAD_HOSTS)
    with build_opener(NoRedirect).open(Request(url), timeout=40) as response:
        blob=response.read(LIMIT+1)
    if len(blob)>LIMIT:
        raise Rejected('V\u00fdsledok KIE.AI presahuje 32 MB.')
    return blob


def wait(task,key,progress=None,*,provider=PROVIDER):
    if provider not in MODELS:
        raise Rejected('Neznámy model KIE.AI.')
    if not isinstance(task,str) or not TASK_ID.fullmatch(task):
        raise Rejected('Neplatn\u00e9 ID \u00falohy KIE.AI.')
    headers=_headers(key)
    deadline=time.monotonic()+240
    for n in range(75):
        remaining=deadline-time.monotonic()
        if remaining<=0: break
        row=request(API+'recordInfo?'+urlencode({'taskId':task}),headers=headers,timeout=min(15,remaining))
        detail=row.get('data') or {}
        if row.get('code')!=200 or detail.get('taskId')!=task or detail.get('model')!=MODELS[provider]:
            raise RuntimeError('KIE.AI nepotvrdilo stav tejto \u00falohy.')
        state=detail.get('state')
        if state=='success':
            try: url=json.loads(detail.get('resultJson') or '{}')['resultUrls'][0]
            except (TypeError,KeyError,IndexError,ValueError):
                raise RuntimeError('KIE.AI nevr\u00e1tilo v\u00fdsledn\u00fd obr\u00e1zok.') from None
            return _download(url)
        if state=='fail':
            raise Rejected('KIE.AI nahl\u00e1silo ne\u00faspe\u0161n\u00e9 generovanie. Podrobnosti s\u00fa v KIE.AI.')
        if state not in ('waiting','queuing','generating'):
            raise RuntimeError('KIE.AI vr\u00e1tilo nezn\u00e1my stav.')
        if progress: progress(state)
        time.sleep(max(0,min(2 if n<3 else 4,deadline-time.monotonic())))
    raise TimeoutError('KIE.AI e\u0161te pracuje. Kontrola zopakuje iba stav existuj\u00facej \u00falohy.')
