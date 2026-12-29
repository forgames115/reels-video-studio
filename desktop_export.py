"""Group finished local and Drive media by model in the configured output folder, keeping original files."""
import ctypes
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path

import bridge_status

def _configured(name):
    import json
    config=Path(__file__).resolve().parent/'data'/'suite-paths.json'
    try:
        p=Path(json.loads(config.read_text(encoding='utf-8-sig'))[name])
        if p.is_absolute():return p
    except (OSError,ValueError,TypeError,KeyError):pass
    return None


def desktop_directory():
    # The program launcher still belongs on Desktop, independently of media destinations.
    buf=ctypes.create_unicode_buffer(32768)
    if ctypes.windll.shell32.SHGetFolderPathW(None,0x10,None,0,buf)!=0 or not buf.value:
        raise OSError("Desktop unavailable")
    return Path(buf.value)


def destination():
    return _configured('desktop_output') or desktop_directory()/"ReelStudio - Výstupy"


def archived_destination():
    return destination().parent / 'Archív modeliek'


def finished_destination():
    return _configured('finished_videos') or destination().parent/"Dokončené videá"


DRIVE=Path(os.environ['REELSTUDIO_GOOGLE_RESULTS']) if os.environ.get('REELSTUDIO_GOOGLE_RESULTS') else (_configured('google_results') or Path(__file__).resolve().parent/'data'/'BridgeResults')


def sources(row, bid, count):
    if not DRIVE.is_dir():
        raise FileNotFoundError
    folder = DRIVE if count == 1 else DRIVE / f"Reels-{row}-{bid}"
    prefix = f"Reels-{row}-"
    matches = sorted(p for p in folder.glob(prefix + "*.mp4")
                     if re.fullmatch(r"[a-zA-Z0-9_-]+", p.stem[len(prefix):])
                     and not p.is_symlink() and p.is_file())
    if len(matches) != count:
        raise ValueError("ambiguous") if len(matches) > count else FileNotFoundError()
    return matches


def copy_mp4(src, folder):
    return copy_media(src,folder,src.name)


def copy_media(src,folder,name):
    import filecmp
    size = src.stat().st_size
    with src.open("rb") as stream:
        if not size or (src.suffix.lower()==".mp4" and (size < 32 or stream.read(8)[4:] != b"ftyp")):
            raise OSError("Incomplete MP4")
        stream.seek(0)
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".part", delete=False) as tmp:
            part = Path(tmp.name)
            try:
                shutil.copyfileobj(stream, tmp, 1024 * 1024)
                tmp.flush()
                os.fsync(tmp.fileno())
            except Exception:
                tmp.close()
                part.unlink(missing_ok=True)
                raise
    try:
        if part.stat().st_size != size or src.stat().st_size != size:
            raise OSError("Incomplete transfer")
        for i in range(1000):
            target = folder / (name if not i else f"{Path(name).stem} ({i}){src.suffix}")
            if target.exists():
                if target.is_file() and not target.is_symlink() and filecmp.cmp(part, target, shallow=False):
                    return target
                continue
            try:
                # Windows rename is atomic and refuses an existing destination.
                part.rename(target)
                return target
            except FileExistsError:
                continue
        raise OSError("Filename conflict")
    finally:
        part.unlink(missing_ok=True)


def folder_label(ref):
    label=ref.get('display_name') or Path(ref.get('name') or 'Modelka').stem
    clean=''.join(c if c.isalnum() or c in ' _-' else '_' for c in label).strip()[:64].rstrip() or 'Modelka'
    if re.fullmatch(r'CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]',clean,re.I):
        clean='_'+clean
    return clean

def model_name(ref,refs=()):
    used=set()
    for item in list(refs)+[ref]:
        label=folder_label(item)
        name=label
        index=1
        while name.casefold() in used:
            index+=1
            name=f'{label} ({index})'
        if item['id']==ref['id']:
            ref['model_dir']=name
            return name
        used.add(name.casefold())


def folders(engine, rid, job=None):
    ref=next((x for x in engine.db['refs'] if x['id']==rid),None)
    if ref is None:
        name=(job or {}).get('model_dir') or 'Modelka-'+rid[:10]
        if not re.fullmatch(r'[\w ()-]+',name) or not name.strip():raise ValueError('Neplatný priečinok.')
    else:name=model_name(ref,engine.db['refs'])
    if job is not None:job['model_dir']=name
    base=(destination() if ref is not None else archived_destination())/name
    for p in (base,base/'Fotky',base/'Videá'):
        if p.is_symlink() or p.is_junction():raise OSError('Neplatný odkaz')
        p.mkdir(parents=True,exist_ok=True)
    return base


SPEECH_LANGS=('ENG','SK','GER','ITA')

def language_folder(base,lang):
    if lang not in SPEECH_LANGS:raise ValueError('Neplatný jazyk videa.')
    directory=base/lang
    if base.is_symlink() or base.is_junction() or directory.is_symlink() or directory.is_junction():
        raise OSError('Neplatný odkaz na priečinok.')
    directory.mkdir(parents=True,exist_ok=True)
    return directory

