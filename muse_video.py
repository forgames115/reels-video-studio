"""KIE Muse 2.0 direct video route. No generation during quoting or preparation."""
import json, math, re, subprocess, time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import build_opener, Request
import kie_image as kie
import bridge_video
from providers import request, Rejected, NoRedirect, mime

MODEL='muse/video-2-0'
BACKEND='muse'
RATE=6
MAX_PROMPT=32000
MAX_VIDEO=50_000_000
MAX_RESULT=160*1024*1024

def duration(seconds):
    if not isinstance(seconds,(int,float)) or not math.isfinite(seconds) or not 4<=seconds<=30:
        raise Rejected('Muse podporuje zdrojové videá od 4 do 30 sekúnd. Neupravujem dĺžku automaticky.')
    return math.floor(seconds+.5)

def quote(job):
    return RATE*duration(job['duration'])*sum(v.get('state')!='done' and not v.get('job_id') and not v.get('muse_terminal') and v.get('state') not in ('uncertain','submitting') for v in job['variants'])

def inspect_video(source):
    ff=bridge_video._ffmpeg()
    if not ff: return (0,False)
    try:
        proc=subprocess.run([ff,'-hide_banner','-nostdin','-i',str(source)],capture_output=True,timeout=15,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        txt=proc.stderr.decode('utf8','replace')
        m=re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)',txt)
        seconds=int(m[1])*3600+int(m[2])*60+float(m[3]) if m else 0
        return seconds,bool(re.search(r'Stream[^\n]*Audio:',txt))
    except (OSError,subprocess.SubprocessError): return (0,False)

def prompt_for(original,dance,seconds):
    # Convert the provider-specific reference syntax without truncating descriptions.
    obj=json.loads(re.sub(r'@(Image|Video|Audio)\s+(\d+)',r'@\1\2',original))
    single=obj.get('reference_policy')=='muse_single_start_video_v1'
    obj['muse_opening']='Begin directly on @Image1, the sole lead identity and outfit reference. Use @Video1 for source scene, background and camera.' if single else 'Begin directly on @Image2. @Image1 defines the lead identity only; preserve the generated opening frame and selected clothes.'
    obj['muse_no_text']='NO TEXT IN VIDEO. No subtitles, captions, lyrics, overlays, titles, labels, logos, watermarks or UI. Do not copy on-screen text from the source. Keep physical objects and layout, but remove legible lettering rather than adding new text.'
    obj['muse_voice_sync']='Synchronize each audible word, phoneme, pause, breath and syllable with the correct visible speaker: exact lip closure, vowel shape, jaw movement, facial articulation and timing. Preserve language, intended dialogue and speaking rhythm; no mismatched lip movement, lag, wrong speaker, extra dialogue, or added dubbing. If nobody speaks, keep mouths naturally at rest.'
    if dance or single:
        obj['muse_motion']='Use @Video1 as the performance reference for timing, dance, mouth shapes, gesture and camera motion, not appearance or wardrobe.'
        if single and not dance:obj['muse_motion']='Use @Video1 for the original story, scene and main action with small natural gesture and expression variations; keep dialogue and timing.'
        obj['muse_audio']='Keep the original audio of @Video1, including voice, music, beat, dialogue, pauses and timing; synchronize mouth shapes, facial articulation and choreography precisely to those sounds. Do not replace the voice or soundtrack, add speech, shift timing or imitate visible mouthing without the original audio.'
    if single and not dance:obj['muse_audio']='Keep the original audio of @Video1, including voice, music, beat, dialogue and pauses. Synchronize speech and visible mouth shapes exactly; allow only small natural nonverbal gesture variations. No extra speech, dubbing or soundtrack.'
    if isinstance(obj.get('timing'),dict):obj['timing']['output_duration_seconds']=seconds
    text=json.dumps(obj,ensure_ascii=False,separators=(',',':'))
    require_prompt(text)
    return text

def require_prompt(text):
    if not isinstance(text,str) or not text.strip() or len(text)>MAX_PROMPT:
        raise Rejected(f'Muse prompt musí mať 1 až {MAX_PROMPT} znakov. Nič nebolo odoslané; plné zadanie ostáva uložené.')

