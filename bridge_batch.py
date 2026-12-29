"""Local-only staging for the existing email-triggered Reels workflow."""
import io, json, os, re, tempfile, uuid, zipfile
from pathlib import Path
import bridge_event
from bridge_video import upload_copy

DRIVE=Path(os.environ.get('REELSTUDIO_GOOGLE_OUTBOX') or str(Path(__file__).resolve().parent/'data'/'BridgeOutbox'))
BOOK=os.environ.get('REELSTUDIO_GOOGLE_SHEET_ID','').strip()
def bridge_ready():
    try:
        p=DRIVE/'reelstudio-bridge.ready'
        return bool(re.fullmatch(r'[A-Za-z0-9_-]{20,}',BOOK)) and p.is_file() and p.stat().st_size<=100 and p.read_text(encoding='utf-8').strip()==BOOK
    except OSError:
        return False

def batch_id_for_job(job):
    return str(uuid.uuid5(uuid.NAMESPACE_URL,'reelstudio-batch/v1:'+job['id']))


SUFFIXES={'main':'.ready.zip','p2':'.p2.ready.zip'}


def marker_profile(bid):
    found=[profile for profile,suffix in SUFFIXES.items() if (DRIVE/(bid+suffix)).is_file()]
    if len(found)>1:
        raise ValueError('Pre toto video sa našli dva rozdielne profily. Ďalšie odoslanie je zablokované.')
    return found[0] if found else None


def existing_batch(job,profile=None):
    bid=batch_id_for_job(job)
    found=marker_profile(bid)
    if found and (profile is None or profile==found) and (DRIVE/(bid+'.source.mp4')).is_file():
        return bid
    return None


def local_route_path(data,bid):
    return data/'bridge-routes'/(bid+'.json')


def staged_profile(engine,job):
    """A different profile, legacy receipt, or local ledger also means staged."""
    bid=batch_id_for_job(job)
    marker=marker_profile(bid)
    route=local_route_path(engine.data,bid)
    if route.exists():
        try:
            if route.stat().st_size>1024: raise ValueError()
            receipt=json.loads(route.read_bytes())
            profile=receipt['profile']
            if receipt['batch_id']!=bid or profile not in SUFFIXES or (marker and marker!=profile):
                raise ValueError()
        except (OSError,ValueError,TypeError,KeyError):
            raise ValueError('Lokálny záznam odoslania sa nedá overiť. Dávka sa nebude opakovať.') from None
        return profile
    if marker: return marker
    if job.get('bridge_batch_id')==bid:
        return 'p2' if job.get('video_profile')=='p2' else 'main'
    if ((DRIVE/(bid+'.status.json')).exists()
            or (engine.data/'bridge-status'/(bid+'.json')).exists()):
        # Without profile-specific evidence, historical receipts belong to main.
        return 'main'
    return None


def record_route(data,bid,profile):
    path=local_route_path(data,bid)
    path.parent.mkdir(exist_ok=True)
    tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        tmp.write_text(json.dumps({'batch_id':bid,'profile':profile}),encoding='utf-8')
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)

def bridge_outfit(choice):
    """Translate only bridge metadata; keep the chosen outfit and prompt in the job."""
    if choice in ('reel', 'reference'):
        return choice
    # The approved frame already depicts the wardrobe choice, not the source outfit.
    return 'reference' if choice else 'reel'