def export_speech(engine,job):
    with engine.lock:
        if job.get('state')!='done' or job.get('desktop_path') or not job.get('output_url'):return
        src=engine.path(job['output_url'])
        if job['lang'] not in SPEECH_LANGS:raise ValueError('Neplatný jazyk videa.')
        folder=folders(engine,job['ref_id'],job)/'Videá'
    name=f"Hlas-{job['lang']}-{job['id'][:12]}.mp4"
    if not re.fullmatch(r'Hlas-(?:ENG|SK|GER|ITA)-[\w-]+\.mp4',name):raise ValueError('Neplatné ID')
    target=copy_media(src,folder,name)
    with engine.lock:
        job.update(desktop_path=str(target),stage='Hotovo')
        engine.save()

def export_ready(engine,job):
    with engine.lock:
        if not any(j is job for j in engine.db['jobs']):return
        # The speaking job owns its MP4, including translated Studio skits.
        if job.get('speech') and any(t.get('parent_id')==job['id'] for t in engine.db.get('talk_jobs',[])):return
        photos=job['kind']=='image'
        work=[]
        for v in job['variants']:
            if v.get('state')!='done':continue
            for key,sub in [('output_url','Fotky' if photos else 'Videá'),('original_output_url','Fotky/Originály')]:
                url=v.get(key)
                if url and url in engine.db['assets']:
                    work.append((url,engine.path(url),sub,v['index']))
        if not photos:
            for i,path in enumerate(job.get('desktop_files') or [],1):
                if Path(path).parent.name=='Videá' and Path(path).parent.parent.parent in (destination(),archived_destination()):continue
                work.append(('mp4:'+path,Path(path),'Videá',i))
        work=[w for w in work if w[0] not in job.get('sorted_media',{})]
        if not work:return
        base=folders(engine,job['ref_id'],job)
        prefix=('Foto' if photos else 'Video')+'-'+job['id'][:12]
        if not re.fullmatch(r'[\w-]+',prefix):raise ValueError('Neplatné ID')
    copied={}
    for token,src,sub,index in work:
        if not src.is_file() or src.is_symlink():continue
        if src.suffix.lower() not in (('.png','.jpg','.jpeg','.webp') if photos else ('.mp4',)):continue
        dest=base/sub
        if dest.is_symlink() or dest.is_junction():raise OSError('Neplatný odkaz')
        dest.mkdir(exist_ok=True)
        name=f'{prefix}-{int(index):02}{src.suffix.lower()}'
        copied[token]=str(copy_media(src,dest,name))
    if copied:
        with engine.lock:
            job.setdefault('sorted_media',{}).update(copied)
            engine.save()


def prepare_models(engine):
    with engine.lock:
        changed=False
        for ref in engine.db['refs']:
            old=ref.get('model_dir')
            folders(engine,ref['id'])
            changed |= old!=ref['model_dir']
        if changed:engine.save()


def process(engine, job):
    bid = job.get("bridge_batch_id")
    record = bridge_status.read(engine.data, bid)
    if record.get("status") != "finished":
        return
    paths = []
    try:
        files = sources(record["row"], bid, job["count"])
        with engine.lock:
            dest=folders(engine,job['ref_id'],job)/'Videá'
        if job.get('folder'):
            local=Path(job['folder'])
            local.mkdir(parents=True,exist_ok=True)
            for source in files:copy_mp4(source,local)
        paths=[str(copy_mp4(p,dest)) for p in files]
        note='Uložené vo výstupoch · '+str(dest.relative_to(destination().parent))
    except FileNotFoundError:
        note = "Čakám na MP4 z Disku Google. Skontroluj synchronizáciu jednotky G."
    except ValueError:
        note = "Na Disku je viac súborov pre rovnaký riadok. Over výsledok v tabuľke."
    except OSError:
        note = "Kopírovanie sa zopakuje. Skontroluj Disk Google a voľné miesto vo výstupnom priečinku."
    with engine.lock:
        if not any(j is job for j in engine.db["jobs"]) or job.get("bridge_batch_id") != bid:
            return
        if note != job.get("desktop_note") or paths != job.get("desktop_files"):
            job.update(desktop_note=note, desktop_files=paths)
            job["events"].append(dict(time=time.strftime("%H:%M:%S"), message=note))
            try:
                engine.save()
            except Exception:
                job.pop("desktop_files", None)
                raise


def start(engine, closed):
    def run():
        while not closed.is_set():
            import logging
            try:prepare_models(engine)
            except Exception:logging.exception('ReelStudio model folders')
            with engine.lock:
                jobs=list(engine.db['jobs'])
                speech=[t for t in engine.db.get('talk_jobs',[]) if t.get('state')=='done' and not t.get('desktop_path') and t['id'] not in getattr(engine,'talk_poll',set())]
            for t in speech:
                if closed.is_set():return
                try:export_speech(engine,t)
                except Exception:logging.exception('ReelStudio language export failed')
            for job in jobs:
                if closed.is_set():return
                try:
                    if job['kind']=='video' and job.get('bridge_batch_id') and not job.get('desktop_files'):
                        process(engine,job)
                    export_ready(engine,job)
                except Exception:
                    logging.exception('ReelStudio desktop export failed')
            closed.wait(5)
    threading.Thread(target=run, daemon=True, name="reelstudio-desktop").start()