def payload(images,videos,text,seconds):
    require_prompt(text)
    obj=json.loads(text)
    single=obj.get('reference_policy')=='muse_single_start_video_v1'
    if single:
        if len(images)!=1 or len(videos)!=1:raise Rejected('Neplatné referencie Muse.')
        if any(tag.group(0) not in ('@Image1','@Video1') for tag in re.finditer(r'@(Image|Video|Audio)\s*\d+',text)):raise Rejected('Muse prompt odkazuje na neexistujúcu referenciu.')
    elif len(images)!=2 or len(videos)>1:raise Rejected('Neplatné referencie Muse.')
    data={'prompt':text,'reference_images':images,'ratio':'9:16','resolution':'720p','duration':duration(seconds),'nsfw_checker':True}
    if videos:data['reference_videos']=videos
    return {'model':MODEL,'input':data}

def prepare(ref, opening, source, dance, key, stop, data, single=False):
    headers=kie._headers(key)
    images=[]; videos=[]
    for p in ((opening,) if single else (ref,opening)):
        stop(); images.append(kie._upload(p,headers))
    if dance or single:
        stop()
        p=source if source.stat().st_size<=MAX_VIDEO else bridge_video.upload_copy(source,inspect_video(source)[0],data)
        if not bridge_video.valid_mp4(p) or p.stat().st_size>MAX_VIDEO: raise Rejected('Muse vyžaduje platné MP4 do 50 MB.')
        videos.append(kie._upload_media(p.read_bytes(),'video/mp4','.mp4',headers,'videos/reelstudio',120))
    return images,videos


def submit(body,key):
    headers=kie._headers(key)
    try: r=request(kie.API+'createTask',body,headers,timeout=40)
    except Rejected as exc:
        # Only documented HTTP rejection codes are definitive; unknown delivery is never resent.
        if re.search(r'HTTP (400|401|402|403|422|429)\b',str(exc)):raise
        raise RuntimeError('Muse nepotvrdilo odoslanie. Neodosielaj znova.') from None
    except Exception:raise RuntimeError('Muse nepotvrdilo odoslanie. Neodosielaj znova.') from None
    task=(r.get('data') or {}).get('taskId') if isinstance(r,dict) and isinstance(r.get('data'),dict) else None
    code=r.get('code') if isinstance(r,dict) else None
    if not task and code in (400,401,402,403,422,429):raise Rejected(f'Muse odmietlo požiadavku ({code}).')
    if code!=200 or not isinstance(task,str) or not kie.TASK_ID.fullmatch(task):raise RuntimeError('Muse nepotvrdilo ID. Neodosielaj znova.')
    return task

def download(url):
    kie._url(url,kie.DOWNLOAD_HOSTS)
    with build_opener(NoRedirect).open(Request(url),timeout=90) as response:
        blob=response.read(MAX_RESULT+1)
    if len(blob)>MAX_RESULT or len(blob)<32 or blob[4:8]!=b'ftyp':raise RuntimeError('Muse nevrátilo platné MP4.')
    return blob

class TerminalFailure(Rejected):pass

def auth_rejected(v):
    return v.get('state')=='error' and v.get('muse_terminal') is True and not v.get('job_id') and not v.get('output_url') and v.get('error') in ('Muse odmietlo požiadavku (401).','api.kie.ai - HTTP 401')

def wait(task,key,progress):
    if not isinstance(task,str) or not kie.TASK_ID.fullmatch(task):raise Rejected('Neplatné ID Muse.')
    deadline=time.monotonic()+540; headers=kie._headers(key)
    while time.monotonic()<deadline:
        r=request(kie.API+'recordInfo?'+urlencode({'taskId':task}),headers=headers,timeout=30)
        d=r.get('data') or {}
        if r.get('code')!=200 or d.get('taskId')!=task or d.get('model')!=MODEL:raise RuntimeError('Muse nepotvrdilo stav tejto úlohy.')
        state=d.get('state')
        if state=='success':
            try:url=json.loads(d.get('resultJson') or '{}')['resultUrls'][0]
            except (TypeError,KeyError,IndexError,ValueError):raise RuntimeError('Muse nevrátilo odkaz na MP4.') from None
            return download(url)
        if state=='fail':raise TerminalFailure('Muse nahlásilo konečnú chybu. Úloha sa neodošle znovu.')
        if state not in ('waiting','queuing','generating'):raise RuntimeError('Muse vrátilo neznámy stav. Obnov iba stav existujúcej úlohy.')
        progress(state);time.sleep(5)
    raise TimeoutError('Muse ešte pracuje. Obnov iba stav existujúcej úlohy.')