def stage(engine, job, dry=True, worker=False):
    if job.get('kind')!='video':
        raise ValueError('Mostík je určený len pre videá.')
    bid=batch_id_for_job(job) if not dry else str(uuid.uuid4())
    profile=job.get('video_profile','main')
    if not dry:
        accepted=staged_profile(engine,job)
        if accepted:
            return {'batch_id':bid,'file':bid+SUFFIXES[accepted],'profile':accepted,'already_queued':True,'dry_run':False}
        if profile not in SUFFIXES:
            raise ValueError('Neznámy profil ChatGPT.')
        if profile=='p2' and not bridge_event.deployment(engine.data,'p2'):
            raise ValueError(bridge_event.P2_DISABLED)
    if not dry and not bridge_ready():
        raise ValueError('Cloudové spracovanie ešte nebolo overené. Nič nebolo odoslané.')
    if (job.get('kind')!='video' or not job.get('confirmed') or not job.get('generated_url')
            or job.get('state') not in (('video',) if worker else ('error','paused','ready'))):
        raise ValueError('Dávka potrebuje schválenú snímku a už pripravený úvodný obrázok.')
    items=job.get('variants',[])
    if job.get('sending') or any(v.get('job_id') or v.get('state') in ('uncertain','submitting','done') for v in items):
        raise ValueError('Niektorá verzia už bola odoslaná alebo jej stav nie je istý.')
    prompts=[v.get('prompt','') for v in items if v.get('prompt')]
    if len(prompts)!=len(items) and job.get('analysis') and job.get('templates'):
        from engine import build
        prompts=[v.get('prompt') or build(job,'video',job['analysis'],v['index'],job['count']) for v in items]
    if len(prompts)!=len(items) or not prompts:
        raise ValueError('Chýba hotový prompt pre všetky varianty.')
    duration=float(job.get('duration') or 0)
    if not 4<=duration<=30:
        raise ValueError('Pre dávku použi video v dĺžke 4 až 30 sekúnd.')
    from PIL import Image,ImageOps
    def jpg(url):
        with Image.open(engine.path(url)) as im:
            im=ImageOps.exif_transpose(im).convert('RGB')
            graded=url==job['generated_url'] and bool(job.get('grade_source')) and any(job.get('grade_values',[]))
            if not graded:im.thumbnail((1600,1600))
            b=io.BytesIO()
            im.save(b,'JPEG',quality=97,subsampling=0) if graded else im.save(b,'JPEG',quality=90,optimize=True)
            return b.getvalue()
    # v1 importer requires two JPG filenames. Both carry the same opening bytes.
    # Do not even read the model sheet. Only start.jpg is a generation input.
    first=jpg(job['generated_url'])
    reference=first
    # In the deployed bridge, the D flag means cache a full source MP4 with sound.
    # The new prompt's creative_mode separately controls exact dance versus standard variants.
    validate_media(job,prompts)
    two_refs=True
    include_video=not dry or job.get('mode')=='lip_sync_dance' or two_refs
    video=engine.path(job['source_url']) if include_video else None
    if include_video:
        video = upload_copy(video, duration, engine.data)
    data={'format':'reelstudio-batch/v1','batch_id':bid,'job_id':job['id'],
          'dry_run':dry,'max_higgsfield_credits':0,'unlimited_only':True,
          'model':'seedance_2_5','aspect_ratio':'9:16','resolution':'720p',
          'duration_seconds':duration,'mode':'lip_sync_dance' if two_refs else job.get('mode'),'creative_mode':job.get('mode'),'outfit':bridge_outfit(job.get('outfit')),
          'generation_inputs':{'@Image 1':'start.jpg','@Video 1':'source.mp4'},
          'prompts':prompts,'reference':'reference.jpg','start_image':'start.jpg',
          'source_video':'source.mp4' if video else None}
    dest=(engine.root/'ReelStudio-outbox') if dry else DRIVE
    if dry: dest.mkdir(exist_ok=True)
    target=dest/(bid+('.dry-run.zip' if dry else SUFFIXES[profile]))
    if target.exists() or (not dry and (dest/(bid+'.status.json')).exists()):
        return {'batch_id':bid,'file':target.name,'profile':profile,'already_queued':True,'dry_run':dry}
    manifest=json.dumps(data,ensure_ascii=False,separators=(',',':')).encode('utf-8')
    if any(len(x.encode('utf-16-le'))//2>45000 for x in prompts) or len(manifest)>460000:
        raise ValueError('Podrobný rozpis presiahol limit dávky (45 000 znakov na prompt alebo 460 000 bajtov spolu). Dávka sa neodoslala. Skús menej variantov alebo kratšie video.')
    if not dry:
        source=dest/(bid+'.source.mp4')
        if not source.exists():
            source_fd,source_tmp=tempfile.mkstemp(dir=dest,suffix='.tmp')
            try:
                with os.fdopen(source_fd,'wb') as out, video.open('rb') as src:
                    import shutil
                    shutil.copyfileobj(src,out)
                os.replace(source_tmp,source)
            finally:
                if os.path.exists(source_tmp):os.unlink(source_tmp)
        elif source.stat().st_size!=video.stat().st_size:
            raise ValueError('Synchronizovaná kópia zdroja má iný rozmer. Skontroluj priečinok.')
    fd,tmp=tempfile.mkstemp(dir=dest,suffix='.tmp')
    try:
        with os.fdopen(fd,'wb') as f:
            with zipfile.ZipFile(f,'w',compression=zipfile.ZIP_STORED) as z:
                z.writestr('manifest.json',manifest)
                z.writestr('reference.jpg',reference)
                z.writestr('start.jpg',first)
                if video:z.write(video,'source.mp4')
        os.replace(tmp,target)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    if not dry: record_route(engine.data,bid,profile)
    return {'batch_id':bid,'file':target.name,'folder':str(dest),'profile':profile,'dry_run':dry,'created':True}


def validate_media(job,prompts):
    def parsed(p):
        try: value=json.loads(p)
        except (TypeError,ValueError):return {}
        return value if isinstance(value,dict) else {}
    schemas=[parsed(p) for p in prompts]
    marked=[p.get('reference_policy')=='seedance_single_start_video_v1' for p in schemas]
    if any(marked) and not all(marked):raise ValueError('Nesúhlasí schéma variantov.')
    two_refs=all(marked)
    if not two_refs or job.get('speech'):
        raise ValueError('Staré alebo nesprávne priradenie médií. Vyžaduje sa len úvodný záber a zdrojové video.')
    for schema,prompt in zip(schemas,prompts):
        tags={(k.lower(),n) for k,n in re.findall(r'(?<![a-zA-Z])@?(Image|Audio|Video)[ _]*(\d+)\b',prompt,re.I)}
        if set(schema.get('references',{}))!={'@Image 1','@Video 1'} or tags!={('image','1'),('video','1')}:
            raise ValueError('Seedance potrebuje iba @Image 1 a @Video 1. Odoslanie zastavené.')
    if two_refs and not all(p.get('creative_mode','lip_sync_dance')==job.get('mode') for p in schemas):
        raise ValueError('Nesúhlasí režim promptu a dávky.')
